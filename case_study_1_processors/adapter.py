"""Window adapter for one CPU power domain: the cores of one package (cpufreq caps) and its uncore range.

Run as root:  python3 -I adapter.py --levels LEVELS_JSON --sock PATH --log PATH [--timeout 3] [--lead 0.002]
                                    [--sysfs-root /]   (another root only for tests)

The adapter sits on the OS power manager (intel_pstate with HWP, governor as found): it writes only the cap
(scaling_max_freq of the domain's CPUs) and the uncore ratio range of the package, so HWP still chooses the
frequency below the cap. LEVELS_JSON (made by make_levels.py):
  {"domain": "pkg0", "cpus": "0-15,64-79", "package": 0,
   "levels": [{"name": ..., "core_max_khz": KHZ or null, "uncore_khz": [LO, HI] or null}, ...]}
levels go from the lowest to the highest; null = the value found at start (the highest level is all null).
Optional fields of a level (absent = the value found at start): "core_min_khz"
(scaling_min_freq, a floor), "epp", "epb", "cmax" (cpuidle states deeper than cmax disabled on the domain's CPUs).
Only values that differ from what was last written are written.

Protocol: one JSON object per line over a Unix stream socket; every request gets one "ack" line.
  {"op": "hello", "session": S}
  {"op": "publish", "session": S, "seq": N, "next_use": [T0, ..., TK], "restore_limit": X}
      next_use[k] = earliest UNIX time at which some query of the session needs level k (null: none known)
  {"op": "bye", "session": S}
  {"op": "mode", "session": S, "mode": "comb" | "uncomb"}   (between runs, with no live window)
      comb (default): the combining above. uncomb: per-engine control for comparison. Each session's own needed
      level is computed from its window alone; when it changes, it is written to the domain (the last change wins),
      and the ack always says ready (each engine believes its own write took effect; nothing holds the query).
  {"op": "mode", "session": S, "mode": "passive", "busy": K, "idle": K0, "poll": 0.02, "thr": 0.1, "hold": 2}
      a load-watching controller that uses no window: every `poll` seconds the adapter reads
      /proc/stat for the domain's CPUs; if their busy share since the last poll is above `thr`, the domain goes to
      level `busy` at once, and after `hold` polls in a row at or below it, to level `idle`. The ack always says
      ready. A live session is still needed (with none, the domain goes back to the state found at start).
  {"op": "mode", "session": S, "mode": "direct"}   each engine sets the shared domain itself, like a
      DBMS that writes the frequency at its own requests (POLARIS-like): on every publish that is not a heartbeat
      ("hb": true), the level that session needs now is written to the domain, whatever the other sessions need
      (the latest writer wins); timers write nothing. The ack always says ready. Unlike uncomb, a session's
      write is not skipped when its own decision did not change.
  ack: {"op": "ack", "seq": N, "ready": BOOL, "level": K}
      ready = the domain is at or above the highest level this session needs now
The adapter combines the windows of all live sessions (for each level, the earliest next use) and keeps the
domain at the highest level whose combined next use is due (<= now + lead); it wakes up at the next due time.
A session that has not published for --timeout seconds is dropped. With no live session, the domain goes back to
the state found at start (the behavior without the control layer). Level changes are logged
("UNIX_TIME level K NAME reason"); this log stands in for the protocol's notify message.
On SIGTERM / SIGINT / exit the domain is put back to the state found at start.
"""
import argparse
import json
import os
import selectors
import signal
import socket
import sys
import time


