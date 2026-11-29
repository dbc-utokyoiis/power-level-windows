"""Window adapter: daemon that owns the volume power. Clients (dispatchers) send per-volume power-level windows
(quiet-until, budget, floor) instead of issuing power commands.

In comb mode the adapter combines the windows of all clients (min quiet-until, min budget, max floor) and issues
STANDBY / ACTIVE by a break-even rule (commands via cs_lib.VolumePower). In uncomb mode each client's window is
applied alone and the last change wins.

usage: python3 -I owner.py SOCKET LOG [--lam 35] [--margin 5] [--volumes TSV] [--fake] [--mode comb|uncomb]
  SOCKET: Unix socket path clients connect to. LOG: log file (one line = time kind args).
  --fake: do not touch the disks (stop and spin-up are emulated by time only).
  On SIGTERM all volumes are woken before exit.

Protocol (one JSON per line):
  client -> adapter
    {"op": "hello", "client": NAME}
    {"op": "publish", "w": {VOL: [quiet_until, budget, floor], ...}, "seq": N}
        quiet_until: time (epoch sec) or null (= inf, no use announced); budget: sec or null (= inf);
        floor: 1 = keep spinning, else 0. With seq the adapter replies {"op": "ack", "seq": N, "ready": {VOL: bool}}
        after applying the values (the client's gate launches only if all volumes are READY; floor = 1 is applied
        first, so the adapter does not stop the volume after the ack).
    {"op": "bye"}  normal end; the client's values are removed
  adapter -> client
    {"op": "state", "ready": {VOL: bool}}                 right after hello
    {"op": "notify", "vol": VOL, "ev": "READY"|"DOWN"}    spin-up finished / stop started
Rule per volume (every 0.5 sec and at every publish):
  - if the combined floor is 1, or combined quiet_until - now <= lam + margin: wake it if stopped
  - if spinning, not read for 2 sec or more, budget >= lam_eff(n) and quiet_until - now > stop time + lam + margin: stop it
    (lam_eff(n) is the effective restore latency for n disks woken together: this volume plus the volumes now stopped)
  - a volume without clients is kept spinning
  - a client that disconnects without bye is "lost": its volumes keep counting as quiet_until = now, floor = 1
    (the safe side); it is removed when a client with the same name says hello again
--mode uncomb: client windows are not combined. For each volume, each client has its own decision from its window alone
  (up = floor 1 or quiet_until - now <= lam + margin; down = stop condition holds; else unchanged). When a client's
  decision changes, it becomes the target of the volume (the last change wins; logged as uncomb_dec). Safety is kept:
  no stop while any client has floor 1, and a floor 1 publish always wakes. Decisions of clients that said bye or were
  lost are removed, and if one was the target the target becomes up. Default --mode comb.
"""
import argparse
import json
import os
import signal
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cs_lib  # noqa: E402

INF = float("inf")


