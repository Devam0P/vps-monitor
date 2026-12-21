#!/usr/bin/env python3
"""Public real-time VPS stats dashboard. Python 3 stdlib only.

Layout: BASE/server.py, BASE/web/*, BASE/data/*
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ------------------------------------------------------------------ config
HOST = os.environ.get("STATS_HOST", "0.0.0.0")
PORT = int(os.environ.get("STATS_PORT", "4448"))
INTERVAL = float(os.environ.get("STATS_INTERVAL", "2"))
RETENTION_DAYS = int(os.environ.get("STATS_RETENTION", "14"))
MAX_CLIENTS = int(os.environ.get("STATS_MAX_CLIENTS", "64"))
HISTORY_MAX_POINTS = 2000

BASE = Path(__file__).resolve().parent
WEB = BASE / "web"
DATA = BASE / "data"

CPU_FIELDS = 10
SECTOR = 512
_PAGE = None


def page_size():
    global _PAGE
    if _PAGE is None:
        _PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
    return _PAGE


def log(msg):
    sys.stderr.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg))


# ------------------------------------------------------------- /proc reads
def read_cpu():
    out = {}
    with open("/proc/stat") as fh:
        for line in fh:
            if not line.startswith("cpu"):
                break
            parts = line.split()
            vals = [int(v) for v in parts[1:]]
            vals += [0] * (CPU_FIELDS - len(vals))
            out[parts[0]] = (sum(vals), vals[3] + vals[4])
    return out


def read_memory():
    mem = {}
    with open("/proc/meminfo") as fh:
        for line in fh:
            key, _, rest = line.partition(":")
            mem[key] = int(rest.split()[0]) * 1024
    total = mem.get("MemTotal", 0)
    avail = mem.get("MemAvailable")
    if avail is None:
        avail = mem.get("MemFree", 0) + mem.get("Buffers", 0) + mem.get("Cached", 0)
    swap_total = mem.get("SwapTotal", 0)
    return total, avail, swap_total, swap_total - mem.get("SwapFree", 0)


def read_loadavg():
    with open("/proc/loadavg") as fh:
        p = fh.read().split()
    return float(p[0]), float(p[1]), float(p[2])


def read_uptime():
    with open("/proc/uptime") as fh:
        return float(fh.read().split()[0])


def read_net():
    rx = tx = 0
    with open("/proc/net/dev") as fh:
        for line in fh:
            name, _, body = line.partition(":")
            name = name.strip()
            if not name or name == "lo":
                continue
            f = body.split()
            if len(f) < 10:
                continue
            rx += int(f[0])
            tx += int(f[8])
    return rx, tx


def read_disk_io():
    rd = wr = 0
    try:
        lines = Path("/proc/diskstats").read_text().splitlines()
    except OSError:
        return 0, 0
    for line in lines:
        f = line.split()
        if len(f) < 10:
            continue
        name = f[2]
        if name.startswith(("loop", "ram", "zram")):
            continue
        if not name.startswith(("sd", "vd", "nvme", "md", "xvd")):
            continue
        rd += int(f[5]) * SECTOR
        wr += int(f[7]) * SECTOR
    return rd, wr


def read_disk():
    st = os.statvfs("/")
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    return total, total - free, free


def read_proc_count():
    try:
        return sum(1 for n in os.listdir("/proc") if n.isdigit())
    except OSError:
        return 0


def cpu_percent(prev, cur):
    """(overall_percent, [per-core percents]) from two /proc/stat snapshots."""
    if not prev:
        return 0.0, []
    p_total, p_idle = prev["cpu"]
    c_total, c_idle = cur["cpu"]
    delta = c_total - p_total
    busy = delta - (c_idle - p_idle)
    overall = 100.0 * busy / delta if delta > 0 else 0.0
    cores = []
    for key, (ct, ci) in cur.items():
        if key == "cpu" or key not in prev:
            continue
        d = ct - prev[key][0]
        if d <= 0:
            continue
        cores.append(100.0 * (d - (ci - prev[key][1])) / d)
    cores.sort()
    return max(0.0, overall), [round(c, 1) for c in cores]


# ------------------------------------------------------------ data files
_history_lock = threading.Lock()


def day_name(ts):
    return time.strftime("history-%Y-%m-%d.jsonl", time.localtime(ts))


def write_current(sample, cores):
    payload = dict(sample)
    payload["cores"] = cores
    payload["generated"] = round(time.time(), 3)
    tmp = DATA / ".current.tmp"
    try:
        with open(tmp, "w") as fh:
            json.dump(payload, fh, separators=(",", ":"))
        os.replace(tmp, DATA / "current.json")
    except OSError as exc:
        log("current write failed: %r" % (exc,))


def append_history(sample):
    line = json.dumps(sample, separators=(",", ":")) + "\n"
    with _history_lock:
        try:
            with open(DATA / day_name(sample["ts"]), "a") as fh:
                fh.write(line)
        except OSError as exc:
            log("history write failed: %r" % (exc,))


def prune_history():
    cutoff = time.time() - RETENTION_DAYS * 86400
    n = 0
    with _history_lock:
        for f in DATA.glob("history-*.jsonl"):
            stamp = f.name[8:-6]
            try:
                day = time.strptime(stamp, "%Y-%m-%d")
            except ValueError:
                continue
            if time.mktime(day) + 86400 < cutoff:
                try:
                    f.unlink()
                    n += 1
                except OSError:
                    pass
    if n:
        log("pruned %d history file(s)" % n)


def read_history(hours):
    hours = min(max(float(hours), 0.05), 48.0)
    start = time.time() - hours * 3600
    points = []
    with _history_lock:
        for f in sorted(DATA.glob("history-*.jsonl")):
            stamp = f.name[8:-6]
            try:
                day = time.strptime(stamp, "%Y-%m-%d")
            except ValueError:
                continue
            if time.mktime(day) + 86400 < start:
                continue
            try:
                with open(f) as fh:
                    for line in fh:
                        if not line:
                            continue
                        try:
                            s = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(s, dict) and s.get("ts", 0) >= start:
                            points.append(s)
            except OSError:
                continue
    points.sort(key=lambda s: s["ts"])
    return downsample(points, HISTORY_MAX_POINTS)


def downsample(points, cap):
    if len(points) <= cap:
        return points
    size = len(points) / float(cap)
    out, acc = [], []
    for i, p in enumerate(points):
        acc.append(p)
        if len(acc) >= size or i == len(points) - 1:
            merged = {"ts": acc[-1]["ts"]}
            for key, val in acc[0].items():
                if isinstance(val, (int, float)):
                    merged[key] = round(sum(a[key] for a in acc) / len(acc), 3)
            out.append(merged)
            acc = []
    return out


# --------------------------------------------------------------- sampler
class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(name="sampler", daemon=True)
        self.stop = threading.Event()
        self.cond = threading.Condition()
        self.seq = 0
        self.latest = None          # {"sample":..., "cores":[...]}
        self._prev_stat = None
        self._prev_counters = None
        self._prev_ts = None
        self._since_prune = 0

    def collect(self):
        now = time.time()
        stat = read_cpu()
        overall, cores = cpu_percent(self._prev_stat, stat)
        mem_total, mem_avail, swap_total, swap_used = read_memory()
        load1, load5, load15 = read_loadavg()
        disk_total, disk_used, disk_free = read_disk()
        net_rx, net_tx = read_net()
        io_rd, io_wr = read_disk_io()
        prev = self._prev_counters
        dt = now - self._prev_ts if self._prev_ts else 0.0

        def rate(cur, key):
            if prev is None or dt <= 0:
                return 0.0
            return round(max(0.0, (cur - prev[key]) / dt), 1)

        sample = {
            "ts": round(now, 3),
            "cpu": round(overall, 1),
            "load1": load1, "load5": load5, "load15": load15,
            "mem_total": mem_total, "mem_used": mem_total - mem_avail,
            "mem_avail": mem_avail,
            "swap_total": swap_total, "swap_used": swap_used,
            "disk_total": disk_total, "disk_used": disk_used, "disk_free": disk_free,
            "io_read": rate(io_rd, "io_rd"), "io_write": rate(io_wr, "io_wr"),
            "net_rx": rate(net_rx, "net_rx"), "net_tx": rate(net_tx, "net_tx"),
            "procs": read_proc_count(),
            "uptime": round(read_uptime(), 1),
        }
        self._prev_stat = stat
        self._prev_counters = {"net_rx": net_rx, "net_tx": net_tx,
                               "io_rd": io_rd, "io_wr": io_wr}
        self._prev_ts = now
        return sample, cores

    def run(self):
        next_tick = time.time()
        while not self.stop.is_set():
            try:
                sample, cores = self.collect()
                with self.cond:
                    self.seq += 1
                    self.latest = {"sample": sample, "cores": cores}
                    self.cond.notify_all()
                write_current(sample, cores)
                append_history(sample)
                self._since_prune += 1
                if self._since_prune >= int(86400 / INTERVAL):
                    self._since_prune = 0
                    prune_history()
            except Exception as exc:
                log("collect error: %r" % (exc,))
            next_tick += INTERVAL
            sleep = next_tick - time.time()
            if sleep <= 0:
                next_tick = time.time()
                sleep = 0
            if self.stop.wait(sleep):
                break


# ---------------------------------------------------------------- server
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript",
                 ".css": "text/css", ".json": "application/json"}

# No inline HTML fallback


APIDOCS_HTML = """<!doctype html>
<html><head><title>VPS Stats API Docs</title>
<style>
  body { font-family: system-ui; background: #090d16; color: #f3f4f6; padding: 40px; line-height: 1.6; max-width: 800px; margin: 0 auto; }
  h1 { color: #38bdf8; border-bottom: 1px solid #1f293d; padding-bottom: 10px; }
  code { background: #111827; padding: 2px 6px; border-radius: 4px; color: #fb923c; font-family: monospace; }
  .endpoint { background: #111827; border: 1px solid #1f293d; padding: 20px; border-radius: 10px; margin-bottom: 20px; }
  .method { color: #4ade80; font-weight: bold; margin-right: 10px; }
  .path { font-weight: bold; font-family: monospace; font-size: 1.1em; }
  .desc { margin-top: 10px; color: #9ca3af; }
</style>
</head>
<body>
  <h1>VPS Stats API Documentation</h1>
  <div class="endpoint">
    <span class="method">GET</span><span class="path">/api/current</span>
    <div class="desc">Returns the latest system snapshot (CPU, RAM, Disk, Net, Load, Uptime, Cores).</div>
  </div>
  <div class="endpoint">
    <span class="method">GET</span><span class="path">/api/history?hours=N</span>
    <div class="desc">Returns historical data points for the last N hours (max 48). Downsampled automatically.</div>
  </div>
  <div class="endpoint">
    <span class="method">GET</span><span class="path">/api/stream</span>
    <div class="desc">Server-Sent Events (SSE) stream. Pushes a new JSON object every 2 seconds.</div>
  </div>
  <div class="endpoint">
    <span class="method">GET</span><span class="path">/api/health</span>
    <div class="desc">Simple health check. Returns <code>{"ok": true}</code>.</div>
  </div>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "stats/1.0"
    sampler = None
    clients = 0
    clients_lock = threading.Lock()

    def log_message(self, fmt, *args):
        pass  # keep journald quiet about per-request chatter

    # ------------------------------------------------------------ helpers
    def _send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, separators=(",", ":")))

    # ----------------------------------------------------------- dispatch
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        query = {}
        if "?" in self.path:
            for pair in self.path.split("?", 1)[1].split("&"):
                k, _, v = pair.partition("=")
                query[k] = v
        if path in ("/", "/index.html"):
            f = WEB / "index.html"
            if f.is_file():
                return self._send(200, f.read_bytes(), CONTENT_TYPES[".html"])
            return self._send(404, b"index.html missing", "text/plain")
        if path in ("/app.js", "/style.css"):
            f = WEB / path.lstrip("/")
            if f.is_file():
                return self._send(200, f.read_bytes(), CONTENT_TYPES[f.suffix])
            return self._json({"error": "not found"}, 404)
        if path == "/api/current":
            return self._current()
        if path == "/apidocs":
            return self._send(200, APIDOCS_HTML, "text/html; charset=utf-8")
        if path == "/api/history":
            try:
                hours = float(query.get("hours", "1"))
            except ValueError:
                hours = 1.0
            return self._json({"points": read_history(hours)})
        if path == "/api/stream":
            return self._stream()
        if path == "/api/health":
            return self._json({"ok": True, "seq": self.sampler.seq})
        return self._json({"error": "not found"}, 404)

    def do_HEAD(self):
        self._send(200, b"", "text/plain")

    # -------------------------------------------------------------- endpoints
    def _current(self):
        latest = self.sampler.latest
        if not latest:
            return self._json({"error": "no sample yet"}, 503)
        out = dict(latest["sample"])
        out["cores"] = latest["cores"]
        out["seq"] = self.sampler.seq
        out["clients"] = self.clients
        out["interval"] = INTERVAL
        return self._json(out)

    def _stream(self):
        if self.clients >= MAX_CLIENTS:
            return self._json({"error": "too many stream clients"}, 503)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        with Handler.clients_lock:
            Handler.clients += 1
        last_seq = 0
        try:
            while not self.server.stopping.is_set():
                with self.sampler.cond:
                    seq = self.sampler.seq
                    if seq == last_seq:
                        self.sampler.cond.wait(INTERVAL * 2 + 1)
                    payload = self.sampler.latest
                if payload is not None and seq != last_seq:
                    last_seq = seq
                    ev = dict(payload["sample"])
                    ev["cores"] = payload["cores"]
                    ev["seq"] = seq
                    ev["clients"] = Handler.clients
                    self.wfile.write(b"data: " + json.dumps(ev, separators=(",", ":")).encode()
                                     + b"\n\n")
                    self.wfile.flush()
                else:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with Handler.clients_lock:
                Handler.clients -= 1


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, sampler):
        super().__init__(addr, handler)
        self.sampler = sampler
        self.stopping = threading.Event()

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if not isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            log("handler error from %s: %r" % (client_address[0], exc))


def main():
    for d in (WEB, DATA):
        d.mkdir(parents=True, exist_ok=True)
    sampler = Sampler()
    sampler.start()
    Handler.sampler = sampler
    httpd = DashboardServer((HOST, PORT), Handler, sampler)

    def shutdown(signum, frame):
        log("signal %d: shutting down" % signum)
        httpd.stopping.set()
        sampler.stop.set()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, shutdown)

    log("listening on http://%s:%d  interval=%ss retention=%dd" % (HOST, PORT, INTERVAL, RETENTION_DAYS))
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        sampler.stop.set()
        sampler.cond.notify_all()
        httpd.server_close()
        log("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
