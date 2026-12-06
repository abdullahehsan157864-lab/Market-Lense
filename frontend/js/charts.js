/**
 * Market Lens — Zero-Dependency Canvas Charts (Bar & Donut)
 * Renders strictly real user telemetry and live profit calculations.
 */
const MarketLensCharts = (() => {
  function drawBarChart(canvasId, items) {
    const canvas = document.getElementById(canvasId);
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const style = getComputedStyle(document.documentElement);
    const textColor = style.getPropertyValue("--text-muted").trim() || "#94a3b8";
    const borderColor = style.getPropertyValue("--border").trim() || "#273549";

    if (!items || items.length === 0) {
      ctx.fillStyle = textColor;
      ctx.font = "14px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("No recorded research activity yet. Run a search or title analysis!", w / 2, h / 2);
      return;
    }

    const padL = 44, padR = 20, padT = 24, padB = 42;
    const chartW = w - padL - padR;
    const chartH = h - padT - padB;
    const maxVal = Math.max(1, ...items.map((i) => i.value));

    ctx.strokeStyle = borderColor;
    ctx.beginPath();
    ctx.moveTo(padL, padT + chartH);
    ctx.lineTo(w - padR, padT + chartH);
    ctx.stroke();

    const colors = ["#3b82f6", "#10b981", "#f59e0b", "#8b5cf6"];
    const slotW = chartW / items.length;
    const barW = Math.min(64, slotW * 0.55);

    items.forEach((item, idx) => {
      const barH = (item.value / maxVal) * (chartH - 10);
      const x = padL + idx * slotW + (slotW - barW) / 2;
      const y = padT + chartH - barH;

      ctx.fillStyle = colors[idx % colors.length];
      ctx.fillRect(x, y, barW, barH);

      ctx.fillStyle = textColor;
      ctx.font = "12px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(String(item.value), x + barW / 2, y - 6);
      ctx.fillText(item.label, x + barW / 2, padT + chartH + 20);
    });
  }

  function drawDonutChart(canvasId, segments, centerText) {
    const canvas = document.getElementById(canvasId);
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const cx = w / 2;
    const cy = h / 2;
    const radius = Math.min(w, h) / 2 - 14;
    const inner = radius * 0.62;
    const total = segments.reduce((acc, s) => acc + Math.max(0, s.value), 0);

    let startAngle = -Math.PI / 2;
    if (total <= 0) {
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.fillStyle = "#334155";
      ctx.fill();
    } else {
      segments.forEach((seg) => {
        const val = Math.max(0, seg.value);
        if (val <= 0) return;
        const slice = (val / total) * Math.PI * 2;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, radius, startAngle, startAngle + slice);
        ctx.closePath();
        ctx.fillStyle = seg.color;
        ctx.fill();
        startAngle += slice;
      });
    }

    const bg = getComputedStyle(document.documentElement).getPropertyValue("--surface").trim() || "#111827";
    const text = getComputedStyle(document.documentElement).getPropertyValue("--text").trim() || "#f1f5f9";
    ctx.beginPath();
    ctx.arc(cx, cy, inner, 0, Math.PI * 2);
    ctx.fillStyle = bg;
    ctx.fill();

    ctx.fillStyle = text;
    ctx.font = "bold 16px Inter, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(centerText || "", cx, cy);
  }

  return { drawBarChart, drawDonutChart };
})();
