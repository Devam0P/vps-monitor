# VPS Monitor 🖥️

A lightweight, **zero-dependency** real-time VPS stats dashboard. One Python file + vanilla JS — no frameworks, no build step, no external libraries. Just `python3 server.py` and open your browser.

Monitors CPU (per-core), memory, swap, disk, network I/O, disk read/write, load average, uptime and process count — streamed live to a modern dark-themed dashboard.

## ✨ Features

- **Real-time streaming** — Server-Sent Events (SSE) push a new sample every 2 seconds
- **Per-core CPU usage** — individual bars for every core
- **Live & historical charts** — hover tooltips, 1H / 6H / 24H ranges
- **History storage** — daily JSONL files with automatic downsampling (max 2000 points served) and 14-day retention with auto-prune
- **Public JSON API** — every metric available via HTTP endpoints ([live API docs](#-api-documentation))
- **Zero dependencies** — Python 3 standard library only on the server; vanilla JS + Canvas on the frontend
- **Resilient** — auto-reconnecting SSE client, atomic file writes, graceful SIGINT/SIGTERM shutdown
- **Multi-threaded server** — handles concurrent API clients (configurable cap, default 64)

## 📸 Dashboard

![VPS Monitor Live Dashboard](docs/dashboard.gif)

*Live dashboard showing CPU usage, Memory, Storage, Network I/O, Disk Read/Write, System Uptime, and real-time performance history chart with interactive hover tooltips.*

### Interactive Hover & API Docs
| Real-time Chart Tooltip | Browsable API Documentation |
|:-------------------------:|:-----------------------------:|
| ![Chart Hover](docs/chart-hover.png) | ![API Docs](docs/apidocs.png) |

## 🚀 Installation

> **Requirement:** Linux. The server reads metrics directly from `/proc` (`/proc/stat`, `/proc/meminfo`, `/proc/loadavg`, `/proc/uptime`, `/proc/net/dev`, `/proc/diskstats`) and `os.statvfs`. It does not run on Windows or macOS.

```bash
# clone
git clone https://github.com/Devam0P/vps-monitor.git
cd vps-monitor

# run (Python 3.8+)
python3 server.py

# open in browser
http://<your-vps-ip>:4448
```

That's it — no pip installs, no npm, nothing else.

## ⚙️ Configuration

All configuration is via environment variables:

| Variable | Default | Description |
|---|---|---|
| `STATS_HOST` | `0.0.0.0` | Bind address |
| `STATS_PORT` | `4448` | HTTP port |
| `STATS_INTERVAL` | `2` | Sampling interval in seconds |
| `STATS_RETENTION` | `14` | History retention in days |
| `STATS_MAX_CLIENTS` | `64` | Max concurrent SSE stream clients |

Example:

```bash
STATS_PORT=8080 STATS_INTERVAL=1 python3 server.py
```

## 🧾 Run as a systemd service

Create `/etc/systemd/system/vps-monitor.service`:

```ini
[Unit]
Description=VPS Monitor dashboard
After=network.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 /opt/vps-monitor/server.py
Environment=STATS_PORT=4448
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now vps-monitor
```

## 📁 Project structure

```
vps-monitor/
├── server.py          # HTTP server + /proc sampler + history storage (stdlib only)
├── web/
│   ├── index.html     # dashboard UI
│   ├── app.js         # SSE client + Canvas chart (vanilla JS)
│   └── style.css      # dark theme styling
└── data/              # created at runtime
    ├── current.json           # latest snapshot (atomic write)
    └── history-YYYY-MM-DD.jsonl  # daily samples
```

## 🔌 API Documentation

A browsable version is available at **`/apidocs`** on any running instance.

### `GET /api/current`
Latest system snapshot:

```json
{
  "ts": 1766300000.123,
  "cpu": 12.5,
  "load1": 0.14, "load5": 0.09, "load15": 0.07,
  "mem_total": 4025479168, "mem_used": 1234567890, "mem_avail": 2790911278,
  "swap_total": 2147483648, "swap_used": 0,
  "disk_total": 52613353472, "disk_used": 11265019904, "disk_free": 41348333568,
  "io_read": 0.0, "io_write": 4096.0,
  "net_rx": 15234.5, "net_tx": 9812.1,
  "procs": 143,
  "uptime": 892345.6,
  "cores": [3.1, 8.7, 12.0, 4.5],
  "seq": 4461, "clients": 2, "interval": 2.0
}
```

### `GET /api/history?hours=N`
Historical data points for the last `N` hours (clamped to `0.05–48`). Downsampled automatically to a maximum of 2000 points:

```json
{ "points": [ { "ts": 1766290000.0, "cpu": 5.2, "mem_used": 1200000000, "net_rx": 8123.4, "...": "..." } ] }
```

### `GET /api/stream`
Server-Sent Events stream. Pushes a JSON object (same shape as `/api/current`) every sampling interval:

```
data: {"ts":1766300002.1,"cpu":11.9,"cores":[2.0,6.1],"seq":4462,"clients":3}
```

Includes keepalive comments (`: keepalive`) between samples. Returns `503` when `STATS_MAX_CLIENTS` is reached.

### `GET /api/health`
```json
{ "ok": true, "seq": 4462 }
```

## 🧮 How metrics are collected

| Metric | Source |
|---|---|
| CPU % (overall + per-core) | `/proc/stat` deltas between samples |
| Memory / Swap | `/proc/meminfo` (`MemAvailable`, falls back to `MemFree + Buffers + Cached`) |
| Load averages | `/proc/loadavg` |
| Uptime | `/proc/uptime` |
| Network rates | `/proc/net/dev` byte counters (excludes `lo`) |
| Disk I/O rates | `/proc/diskstats` sector counters × 512 (skips `loop`/`ram`/`zram`) |
| Disk usage | `os.statvfs("/")` |
| Process count | numeric entries in `/proc` |

Rates (`net_rx`, `net_tx`, `io_read`, `io_write`) are computed as counter deltas ÷ elapsed time.

## 📄 License

MIT — see [LICENSE](LICENSE).

## 💖 Support the project

If this project saves you time, consider sponsoring its development:

**👉 https://razorpay.me/@devam69**

Every contribution helps keep this project free and open source. Thank you! 🙏
