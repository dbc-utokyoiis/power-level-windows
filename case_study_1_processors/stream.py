"""Dispatcher: a stream of announced queries on one CPU package under several processor-level policies.

  stream.py run --schedule SCHED.json --profile PROFILE.json --levels LEVELS.json --policies T,K0,W0.5
                   --reps 3 --db DB --qdir DIR --out OUT --temp-dir DIR [--cmd FIFO --ack FIFO] [--adapter-sock S]

One DuckDB process (16 threads on the package's cores) runs every policy in turn, so that all of them share the same
buffer pool and memory placement; the order of the policies rotates from one repetition to the next.
Each run replays the same schedule from a fresh origin: query i is started when its arrival time has come and the
previous query has ended (one query at a time, FIFO), and the run lasts the schedule's fixed span.

Policies (eps = the slowdown bound; R_q = the query's full-power execution time from the profile):
  T        off-the-shelf: the processor state found at start (intel_pstate + HWP, powersave, EPP; uncore dynamic).
           No windows are sent; the window adapter, with no live session, leaves the state as found.
  F<eps>   one fixed level for every query: the level with the least predicted energy above idle over the schedule
           among those that keep every query type's execution within (1 - margin)(1 + eps) R_q, kept
           for the whole run. With an adapter it is set the same way as W's levels (a constant window: that level
           needed now, re-sent as a heartbeat), so that F and W differ only in which level they ask for; without
           one, through the frequency daemon (cap and uncore range of the package).
           With --rule lowest: the lowest such level.
  W<eps>   power-level windows. Before each query, the dispatcher takes the level with the least predicted energy
           above idle such that (a) its wait so far plus its predicted execution stays within (1 - margin)(1 + eps) R_q
           and (b) the next announced query, if it arrives before this one would end, can still meet its own bound at
           the highest level. It publishes the window (levels up to the chosen one are needed now; higher levels are
           next needed at the next query's predicted start), waits for the adapter's ack (the domain-ready gate,
           counted in the response time), and runs the query. Between queries, the levels up to the one predicted for
           the next query are next needed at its arrival. The window is re-sent every second as a heartbeat.
           With --rule lowest: the lowest level that meets (a) and (b), whatever its predicted energy.
  K<k>     level k (index, lowest = 0) kept for the whole run through the adapter, whatever eps: a static setting.
  N        notice only: every query needs the highest level, announced as its next use at its arrival; between
           queries no level is needed until then (the adapter raises the level --lead seconds before the arrival).
           The window says when, not which level.
  U<eps>   like W, but the adapter runs in "uncomb" mode: each session's own decision is written to the domain when
           it changes (the last change wins), and the ack never holds a query (per-engine control, as if each engine
           wrote the shared setting itself). Only meaningful with two or more tenants.
  X<eps>   like W, and a query whose type is listed in --remote-need TYPE:LEVEL also announces that level as needed
           now to the other packages' adapters (--remote-socks) while it runs (it waits for their acks too); each of
           those adapters combines it with its own tenant's window. For a query type that leans on the other
           sockets' uncore.
  G<eps>   idle-low only: every query runs at F<eps>'s fixed level, and between queries the package is at the
           lowest level (announced like W, with the fixed level as each query's next need). It stands in for a
           passive controller that lowers the uncore while the package's cores are idle; W - G is the part that only
           per-query levels give.
  D<eps>   like U, but the adapter runs in "direct" mode: every window this engine sends (not the heartbeat) writes
           the level it needs now to the shared domain, so each engine sets the domain at its own query starts and
           ends, the latest writer winning.
  L<eps>   a load-watching controller that uses no window (the load watcher): the adapter runs in "passive" mode
           and, every --passive-poll seconds, reads its domain's CPU load from /proc/stat; above --passive-thr it
           raises the domain to F<eps>'s fixed level at once, and after --passive-hold idle polls it lowers it to the
           lowest level. The engine only keeps a session alive and never waits (like T).
Two or more tenants: run one stream.py per tenant with --tenant NAME --cores LIST --barrier DIR
--parties N and the same --policies, --reps and --span; each run starts at a common origin agreed through the
barrier directory, and only the tenant given --cmd/--ack (frequency daemon) reads RAPL. Outputs get the suffix _NAME.
Rules (--rule): energy (default) or lowest. The levels are ordered lowest first and the conditions are monotone in
the level, so "lowest" is the first level that meets them.
Outputs in --out: queries.csv, runs.csv (with RAPL of every package when the frequency daemon is given), events.txt.
"""
import argparse
import csv
import json
import os
import socket
import threading
import time

import duckdb

