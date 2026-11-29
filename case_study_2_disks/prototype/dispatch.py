"""Dispatcher for the disk case study. Runs queries following an arrival trace and decides the power of the volumes.

usage: python -I prototype/dispatch.py OUTDIR --trace TRACE.csv --policy L|T|Dd|Dc|D --profiles PROFILES.json
          [--eps 0.2] [--timer 10] [--lam 15] [--margin 5] [--mem 20GB] [--cg-limit 56G] [--dry]
TRACE.csv: columns arrival (sec), q, and optionally dims (v1|v4, default v1). A v4 query reads the dimension tables
  from a copy on v4: the profile's v1 is remapped to v4 and the worker is started with CS2_LAYOUT=prototype/layout_v4dims.json.
Policies:
  L  : all volumes always spinning (no power control)
  T  : a volume goes to STANDBY when not read for TIMER sec (the next read wakes it and waits)
  Dd : disk power-level windows: stop a volume until its next use, wake it lam sec before
  Dc : CPU control only (socket placement, uncore, frequency); volumes always spinning
  D  : Dd and Dc together (with queue reordering)
  Dp : like D, but a volume is not stopped if some possible query type cannot absorb its spin-up wait within its slack
  Dk : D with every arrival known in advance (--clairvoyant)
  Dt : disks only; absolute delay budget D_t (--dt sec); the set of volumes allowed to stop is chosen at start
  --notice SEC (without --owner only): a query is known SEC sec before its arrival; --clairvoyant is SEC = infinity.
Next use of a volume: for a running query, from the profile intervals and the position in the profile estimated from
  read_bytes in /proc/PID/io; for an arrived, not yet started query, from the expected start time plus the intervals.
  Queries that have not arrived are unknown unless --notice / --clairvoyant. A volume used by a running query is not
  stopped until that query ends.
With --owner SOCKET the volume power commands are not issued here; power-level windows (per-volume quiet-until, budget,
  floor) are sent to owner.py. The gate starts a query only when the owner acks that all its volumes are READY, and
  sends bye at the end. --client is the name given to the owner, --t-base the common time origin of the arrivals.
Output: OUTDIR/events.log (time kind args), queries.csv (per-query arrival, launch, end, response), uncore log of the
  frequency daemon. Power sampling is run separately.
"""
import argparse
import csv
import itertools
import json
import os
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cs_lib  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
WS = cs_lib.WS
PY = os.environ.get("CS2_PYTHON", f"{WS}/venv/bin/python")
WORKER = f"{HERE}/worker.py"
FREQD = os.environ.get("CS2_FREQD", os.path.join(WS, "sys", "freqd.py"))
LAYOUT_V4DIMS = f"{HERE}/layout_v4dims.json"     # dimension tables read from v4 (queries with dims = v4)
CG = os.environ.get("CS2_CGROUP", "/sys/fs/cgroup/cs2")
SOCK_CPUS = {0: ",".join(str(c) for c in range(0, 56, 2)), 1: ",".join(str(c) for c in range(1, 56, 2))}
TCK = os.sysconf("SC_CLK_TCK")
FMIN, FMAX = 1000000, 3700000


def sudo(*cmd):
    subprocess.run(["sudo", "-n", *cmd], stdin=subprocess.DEVNULL, check=True)


def remap_profile(p, frm, to):
    """Copy of profile p with volume frm renamed to to (vols, intervals, mb)."""
    p = json.loads(json.dumps(p))
    p["vols"] = sorted(to if v == frm else v for v in p["vols"])
    for k in ("intervals", "mb"):
        if isinstance(p.get(k), dict) and frm in p[k]:
            p[k][to] = p[k].pop(frm)
    return p


def read_bytes(pid):
    try:
        for line in open(f"/proc/{pid}/io"):
            if line.startswith("read_bytes:"):
                return int(line.split()[1])
    except OSError:
        pass
    return None


