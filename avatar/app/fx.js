// 窗口底下的点阵：整个窗口铺一层很淡的小点，像一块会呼吸的屏幕。
// 平时有一股慢慢流动的亮纹；在想事情时有一道扫描线从上往下扫；在做事时流得快、亮得多；
// 发消息、收到回答、状态变化时，从那里荡开一圈亮点。颜色跟她的状态走（body 的 --c）。
// 对外：Fx.pulse(x, y, 强度)
(() => {
  const cv = document.getElementById("fx"), g = cv.getContext("2d");
  const GAP = 11;
  let W = 0, H = 0, cols = 0, rows = 0, last = 0, tick = 0, col = [255, 190, 225], st = "idle";
  const pulses = [];
  function fit() {
    const d = window.devicePixelRatio || 1;
    W = innerWidth; H = innerHeight;
    cv.width = W * d; cv.height = H * d; g.setTransform(d, 0, 0, d, 0, 0);
    cols = Math.ceil(W / GAP); rows = Math.ceil(H / GAP);
  }
  addEventListener("resize", fit); fit();
  const LV = 6, buckets = Array.from({ length: LV }, () => []);
  const SPEED = { idle: .5, listening: .8, thinking: 1.1, working: 1.9, speaking: .9, offline: .2 };
  const AMP = { idle: .5, listening: .7, thinking: .8, working: 1, speaking: .75, offline: .2 };
  let phase = 0, amp = .5;
  function frame(now) {
    requestAnimationFrame(frame);
    if (now - last < 33) return;   // 30 帧就够了
    const dt = Math.min(.1, (now - last) / 1000); last = now;
    if (document.body.classList.contains("mini") || document.hidden) return;
    if (tick++ % 10 === 0) {
      const m = getComputedStyle(document.body).getPropertyValue("--c").split(",").map(Number);
      if (m.length === 3) col = m;
      st = document.body.dataset.state || "idle";
    }
    phase += dt * (SPEED[st] || .5);
    amp += ((AMP[st] || .5) - amp) * Math.min(1, dt * 2);
    const t = now / 1000, scanY = st === "thinking" ? ((t * 120) % (H + 120)) - 60 : -999;
    g.clearRect(0, 0, W, H);
    for (const b of buckets) b.length = 0;
    for (let r = 0; r < rows; r++) {
      const y = r * GAP + GAP / 2;
      for (let c = 0; c < cols; c++) {
        const x = c * GAP + GAP / 2 + (r % 2 ? GAP / 2 : 0);
        // 流动的亮纹：两组斜着走的波叠在一起
        let v = Math.sin(x * .045 + y * .03 - phase * 2.2) * Math.sin(y * .052 - x * .018 + phase * 1.5);
        v = Math.max(0, v) * amp * .55;
        if (scanY > -999) { const d = Math.abs(y - scanY); if (d < 26) v += (1 - d / 26) * .7; }
        for (const p of pulses) {
          const u = (now - p.t) / 1100, d = Math.abs(Math.hypot(x - p.x, y - p.y) - u * 420);
          if (u < 1 && d < 22) v += (1 - d / 22) * (1 - u) * p.k;
        }
        buckets[Math.min(LV - 1, v * LV | 0)].push(x, y);
      }
    }
    for (let b = 0; b < LV; b++) {
      const k = b / (LV - 1), a = .13 + k * .6, s = 1 + k * .9;
      const c = [col[0] + (255 - col[0]) * k * .4, col[1] + (255 - col[1]) * k * .4, col[2] + (255 - col[2]) * k * .4];
      g.fillStyle = `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
      const arr = buckets[b];
      for (let j = 0; j < arr.length; j += 2) g.fillRect(arr[j] - s / 2, arr[j + 1] - s / 2, s, s);
    }
    for (let i = pulses.length - 1; i >= 0; i--) if (now - pulses[i].t > 1100) pulses.splice(i, 1);
  }
  requestAnimationFrame(frame);
  window.Fx = { pulse(x = innerWidth / 2, y = innerHeight / 2, k = 1) { pulses.push({ x, y, k, t: performance.now() }); if (pulses.length > 6) pulses.shift(); } };
})();