class Domain:
    def __init__(self, cfg, root):
        self.root = root.rstrip("/")
        self.cpus = cpulist(cfg["cpus"])
        self.pkg = int(cfg["package"])
        self.levels = cfg["levels"]
        cpufreq = [f"{self.root}/sys/devices/system/cpu/cpu{c}/cpufreq" for c in self.cpus]
        self.maxf = [p + "/scaling_max_freq" for p in cpufreq]
        self.init_max = [int(rd(p)) for p in self.maxf]
        self.cpu_max = int(rd(cpufreq[0] + "/cpuinfo_max_freq"))
        self.cpu_min = int(rd(cpufreq[0] + "/cpuinfo_min_freq"))
        self.minf = [p + "/scaling_min_freq" for p in cpufreq]
        self.init_min = [int(rd(p)) for p in self.minf]
        self.eppf = [p + "/energy_performance_preference" for p in cpufreq]
        self.init_epp = [rd(p) if os.path.exists(p) else None for p in self.eppf]
        self.epbf = [f"{self.root}/sys/devices/system/cpu/cpu{c}/power/energy_perf_bias" for c in self.cpus]
        self.init_epb = [rd(p) if os.path.exists(p) else None for p in self.epbf]
        cid = f"{self.root}/sys/devices/system/cpu/cpu{{}}/cpuidle"
        self.cidle = [sorted((d for d in (os.listdir(cid.format(c)) if os.path.isdir(cid.format(c)) else [])
                              if d.startswith("state")), key=lambda d: int(d[5:])) for c in self.cpus]
        self.cidle = [[f"{cid.format(c)}/{d}/disable" for d in ds] for c, ds in zip(self.cpus, self.cidle)]
        self.init_cidle = [[rd(p) for p in ps] for ps in self.cidle]
        self.written = {}  # path -> last value written by this adapter
        self.unc = f"{self.root}/sys/devices/system/cpu/intel_uncore_frequency/package_{self.pkg:02d}_die_00"
        if os.path.isdir(self.unc):
            self.unc_init = (int(rd(self.unc + "/min_freq_khz")), int(rd(self.unc + "/max_freq_khz")))
            self.unc_range = (int(rd(self.unc + "/initial_min_freq_khz")), int(rd(self.unc + "/initial_max_freq_khz")))
        else:
            self.unc_init = None
        for lv in self.levels:  # check every level against the hardware once, before anything is written
            k = lv.get("core_max_khz")
            if k is not None and not self.cpu_min <= k <= self.cpu_max:
                raise ValueError(f"level {lv['name']}: core_max_khz {k} outside {self.cpu_min}-{self.cpu_max}")
            m = lv.get("core_min_khz")
            if m is not None and not (self.cpu_min <= m <= self.cpu_max and (k is None or m <= k)):
                raise ValueError(f"level {lv['name']}: core_min_khz {m} outside {self.cpu_min}-{k or self.cpu_max}")
            if lv.get("cmax") is not None and not all(0 <= lv["cmax"] < len(ps) for ps in self.cidle):
                raise ValueError(f"level {lv['name']}: cmax {lv['cmax']} outside the cpuidle states")
            if lv.get("epb") is not None and not 0 <= int(lv["epb"]) <= 15:
                raise ValueError(f"level {lv['name']}: epb {lv['epb']}")
            u = lv.get("uncore_khz")
            if u is not None:
                if self.unc_init is None:
                    raise ValueError(f"level {lv['name']} sets the uncore, but {self.unc} is missing")
                if not self.unc_range[0] <= u[0] <= u[1] <= self.unc_range[1]:
                    raise ValueError(f"level {lv['name']}: uncore {u} outside {self.unc_range}")
        self.cur = None

    def put(self, path, v):
        v = str(v)
        if self.written.get(path) != v:
            wr(path, v)
            self.written[path] = v

    def apply(self, k):
        lv = self.levels[k]
        cap, floor = lv.get("core_max_khz"), lv.get("core_min_khz")
        for pmax, pmin, imax, imin in zip(self.maxf, self.minf, self.init_max, self.init_min):
            hi, lo = (imax if cap is None else cap), (imin if floor is None else floor)
            if int(rd(pmin)) > hi:  # lower the floor before the cap goes under it
                self.put(pmin, lo)
                self.put(pmax, hi)
            else:
                self.put(pmax, hi)
                self.put(pmin, lo)
        for p, init in zip(self.eppf, self.init_epp):
            if init is not None:
                self.put(p, lv.get("epp") if lv.get("epp") is not None else init)
        for p, init in zip(self.epbf, self.init_epb):
            if init is not None:
                self.put(p, lv.get("epb") if lv.get("epb") is not None else init)
        for ps, inits in zip(self.cidle, self.init_cidle):
            for i, (p, init) in enumerate(zip(ps, inits)):
                self.put(p, init if lv.get("cmax") is None else ("1" if i > lv["cmax"] else "0"))
        if self.unc_init is not None:
            lo, hi = lv.get("uncore_khz") or self.unc_init
            wr(self.unc + "/max_freq_khz", self.unc_range[1])  # widen first so that neither write is rejected
            wr(self.unc + "/min_freq_khz", self.unc_range[0])
            wr(self.unc + "/min_freq_khz", lo)
            wr(self.unc + "/max_freq_khz", hi)
        self.cur = k

    def restore(self):
        for pmax, pmin, imax, imin in zip(self.maxf, self.minf, self.init_max, self.init_min):
            wr(pmin, min(imin, int(rd(pmin))))
            wr(pmax, imax)
            wr(pmin, imin)
        for p, init in zip(self.eppf, self.init_epp):
            if init is not None and rd(p) != init:
                wr(p, init)
        for p, init in zip(self.epbf, self.init_epb):
            if init is not None and rd(p) != init:
                wr(p, init)
        for ps, inits in zip(self.cidle, self.init_cidle):
            for p, init in zip(ps, inits):
                if rd(p) != init:
                    wr(p, init)
        self.written = {}
        if self.unc_init is not None:
            wr(self.unc + "/max_freq_khz", self.unc_range[1])
            wr(self.unc + "/min_freq_khz", self.unc_range[0])
            wr(self.unc + "/min_freq_khz", self.unc_init[0])
            wr(self.unc + "/max_freq_khz", self.unc_init[1])
        self.cur = None


