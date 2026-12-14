// 最小化时的小圆：一个由几千颗发光小点组成的细圆环（像电影里 AI 说话时的那个圈）。形状永远是圆，不变成别的东西。
// 粒子一直沿着圆环流动（闲着也是活的）；中间一团随呼吸明暗的光芯；外面两条稀疏的轨道。
// 在想 / 在做事：彗星似的亮光绕着圈跑、点一颗颗放电、点和点之间闪过细线，转得更快；
// 说话：整圈跟着声音起伏、往外扩散波纹。颜色跟状态走。手机（Telegram）上和她说话时也一样会亮。
// 画法：每颗点是一张预先画好的发光小圆（叠加混合，越密越亮），最后整张再叠一层模糊的泛光。
// 按住拖可以挪，点一下恢复成完整的她。
// 对外：Mini.show(bool) / voice(env, seconds) / talk(chars) / ping() / setAsk(bool) / onOpen
(() => {
  const box = document.getElementById("mini"), cv = document.getElementById("mini-cv"), badge = document.getElementById("mini-badge");
  const g = cv.getContext("2d");
  const bloom = document.createElement("canvas"), bg = bloom.getContext("2d");
  let S = 150, C = 75, R = 44;
  const N = 4200, TAU = Math.PI * 2, rnd = Math.random;
  // 每颗点：在哪条轨道（0 主环、1 内圈、2 外圈、3 飘着的灰）、角度、离轨道中线多远、自己转多快
  const orb = new Uint8Array(N), ang = new Float32Array(N), off = new Float32Array(N), w = new Float32Array(N);
  const size = new Float32Array(N), seed = new Float32Array(N), spike = new Float32Array(N);
  const x = new Float32Array(N), y = new Float32Array(N), vx = new Float32Array(N), vy = new Float32Array(N);
  const RAD = [1, .8, 1.16, 1];
  for (let i = 0; i < N; i++) {
    const r = rnd();
    orb[i] = r < .8 ? 0 : r < .87 ? 1 : r < .94 ? 2 : 3;
    ang[i] = rnd() * TAU;
    const gss = (rnd() + rnd() + rnd() - 1.5) / 1.5;   // 中间密、两边稀
    off[i] = orb[i] === 0 ? gss * 2.6 : orb[i] === 3 ? (rnd() - .4) * 34 : gss * 1.2;
    // 主环上大多顺着转，少数逆着、快慢不一，流动起来才有层次
    w[i] = (orb[i] === 1 ? -1 : 1) * (.25 + rnd() * .5) * (rnd() < .12 ? -1 : 1);
    size[i] = .55 + Math.pow(rnd(), 3) * 1.3;
    seed[i] = rnd();
  }
  const ACT = {   // fire 每秒放电多少颗、comet 绕圈的亮光几条、sp 流动快慢、link 连线、shake 颤动、breath 呼吸快慢、core 光芯亮度
    idle:      { fire: 8,   comet: 1, sp: 1,   link: 0,  shake: 0,   breath: .9,  core: .35 },
    offline:   { fire: 0,   comet: 0, sp: .4,  link: 0,  shake: 0,   breath: .4,  core: .12 },
    listening: { fire: 60,  comet: 2, sp: 1.8, link: 5,  shake: .25, breath: 1.6, core: .55 },
    thinking:  { fire: 200, comet: 3, sp: 3.2, link: 18, shake: .45, breath: 2.4, core: .7 },
    working:   { fire: 340, comet: 4, sp: 4.5, link: 26, shake: .8,  breath: 3.2, core: .8 },
    speaking:  { fire: 140, comet: 2, sp: 2.2, link: 10, shake: .3,  breath: 2,   core: .75 },
  };
  let on = false, last = 0, hov = 0, hover = false, flow = 0, tick = 0, stateNow = "idle";
  let col = [255, 190, 225], want = col.slice();
  let env = null, envT0 = 0, envEnd = 0, level = 0, unread = false, ask = false;
  const cur = { ...ACT.idle };
  const comets = [], links = [], waves = [];
  const mix = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
  const angDist = (a, b) => { const d = Math.abs(a - b) % TAU; return d > Math.PI ? TAU - d : d; };

  // 发光小点的贴图：按亮度分几档，颜色变了才重画
  const LV = 6, sprites = [];
  let spriteCol = "";
  function makeSprites() {
    const key = col.map((c) => c | 0).join(",");
    if (key === spriteCol) return;
    spriteCol = key;
    for (let b = 0; b < LV; b++) {
      const d = b / (LV - 1), c = d < .3 ? mix(mix(col, [70, 30, 110], .45), col, d / .3) : mix(col, [255, 255, 255], (d - .3) * .9);
      const s = sprites[b] || (sprites[b] = document.createElement("canvas"));
      s.width = s.height = 16;
      const sg = s.getContext("2d"), gr = sg.createRadialGradient(8, 8, 0, 8, 8, 8);
      const a = .16 + d * .7;
      gr.addColorStop(0, `rgba(255,255,255,${a})`);
      gr.addColorStop(.18, `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`);
      gr.addColorStop(.5, `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a * .28})`);
      gr.addColorStop(1, `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},0)`);
      sg.clearRect(0, 0, 16, 16); sg.fillStyle = gr; sg.fillRect(0, 0, 16, 16);
    }
  }
  const buckets = Array.from({ length: LV }, () => []);
  function fit() {
    S = Math.min(innerWidth, innerHeight) || 150; C = S / 2; R = S * .29;
    const d = window.devicePixelRatio || 1;
    cv.width = bloom.width = S * d; cv.height = bloom.height = S * d;
    g.setTransform(d, 0, 0, d, 0, 0);
  }
  function scatter(k) { for (let i = 0; i < N; i++) { const a = rnd() * TAU, f = rnd() * k; vx[i] += Math.cos(a) * f; vy[i] += Math.sin(a) * f; } }

  function frame(now) {
    if (!on) return;
    requestAnimationFrame(frame);
    const dt = Math.min(.05, (now - last) / 1000 || .016); last = now;
    const t = now / 1000;
    if (tick++ % 10 === 0) {
      const m = getComputedStyle(document.body).getPropertyValue("--c").split(",").map(Number);
      if (m.length === 3 && m.every((v) => v >= 0)) want = m;
      const st = document.body.dataset.state || "idle";
      if (ask) want = [255, 196, 96];
      if (st !== stateNow) { if (ACT[st] && st !== "idle" && st !== "offline") scatter(.8); stateNow = st; }
    }
    const goal = ACT[stateNow] || ACT.idle, ease = 1 - Math.pow(.05, dt);
    for (const key in cur) cur[key] += (goal[key] - cur[key]) * ease;
    col = mix(col, want, 1 - Math.pow(.03, dt));
    makeSprites();
    hov += ((hover ? 1 : 0) - hov) * (1 - Math.pow(.002, dt));
    flow += dt * cur.sp * (1 + hov * .6);
    let v = 0;
    if (env && now < envEnd) { const q = (now - envT0) / 50; v = q < 0 ? 0 : (env[q | 0] || 0); } else env = null;
    level += (v - level) * (1 - Math.pow(.00002, dt));
    if (v > .55 && rnd() < dt * 3) waves.push(now);   // 说话声音大的地方往外扩一圈
    const act = Math.min(1, cur.shake + level * .8);

    const fires = (cur.fire + level * 450) * dt;
    for (let n = Math.floor(fires) + (rnd() < fires % 1 ? 1 : 0); n > 0; n--) spike[rnd() * N | 0] = 1;
    while (comets.length < Math.round(cur.comet)) comets.push({ a: rnd() * TAU, v: (comets.length % 2 ? -1 : 1) * (1.2 + rnd() * 1.6) });
    if (comets.length > Math.round(cur.comet)) comets.pop();
    for (const c of comets) c.a += c.v * dt * (.6 + cur.sp * .45);
    while (links.length < Math.round(cur.link)) {
      const i = rnd() * N | 0;
      let j = rnd() * N | 0;
      for (let k = 0; k < 30 && angDist(ang[j], ang[i]) > .6; k++) j = rnd() * N | 0;
      links.push({ i, j, life: 1 }); spike[i] = Math.max(spike[i], .8); spike[j] = Math.max(spike[j], .8);
    }
    for (let l = links.length - 1; l >= 0; l--) { links[l].life -= dt * (2 + cur.sp * .4); if (links[l].life <= 0) links.splice(l, 1); }

    const breath = .5 + .5 * Math.sin(t * cur.breath * 1.6);
    const r0 = R * (1 + hov * .05 + breath * .015) + level * R * .06;
    const k = 1 - Math.pow(.00001, dt), damp = Math.pow(.004, dt), spd = Math.pow(.03, dt);
    for (const b of buckets) b.length = 0;
    for (let i = 0; i < N; i++) {
      ang[i] += w[i] * dt * (.35 + cur.sp * .35);   // 沿着圈流动
      const a = ang[i];
      const wave = Math.sin(a * 3 + flow * 1.7) * .55 + Math.sin(a * 5 - flow * 2.3 + 1) * .3 + Math.sin(a * 9 + flow * 3.1 + seed[i]) * .15;
      const rr = r0 * RAD[orb[i]] + wave * (.8 + level * 9) * (orb[i] === 0 ? 1 : .6) + off[i] * (1 + level * .6) + (rnd() - .5) * act * 2.2;
      const tx = C + Math.cos(a) * rr, ty = C + Math.sin(a) * rr;
      vx[i] = (vx[i] + (tx - x[i]) * k * .4) * damp; vy[i] = (vy[i] + (ty - y[i]) * k * .4) * damp;
      x[i] += vx[i]; y[i] += vy[i];
      let b = (orb[i] === 0 ? .22 : .14) + .25 * Math.pow(.5 + .5 * Math.sin(t * (1 + seed[i] * 2) + seed[i] * 40), 3) + breath * .1 + spike[i];
      for (const c of comets) { const d = angDist(a, c.a), dir = Math.sign(c.v); const behind = ((a - c.a) * -dir + TAU * 2) % TAU; if (d < .12) b += 1.3; else if (behind < 1.4 && orb[i] === 0) b += (1 - behind / 1.4) * .8; }
      for (const w0 of waves) {
        const u = (now - w0) / 1100, d = Math.abs(Math.hypot(x[i] - C, y[i] - C) - (r0 + u * S * .32));
        if (u < 1 && d < 5) b += (1 - d / 5) * (1 - u) * .9;
      }
      if (spike[i] > 0) spike[i] *= spd;
      buckets[Math.min(LV - 1, Math.max(0, b * (LV - 1) * .85 | 0))].push(x[i], y[i], size[i]);
    }

    g.globalCompositeOperation = "source-over";
    g.clearRect(0, 0, S, S);
    // 光芯：中间一团淡淡的光，随呼吸明暗
    const core = cur.core * (.75 + .25 * breath) + level * .35;
    const cg = g.createRadialGradient(C, C, 0, C, C, r0 * 1.05);
    cg.addColorStop(0, `rgba(${col.map((c) => c | 0).join(",")},${.14 * core})`);
    cg.addColorStop(.6, `rgba(${col.map((c) => c | 0).join(",")},${.05 * core})`);
    cg.addColorStop(1, `rgba(${col.map((c) => c | 0).join(",")},0)`);
    g.fillStyle = cg; g.fillRect(0, 0, S, S);
    g.globalCompositeOperation = "lighter";
    if (links.length) {
      g.lineWidth = .6;
      for (const l of links) {
        g.strokeStyle = `rgba(${mix(col, [255, 255, 255], .6).map((c) => c | 0).join(",")},${l.life * .5})`;
        g.beginPath(); g.moveTo(x[l.i], y[l.i]); g.lineTo(x[l.j], y[l.j]); g.stroke();
      }
    }
    for (let b = 0; b < LV; b++) {
      const arr = buckets[b], sp = sprites[b], grow = 1.7 + b * .35;
      for (let j = 0; j < arr.length; j += 3) { const s = arr[j + 2] * grow; g.drawImage(sp, arr[j] - s / 2, arr[j + 1] - s / 2, s, s); }
    }
    // 泛光：整张模糊一下再叠上去
    bg.setTransform(1, 0, 0, 1, 0, 0); bg.clearRect(0, 0, bloom.width, bloom.height);
    bg.filter = `blur(${(2.5 + core * 2) * (window.devicePixelRatio || 1)}px)`; bg.drawImage(cv, 0, 0); bg.filter = "none";
    g.setTransform(1, 0, 0, 1, 0, 0); g.globalAlpha = .28 + core * .25; g.drawImage(bloom, 0, 0); g.globalAlpha = 1;
    const dpr = window.devicePixelRatio || 1; g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.globalCompositeOperation = "source-over";
    for (let i = waves.length - 1; i >= 0; i--) if (now - waves[i] > 1100) waves.splice(i, 1);
  }
  function mark() {
    badge.hidden = !(ask || unread);
    badge.textContent = ask ? "!" : "";
    badge.className = ask ? "ask" : "dot";
    box.title = ask ? "她有件事要你确认：点一下打开" : "点一下恢复 Monika，按住可以拖走";
  }

  // 点和拖：按下后挪了几像素算拖（主进程让窗口跟着鼠标走），否则算点
  let press = null, dragging = false;
  const endDrag = () => { if (dragging) window.monika.drag(false); dragging = false; press = null; };
  box.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    press = { cx: e.clientX, cy: e.clientY };
    try { box.setPointerCapture(e.pointerId); } catch {}
  });
  box.addEventListener("pointermove", (e) => {
    if (!press || dragging) return;
    if (Math.hypot(e.clientX - press.cx, e.clientY - press.cy) > 4) { dragging = true; window.monika.drag(true); }
  });
  box.addEventListener("pointerup", () => {
    const click = press && !dragging;
    endDrag();
    if (!click) return;
    scatter(5);
    setTimeout(() => Mini.onOpen && Mini.onOpen(), 260);
  });
  box.addEventListener("pointercancel", endDrag);
  box.addEventListener("pointerenter", () => { hover = true; scatter(.8); });
  box.addEventListener("pointerleave", () => (hover = false));
  addEventListener("resize", () => on && fit());

  const Mini = window.Mini = {
    show(v) {
      v = !!v;
      if (v === on) return;
      on = v;
      if (on) {
        fit(); last = performance.now();
        for (let i = 0; i < N; i++) { const a = rnd() * TAU, d = S * (.3 + rnd() * .3); x[i] = C + Math.cos(a) * d; y[i] = C + Math.sin(a) * d; vx[i] = vy[i] = 0; }
        requestAnimationFrame(frame);
      } else { endDrag(); unread = false; hover = false; mark(); }
    },
    // 只出字不出声时（打字聊天、手机那轮）：按字数编一段起伏，让圆圈也像在说话
    talk(chars) {
      if (!on || !chars) return;
      const now = performance.now(), more = Math.min(120, Math.ceil(chars * 70 / 50));
      const fresh = Array.from({ length: more }, (_, i) => .25 + .55 * Math.abs(Math.sin(i * .7 + rnd())) * (.6 + .4 * rnd()));
      if (env && now < envEnd) { env = env.concat(fresh); envEnd += more * 50; }
      else { env = fresh; envT0 = now; envEnd = now + more * 50; }
    },
    voice(e, seconds) { if (on && e && e.length) { env = e; envT0 = performance.now() + 220; envEnd = envT0 + seconds * 1000; } },
    ping() { if (!on) return; waves.push(performance.now()); for (let n = 0; n < 400; n++) spike[rnd() * N | 0] = 1; unread = true; mark(); },
    setAsk(v) { ask = !!v; tick = 0; if (on && ask) { waves.push(performance.now()); scatter(1.5); } mark(); },
    get on() { return on; },
    onOpen: null,
  };
  mark();
})();
