// Small canvas charts shared by the trading floor and the Trading City dashboards.
export function lineChart(canvas, pts, color = "#38d6ff") {
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth || 400, hh = canvas.clientHeight || 160;
  canvas.width = w * dpr; canvas.height = hh * dpr; const c = canvas.getContext("2d"); c.scale(dpr, dpr); c.clearRect(0, 0, w, hh);
  if (pts.length < 2) { c.fillStyle = "#7f93b0"; c.font = "12px sans-serif"; c.fillText("No real price data to chart yet", 10, 20); return; }
  const lo = Math.min(...pts), hi = Math.max(...pts), span = hi - lo || 1, x = (i) => (i / (pts.length - 1)) * (w - 8) + 4, y = (v) => hh - 16 - ((v - lo) / span) * (hh - 32);
  const g = c.createLinearGradient(0, 0, 0, hh); g.addColorStop(0, color + "55"); g.addColorStop(1, color + "00");
  c.beginPath(); pts.forEach((v, i) => (i ? c.lineTo(x(i), y(v)) : c.moveTo(x(i), y(v)))); c.strokeStyle = color; c.lineWidth = 2; c.stroke();
  c.lineTo(x(pts.length - 1), hh); c.lineTo(x(0), hh); c.closePath(); c.fillStyle = g; c.fill();
  c.fillStyle = "#7f93b0"; c.font = "10px monospace"; c.fillText(hi.toFixed(2), 4, 11); c.fillText(lo.toFixed(2), 4, hh - 4);
}
export function donut(canvas, slices) {
  const dpr = window.devicePixelRatio || 1, s = Math.min(canvas.clientWidth || 160, 200); canvas.width = canvas.height = s * dpr; const c = canvas.getContext("2d"); c.scale(dpr, dpr); c.clearRect(0, 0, s, s);
  const colors = ["#38d6ff", "#2fe39b", "#ffaa28", "#a98bff", "#ff5064", "#4fa3ff", "#ffd166", "#8be9fd"]; let a = -Math.PI / 2;
  slices.forEach((sl, i) => { const ang = (Math.max(0, sl.pct) / 100) * Math.PI * 2; c.beginPath(); c.arc(s / 2, s / 2, s / 2 - 6, a, a + ang); c.strokeStyle = sl.name === "Cash" ? "#59657a" : colors[i % colors.length]; c.lineWidth = 16; c.stroke(); a += ang; });
}

