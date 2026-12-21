"use strict";

const $ = (s) => document.querySelector(s);

const fmtB = (n) => {
  if (n === undefined || n === null || isNaN(n)) return "0 B";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0, v = Math.abs(n);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (n < 0 ? "-" : "") + v.toFixed(1) + " " + u[i];
};

const fmtR = (n) => fmtB(n) + "/s";

class Chart {
  constructor(id) {
    this.canvas = document.getElementById(id);
    if (!this.canvas) return;
    this.ctx = this.canvas.getContext("2d");
    this.samples = [];
    this.mouseX = -1;
    this.resize();
    window.addEventListener("resize", () => this.resize());
    
    this.canvas.addEventListener("mousemove", (e) => {
      const rect = this.canvas.getBoundingClientRect();
      this.mouseX = (e.clientX - rect.left) * (this.canvas.width / rect.width);
      this.draw();
    });
    this.canvas.addEventListener("mouseleave", () => {
      this.mouseX = -1;
      this.draw();
    });
  }

  resize() {
    if (!this.canvas) return;
    const rect = this.canvas.parentElement.getBoundingClientRect();
    this.canvas.width = rect.width * (window.devicePixelRatio || 1);
    this.canvas.height = rect.height * (window.devicePixelRatio || 1);
    this.draw();
  }

  loadHistory(points) {
    this.samples = points || [];
    this.draw();
  }

  push(s) {
    this.samples.push(s);
    if (this.samples.length > 120) this.samples.shift();
    this.draw();
  }

  draw() {
    if (!this.canvas || !this.ctx) return;
    const { ctx, canvas, samples } = this;
    const W = canvas.width;
    const H = canvas.height;
    const dpr = window.devicePixelRatio || 1;
    ctx.clearRect(0, 0, W, H);

    if (samples.length < 2) return;

    // Scaling
    let maxNet = Math.max(...samples.map(s => s.net_rx || 0)) || 1024;
    maxNet = Math.ceil(maxNet / 1024) * 1024; // Round up to nearest KB

    const padL = 40 * dpr;
    const padR = 60 * dpr;
    const padT = 30 * dpr;
    const padB = 30 * dpr;
    const graphW = W - padL - padR;
    const graphH = H - padT - padB;
    const step = graphW / (samples.length - 1);

    // Grid & Labels
    ctx.strokeStyle = "#1a1a1a";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#71717a";
    ctx.font = (10 * dpr) + "px Inter, sans-serif";
    
    for(let i=0; i<=4; i++) {
        const y = padT + graphH - (i/4 * graphH);
        ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
        
        // Left: %
        ctx.textAlign = "right";
        ctx.fillText((i*25) + "%", padL - 10*dpr, y + 4*dpr);
        
        // Right: KB/s
        ctx.textAlign = "left";
        const netLabel = (maxNet * i / 4 / 1024).toFixed(0) + " KB/s";
        ctx.fillText(netLabel, W - padR + 10*dpr, y + 4*dpr);
    }

    const getX = (i) => padL + i * step;
    const getY = (v, max) => padT + graphH - (v / max * graphH);

    const drawLine = (arr, color, max) => {
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 2.5 * dpr;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      arr.forEach((v, i) => {
        const px = getX(i);
        const py = getY(Math.min(max, Math.max(0, v)), max);
        i === 0 ? ctx.moveTo(px, py) : ctx.lineTo(px, py);
      });
      ctx.stroke();
      
      ctx.lineTo(padL + (arr.length-1)*step, padT + graphH);
      ctx.lineTo(padL, padT + graphH);
      ctx.fillStyle = color + "10";
      ctx.fill();
    };

    drawLine(samples.map(s => s.net_rx || 0), "#f59e0b", maxNet);
    drawLine(samples.map(s => s.mem_total ? (s.mem_used / s.mem_total * 100) : 0), "#a855f7", 100);
    drawLine(samples.map(s => s.cpu || 0), "#3b82f6", 100);

    // Tooltip / Hover
    if (this.mouseX >= padL && this.mouseX <= W - padR) {
        const idx = Math.round((this.mouseX - padL) / step);
        const s = samples[idx];
        if (s) {
            const hx = getX(idx);
            ctx.strokeStyle = "rgba(255,255,255,0.2)";
            ctx.setLineDash([5, 5]);
            ctx.beginPath(); ctx.moveTo(hx, padT); ctx.lineTo(hx, padT + graphH); ctx.stroke();
            ctx.setLineDash([]);

            // Tooltip Box
            const tw = 140 * dpr;
            const th = 85 * dpr;
            let tx = hx + 10*dpr;
            if (tx + tw > W) tx = hx - tw - 10*dpr;
            
            ctx.fillStyle = "rgba(10, 10, 10, 0.9)";
            ctx.strokeStyle = "#333";
            ctx.beginPath(); ctx.roundRect(tx, padT, tw, th, 8*dpr); ctx.fill(); ctx.stroke();

            ctx.fillStyle = "#fff";
            ctx.textAlign = "left";
            const timeStr = new Date(s.ts * 1000).toLocaleTimeString([], {hour12:false});
            ctx.fillText(timeStr, tx + 10*dpr, padT + 20*dpr);
            
            ctx.fillStyle = "#3b82f6"; ctx.fillText("CPU: " + s.cpu.toFixed(1) + "%", tx + 10*dpr, padT + 40*dpr);
            ctx.fillStyle = "#a855f7"; ctx.fillText("MEM: " + (s.mem_total ? (s.mem_used/s.mem_total*100).toFixed(1) : 0) + "%", tx + 10*dpr, padT + 55*dpr);
            ctx.fillStyle = "#f59e0b"; ctx.fillText("NET: " + fmtR(s.net_rx), tx + 10*dpr, padT + 70*dpr);
        }
    }
  }
}

