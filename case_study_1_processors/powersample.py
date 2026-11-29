#!/usr/bin/env python3
"""Sample power into a CSV: RAPL (sysfs powercap) and the baseboard management controller (BMC) over IPMI.

Run as root (needs /dev/ipmi0).  Read-only: only IPMI "Get Sensor Reading" (NetFn 0x04, Cmd 0x2D)
and DCMI "Get Power Reading" (NetFn 0x2C, Cmd 0x02) are sent; nothing is written to the BMC.

  sudo python3 powersample.py --out FILE.csv --interval 0.2 [--duration SEC] [--no-ipmi]

Columns
  t_unix, t_mono            sample time
  pkg0..pkgN, dram0..dramN   RAPL power [W] over the interval since the previous sample
                             (index = socket number from the powercap "name" file, package-N)
  dcmi_cur, dcmi_avg         DCMI system power [W] (current, average over the BMC's sampling period)
  dcmi_ts                    BMC timestamp of the DCMI reading
  sys, cpu, mem, psu1_ac, psu2_ac, fan   SDR sensors [W] (raw byte x factor: 10, 10, 5, 5, 5, 1)
"""
import argparse
import ctypes
import fcntl
import glob
import os
import select
import struct
import sys
import time


# ---------------------------------------------------------------- IPMI via /dev/ipmi0 (linux/ipmi.h)
class IpmiMsg(ctypes.Structure):
    _fields_ = [("netfn", ctypes.c_ubyte), ("cmd", ctypes.c_ubyte),
                ("data_len", ctypes.c_ushort), ("data", ctypes.POINTER(ctypes.c_ubyte))]


class IpmiReq(ctypes.Structure):
    _fields_ = [("addr", ctypes.c_void_p), ("addr_len", ctypes.c_uint),
                ("msgid", ctypes.c_long), ("msg", IpmiMsg)]


class IpmiRecv(ctypes.Structure):
    _fields_ = [("recv_type", ctypes.c_int), ("addr", ctypes.c_void_p), ("addr_len", ctypes.c_uint),
                ("msgid", ctypes.c_long), ("msg", IpmiMsg)]


class IpmiSysAddr(ctypes.Structure):
    _fields_ = [("addr_type", ctypes.c_int), ("channel", ctypes.c_short), ("lun", ctypes.c_ubyte)]


def _ioc(d, nr, size):
    return (d << 30) | (size << 16) | (ord('i') << 8) | nr


IPMICTL_SEND_COMMAND = _ioc(2, 13, ctypes.sizeof(IpmiReq))
IPMICTL_RECEIVE_MSG_TRUNC = _ioc(3, 11, ctypes.sizeof(IpmiRecv))
IPMI_SYSTEM_INTERFACE_ADDR_TYPE = 0x0c
IPMI_BMC_CHANNEL = 0x0f


class Ipmi:
    def __init__(self, dev="/dev/ipmi0"):
        self.fd = os.open(dev, os.O_RDWR)
        self.msgid = 0

    def cmd(self, netfn, cmd, data=b"", timeout=2.0):
        self.msgid += 1
        addr = IpmiSysAddr(IPMI_SYSTEM_INTERFACE_ADDR_TYPE, IPMI_BMC_CHANNEL, 0)
        buf = (ctypes.c_ubyte * max(1, len(data)))(*data)
        req = IpmiReq(ctypes.cast(ctypes.pointer(addr), ctypes.c_void_p), ctypes.sizeof(addr), self.msgid,
                      IpmiMsg(netfn, cmd, len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))))
        fcntl.ioctl(self.fd, IPMICTL_SEND_COMMAND, req)
        while True:
            r, _, _ = select.select([self.fd], [], [], timeout)
            if not r:
                raise TimeoutError("IPMI response timeout")
            rbuf = (ctypes.c_ubyte * 80)()
            raddr = IpmiSysAddr()
            rec = IpmiRecv(0, ctypes.cast(ctypes.pointer(raddr), ctypes.c_void_p), ctypes.sizeof(raddr), 0,
                           IpmiMsg(0, 0, 80, ctypes.cast(rbuf, ctypes.POINTER(ctypes.c_ubyte))))
            fcntl.ioctl(self.fd, IPMICTL_RECEIVE_MSG_TRUNC, rec)
            if rec.msgid == self.msgid:
                return bytes(rbuf[:rec.msg.data_len])

    def sensor_raw(self, num):
        r = self.cmd(0x04, 0x2D, bytes([num]))
        if r[0] != 0 or len(r) < 2:
            return None
        return r[1]

    def dcmi_power(self):
        r = self.cmd(0x2C, 0x02, bytes([0xDC, 0x01, 0x00, 0x00]))
        if r[0] != 0 or len(r) < 18:
            return None
        cur, mn, mx, avg, ts, period = struct.unpack_from("<HHHHII", r, 2)
        return cur, avg, ts


