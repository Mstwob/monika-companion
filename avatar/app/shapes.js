// 形象的粒子形状：设定稿里的一个姿势 / 画出来的字和表情 / 一团光 → 一组点（坐标相对中心）+ 颜色。
// 只算点和颜色，不碰 WebGL；avatar.js 用。对外：AvatarShapes.figure(env, name, maxH, cropFrac) / sharedGrid(w, h, n) /
// sampleDrawing(w, h, step, draw) / emoji(字, 大小) / text(文字) / orb(半径, 亮度, palette)
window.AvatarShapes = (() => {
  // 一个全身像 → 一组点（相对中心）+ 颜色；有脸的再算闭眼、张嘴的颜色
  // 同样大小的画面用同一套点阵（抖动是固定的），站姿和视频之间切换时每个粒子位置不变
  const gridCache = {};
  function sharedGrid(w, h, NP) {
    const k = w.toFixed(1) + "x" + h.toFixed(1) + "/" + NP;
    if (gridCache[k]) return gridCache[k];
    const step = Math.sqrt(w * h / NP) * 1.02, pts = [];
    let n = 0;
    const rnd = () => { n = (n * 1103515245 + 12345) % 2147483648; return n / 2147483648; };
    for (let y = 0; y < h; y += step) for (let x = 0; x < w; x += step)
      pts.push(Math.min(w - .01, Math.max(0, x + (rnd() - .5) * step * .25)), Math.min(h - .01, Math.max(0, y + (rnd() - .5) * step * .25)));
    return (gridCache[k] = Float32Array.from(pts));
  }
  // env：{cfg, images, palette（会往里加她身上的颜色）, n（粒子数）, crop（取景框，没有就 null）}
  function figure(env, name, maxH, cropFrac = 1) {
    const { cfg, images, palette, n: NP, crop } = env;
    const f = cfg.figures[name];
    let [bx, by, bw, bh0] = f.box;
    const fcr = crop, im0 = images[f.image || "sheet"];
    if (fcr) { const W0 = im0.naturalWidth, H0 = im0.naturalHeight; [bx, by, bw, bh0] = [fcr[0] * W0, fcr[1] * H0, (fcr[2] - fcr[0]) * W0, (fcr[3] - fcr[1]) * H0]; }
    const bh = Math.round(bh0 * cropFrac);
    const s = maxH / Math.round((f.refH || bh0) * cropFrac), w = Math.round(bw * s), h = Math.round(bh * s), SS = 2;
    const c = new OffscreenCanvas(w * SS, h * SS), g = c.getContext("2d");
    g.drawImage(images[f.image || "sheet"], bx, by, bw, bh, 0, 0, w * SS, h * SS);
    const d = g.getImageData(0, 0, w * SS, h * SS).data, [br, bgc, bb] = cfg.bg;
    const at = (x, y) => { const i = (Math.min(h * SS - 1, Math.max(0, y * SS | 0)) * w * SS + Math.min(w * SS - 1, Math.max(0, x * SS | 0))) * 4; return [d[i], d[i + 1], d[i + 2]]; };
    const sampler = (name) => {   // 画好的变体图（闭眼、嘴形）：和站姿同样裁、同样缩放，取同一点的颜色
      const im = name && images[name];
      if (!im) return null;
      const c2 = new OffscreenCanvas(w * SS, h * SS), g2 = c2.getContext("2d");
      g2.drawImage(im, bx, by, bw, bh, 0, 0, w * SS, h * SS);
      const d2 = g2.getImageData(0, 0, w * SS, h * SS).data;
      return (x, y) => { const i = (Math.min(h * SS - 1, Math.max(0, y * SS | 0)) * w * SS + Math.min(w * SS - 1, Math.max(0, x * SS | 0))) * 4; return [d2[i], d2[i + 1], d2[i + 2]]; };
    };
    const atB = sampler(f.blinkImage), atT = sampler((f.mouthImages || [])[0]), atT2 = sampler((f.mouthImages || [])[1]);
    const toLocal = (r) => ({ x: (r[0] - bx) * s, y: (r[1] - by) * s, w: r[2] * s, h: r[3] * s });
    const eyes = (f.eyes || []).map(toLocal), mo = f.mouth ? toLocal(f.mouth) : null;
    const oval = (b, x, y, grow) => {
      const nx = (x - (b.x + b.w / 2)) / (b.w / 2 * grow), ny = (y - (b.y + b.h / 2)) / (b.h / 2 * grow);
      const dd = Math.sqrt(nx * nx + ny * ny);
      return dd >= 1 ? 0 : dd <= .6 ? 1 : 1 - (dd - .6) / .4;
    };
    const skinOf = (e) => at(e.x + e.w / 2, e.y + e.h * 1.25);
    const mix3 = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));
    const xy = [], rgba = [], rgbaB = [], rgbaT = [], rgbaT2 = [];
    const STEP = 0.85, grid = f.grid ? sharedGrid(w, h, NP) : null, G = grid ? grid.length / 2 : 0;
    const pts = function* () {
      if (grid) { for (let i = 0; i < G; i++) yield [grid[i * 2], grid[i * 2 + 1]]; return; }
      for (let y = 0; y < h; y += STEP) for (let x = 0; x < w; x += STEP) yield [x + (Math.random() - .5) * STEP * .5, y + (Math.random() - .5) * STEP * .5];
    };
    for (const [jx, jy] of pts()) {
      const col = at(jx, jy);
      const dist = Math.abs(col[0] - br) + Math.abs(col[1] - bgc) + Math.abs(col[2] - bb);
      let a = Math.min(1, Math.max(0, (dist - 22) / 40));
      if (cropFrac < 1 || f.fade || fcr && fcr[3] < 1) a *= Math.min(1, Math.max(0, (h - jy) / (h * .12)));
      if (a < .05 && !grid) continue;
      // 闭眼：眼睛换成肤色，中间偏下一道睫毛
      let cb = col;
      if (atB) cb = atB(jx, jy);
      else for (const e of eyes) {
        const wgt = oval(e, jx, jy, 1.25);
        if (!wgt) continue;
        const nx = (jx - (e.x + e.w / 2)) / (e.w / 2);
        const lash = e.y + e.h * .62 + e.h * .18 * nx * nx;
        const closed = Math.abs(jy - lash) < Math.max(.9, e.h * .07) && Math.abs(nx) < 1 ? [70, 38, 36] : skinOf(e);
        cb = mix3(col, closed, wgt);
      }
      // 张嘴：嘴里一小块深色，边上淡淡的唇色
      let ct = col, ct2 = null;
      if (atT) { ct = atT(jx, jy); ct2 = atT2 ? atT2(jx, jy) : ct; }
      else if (mo) {
        const wo = oval({ x: mo.x + mo.w * .25, y: mo.y + mo.h * .25, w: mo.w * .5, h: mo.h * .75 }, jx, jy, 1);
        if (wo) ct = mix3(col, wo > .8 ? [140, 64, 68] : [214, 140, 132], Math.min(1, wo));
      }
      xy.push(jx - w / 2, jy - h / 2);
      const al = Math.round(a * 255);
      rgba.push(...col, al); rgbaB.push(...cb, al); rgbaT.push(...ct, al); rgbaT2.push(...(ct2 || ct), al);
      if (al > 220 && Math.random() < .01) palette.push(col);
    }
    // 按从上到下、从左到右排好：每个粒子在各个角度里都落在差不多的位置，转身时就地变换（共用点阵的已经排好了）
    const M = xy.length / 2, order = Array.from({ length: M }, (_, i) => i);
    const key = (i) => Math.round((xy[i * 2 + 1] + h / 2) / 2.5) * 10000 + (xy[i * 2] + w / 2);
    if (!grid) order.sort((a, b) => key(a) - key(b));
    const pick = (arr, n) => { const out = new (arr.constructor)(M * n); order.forEach((o, i) => out.set(arr.slice(o * n, o * n + n), i * n)); return out; };
    return { xy: pick(Float32Array.from(xy), 2), rgba: pick(Uint8Array.from(rgba), 4), rgbaB: pick(Uint8Array.from(rgbaB), 4), rgbaT: pick(Uint8Array.from(rgbaT), 4), rgbaT2: pick(Uint8Array.from(rgbaT2), 4),
             sorted: true, M, w, h, face: eyes.length ? { eyes: eyes.map((e) => ({ x: e.x - w / 2, y: e.y - h / 2, w: e.w, h: e.h })),
             mouthY: mo ? mo.y - h / 2 : 0 } : null };
  }

  // ---------- 其他形态：画到画布上再撒点（坐标相对中心）
  function sampleDrawing(w, h, step, draw) {
    const SS = 2, c = new OffscreenCanvas(w * SS, h * SS), g = c.getContext("2d");
    g.scale(SS, SS); draw(g, w, h);
    const d = g.getImageData(0, 0, w * SS, h * SS).data, xy = [], rgba = [];
    for (let y = 0; y < h; y += step) for (let x = 0; x < w; x += step) {
      const jx = Math.max(0, x + (Math.random() - .5) * step), jy = Math.max(0, y + (Math.random() - .5) * step);
      const i = ((Math.min(h * SS - 1, jy * SS | 0)) * w * SS + Math.min(w * SS - 1, jx * SS | 0)) * 4;
      if (d[i + 3] < 50) continue;
      xy.push(jx - w / 2, jy - h / 2); rgba.push(d[i], d[i + 1], d[i + 2], d[i + 3]);
    }
    return { xy: Float32Array.from(xy), rgba: Uint8Array.from(rgba), M: xy.length / 2 };
  }
  const emoji = (ch, size) => sampleDrawing(size * 1.3, size * 1.3, 1.5, (g, w, h) => {
    g.font = `${size}px "Twemoji", "Noto Color Emoji", sans-serif`; g.textAlign = "center"; g.textBaseline = "middle";
    g.fillText(ch, w / 2, h / 2 + size * .06);
  });
  function text(text) {
    let size = 96;
    const probe = new OffscreenCanvas(10, 10).getContext("2d");
    const font = (sz) => `bold ${sz}px "Noto Sans CJK SC", "Noto Sans CJK TC", sans-serif`;
    probe.font = font(size);
    while (probe.measureText(text).width > 330 && size > 30) { size -= 6; probe.font = font(size); }
    const w = Math.ceil(probe.measureText(text).width) + 20, h = Math.ceil(size * 1.4);
    return sampleDrawing(w, h, 1.4, (g) => {
      const grad = g.createLinearGradient(0, 0, w, h);
      grad.addColorStop(0, "#ffb3d1"); grad.addColorStop(.5, "#ffe7a8"); grad.addColorStop(1, "#c7a8ff");
      g.font = font(size); g.fillStyle = grad; g.textAlign = "center"; g.textBaseline = "middle";
      g.fillText(text, w / 2, h / 2);
    });
  }
  function orb(R, dim = 1, palette = []) {   // 用她身上的颜色做的一团光
    const M = 2600, xy = new Float32Array(M * 2), rgba = new Uint8Array(M * 4);
    for (let i = 0; i < M; i++) {
      const r = R * Math.pow(Math.random(), .7), a = Math.random() * 6.283;
      xy[i * 2] = Math.cos(a) * r; xy[i * 2 + 1] = Math.sin(a) * r;
      const c = palette.length ? palette[Math.random() * palette.length | 0] : [255, 200, 220];
      const glow = 1 - r / R;
      rgba.set([Math.min(255, c[0] + 90 * glow), Math.min(255, c[1] + 90 * glow), Math.min(255, c[2] + 90 * glow), (140 + 115 * glow) * dim], i * 4);
    }
    return { xy, rgba, M };
  }

  return { figure, sharedGrid, sampleDrawing, emoji, text, orb };
})();
