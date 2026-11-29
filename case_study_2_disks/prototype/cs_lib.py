"""Shared helpers for the multi-query disk case study.

- Volumes: read the md device, mount point and drive IDs of v1..v4 from volumes.tsv
  (CS2_VOLS="v1 v2 v3" restricts the volumes used; default is all rows).
- Table-to-volume layout and the tables a query reads (table names found in the SQL); CS2_LAYOUT overrides it.
- Volume power: smartctl pass-through (STANDBY / ACTIVE) sent per drive ID in parallel.
- Sectors read per md device (/sys/block/mdX/stat).
"""
import json
import math
import os
import re
import subprocess
import threading
import time

WS = os.environ.get("CS2_HOME", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VOLTSV = os.environ.get("CS2_VOLUMES", os.path.join(WS, "hdd", "volumes.tsv"))
QDIR = f"{WS}/queries"
SF = 300
# Table-to-volume layout (default). CS2_LAYOUT may name a JSON file that overrides the entries it lists:
#   {"table_vol": {"part": "v4", "partsupp": "v4"}, "vol_file": {"v4": "part"}}
# The DB file of a volume is {mount}/sf300_{vol_file}.duckdb.
TABLE_VOL = {
    "nation": "v1", "region": "v1", "part": "v1", "partsupp": "v1", "supplier": "v1", "customer": "v1",
    "orders": "v2", "lineitem": "v3",
}
VOL_FILE = {"v1": "dims", "v2": "orders", "v3": "lineitem"}
LAYOUT = os.environ.get("CS2_LAYOUT", "")
if LAYOUT:
    with open(LAYOUT) as _f:
        _lay = json.load(_f)
    TABLE_VOL.update(_lay.get("table_vol", {}))
    VOL_FILE.update(_lay.get("vol_file", {}))


def load_volumes(path=VOLTSV):
    """Return {vol: {"md", "mount", "names", "dids", "devs"}}; CS2_VOLS (space separated) keeps only those volumes."""
    only = os.environ.get("CS2_VOLS", "").split()
    vols = {}
    with open(path) as f:
        next(f)
        for line in f:
            v, md, mnt, names, dids, devs = line.rstrip("\n").split("\t")
            if only and v not in only:
                continue
            vols[v] = {"md": md, "mount": mnt, "names": names.split(), "dids": [int(x) for x in dids.split()],
                       "devs": devs.split()}
    return vols


def vols_without_tables(vols):
    """Volumes that hold no table (no query reads them)."""
    used = set(TABLE_VOL.values())
    return sorted(v for v in vols if v not in used)


def db_file(vol, vols):
    return f"{vols[vol]['mount']}/sf{SF}_{VOL_FILE[vol]}.duckdb"


def query_sql(q):
    return open(f"{QDIR}/q{q:02d}.sql").read()


def query_tables(sql):
    """TPC-H table names that occur as words in the SQL."""
    words = set(re.findall(r"[a-z_]+", sql.lower()))
    return sorted(t for t in TABLE_VOL if t in words)


def query_vols(sql):
    return sorted({TABLE_VOL[t] for t in query_tables(sql)})


def init_sql(vols_needed, vols, threads, mem, tmp):
    """ATTACH only the DB files of the volumes the query reads and create views named after the tables.
    Attaching an unused volume would wake a stopped disk to read its catalog."""
    lines = [f"SET threads={threads}", f"SET memory_limit='{mem}'", f"SET temp_directory='{tmp}'",
             "SET storage_block_prefetch='ALWAYS_PREFETCH'"]
    for v in vols_needed:
        lines.append(f"ATTACH '{db_file(v, vols)}' AS {v} (READ_ONLY)")
    for t, v in TABLE_VOL.items():
        if v in vols_needed:
            lines.append(f"CREATE VIEW {t} AS FROM {v}.{t}")
    return lines


def md_read_sectors(md):
    """Sectors read (512 B units) from /sys/block/mdX/stat."""
    return int(open(f"/sys/block/{os.path.basename(md)}/stat").read().split()[2])


class VolumePower:
    """Send STANDBY / ACTIVE per volume, asynchronously (threads); events are reported through log(kind, vol).
    STANDBY returns only after the drive stops spinning, and the controller handles a few drives at a time, so
    drives are sent BATCH at a time. If start() arrives while stopping, the remaining batches are cancelled and
    ACTIVE is sent to all drives after the batch in flight finishes."""
    BATCH = 3
    # Wait until the drives have spun up: ready_wait(n) is READY_ONE_GROUP seconds for up to GROUP drives started
    # together, plus GROUP_STEP seconds for each additional group of GROUP drives.
    READY_ONE_GROUP, READY_TWO_GROUPS, GROUP, GROUP_STEP = 20.0, 35.0, 13, 15.0

    @classmethod
    def ready_wait(cls, n):
        """Seconds to wait after starting n drives together before they can be read."""
        return cls.READY_ONE_GROUP + cls.GROUP_STEP * max(0, math.ceil(n / cls.GROUP) - 1)

    def __init__(self, vols, log):
        self.vols, self.log = vols, log
        self.state = {v: "on" for v in vols}       # on / stopping / off / starting (state as commanded)
        self.lock = threading.Lock()
        self.oplock = {v: threading.Lock() for v in vols}
        self.gen = {v: 0 for v in vols}
        self.recent_starts = []                     # (time, number of drives)

    def ready(self, v):
        return self.state[v] == "on"

    @staticmethod
    def _one(d, mode):
        subprocess.run(["sudo", "-n", "smartctl", "-s", f"standby,{mode}", "-d", f"megaraid,{d}", os.environ.get("CS2_RAID_DEV", "/dev/sda")],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _par(self, dids, mode):
        ths = [threading.Thread(target=self._one, args=(d, mode)) for d in dids]
        for th in ths:
            th.start()
        for th in ths:
            th.join()

    def stop(self, v):
        with self.lock:
            if self.state[v] in ("off", "stopping"):
                return
            self.state[v] = "stopping"
            self.gen[v] += 1
            g = self.gen[v]
        self.log("vol_stop_begin", v)

        def run():
            dids = self.vols[v]["dids"]
            for i in range(0, len(dids), self.BATCH):
                with self.oplock[v]:
                    if self.gen[v] != g:
                        self.log("vol_stop_cancel", v)
                        return
                    self._par(dids[i:i + self.BATCH], "now")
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
            with self.oplock[v]:
                self._par(self.vols[v]["dids"], "off")
            time.sleep(wait)
            with self.lock:
                if self.gen[v] == g:
                    self.state[v] = "on"
            self.log("vol_ready", v)
        threading.Thread(target=run, daemon=True).start()

    def start_all_sync(self):
        """Send ACTIVE to all volumes and wait until they have spun up (cleanup)."""
        for v in self.vols:
            with self.lock:
                self.gen[v] += 1
            with self.oplock[v]:
                self._par(self.vols[v]["dids"], "off")
        time.sleep(self.ready_wait(sum(len(self.vols[v]["dids"]) for v in self.vols)))
        for v in self.vols:
            self.state[v] = "on"