SENSORS = [("sys", 0xCC, 10), ("cpu", 0xCD, 10), ("mem", 0xCE, 5),
           ("psu1_ac", 0x31, 5), ("psu2_ac", 0x33, 5), ("fan", 0xAD, 1)]


# ---------------------------------------------------------------- RAPL via sysfs powercap
def rapl_domains():
    doms = []
    for d in sorted(glob.glob("/sys/class/powercap/intel-rapl:*")):
        name = open(d + "/name").read().strip()
        if name.startswith("package-"):
            sock = int(name.split("-")[1])
            doms.append(("pkg%d" % sock, d))
        elif name == "dram":
            parent = open(d.rsplit(":", 1)[0] + "/name").read().strip()  # intel-rapl:N:0 -> intel-rapl:N
            sock = int(parent.split("-")[1])
            doms.append(("dram%d" % sock, d))
    doms.sort()
    return [(n, d + "/energy_uj", int(open(d + "/max_energy_range_uj").read())) for n, d in doms]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--interval", type=float, default=0.2)
    ap.add_argument("--duration", type=float, default=0, help="0 = until SIGTERM/SIGINT")
    ap.add_argument("--no-ipmi", action="store_true")
    a = ap.parse_args()

    doms = rapl_domains()
    ipmi = None if a.no_ipmi else Ipmi()
    cols = ["t_unix", "t_mono"] + [n for n, _, _ in doms]
    if ipmi:
        cols += ["dcmi_cur", "dcmi_avg", "dcmi_ts"] + [s[0] for s in SENSORS]

    def read_e():
        return [int(open(p).read()) for _, p, _ in doms]

    import signal
    stop = [False]
    signal.signal(signal.SIGTERM, lambda *x: stop.__setitem__(0, True))
    signal.signal(signal.SIGINT, lambda *x: stop.__setitem__(0, True))

    with open(a.out, "w", buffering=1) as f:
        f.write(",".join(cols) + "\n")
        t0 = time.monotonic()
        prev_t, prev_e = time.monotonic(), read_e()
        nxt = t0 + a.interval
        while not stop[0]:
            dt = nxt - time.monotonic()
            if dt > 0:
                time.sleep(dt)
            nxt += a.interval
            tm, tu, e = time.monotonic(), time.time(), read_e()
            el = tm - prev_t
            pw = []
            for i, (_, _, rng) in enumerate(doms):
                de = e[i] - prev_e[i]
                if de < 0:
                    de += rng
                pw.append(de / 1e6 / el)
            prev_t, prev_e = tm, e
            row = ["%.3f" % tu, "%.4f" % tm] + ["%.2f" % p for p in pw]
            if ipmi:
                try:
                    d = ipmi.dcmi_power()
                    row += list(map(str, d)) if d else ["", "", ""]
                    for _, num, k in SENSORS:
                        v = ipmi.sensor_raw(num)
                        row.append("" if v is None else str(v * k))
                except Exception as ex:  # keep sampling RAPL even if the BMC hiccups
                    sys.stderr.write("ipmi error: %r\n" % ex)
                    row += [""] * (3 + len(SENSORS))
            f.write(",".join(row) + "\n")
            if a.duration and tm - t0 >= a.duration:
                break


if __name__ == "__main__":
    main()