SYS = "/sys/devices/system/cpu"


class Freqd:
    def __init__(self, cmd, ack):
        self.cmd = open(cmd, "w", buffering=1)
        self.ack = open(ack)

    def __call__(self, line):
        self.cmd.write(line + "\n")
        out = self.ack.readline().strip()
        if not out.startswith("ok"):
            raise RuntimeError(f"freqd: {line} -> {out}")
        return out

    def rapl(self):
        return [int(x) for x in self("rapl").split()[1:]]


def rapl_diff(r0, r1):
    n = (len(r0) - 2) // 2
    pmax, dmax = r0[-2], r0[-1]
    return [(b - a) % m for a, b, m in zip(r0[:2 * n], r1[:2 * n], [pmax] * n + [dmax] * n)]


class AdapterClient:
    def __init__(self, path, session, nlevels):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.connect(path)
        self.f = self.s.makefile("r")
        self.session, self.n = session, nlevels
        self.lock = threading.Lock()
        self.seq = 0
        self.last = None
        self.stop = threading.Event()
        self.hb = None

    def _send(self, msg):
        with self.lock:
            self.s.sendall((json.dumps(msg) + "\n").encode())
            rep = json.loads(self.f.readline())
        if "error" in rep:
            raise RuntimeError(f"adapter: {rep}")
        return rep

    def hello(self):
        rep = self._send({"op": "hello", "session": self.session})
        self.stop.clear()
        self.hb = threading.Thread(target=self._heartbeat, daemon=True)
        self.hb.start()
        return rep

    def publish(self, next_use, hb=False):
        self.seq += 1
        self.last = list(next_use)
        msg = {"op": "publish", "session": self.session, "seq": self.seq, "next_use": self.last, "restore_limit": None}
        if hb:
            msg["hb"] = True  # the adapter's direct mode does not write on heartbeats
        return self._send(msg)

    def mode(self, m, **kw):
        key = (m, tuple(sorted(kw.items())))
        if getattr(self, "_mode", None) != key:
            self._send({"op": "mode", "session": self.session, "mode": m, **kw})
            self._mode = key

    def _heartbeat(self):
        while not self.stop.wait(1.0):
            if self.last is not None:
                self.publish(self.last, hb=True)

    def bye(self):
        self.stop.set()
        if self.hb:
            self.hb.join()
        self.last = None
        return self._send({"op": "bye", "session": self.session})


def socket0_cores():
    """Socket 0's physical cores, one logical CPU each (the first sibling)."""
    cpus = []
    for c in sorted(int(d[3:]) for d in os.listdir(SYS) if d.startswith("cpu") and d[3:].isdigit()):
        if int(open(f"{SYS}/cpu{c}/topology/physical_package_id").read()) != 0:
            continue
        first = open(f"{SYS}/cpu{c}/topology/thread_siblings_list").read().strip().replace("-", ",").split(",")[0]
        if int(first) == c:
            cpus.append(c)
    return cpus


def cpulist(spec):
    out = []
    for part in spec.split(","):
        lo, _, hi = part.partition("-")
        out += range(int(lo), int(hi or lo) + 1)
    return out


def pin_all_threads(cpus):
    for tid in os.listdir("/proc/self/task"):
        try:
            os.sched_setaffinity(int(tid), cpus)
        except OSError:
            pass