class Freqd:
    """Drives the frequency daemon (root) through FIFOs; the daemon restores the initial state at exit."""

    def __init__(self, outdir):
        self.cmdp, self.ackp = f"{outdir}/freqd.cmd", f"{outdir}/freqd.ack"
        for p in (self.cmdp, self.ackp):
            if not os.path.exists(p):
                os.mkfifo(p)
        self.proc = subprocess.Popen(["sudo", "-n", "taskset", "-c", "53", "python3", "-I", FREQD, self.cmdp, self.ackp,
                                      f"{outdir}/uncore.log"], stdin=subprocess.DEVNULL,
                                     stdout=open(f"{outdir}/freqd.log", "w"), stderr=subprocess.STDOUT)
        self.cmd = open(self.cmdp, "w", buffering=1)
        self.ack = open(self.ackp)
        self.lock = threading.Lock()

    def __call__(self, line):
        with self.lock:
            self.cmd.write(line + "\n")
            out = self.ack.readline().strip()
        if not out.startswith("ok"):
            raise RuntimeError(f"freqd: {line} -> {out}")
        return out

    def close(self):
        self.cmd.close()
        self.proc.wait(timeout=30)


class OwnerClient:
    """Replaces VolumePower when going through owner.py: sends power-level windows instead of power commands.
    Volume state (READY or not) is learned from the owner's notify and ack messages."""

    def __init__(self, path, vols, log, name):
        self.vols, self.log, self.name = vols, log, name
        self.state = {v: "off" for v in vols}
        self.cv = threading.Condition()
        self.acks = {}
        self.seq = 0
        self.got_state = False
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.wlock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()
        self._send({"op": "hello", "client": name})
        with self.cv:
            self.cv.wait_for(lambda: self.got_state, timeout=10)
        log("owner_connect", name, " ".join(f"{v}={self.state[v]}" for v in vols))

    def _send(self, obj):
        with self.wlock:
            self.sock.sendall((json.dumps(obj) + "\n").encode())

    def _reader(self):
        f = self.sock.makefile("r")
        for line in f:
            m = json.loads(line)
            with self.cv:
                if m["op"] == "state":
                    for v, r in m["ready"].items():
                        self.state[v] = "on" if r else "off"
                    self.got_state = True
                elif m["op"] == "notify":
                    self.state[m["vol"]] = "on" if m["ev"] == "READY" else "off"
                    self.log("owner_notify", m["vol"], m["ev"])
                elif m["op"] == "ack":
                    self.acks[m["seq"]] = m["ready"]
                    for v, r in m["ready"].items():
                        self.state[v] = "on" if r else "off"
                self.cv.notify_all()
        self.log("owner_eof")
        with self.cv:
            for v in self.state:
                self.state[v] = "off"     # without an owner no volume may be read (the gate blocks)
            self.cv.notify_all()

    def ready(self, v):
        return self.state[v] == "on"

    def publish(self, w, ack=False, timeout=5.0):
        """w = {vol: [quiet_until (time, 0 = now, None = inf), budget (sec, None = inf), floor]}. With ack, returns the READY table."""
        msg = {"op": "publish", "w": w}
        with self.cv:
            self.seq += 1
            s = self.seq
        if ack:
            msg["seq"] = s
        self._send(msg)
        if not ack:
            return None
        with self.cv:
            self.cv.wait_for(lambda: s in self.acks, timeout=timeout)
            return self.acks.pop(s, {})

    def start(self, v):
        pass       # the owner wakes volumes (the gate sends floor = 1)

    def stop(self, v):
        raise RuntimeError("no stop commands when going through the owner")

    def bye(self):
        try:
            self._send({"op": "bye"})
            self.sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass


class Query:
    def __init__(self, idx, arrival, q, prof):
        self.idx, self.arrival, self.q, self.prof = idx, arrival, q, prof
        self.proc = None
        self.t_launch = self.t_end = None
        self.socket = None          # None = both sockets (unpinned)
        self.out = None
        self.pos = 0.0              # position in the profile [sec]
        self.last_rb = 0
        self.last_t = None
        self.cum = prof["cum_read"]  # [[t, MB], ...]
        self.vols = prof["vols"]
        self.ivals = prof["intervals"]
        self.light = None           # one socket suffices (from the ratio of calibration runs S0 and L)
        self.notice = None          # sec before arrival from which the query is known (None = unknown until arrival, inf = --clairvoyant)
        self.known_logged = False   # whether the early-known time was logged (--notice)
        self.t_gate = None          # time the gate started waiting for volumes to spin up
        self.dims = "v1"            # volume holding the dimension tables (dims column of the trace)
        self.layout = None          # CS2_LAYOUT passed to the worker (when dims = v4)

    def known_ahead(self, now):
        """Whether this not yet arrived query is known at time now (from SEC sec before arrival with --notice,
        always with --clairvoyant). After arrival the caller handles it with now >= arrival_abs."""
        return self.notice is not None and now >= self.arrival_abs - self.notice

    def update_pos(self, now):
        """Estimate the profile position from read_bytes; if no read progress, advance by wall clock (up to the next read interval)."""
        rb = read_bytes(self.proc.pid)
        if rb is None:
            return
        mb = rb / 1e6
        if self.last_t is None:
            self.last_t = now
        if rb > self.last_rb:
            # invert the cumulative read curve
            t_at = self.pos
            for t, m in self.cum:
                if m >= mb:
                    t_at = t
                    break
            else:
                t_at = self.cum[-1][0] if self.cum else self.pos
            self.pos = max(self.pos, t_at)
            self.last_rb = rb
        else:
            nxt = min([s for iv in self.ivals.values() for s, e in iv if s > self.pos] or [self.prof["dur"]])
            self.pos = min(self.pos + (now - self.last_t), nxt)
        self.last_t = now

    def next_use(self, v, now, est_start=None):
        """Seconds until the next use of volume v (0 if in use, None if never again).
        For a query not yet started, counted from the expected start est_start (sec from now); every volume
        the query uses is needed at start because ATTACH reads the catalog."""
        iv = self.ivals.get(v, [])
        if self.proc is None:
            if v not in self.vols or (now < self.arrival_abs and not self.known_ahead(now)):
                return None   # a query that has not arrived is unknown
            return max(self.arrival_abs - now, est_start or 0.0)
        for s, e in iv:
            if s <= self.pos <= e + 2:
                return 0.0
            if s > self.pos:
                return s - self.pos
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--trace", required=True)
    ap.add_argument("--policy", choices=["L", "T", "Dd", "Dc", "D", "Dp", "Dk", "Dt"], required=True)
    ap.add_argument("--profiles", required=True)
    ap.add_argument("--eps", type=float, default=0.2)
    ap.add_argument("--timer", type=float, default=10)
    ap.add_argument("--lam", type=float, default=25, help="sec from wake-up until the volume can be read (matches the VolumePower wait of 20-35 sec)")
    ap.add_argument("--stop-per-disk", type=float, default=2.3,
                    help="sec per disk until the stop command completes (the controller processes a few disks at a time)")
    ap.add_argument("--mpl", type=int, default=2, help="maximum number of concurrent queries")
    ap.add_argument("--reorder", action="store_true",
                    help="pick first the queued query that needs only spinning volumes (policy D); do not delay beyond the slack")
    ap.add_argument("--margin", type=float, default=5)
    ap.add_argument("--mem", default="20GB")
    ap.add_argument("--cg-limit", default="56G")
    ap.add_argument("--io-fmax", type=int, default=2000000, help="core frequency cap [kHz] in I/O-bound intervals (Dc, D)")
    ap.add_argument("--io-umax", type=int, default=1600000, help="uncore frequency cap [kHz] in I/O-bound intervals (Dc, D)")
    ap.add_argument("--dry", action="store_true", help="do not start workers (check the control flow only)")
    ap.add_argument("--clairvoyant", action="store_true", help="queries are known before arrival (default: unknown)")
    ap.add_argument("--notice", type=float, help="know each query SEC sec before arrival (without --owner only; --clairvoyant is SEC = inf)")
    ap.add_argument("--dt", type=float, default=0.0, help="policy Dt: absolute delay budget D_t [sec]")
    ap.add_argument("--owner", help="Unix socket of the window adapter (owner.py); if given, send power-level windows instead of power commands")
    ap.add_argument("--client", default="A", help="client name given to the owner")
    ap.add_argument("--t-base", type=float, help="time origin of arrivals (epoch sec); aligns two dispatchers")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    with open(f"{a.outdir}/dispatch.pid", "w") as f:
        f.write(str(os.getpid()))
    pol = a.policy
    if pol == "Dk":            # D with every arrival known in advance
        a.clairvoyant = True
    if pol in ("D", "Dp", "Dk"):
        a.reorder = True
    if a.notice is not None:
        if a.clairvoyant:
            raise SystemExit("--notice cannot be combined with --clairvoyant (including policy Dk); --clairvoyant is notice = inf")
        if a.owner:
            raise SystemExit("--notice is for runs without --owner (the budget sent to the owner depends on --clairvoyant only)")
        if a.notice < 0:
            raise SystemExit("--notice must be >= 0")
    notice = float("inf") if a.clairvoyant else a.notice     # None = unknown until arrival
    disk_ctl = pol in ("Dd", "D", "Dp", "Dk", "Dt")
    cpu_ctl = pol in ("Dc", "D", "Dp", "Dk")
    prof = json.load(open(a.profiles))
    vols = cs_lib.load_volumes()
    evf = open(f"{a.outdir}/events.log", "a", buffering=1)
    lock = threading.Lock()

    def ev(kind, *x):
        with lock:
            evf.write(f"{time.time():.3f} {kind} " + " ".join(str(y) for y in x) + "\n")

    vp = OwnerClient(a.owner, vols, ev, a.client) if a.owner else cs_lib.VolumePower(vols, ev)
    trace = [(float(r["arrival"]), int(r["q"]), (r.get("dims") or "v1").strip())
             for r in csv.DictReader(open(a.trace))]
    qs = []
    for i, (arr, q, dims) in enumerate(trace):
        if dims not in ("v1", "v4"):
            raise SystemExit(f"trace row {i}: dims={dims} (v1 or v4)")
        p = prof[f"q{q:02d}:L"]
        if dims == "v4":
            p = remap_profile(p, "v1", "v4")
        x = Query(i, arr, q, p)
        x.dims = dims
        x.layout = LAYOUT_V4DIMS if dims == "v4" else None
        s0 = prof.get(f"q{q:02d}:S0")
        x.light = bool(s0) and s0["dur"] <= (1 + a.eps / 2) * p["dur"]
        x.cores1 = s0["mean_cores"] if s0 else p["mean_cores"]   # mean cores used on one socket (28 threads)
        x.notice = notice
        qs.append(x)
    ev("dispatch_start", f"policy={pol}", f"n={len(qs)}", f"eps={a.eps}",
       f"notice={'-' if notice is None else ('inf' if notice == float('inf') else notice)}",
       f"clairvoyant={a.clairvoyant}", f"lam={a.lam}", f"margin={a.margin}", f"mpl={a.mpl}")
    # log the volumes and tables in use (set by CS2_VOLS, CS2_LAYOUT and the trace dims; see cs_lib)
    bound = sorted({v for x in qs for v in x.vols})     # volumes read by the queries of this trace
    ev("volumes", " ".join(f"{v}={len(vols[v]['dids'])}" for v in vols), f"layout={cs_lib.LAYOUT or '-'}",
       "tables=" + ",".join(f"{t}:{v}" for t, v in cs_lib.TABLE_VOL.items()),
       f"dims_v4={sum(1 for x in qs if x.dims == 'v4')}", "bound=" + ",".join(bound),
       "per_vol=" + ",".join(f"{v}:{sum(1 for x in qs if v in x.vols)}" for v in vols))
    unread = [v for v in vols if v not in bound]
    if unread:
        # a volume no query reads would show an apparent saving just by being stopped
        ev("warn_vols_unread", ",".join(unread))
        print(f"warning: no query in the trace reads {','.join(unread)}", file=sys.stderr)
    sudo("mkdir", "-p", CG)
    sudo("sh", "-c", f"echo {a.cg_limit} > {CG}/memory.max; echo 0 > {CG}/memory.swap.max")
    fq = Freqd(a.outdir)
    ev("freqd", fq("state"))
    sudo("sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches")
    t_base = a.t_base or time.time()
    if a.t_base:
        time.sleep(max(0.0, a.t_base - time.time()))
    for x in qs:
        x.arrival_abs = t_base + x.arrival
    stop_time = {v: max(7.0, a.stop_per_disk * len(vols[v]["dids"])) for v in vols}
    # Dp: v may be stopped only if every possible query type that uses v can absorb the spin-up wait (lam)
    # within its slack eps x standalone time
    types = {int(k[1:3]): pr for k, pr in prof.items() if k.endswith(":L")}
    if any(x.dims == "v4" for x in qs):
        # add the variants reading dimension tables from v4 to the possible types
        types = {**{(q, "v1"): pr for q, pr in types.items()},
                 **{(q, "v4"): remap_profile(pr, "v1", "v4") for q, pr in types.items() if "v1" in pr["vols"]}}
    may_stop = {v: all(a.eps * pr["dur"] >= a.lam for pr in types.values() if v in pr["vols"]) for v in vols}
    if pol == "Dp":
        ev("may_stop", " ".join(f"{v}={may_stop[v]}" for v in vols))
    ev("stop_time", " ".join(f"{v}={t:.0f}" for v, t in stop_time.items()))
    # Dt: owner rule lam(n) <= budget. The restore latency depends on the number n of disks woken together:
    #   lam_eff(n) = remaining time of the disk group being stopped (up to 6.6 sec)
    #                + spin-up wait VolumePower.ready_wait(n) + margin.
    # Choose once at start the set of stoppable volumes such that, for every query type, lam_eff of the disks it would
    # wake fits its budget max(eps * R, D_t), maximizing (disks stopped) x (fraction of types not using the volume).
    # Volumes outside the set are never stopped.
    allowed = {v: True for v in vols}
    if pol == "Dt":
        def lam_eff(n):
            return 6.6 + cs_lib.VolumePower.ready_wait(n) + a.margin
        tl = list(types.values())
        bud = [max(a.eps * pr["dur"], a.dt) for pr in tl]
        ndisk = {v: len(vols[v]["dids"]) for v in vols}
        unused = {v: sum(1 for pr in tl if v not in pr["vols"]) / len(tl) for v in vols}
        best, best_score = (), 0.0
        names = sorted(vols)
        for r in range(1, len(names) + 1):
            for S in itertools.combinations(names, r):
                ok = all(lam_eff(sum(ndisk[v] for v in S if v in pr["vols"])) <= b
                         for pr, b in zip(tl, bud) if any(v in pr["vols"] for v in S))
                score = sum(ndisk[v] * unused[v] for v in S)
                if ok and score > best_score:
                    best, best_score = S, score
        allowed = {v: v in best for v in vols}
        ev("dt_allowed", f"dt={a.dt}", " ".join(f"{v}={allowed[v]}" for v in vols),
           f"lam_eff_le13={lam_eff(1):.1f}", f"lam_eff_gt13={lam_eff(vp.GROUP + 1):.1f}",
           f"lam_eff_gt26={lam_eff(2 * vp.GROUP + 1):.1f}", f"min_budget={min(bud):.1f}")
    md_last = {v: cs_lib.md_read_sectors(vols[v]["md"]) for v in vols}
    md_last_change = {v: time.time() for v in vols}
    was_ready = {v: True for v in vols}
    cur_cpu = {}   # CPU settings already sent (not resent)

    def set_cpu(key, line):
        if cur_cpu.get(key) != line:
            fq(line)
            cur_cpu[key] = line
            ev("cpu", line)

    def launch(x):
        if cpu_ctl and x.light:
            run_ = [y for y in qs if y.proc and y.t_end is None]
            cores = {s: sum(y.cores1 for y in run_ if y.socket == s) for s in (0, 1)}
            both = any(y.socket is None for y in run_)
            # a query that fits on one socket goes to socket 0 while the total cores stay within 14
            # (leaving the other idle); otherwise to the other socket
            if both or cores[0] + x.cores1 <= 14:
                x.socket = 0
            elif cores[1] + x.cores1 <= 14 or cores[1] < cores[0]:
                x.socket = 1
            else:
                x.socket = 0
        threads = 28 if x.socket is not None else 56
        cmd = [PY, "-I", WORKER, str(x.q), "--threads", str(threads), "--mem", a.mem]
        if x.socket is not None:
            cmd = ["numactl", f"--membind={x.socket}"] + cmd + ["--cpus", SOCK_CPUS[x.socket]]
        x.t_launch = time.time()
        ev("launch", x.idx, f"q{x.q:02d}", f"socket={x.socket}", f"threads={threads}", f"dims={x.dims}")
        if a.dry:
            x.proc = subprocess.Popen(["sleep", str(x.prof["dur"])])
        else:
            env = dict(os.environ)
            if x.layout:
                env["CS2_LAYOUT"] = x.layout
            x.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True, env=env)
            sudo("sh", "-c", f"echo {x.proc.pid} > {CG}/cgroup.procs")

    # budget sent to the owner: inf (None) if arrivals are known, else the minimum of max(eps * R, D_t) over possible types
    budget_pub = {v: None if a.clairvoyant else
                  min([max(a.eps * pr["dur"], a.dt) for pr in types.values() if v in pr["vols"]] or [0.0]) for v in vols}
    win, last_win, last_pub = {}, None, 0.0
    # initial state (decided by the owner when --owner is used)
    if disk_ctl and not a.owner:
        for v in vols:
            nu = [n for n in (y.next_use(v, time.time()) for y in qs) if n is not None]
            if (not nu or min(nu) > stop_time[v] + a.lam + a.margin) and (pol != "Dp" or may_stop[v]) and allowed[v]:
                vp.stop(v)
    if cpu_ctl:
        set_cpu("u1", "uncore 1200000 1200000 1")
        set_cpu("u0", "uncore dyn 0")
    try:
        while True:
            now = time.time()
            if a.notice is not None:
                # log the time a query became known (--notice SEC; at 0.5 sec loop granularity)
                for x in qs:
                    if not x.known_logged and x.proc is None and x.known_ahead(now):
                        x.known_logged = True
                        ev("known", x.idx, f"q{x.q:02d}", f"ahead={x.arrival_abs - now:.1f}", f"notice={a.notice}")
            # arrival and launch (up to MPL at once; queue in arrival order, or with --reorder spinning-volume queries first)
            nrun = sum(1 for x in qs if x.proc and x.t_end is None)
            waiting = [x for x in qs if x.proc is None and now >= x.arrival_abs]
            # launch gate: do not launch until all volumes the query uses are "on" (spun up), so that no I/O
            # reaches a stopped or spinning-up disk; wake them if stopped.
            while waiting and nrun < a.mpl:
                pick = waiting[0]
                if a.reorder:
                    def cost(x):
                        overdue = (now - x.arrival_abs) > a.eps * x.prof["dur"]   # queries that used up their slack go first
                        return (0 if overdue else 1, sum(1 for v in x.vols if not vp.ready(v)), x.idx)
                    pick = min(waiting, key=cost)
                if a.owner:
                    # send floor = 1 for the volumes used; launch if the owner acks all READY
                    rd = vp.publish({v: [0, budget_pub[v], 1] for v in pick.vols}, ack=True)
                    notready = [v for v in pick.vols if not rd.get(v)]
                    last_win = None     # owner values changed: resend all volumes in the next loop
                else:
                    notready = [v for v in pick.vols if not vp.ready(v)]
                if notready:
                    for v in notready:
                        vp.start(v)
                    if pick.t_gate is None:
                        pick.t_gate = now
                        ev("gate_wait", pick.idx, f"q{pick.q:02d}", "+".join(notready))
                    break   # keep arrival (or pick) order and wait for spin-up
                launch(pick)
                waiting.remove(pick)
                nrun += 1
            # completion
            running = []
            for x in qs:
                if x.proc and x.t_end is None:
                    if x.proc.poll() is not None:
                        x.t_end = time.time()
                        if not a.dry:
                            out = x.proc.stdout.read().strip().splitlines()
                            x.out = json.loads(out[-1]) if out and out[-1].startswith("{") else None
                        ev("end", x.idx, f"q{x.q:02d}", f"rc={x.proc.returncode}",
                           f"resp={x.t_end - x.arrival_abs:.2f}")
                    else:
                        x.update_pos(now)
                        running.append(x)
            # volumes
            for v in vols:
                cur = cs_lib.md_read_sectors(vols[v]["md"])
                if cur != md_last[v]:
                    md_last[v], md_last_change[v] = cur, now
                    if not vp.ready(v):           # read on a volume that is not awake (must not happen)
                        ev("UNSAFE_READ", v, vp.state[v])
                if vp.ready(v) and not was_ready[v]:
                    md_last_change[v] = now       # count the spin-up completion time as the last read time (timer emulation)
                was_ready[v] = vp.ready(v)
                # volumes used by queries waiting at the gate (with a real timer, the read that woke the disk would be waiting)
                pending = any(v in y.vols for y in qs if y.proc is None and y.t_gate is not None)
                # volumes used by a running query (ATTACHed) are not stopped until the query ends,
                # because the "no more reads" prediction from the calibration profile can be wrong
                in_use_later = any(v in y.vols for y in running)
                if pol == "T":
                    # timer emulation: stop after TIMER sec without reads, except volumes a running query uses later
                    # (a real timer would wake on the read and wait)
                    if vp.state[v] == "on" and now - md_last_change[v] >= a.timer and not in_use_later \
                            and not pending:
                        vp.stop(v)
                elif disk_ctl:
                    rem = sorted(max(y.prof["dur"] - y.pos, 0) for y in qs if y.proc and y.t_end is None)
                    queued = [y for y in qs if y.proc is None and (now >= y.arrival_abs or y.known_ahead(now))]
                    nu = [n for n in (y.next_use(v, now) for y in qs if y.proc and y.t_end is None) if n is not None]
                    free = a.mpl - len(rem)
                    for k, y in enumerate(queued):   # expected start: now if a slot is free, else when the k-th running query is expected to end
                        est = 0.0 if k < free else (rem[min(k - free, len(rem) - 1)] if rem else 0.0)
                        n = y.next_use(v, now, est)
                        if n is not None:
                            nu.append(n)
                    nxt = min(nu) if nu else None
                    if a.owner:
                        # power-level window: floor = 1 and quiet-until = now if in use (by a running query or one waiting
                        # at the gate); otherwise the time of the next use (inf if unknown). Nothing is sent for volumes
                        # this trace does not read (then only the other client decides them).
                        if v in bound:
                            fl = 1 if (in_use_later or pending) else 0
                            win[v] = [0 if fl else (None if nxt is None else round(now + nxt)), budget_pub[v], fl]
                        continue
                    # do not stop a volume a running query uses later (a wrong prediction would read a stopped disk)
                    if vp.state[v] == "on" and (nxt is None or nxt > stop_time[v] + a.lam + a.margin) \
                            and not in_use_later \
                            and now - md_last_change[v] > 2 and (pol != "Dp" or may_stop[v]) and allowed[v]:
                        vp.stop(v)
                        ev("decide_stop", v, f"next={nxt}")
                    elif vp.state[v] in ("off", "stopping") and nxt is not None and nxt <= a.lam + a.margin:
                        vp.start(v)
                        ev("decide_start", v, f"next={nxt:.1f}")
            if a.owner and disk_ctl and win and (win != last_win or now - last_pub >= 5.0) \
                    and not all(x.t_end is not None for x in qs):    # nothing is sent after all queries end (the owner wakes volumes on bye)
                vp.publish(dict(win))
                last_win, last_pub = dict(win), now
            # CPU
            if cpu_ctl:
                for s in (0, 1):
                    mine = [x for x in running if x.socket == s]
                    shared = [x for x in running if x.socket is None]
                    if not mine and not shared:
                        set_cpu(f"u{s}", f"uncore 1200000 1200000 {s}")
                        set_cpu(f"f{s}", f"fmax {FMIN} {SOCK_CPUS[s]}")
                    else:
                        # if every query on this socket is in an I/O interval, cap core and uncore frequency
                        io = all(any(s_ <= x.pos <= e_ for iv in x.ivals.values() for s_, e_ in iv)
                                 and x.prof["mean_cores"] < 14 for x in mine + shared)
                        if io:
                            set_cpu(f"u{s}", f"uncore 1200000 {a.io_umax} {s}")
                            set_cpu(f"f{s}", f"fmax {a.io_fmax} {SOCK_CPUS[s]}")
                        else:
                            set_cpu(f"u{s}", f"uncore dyn {s}")
                            set_cpu(f"f{s}", f"gov powersave {SOCK_CPUS[s]}")
            if all(x.t_end is not None for x in qs):
                break
            time.sleep(0.5)
    finally:
        for x in qs:
            if x.proc and x.t_end is None:
                x.proc.kill()
        if a.owner:
            vp.bye()
            ev("owner_bye")
        elif pol != "L":
            vp.start_all_sync()
            ev("vols_all_on")
        fq.close()
        ev("dispatch_end")
        with open(f"{a.outdir}/queries.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["idx", "q", "arrival", "t_launch", "t_end", "resp", "socket", "light", "rows", "hash", "gate_wait",
                        "dims"])
            for x in qs:
                w.writerow([x.idx, x.q, f"{x.arrival_abs:.3f}", f"{x.t_launch:.3f}" if x.t_launch else "",
                            f"{x.t_end:.3f}" if x.t_end else "",
                            f"{x.t_end - x.arrival_abs:.2f}" if x.t_end else "", x.socket, x.light,
                            (x.out or {}).get("rows", ""), (x.out or {}).get("hash", ""),
                            f"{x.t_launch - x.t_gate:.2f}" if x.t_gate and x.t_launch else "", x.dims])


if __name__ == "__main__":
    main()