class FakeVolumePower:
    """Same interface as VolumePower without touching the disks (stops 3 disks per 6.6 sec; readable ready_wait(n) sec after start)."""
    BATCH = 3
    READY_ONE_GROUP, READY_TWO_GROUPS, GROUP, GROUP_STEP = (cs_lib.VolumePower.READY_ONE_GROUP,
                                                            cs_lib.VolumePower.READY_TWO_GROUPS,
                                                            cs_lib.VolumePower.GROUP, cs_lib.VolumePower.GROUP_STEP)
    ready_wait = classmethod(cs_lib.VolumePower.ready_wait.__func__)

    def __init__(self, vols, log):
        self.vols, self.log = vols, log
        self.state = {v: "on" for v in vols}
        self.lock = threading.Lock()
        self.gen = {v: 0 for v in vols}
        self.recent_starts = []

    def ready(self, v):
        return self.state[v] == "on"

    def stop(self, v):
        with self.lock:
            if self.state[v] in ("off", "stopping"):
                return
            self.state[v] = "stopping"
            self.gen[v] += 1
            g = self.gen[v]
        self.log("vol_stop_begin", v)

        def run():
            for _ in range(0, len(self.vols[v]["dids"]), self.BATCH):
                time.sleep(6.6)
                if self.gen[v] != g:
                    self.log("vol_stop_cancel", v)
                    return
            with self.lock:
                if self.gen[v] == g:
                    self.state[v] = "off"
            self.log("vol_stop_end", v)
        threading.Thread(target=run, daemon=True).start()

    def start(self, v):
        with self.lock:
            if self.state[v] in ("on", "starting"):
                return
            self.state[v] = "starting"
            self.gen[v] += 1
            g = self.gen[v]
            now = time.time()
            self.recent_starts = [(t, n) for t, n in self.recent_starts if now - t < self.READY_ONE_GROUP]
            n = len(self.vols[v]["dids"])
            wait = self.ready_wait(sum(k for _, k in self.recent_starts) + n)
            self.recent_starts.append((now, n))
        self.log("vol_start", v, f"ready_in={wait:.0f}")

        def run():
            time.sleep(wait)
            with self.lock:
                if self.gen[v] == g:
                    self.state[v] = "on"
            self.log("vol_ready", v)
        threading.Thread(target=run, daemon=True).start()


class Client:
    def __init__(self, conn):
        self.conn = conn
        self.name = None
        self.w = {}            # vol -> (quiet_until, budget, floor)
        self.bye = False
        self.lost = False
        self.wlock = threading.Lock()

    def send(self, obj):
        try:
            with self.wlock:
                self.conn.sendall((json.dumps(obj) + "\n").encode())
        except OSError:
            pass