class Stream:
    def __init__(self, a):
        self.a = a
        self.sched = json.load(open(a.schedule))
        self.prof = json.load(open(a.profile))
        # --rhat-json: the estimate R^_q of each kind used for the bound (default: the profile's time at the highest level)
        self.rhat_over = json.load(open(a.rhat_json)) if getattr(a, "rhat_json", None) else None
        self.levels = json.load(open(a.levels))
        self.names = [lv["name"] for lv in self.levels["levels"]]
        self.top = len(self.names) - 1
        self.idle_ac = self.prof["idle_ac_w"]
        qset = sorted({q for _, q in self.sched["arrivals"]})
        missing = [(q, n) for q in qset for n in self.names if n not in self.prof["queries"].get(q, {})]
        if missing:
            raise SystemExit(f"profile lacks {missing[:5]} ...")
        self.sql = {q: open(os.path.join(a.qdir, q + ".sql")).read() for q in qset}
        self.fq = Freqd(a.cmd, a.ack) if a.cmd else None
        self.ad = AdapterClient(a.adapter_sock, f"stream{os.getpid()}", len(self.names)) if a.adapter_sock else None
        self.remote = [AdapterClient(pth, f"stream{os.getpid()}r{i}", len(self.names))
                       for i, pth in enumerate(a.remote_socks.split(",")) if pth] if a.remote_socks else []
        # TYPE:LEVEL (index or name) or TYPE:same (the level the query runs at on its own socket: the profile was
        # measured with the other sockets following that level)
        self.remote_need = {t: ("same" if lv == "same" else self.names.index(lv) if not lv.isdigit() else int(lv))
                            for t, lv in (x.split(":", 1) for x in a.remote_need.split(",") if x)} if a.remote_need else {}
        self.cores = cpulist(a.cores) if a.cores else socket0_cores()[:a.threads]
        self.span = a.span if a.span else self.sched["span_s"]
        self.con = duckdb.connect(":memory:")
        self.con.execute(f"SET memory_limit='{a.memory_limit}'")
        self.con.execute(f"SET temp_directory='{a.temp_dir}'")
        self.con.execute(f"SET threads={a.threads}")
        pin_all_threads(self.cores)
        self.con.execute(f"ATTACH '{a.db}' AS db (READ_ONLY)")
        self.con.execute("USE db")
        sfx = f"_{a.tenant}" if a.tenant else ""
        self.qcsv = os.path.join(a.out, f"queries{sfx}.csv")
        self.rcsv = os.path.join(a.out, f"runs{sfx}.csv")
        self.evf = os.path.join(a.out, f"events{sfx}.txt")

    # ---- profile helpers
    def t(self, q, k):
        return self.prof["queries"][q][self.names[k]]["t"]

    def e_above_idle(self, q, k):
        p = self.prof["queries"][q][self.names[k]]
        return (p["p_ac"] - self.idle_ac) * p["t"]

    def rhat(self, q):
        return self.rhat_over[q] if self.rhat_over else self.t(q, self.top)

    def bound(self, q, eps):
        return (1 - self.a.margin) * (1 + eps) * self.rhat(q)

    def fixed_level(self, eps):
        qs = [q for _, q in self.sched["arrivals"]]
        ok = [k for k in range(len(self.names)) if not self.static_only(k)
              and all(self.t(q, k) <= self.bound(q, eps) for q in set(qs))]
        if self.a.rule == "lowest":
            return min(ok)
        return min(ok, key=lambda k: sum(self.e_above_idle(q, k) for q in qs))

    def static_only(self, k):
        """A level marked for the static policies only (e.g. the 2.0 and 2.2 GHz caps)."""
        return bool(self.levels["levels"][k].get("static_only"))

    def choose(self, q, eps, arrival, start, nxt):
        best = None
        for k in range(len(self.names)):
            if self.static_only(k):
                continue
            t = self.t(q, k)
            if (start - arrival) + t > self.bound(q, eps):
                continue
            if nxt is not None and nxt[0] < start + t:
                an, qn = nxt
                if (start + t - an) + self.rhat(qn) > self.bound(qn, eps):
                    continue
            if self.a.rule == "lowest":
                return k
            e = self.e_above_idle(q, k)
            if best is None or e < best[0]:
                best = (e, k)
        return best[1] if best else self.top

    def barrier(self, key):
        """A common origin for the tenants' runs: each writes its time, waits for the others, takes the latest + 1 s."""
        if not self.a.barrier:
            return time.time() + 1.0
        d = self.a.barrier
        os.makedirs(d, exist_ok=True)
        mine = os.path.join(d, f"{key}.{self.a.tenant or os.getpid()}")
        with open(mine + ".tmp", "w") as f:
            f.write(f"{time.time():.6f}")
        os.rename(mine + ".tmp", mine)
        t_wait = time.time()
        while True:
            fs = [x for x in os.listdir(d) if x.startswith(key + ".") and not x.endswith(".tmp")]
            if len(fs) >= self.a.parties:
                break
            if time.time() - t_wait > 600:
                raise SystemExit(f"barrier {key}: only {fs} after 600 s")
            time.sleep(0.005)
        return max(float(open(os.path.join(d, x)).read()) for x in fs) + 1.0

    # ---- logging
    def mark(self, kind, label):
        with open(self.evf, "a") as f:
            f.write(f"{time.time():.6f} {kind} {label}\n")

    def write(self, path, row):
        new = not os.path.exists(path)
        with open(path, "a", newline="") as f:
            w = csv.DictWriter(f, list(row))
            if new:
                w.writeheader()
            w.writerow(row)

    # ---- one run of the schedule
    def run(self, policy, rep):
        kind, eps = policy[0], (float(policy[1:]) if len(policy) > 1 and policy[0] in "FWUXGLD" else None)
        passive = kind == "L"  # a load-watching controller in the adapter; the engine sends no window
        lfix = self.fixed_level(eps) if passive else None
        if self.ad:
            if passive:
                self.ad.mode("passive", busy=lfix, idle=0, poll=self.a.passive_poll, thr=self.a.passive_thr,
                             hold=self.a.passive_hold)
            else:
                self.ad.mode("uncomb" if kind == "U" else "direct" if kind == "D" else "comb")
        if passive:
            if not self.ad:
                raise SystemExit("policy L needs --adapter-sock")
            kind = "T"
        uncomb = kind in "UD"
        if uncomb:
            kind = "W"
        remote = kind == "X" and bool(self.remote)
        if kind == "X":
            kind = "W"
        gfix = self.fixed_level(eps) if kind == "G" else None
        if kind == "G":
            kind = "W"
        if remote:
            for rc in self.remote:
                rc.mode("comb")
                rc.hello()
                rc.publish([None] * rc.n)
        arr = self.sched["arrivals"]
        fixed = None
        if kind in "FK":
            fixed = self.fixed_level(eps) if kind == "F" else int(policy[1:])
            lv = self.levels["levels"][fixed]
            if self.ad:
                self.ad.hello()
                self.ad.publish([time.time() if j <= fixed else None for j in range(len(self.names))])
            elif self.fq:
                self.fq("reset")
                if lv.get("core_max_khz") is not None:
                    self.fq(f"fmax {lv['core_max_khz']} {self.levels['cpus']}")
                if lv.get("uncore_khz") is not None:
                    self.fq(f"uncore {lv['uncore_khz'][0]} {lv['uncore_khz'][1]} {self.levels['package']}")
        if kind in "WN":
            if not self.ad:
                raise SystemExit(f"policy {kind} needs --adapter-sock")
            self.ad.hello()
        if passive:
            self.ad.hello()
            self.ad.publish([None] * len(self.names))  # a live session, kept by the heartbeat; no window
        origin = self.barrier(f"{policy}_{rep}")
        while time.time() < origin - 0.2:
            time.sleep(0.01)
        r0 = self.fq.rapl() if self.fq else None
        self.mark("start", f"{policy}|{rep}|origin={origin:.3f}|fixed={fixed}|rule={self.a.rule}")
        prev_end = origin
        for i, (off, q) in enumerate(arr):
            arrival = origin + off
            nxt = (origin + arr[i + 1][0], arr[i + 1][1]) if i + 1 < len(arr) else None
            if kind in "WN" and arrival > time.time():
                # in the gap: the levels up to the one predicted for this query are next needed at its arrival
                kp = self.top if kind == "N" else gfix if gfix is not None else self.choose(q, eps, arrival, arrival, nxt)
                self.ad.publish([arrival if j <= kp else None for j in range(len(self.names))])
            while time.time() < arrival:
                time.sleep(min(0.01, max(0.0, arrival - time.time())))
            start0 = time.time()
            k = (lfix if passive else self.top) if kind == "T" else fixed
            if kind in "WN":
                k = self.top if kind == "N" else gfix if gfix is not None else self.choose(q, eps, arrival, start0, nxt)
                later = max(nxt[0], start0 + self.t(q, k)) if nxt else None
                rep_ = self.ad.publish([start0 if j <= k else later for j in range(len(self.names))])
                while not rep_["ready"]:  # the gate; the adapter applies the level before it answers
                    time.sleep(0.001)
                    rep_ = self.ad.publish(self.ad.last)
            if remote and q in self.remote_need:
                kr = k if self.remote_need[q] == "same" else self.remote_need[q]
                for rc in self.remote:
                    rr = rc.publish([start0 if j <= kr else None for j in range(rc.n)])
                    while not rr["ready"]:
                        time.sleep(0.001)
                        rr = rc.publish(rc.last)
            start = time.time()
            self.con.execute(self.sql[q]).fetchall()
            end = time.time()
            if remote and q in self.remote_need:
                for rc in self.remote:
                    rc.publish([None] * rc.n)
            prev_end = end
            self.write(self.qcsv, {
                "policy": policy, "rep": rep, "tenant": self.a.tenant, "idx": i, "query": q, "level": k, "level_name": self.names[k],
                "arrival": f"{arrival:.6f}", "gate_start": f"{start0:.6f}", "start": f"{start:.6f}",
                "end": f"{end:.6f}", "exec_s": f"{end - start:.5f}", "response_s": f"{end - arrival:.5f}",
                "pred_exec_s": f"{self.t(q, k):.5f}", "rhat_s": f"{self.rhat(q):.5f}"})
        if kind in "WN":
            self.ad.publish([None] * len(self.names))
        t_end = origin + self.span
        if prev_end > t_end:
            print(f"WARN {policy} rep {rep}: the last query ended {prev_end - t_end:.1f}s after the span", flush=True)
        while time.time() < t_end:
            time.sleep(0.05)
        r1 = self.fq.rapl() if self.fq else None
        self.mark("end", f"{policy}|{rep}")
        if remote:
            for rc in self.remote:
                rc.bye()
        if kind in "WN" or (kind in "FK" and self.ad) or passive:
            self.ad.bye()
        elif kind in "FK" and self.fq:
            self.fq("reset")
        e = rapl_diff(r0, r1) if r0 else []
        n = len(e) // 2
        row = {"policy": policy, "rep": rep, "tenant": self.a.tenant, "rule": self.a.rule, "t0": f"{origin:.6f}", "t1": f"{t_end:.6f}",
               "fixed_level": "" if fixed is None else self.names[fixed], "last_end": f"{prev_end:.6f}"}
        row.update({f"pkg{i}_uj": e[i] for i in range(n)})
        row.update({f"dram{i}_uj": e[n + i] for i in range(n)})
        self.write(self.rcsv, row)
        print(f"{policy:6} rep {rep} done, last end {prev_end - origin:.1f}s of {self.span}s"
              + (f", RAPL {sum(e) / 1e6 / self.sched['span_s']:.1f} W" if e else ""), flush=True)

    def main(self):
        if self.fq:
            self.fq("reset")
        for q, sql in self.sql.items():  # warm-up: the blocks come into the buffer pool
            for _ in range(2):
                self.con.execute(sql).fetchall()
        for p in self.a.policies:
            if p[0] == "K":
                print(f"{p}: fixed level {self.names[int(p[1:])]}", flush=True)
            if p[0] == "F":
                print(f"{p}: fixed level {self.names[self.fixed_level(float(p[1:]))]} (rule {self.a.rule})", flush=True)
        pol = self.a.policies
        time.sleep(self.a.pause)  # the first run, too, starts after the same rest (not right after the warm-up)
        for rep in range(1, self.a.reps + 1):
            order = pol[(rep - 1) % len(pol):] + pol[:(rep - 1) % len(pol)]
            for p in order:
                self.run(p, rep)
                time.sleep(self.a.pause)
        if self.fq:
            self.fq("reset")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run"])
    ap.add_argument("--schedule", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--levels", required=True)
    ap.add_argument("--policies", required=True)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--db", required=True)
    ap.add_argument("--qdir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--temp-dir", required=True)
    ap.add_argument("--cmd")
    ap.add_argument("--ack")
    ap.add_argument("--adapter-sock")
    ap.add_argument("--threads", type=int, default=16)
    ap.add_argument("--cores", help="logical CPUs to run on (default: socket 0's first THREADS cores)")
    ap.add_argument("--tenant", default="", help="name of this tenant (outputs get the suffix _NAME)")
    ap.add_argument("--barrier", help="directory through which the tenants agree on each run's origin")
    ap.add_argument("--parties", type=int, default=1)
    ap.add_argument("--span", type=float, help="length of every run [s] (default: the schedule's span_s)")
    ap.add_argument("--remote-socks", default="", help="the other packages' adapter sockets (policy X)")
    ap.add_argument("--remote-need", default="", help="TYPE:LEVEL (index or name) that policy X announces remotely")
    ap.add_argument("--passive-poll", type=float, default=0.02, help="policy L: seconds between the adapter's load reads")
    ap.add_argument("--passive-thr", type=float, default=0.1, help="policy L: busy share of the domain's CPUs above which it raises")
    ap.add_argument("--passive-hold", type=int, default=2, help="policy L: idle polls in a row before it lowers")
    ap.add_argument("--memory-limit", default="300GB")
    ap.add_argument("--margin", type=float, default=0.05, help="plan to (1 - margin) of the bound")
    ap.add_argument("--rhat-json", default=None, help="JSON {kind: seconds}: R^_q for the bound (default: the profile's highest level)")
    ap.add_argument("--pause", type=float, default=10.0, help="idle seconds between runs")
    ap.add_argument("--rule", choices=["energy", "lowest"], default="energy",
                    help="level rule of F and W: least predicted energy above idle, or the lowest level within the bound")
    a = ap.parse_args()
    a.policies = a.policies.split(",")
    for p in a.policies:
        if p[0] not in "TFWKNUXGLD" or (p[0] in "FWKUXGLD" and len(p) == 1) or (p[0] in "TN" and len(p) > 1):
            ap.error(f"bad policy {p}")
    Stream(a).main()


if __name__ == "__main__":
    main()