def rd(p):
    with open(p) as f:
        return f.read().strip()


def wr(p, v):
    with open(p, "w") as f:
        f.write(str(v))


def cpulist(s):
    out = []
    for part in s.split(","):
        lo, _, hi = part.partition("-")
        out += range(int(lo), int(hi or lo) + 1)
    return out


class Adapter:
    def __init__(self, dom, timeout, lead, log):
        self.dom, self.timeout, self.lead, self.log = dom, timeout, lead, log
        self.top = len(dom.levels) - 1
        self.sessions = {}  # name -> {"next_use": [...], "heard": t, "restore_limit": x, "dec": k}
        self.mode = "comb"
        self.cpuset = set(dom.cpus)
        self.pas = None
        self._hb = False

    def cpu_ticks(self):
        """Busy and total ticks of the domain's CPUs (/proc/stat: user nice system idle iowait irq softirq steal)."""
        busy = tot = 0
        with open("/proc/stat") as f:
            for line in f:
                if not line.startswith("cpu") or line.startswith("cpu "):
                    continue
                p = line.split()
                if int(p[0][3:]) in self.cpuset:
                    v = [int(x) for x in p[1:9]]
                    t = sum(v)
                    tot += t
                    busy += t - v[3] - v[4]
        return busy, tot

    def poll(self, now):
        ps = self.pas
        b, t = self.cpu_ticks()
        pb, pt = ps["prev"]
        ps["prev"] = (b, t)
        frac = (b - pb) / (t - pt) if t > pt else 0.0
        if frac > ps["thr"]:
            k, ps["idle_n"] = ps["busy"], 0
        else:
            ps["idle_n"] += 1
            k = ps["idle"] if ps["idle_n"] >= ps["hold"] or self.dom.cur is None else self.dom.cur
        if k != self.dom.cur:
            self.dom.apply(k)
            self.note(now, f"level {k} {self.dom.levels[k]['name']} passive busy={frac:.2f}")
        ps["next"] = now + ps["poll"]
        return ps["next"]

    def combined(self):
        k = len(self.dom.levels)
        nu = [None] * k
        for s in self.sessions.values():
            for i, t in enumerate(s["next_use"][:k]):
                if t is not None and (nu[i] is None or t < nu[i]):
                    nu[i] = t
        return nu

    def needed(self, next_use, now):
        due = [i for i, t in enumerate(next_use) if t is not None and t <= now + self.lead]
        return max(due) if due else 0

    def expire(self, now):
        for name in [n for n, s in self.sessions.items() if now - s["heard"] > self.timeout]:
            del self.sessions[name]
            self.note(now, f"session {name} timed out")

    def decide(self, now, reason, who=None):
        """Set the domain level from the live windows; return the next time a decision is due (or None)."""
        self.expire(now)
        if not self.sessions:
            if self.dom.cur is not None:
                self.dom.restore()
                self.note(now, f"level - found-at-start {reason} (no live session)")
            return None
        if self.mode == "uncomb":
            return self.decide_uncomb(now, reason, who)
        if self.mode == "direct":
            if who in self.sessions and not self._hb and (reason.startswith("publish") or self.dom.cur is None):
                k = self.needed(self.sessions[who]["next_use"], now)
                if k != self.dom.cur:
                    self.dom.apply(k)
                    self.note(now, f"level {k} {self.dom.levels[k]['name']} {reason} (direct)")
            expiry = [s["heard"] + self.timeout for s in self.sessions.values()]
            return min(expiry) if expiry else None
        if self.mode == "passive":
            if now >= self.pas["next"]:
                self.poll(now)
            expiry = [s["heard"] + self.timeout for s in self.sessions.values()]
            return min([self.pas["next"]] + expiry)
        nu = self.combined()
        k = self.needed(nu, now)
        if k != self.dom.cur:
            self.dom.apply(k)
            self.note(now, f"level {k} {self.dom.levels[k]['name']} {reason}")
        later = [t - self.lead for i, t in enumerate(nu) if t is not None and i > k and t > now + self.lead]
        expiry = [s["heard"] + self.timeout for s in self.sessions.values()]
        return min(later + expiry) if later + expiry else None

    def decide_uncomb(self, now, reason, who):
        changed = []
        for name, ses in self.sessions.items():
            k = self.needed(ses["next_use"], now)
            if ses.get("dec") != k:
                ses["dec"] = k
                changed.append(name)
        if changed:  # the publisher's own change wins over a timer's at the same instant
            speaker = who if who in changed else changed[-1]
            k = self.sessions[speaker]["dec"]
            if k != self.dom.cur:
                self.dom.apply(k)
                self.note(now, f"level {k} {self.dom.levels[k]['name']} {reason} (uncomb: {speaker})")
        elif self.dom.cur is None:
            k = max(s.get("dec", 0) for s in self.sessions.values())
            self.dom.apply(k)
            self.note(now, f"level {k} {self.dom.levels[k]['name']} {reason} (uncomb start)")
        later = []
        for ses in self.sessions.values():
            later += [t - self.lead for i, t in enumerate(ses["next_use"])
                      if t is not None and i > ses["dec"] and t > now + self.lead]
        expiry = [s["heard"] + self.timeout for s in self.sessions.values()]
        return min(later + expiry) if later + expiry else None

    def note(self, now, msg):
        self.log.write(f"{now:.6f} {msg}\n")
        self.log.flush()

    def handle(self, msg, now):
        op, name = msg.get("op"), msg.get("session")
        self._hb = False
        if not name:
            return {"op": "ack", "seq": msg.get("seq"), "error": "no session"}
        if op == "hello":
            self.sessions[name] = {"next_use": [None] * len(self.dom.levels), "heard": now, "restore_limit": None}
            self.note(now, f"hello {name}")
        elif op == "publish":
            self._hb = bool(msg.get("hb"))
            nu = msg.get("next_use") or []
            if len(nu) != len(self.dom.levels):
                return {"op": "ack", "seq": msg.get("seq"), "error": f"next_use needs {len(self.dom.levels)} entries"}
            old = self.sessions.get(name, {})
            self.sessions[name] = {"next_use": nu, "heard": now, "restore_limit": msg.get("restore_limit"),
                                   "dec": old.get("dec")}
        elif op == "mode":
            m = msg.get("mode")
            if m not in ("comb", "uncomb", "passive", "direct"):
                return {"op": "ack", "seq": msg.get("seq"), "error": f"unknown mode {m}"}
            if m == "passive":
                self.pas = {"busy": int(msg["busy"]), "idle": int(msg.get("idle", 0)), "poll": float(msg.get("poll", 0.02)),
                            "thr": float(msg.get("thr", 0.1)), "hold": int(msg.get("hold", 2)),
                            "prev": self.cpu_ticks(), "idle_n": 0, "next": now}
            if m != self.mode or m == "passive":
                self.mode = m
                self.note(now, f"mode {m} (from {name})" + (f" {json.dumps({k: v for k, v in self.pas.items() if k in ('busy', 'idle', 'poll', 'thr', 'hold')})}" if m == "passive" else ""))
            return {"op": "ack", "seq": msg.get("seq", -1), "ready": True, "level": self.dom.cur}
        elif op == "bye":
            self.sessions.pop(name, None)
            self.note(now, f"bye {name}")
        else:
            return {"op": "ack", "seq": msg.get("seq"), "error": f"unknown op {op}"}
        self.wake = self.decide(now, f"{op}:{name}", who=name)
        mine = self.sessions.get(name)
        need = self.needed(mine["next_use"], now) if mine else 0
        level = self.dom.cur if self.dom.cur is not None else self.top
        ready = True if self.mode in ("uncomb", "passive", "direct") else level >= need
        return {"op": "ack", "seq": msg.get("seq", -1), "ready": ready, "level": level}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", required=True)
    ap.add_argument("--sock", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--timeout", type=float, default=3.0)
    ap.add_argument("--lead", type=float, default=0.002, help="raise this many seconds before a next use")
    ap.add_argument("--sysfs-root", default="/")
    a = ap.parse_args()
    dom = Domain(json.load(open(a.levels)), a.sysfs_root)
    log = open(a.log, "a")
    ad = Adapter(dom, a.timeout, a.lead, log)
    ad.wake = None
    ad.note(time.time(), f"start domain={json.load(open(a.levels))['domain']} cpus={len(dom.cpus)} "
                         f"levels={[lv['name'] for lv in dom.levels]} uncore_init={dom.unc_init}")

    stop = []
    signal.signal(signal.SIGTERM, lambda *x: stop.append(1))
    signal.signal(signal.SIGINT, lambda *x: stop.append(1))
    if os.path.exists(a.sock):
        os.unlink(a.sock)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(a.sock)
    os.chmod(a.sock, 0o666)
    srv.listen(8)
    srv.setblocking(False)
    sel = selectors.DefaultSelector()
    sel.register(srv, selectors.EVENT_READ, None)
    bufs = {}
    try:
        while not stop:
            now = time.time()
            timeout = 1.0 if ad.wake is None else max(0.0, min(1.0, ad.wake - now))
            for key, _ in sel.select(timeout):
                if key.data is None:
                    conn, _ = srv.accept()
                    conn.setblocking(False)
                    sel.register(conn, selectors.EVENT_READ, "c")
                    bufs[conn] = b""
                    continue
                conn = key.fileobj
                try:
                    data = conn.recv(65536)
                except ConnectionError:
                    data = b""
                if not data:
                    sel.unregister(conn)
                    bufs.pop(conn, None)
                    conn.close()
                    continue
                bufs[conn] += data
                while b"\n" in bufs[conn]:
                    line, bufs[conn] = bufs[conn].split(b"\n", 1)
                    try:
                        reply = ad.handle(json.loads(line), time.time())
                    except (ValueError, OSError) as e:
                        reply = {"op": "ack", "error": str(e)}
                    conn.sendall((json.dumps(reply) + "\n").encode())
            now = time.time()
            if ad.wake is not None and now >= ad.wake:
                ad.wake = ad.decide(now, "timer")
    finally:
        dom.restore()
        ad.note(time.time(), "stop: domain put back to the state found at start")
        srv.close()
        if os.path.exists(a.sock):
            os.unlink(a.sock)


if __name__ == "__main__":
    sys.exit(main())