let mainChart;

function render(s) {
  try {
    if (!s) return;
    if($("#cpu-val")) $("#cpu-val").innerHTML = (s.cpu || 0).toFixed(1) + '<span class="unit">%</span>';
    if($("#cpu-bar")) $("#cpu-bar").style.width = Math.min(100, Math.max(0, s.cpu || 0)) + "%";
    if($("#cpu-sub")) $("#cpu-sub").textContent = `Load: ${(s.load1 || 0).toFixed(2)} · ${(s.load5 || 0).toFixed(2)} · ${(s.load15 || 0).toFixed(2)}`;
    const memParts = fmtB(s.mem_used).split(" ");
    if($("#mem-val")) $("#mem-val").innerHTML = memParts[0] + '<span class="unit">' + memParts[1] + '</span>';
    const memPct = s.mem_total ? ((s.mem_used / s.mem_total) * 100) : 0;
    if($("#mem-bar")) $("#mem-bar").style.width = Math.min(100, Math.max(0, memPct)) + "%";
    if($("#mem-sub")) $("#mem-sub").textContent = `${fmtB(s.mem_used)} / ${fmtB(s.mem_total)} Used`;
    const diskParts = fmtB(s.disk_used).split(" ");
    if($("#disk-val")) $("#disk-val").innerHTML = diskParts[0] + '<span class="unit">' + diskParts[1] + '</span>';
    const diskPct = s.disk_total ? ((s.disk_used / s.disk_total) * 100) : 0;
    if($("#disk-bar")) $("#disk-bar").style.width = Math.min(100, Math.max(0, diskPct)) + "%";
    if($("#disk-sub")) $("#disk-sub").textContent = `${fmtB(s.disk_free)} Free of ${fmtB(s.disk_total)}`;
    if($("#net-rx")) $("#net-rx").textContent = fmtR(s.net_rx || 0);
    if($("#net-tx")) $("#net-tx").textContent = fmtR(s.net_tx || 0);
    if($("#io-rd")) $("#io-rd").textContent = fmtR(s.io_read || 0);
    if($("#io-wr")) $("#io-wr").textContent = fmtR(s.io_write || 0);
    const hrs = Math.floor((s.uptime || 0) / 3600);
    const mins = Math.floor(((s.uptime || 0) % 3600) / 60);
    
    let uptimeDisplay = "";
    const days = Math.floor(hrs / 24);
    const remainingHrs = hrs % 24;
    
    if (days > 0) uptimeDisplay += days + "d ";
    if (remainingHrs > 0 || days > 0) uptimeDisplay += remainingHrs + "h ";
    uptimeDisplay += mins + "m";
    
    if($("#sys-uptime")) $("#sys-uptime").textContent = uptimeDisplay;
    if($("#sys-procs")) $("#sys-procs").textContent = s.procs || 0;
    if (mainChart) mainChart.push(s);
  } catch (err) { console.error(err); }
}

function loadHistory(hours) {
  fetch("/api/history?hours=" + hours).then(r => r.json()).then(j => {
      if (j.points && mainChart) mainChart.loadHistory(j.points);
  }).catch(console.error);
}

function connect() {
  mainChart = new Chart("main-chart");
  fetch("/api/current").then(r => r.json()).then(render).catch(console.error);
  loadHistory(1);
  document.querySelectorAll(".range-btn").forEach(btn => {
    btn.onclick = () => {
      document.querySelectorAll(".range-btn").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      loadHistory(parseFloat(btn.dataset.h));
    };
  });
  const es = new EventSource("/api/stream");
  es.onopen = () => {
    const pill = $("#status-pill");
    if (pill) pill.innerHTML = '<span class="status-dot" style="background: #10b981; box-shadow: 0 0 8px #10b981;"></span><span id="status-text">LIVE</span>';
  };
  es.onmessage = (e) => {
    try { render(JSON.parse(e.data)); } catch (err) { console.error(err); }
  };
  es.onerror = () => {
    const pill = $("#status-pill");
    if (pill) pill.innerHTML = '<span class="status-dot" style="background: #ef4444; box-shadow: 0 0 8px #ef4444;"></span><span id="status-text">RECONNECTING</span>';
    es.close();
    setTimeout(connect, 3000);
  };
}

window.addEventListener("load", connect);