class Owner:
    def __init__(self, vols, logf, lam, margin, fake, mode="comb"):
        self.mode = mode
        self.dec = {}                                 # uncomb: (client, v) -> "up" / "down"
        self.target = {v: ("up", None) for v in vols}  # uncomb: target of v and the client that set it
        self.vols = vols
        self.logf = logf
        self.loglock = threading.Lock()
        self.lam, self.margin = lam, margin
        self.vp = (FakeVolumePower if fake else cs_lib.VolumePower)(vols, self.vp_log)
        self.fake = fake
        self.ndisk = {v: len(vols[v]["dids"]) for v in vols}
        self.stop_time = {v: max(7.0, 2.3 * self.ndisk[v]) for v in vols}
        self.clients = []
        self.lock = threading.RLock()
        self.md_last = {v: self.md(v) for v in vols}
        self.md_change = {v: time.time() for v in vols}
        self.reason = {}

    def log(self, kind, *x):
        with self.loglock:
            self.logf.write(f"{time.time():.3f} {kind} " + " ".join(str(y) for y in x) + "\n")
            self.logf.flush()

    def md(self, v):
        if self.fake:
            return 0
        try:
            return cs_lib.md_read_sectors(self.vols[v]["md"])
        except OSError:
            return 0

    def vp_log(self, kind, v, *x):
        self.log(kind, v, *x)
        if kind == "vol_ready":
            self.broadcast({"op": "notify", "vol": v, "ev": "READY"})
            with self.lock:
                self.evaluate(v, time.time())   # when spin-up finishes, move on if stopping is now allowed
        elif kind == "vol_stop_begin":
            self.broadcast({"op": "notify", "vol": v, "ev": "DOWN"})

    def broadcast(self, obj):
        for c in list(self.clients):
            if not c.lost and not c.bye:
                c.send(obj)

    def ready_map(self, vs=None):
        return {v: self.vp.ready(v) for v in (vs or self.vols)}

    def combined(self, v, now):
        """(quiet_until, budget, floor, number of clients). A lost client counts as (now, 0, 1)."""
        qu, bud, fl, n = INF, INF, 0, 0
        for c in self.clients:
            if v not in c.w:
                continue
            q, b, f = (now, 0.0, 1) if c.lost else c.w[v]
            qu, bud, fl, n = min(qu, q), min(bud, b), max(fl, f), n + 1
        return qu, bud, fl, n

    def lam_eff(self, v):
        n = self.ndisk[v] + sum(self.ndisk[u] for u in self.vols if u != v and self.vp.state[u] in ("off", "stopping"))
        return 6.6 + self.vp.ready_wait(n) + self.margin

    def client_decision(self, c, v, now):
        """uncomb: decision from client c alone (up / down / None = unchanged)."""
        q, b, f = (now, 0.0, 1) if c.lost else c.w[v]
        if f >= 1 or q - now <= self.lam + self.margin:
            return "up"
        if b >= self.lam_eff(v) and q - now > self.stop_time[v] + self.lam + self.margin:
            return "down"
        return None

    def forget(self, c):
        """uncomb: drop the decisions of a departed client; volumes it targeted go to up."""
        for (cl, v) in [k for k in self.dec if k[0] is c]:
            del self.dec[(cl, v)]
            if self.target[v][1] is c:
                self.target[v] = ("up", None)
                self.log("uncomb_dec", v, c.name, "forget", "target=up")

    def evaluate_uncomb(self, v, now):
        cs = [c for c in self.clients if v in c.w]
        st = self.vp.state[v]
        if not cs:
            if st in ("off", "stopping"):
                self.vp.start(v)
                self.log("raise", v, "no_client")
            return
        for c in cs:
            d = self.client_decision(c, v, now)
            if d is not None and self.dec.get((c, v)) != d:
                self.dec[(c, v)] = d
                self.target[v] = (d, c)
                q = c.w[v][0]
                self.log("uncomb_dec", v, c.name, d,
                         f"quiet_until_in={'inf' if q == INF else ('now' if q <= now else f'{q - now:.1f}')}",
                         f"floor={1 if c.lost else c.w[v][2]}")
        floor = [c.name for c in cs if c.lost or c.w[v][2] >= 1]
        tgt, by = self.target[v]
        if floor or tgt == "up":
            if st in ("off", "stopping"):
                self.vp.start(v)
                self.log("raise", v, f"floor={'+'.join(floor)}" if floor else f"uncomb_by={by.name if by else '-'}")
            return
        idle = now - self.md_change[v] >= 2.0
        if st == "on" and idle:
            self.vp.stop(v)
            self.log("lower", v, f"uncomb_by={by.name if by else '-'}", f"lam_eff={self.lam_eff(v):.1f}")

    def evaluate(self, v, now):
        if self.mode == "uncomb":
            return self.evaluate_uncomb(v, now)
        qu, bud, fl, n = self.combined(v, now)
        st = self.vp.state[v]
        if n == 0:
            why = "no_client"
            up = True
        else:
            up = fl >= 1 or qu - now <= self.lam + self.margin
            why = "floor" if fl >= 1 else (f"quiet_until_in={qu - now:.1f}" if up else "")
        if up:
            if st in ("off", "stopping"):
                self.vp.start(v)
                self.log("raise", v, why)
            return
        idle = now - self.md_change[v] >= 2.0
        if st == "on" and idle and bud >= self.lam_eff(v) and qu - now > self.stop_time[v] + self.lam + self.margin:
            self.vp.stop(v)
            self.log("lower", v, f"quiet_until_in={'inf' if qu == INF else f'{qu - now:.1f}'}",
                     f"budget={'inf' if bud == INF else f'{bud:.1f}'}", f"lam_eff={self.lam_eff(v):.1f}")

    def tick(self):
        while True:
            now = time.time()
            with self.lock:
                for v in self.vols:
                    cur = self.md(v)
                    if cur != self.md_last[v]:
                        self.md_last[v], self.md_change[v] = cur, now
                        if self.vp.state[v] != "on":
                            self.log("UNSAFE_READ", v, self.vp.state[v])
                    self.evaluate(v, now)
            time.sleep(0.5)

    def serve(self, conn):
        c = Client(conn)
        with self.lock:
            self.clients.append(c)
        buf = b""
        try:
            while True:
                data = conn.recv(65536)
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        self.handle(c, json.loads(line))
                if c.bye:
                    break
        except (OSError, ValueError) as e:
            self.log("client_error", c.name, repr(e))
        with self.lock:
            if c.bye:
                self.clients.remove(c)
                self.log("client_bye", c.name)
                self.forget(c)
            else:
                c.lost = True
                self.log("client_lost", c.name, "vols=" + ",".join(sorted(c.w)))
                self.forget(c)
            now = time.time()
            for v in self.vols:
                self.evaluate(v, now)
        try:
            conn.close()
        except OSError:
            pass

    def handle(self, c, m):
        op = m.get("op")
        now = time.time()
        with self.lock:
            if op == "hello":
                c.name = m["client"]
                for o in [o for o in self.clients if o is not c and o.name == c.name and o.lost]:
                    self.clients.remove(o)
                    self.log("client_replaced", c.name)
                self.log("client_hello", c.name)
                c.send({"op": "state", "ready": self.ready_map()})
            elif op == "publish":
                changed = []
                for v, (q, b, f) in m["w"].items():
                    val = (INF if q is None else float(q), INF if b is None else float(b), int(f))
                    if c.w.get(v) != val:
                        c.w[v] = val
                        changed.append(v)
                if changed:
                    def qs(q):
                        return "inf" if q == INF else ("now" if q <= now else f"{q - now:+.1f}")
                    self.log("publish", c.name, " ".join(
                        f"{v}=({qs(c.w[v][0])},{'inf' if c.w[v][1] == INF else f'{c.w[v][1]:.1f}'},{c.w[v][2]})"
                        for v in changed))
                for v in changed:
                    self.evaluate(v, now)
                if "seq" in m:
                    c.send({"op": "ack", "seq": m["seq"], "ready": self.ready_map(list(m["w"]))})
            elif op == "bye":
                c.bye = True

    def shutdown(self):
        self.log("owner_shutdown")
        with self.lock:
            for v in self.vols:
                if self.vp.state[v] != "on":
                    self.vp.start(v)
        deadline = time.time() + self.vp.ready_wait(sum(self.ndisk.values())) + 15   # worst-case spin-up wait plus 15 sec
        while time.time() < deadline and not all(self.vp.ready(v) for v in self.vols):
            time.sleep(0.5)
        self.log("owner_exit", " ".join(f"{v}={self.vp.state[v]}" for v in self.vols))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sock")
    ap.add_argument("log")
    ap.add_argument("--lam", type=float, default=35.0)
    ap.add_argument("--margin", type=float, default=5.0)
    ap.add_argument("--volumes", default=cs_lib.VOLTSV)
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--mode", choices=["comb", "uncomb"], default="comb")
    a = ap.parse_args()
    vols = cs_lib.load_volumes(a.volumes)
    logf = open(a.log, "a")
    ow = Owner(vols, logf, a.lam, a.margin, a.fake, a.mode)
    if os.path.exists(a.sock):
        os.unlink(a.sock)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(a.sock)
    srv.listen(8)
    ow.log("owner_start", f"pid={os.getpid()}", f"lam={a.lam}", f"margin={a.margin}", f"fake={a.fake}", f"mode={a.mode}",
           " ".join(f"{v}={ow.vp.state[v]}" for v in vols))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    threading.Thread(target=ow.tick, daemon=True).start()

    def accept():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=ow.serve, args=(conn,), daemon=True).start()
    threading.Thread(target=accept, daemon=True).start()
    stop.wait()
    ow.shutdown()
    srv.close()
    os.unlink(a.sock)


if __name__ == "__main__":
    main()
