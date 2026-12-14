// 粒子形象（WebGL）。形象取自角色设定稿（img/face.json 里的 sheet），同一批粒子可以排成不同的「形态」，
// 切换时打散、打着旋重组：
//   portrait 3/4 侧身（平时）  front 正面  back 背面  side 侧面   turn 原地转一圈
//   walk 缩小的她在窗口里走来走去   orb 光球（跟着鼠标）   heart / cat / star   sleep 睡觉   text 拼字
// 有脸的形态（portrait/front）会眨眼、说话时张嘴：在眼睛、嘴周围的羽化椭圆里换颜色。
// 另外有呼吸、摆头、头发飘、边缘光点飘散。鼠标拨得开，点一下散开再聚拢，双击冒个爱心。
// 对外：Avatar.setState(s) / setFeeling({tone, level, valence}) / talk(字数) / setOnline(bool) / burst() / blink(ms) / setForm(form, {text, seconds}) / form
(() => {
  const cv = document.getElementById("stage");
  const gl = cv.getContext("webgl", { premultipliedAlpha: true, alpha: true, antialias: false });
  let DPR = window.devicePixelRatio || 1;
  const PLAY_TOP = 34, PLAY_BOTTOM = 470;   // 活动范围（下面是对话框），按 380×640 的窗口算
  // 窗口被拖大拖小时她跟着等比例放大缩小（Z），站在新窗口的正中
  let Z = 1, PB = PLAY_BOTTOM;
  function zoom() {
    const [bw, bh] = document.body.classList.contains("ui-off") ? [280, 480] : [380, 640];
    Z = Math.max(.5, Math.min(3, Math.min(innerWidth / bw, innerHeight / bh)));
    PB = PLAY_TOP + (PLAY_BOTTOM - PLAY_TOP) * Z;
  }

  // 每种状态一种光环：还是原来那一个圈，只换颜色 aura、亮度 auraA、转速 auraSp（负数 = 反着转）
  const MOODS = {
    idle:      { tint: [1, .8, .9],  tintA: 0,   aura: [1, .42, .68], auraA: .5,  auraSp: .2,   wave: 0,  tilt: 0 },
    listening: { tint: [.6, .9, 1],  tintA: .08, aura: [.15, .68, 1], auraA: .75, auraSp: -.35, wave: 0,  tilt: .03 },
    thinking:  { tint: [.6, .72, 1], tintA: .10, aura: [.42, .42, 1], auraA: .75, auraSp: .9,   wave: .35,  tilt: -.05 },
    working:   { tint: [1, .85, .5], tintA: .06, aura: [1, .62, .08], auraA: .85, auraSp: -1.5, wave: .5, tilt: .02 },
    speaking:  { tint: [1, .8, .9],  tintA: .03, aura: [1, .32, .58], auraA: .65, auraSp: .45,  wave: 0,  tilt: .015 },
  };
  // 她的心情（服务的 feeling 事件，见 state.py）：叠在上面的状态外观上，按强度 0–1 缩放。
  // tint/tintA 偏色、sat 饱和度倍数、aura 光环亮度倍数、sp 光环转速倍数、jit 身上粒子的轻微颤动（像素）、pace 小动作间隔倍数（>1 更少）
  const FEEL = {
    开心: { tint: [1, .78, .86], tintA: .07, sat: 1.12, aura: 1.25, sp: 1.6, jit: 0, pace: .7 },
    兴奋: { tint: [1, .82, .7], tintA: .08, sat: 1.15, aura: 1.35, sp: 2, jit: .12, pace: .6 },
    甜蜜: { tint: [1, .66, .8], tintA: .09, sat: 1.1, aura: 1.3, sp: 1.3, jit: 0, pace: .8 },
    满足: { tint: [1, .85, .75], tintA: .05, sat: 1.05, aura: 1.15, sp: 1.1, jit: 0, pace: .9 },
    害羞: { tint: [1, .6, .72], tintA: .1, sat: 1.08, aura: 1.1, sp: 1.2, jit: .08, pace: .9 },
    想念: { tint: [.82, .78, 1], tintA: .06, sat: .95, aura: 1, sp: .8, jit: 0, pace: 1.1 },
    好奇: { tint: [.75, .95, 1], tintA: .05, sat: 1.05, aura: 1.1, sp: 1.3, jit: 0, pace: .8 },
    困: { tint: [.85, .85, .95], tintA: .04, sat: .8, aura: .75, sp: .5, jit: 0, pace: 1.6 },
    累: { tint: [.85, .85, .95], tintA: .04, sat: .8, aura: .75, sp: .5, jit: 0, pace: 1.6 },
    担心: { tint: [.75, .8, 1], tintA: .07, sat: .85, aura: .9, sp: .7, jit: .18, pace: 1.3 },
    心疼: { tint: [.8, .78, 1], tintA: .07, sat: .85, aura: .95, sp: .7, jit: .1, pace: 1.3 },
    难过: { tint: [.55, .65, 1], tintA: .1, sat: .6, aura: .6, sp: .45, jit: 0, pace: 1.8 },
    失落: { tint: [.6, .68, 1], tintA: .09, sat: .65, aura: .6, sp: .5, jit: 0, pace: 1.8 },
    委屈: { tint: [.62, .62, 1], tintA: .1, sat: .65, aura: .65, sp: .5, jit: .1, pace: 1.7 },
    生气: { tint: [1, .35, .4], tintA: .12, sat: 1, aura: 1.1, sp: 1.8, jit: .3, pace: 1.4 },
    吃醋: { tint: [1, .5, .55], tintA: .08, sat: 1, aura: 1, sp: 1.5, jit: .22, pace: 1.4 },
  };
  const FEEL_BY_VALENCE = { 1: FEEL.开心, 0: null, "-1": FEEL.难过 };
  const feelGoal = { tint: [1, 1, 1], tintA: 0, sat: 1, aura: 1, sp: 1, jit: 0, pace: 1 };
  const feel = { tint: [1, 1, 1], tintA: 0, sat: 1, aura: 1, sp: 1, jit: 0, pace: 1 };
  let basePace = 1;
  let state = "idle", online = false;
  const cur = { tint: [1, 1, 1], tintA: 0, aura: [1, .42, .68], auraA: 0, auraSp: .2, wave: 0, tilt: 0, alpha: .4, sat: .3, spin: 0 };
  const LIP_DELAY = 220;   // 服务端说"开始播"到真的出声，大约隔这么多毫秒（mpv 启动）
  let lipEnv = null, lipStart = 0, lipEnd = 0;
  let talkUntil = 0, mouth = 0, blink = 1, nextBlink = 0, blinkT = -1, blinkMs = 160, mouse = null;

  // ---------- 着色器
  const VS = `
    attribute vec2 aPos, aUV; attribute vec4 aCol, aColN, aColB, aColT, aColT2; attribute vec3 aExt;
    uniform sampler2D uVid, uPrev, uFace; uniform vec4 uFaceRect; uniform vec3 uFaceOff; uniform float uSpeak; uniform vec2 uCropY; uniform float uVidOn, uFade; uniform vec3 uKey, uKeyPrev;
    // aCol 上一个形态的颜色，aColN 这个形态的颜色；aColB/aColT 这个形态闭眼/张嘴时的颜色；ext：大小、闪烁相位、是不是光环
    varying float vRing;
    uniform vec2 uRes; uniform float uGlow; uniform float uDpr, uTime, uAlpha, uSat, uBlink, uMouth, uWave, uTintA, uAuraA, uMorph, uSize;
    uniform vec3 uTint, uAura, uRing;
    varying vec4 vCol;
    void main() {
      vec2 p = aPos / uRes * 2.0 - 1.0; p.y = -p.y;
      gl_Position = vec4(p, 0.0, 1.0);
      vec4 n = mix(aColN, aColB, 1.0 - smoothstep(0.1, 0.9, uBlink));
      n = mix(n, aColT, clamp(uMouth * 2.0, 0.0, 1.0)); n = mix(n, aColT2, clamp(uMouth * 2.0 - 1.0, 0.0, 1.0));   // 两档嘴形：半张 → 张开
      if (uVidOn > 0.5) {   // 视频形态：颜色取自视频这一帧，背景色当透明
        vec3 v = texture2D(uVid, aUV).rgb;
        vec3 dv = abs(v - uKey);
        n = vec4(v, clamp(((dv.r + dv.g + dv.b) * 255.0 - 30.0) / 45.0, 0.0, 1.0));
        if (uCropY.y < 0.999) n.a *= clamp((uCropY.y - aUV.y) / ((uCropY.y - uCropY.x) * 0.12), 0.0, 1.0);   // 半身取景：下边缘淡出，不是一刀切
        // 脸和站姿对得上的帧：按这一帧脸的偏移贴上画好的眨眼、嘴形（图集：左上原样、右上闭眼、左下半张、右下张开；透明度 = 贴的范围）
        if (uFaceOff.z > 0.01) {
          vec2 f = (aUV - uFaceOff.xy - uFaceRect.xy) / uFaceRect.zw;
          if (f.x > 0.0 && f.y > 0.0 && f.x < 1.0 && f.y < 1.0) {
            vec2 q = f * 0.5;
            vec4 tb = texture2D(uFace, q + vec2(0.5, 0.0));
            n.rgb = mix(n.rgb, tb.rgb, tb.a * (1.0 - smoothstep(0.1, 0.9, uBlink)) * uFaceOff.z);
            vec4 t0 = texture2D(uFace, q), t1 = texture2D(uFace, q + vec2(0.0, 0.5)), t2 = texture2D(uFace, q + vec2(0.5, 0.5));
            vec3 mc = uMouth < 0.5 ? mix(t0.rgb, t1.rgb, uMouth * 2.0) : mix(t1.rgb, t2.rgb, uMouth * 2.0 - 1.0);
            n.rgb = mix(n.rgb, mc, t1.a * uSpeak * uFaceOff.z);
          }
        }
      }
      if (uFade > 0.001) {   // 刚换动作：和上一段的最后一帧交叉淡化，首尾对不上也不会一下跳过去
        vec3 pv = texture2D(uPrev, aUV).rgb;
        vec3 dp = abs(pv - uKeyPrev);
        n = mix(n, vec4(pv, clamp(((dp.r + dp.g + dp.b) * 255.0 - 30.0) / 45.0, 0.0, 1.0)), uFade);
      }
      vec4 k = mix(aCol, n, uMorph);
      vec3 c = k.rgb; float a = k.a;
      float size = aExt.x * uSize;
      vRing = 0.0;
      if (aExt.z > 0.5) {   // 光环
        float front = clamp((aPos.y - uRing.y) / uRing.z * 0.5 + 0.5, 0.0, 1.0);   // 0 = 圈的后面（上方），1 = 前面（下方）
        float tw2 = pow(0.5 + 0.5 * sin(uTime * 2.3 + aExt.y * 7.0), 3.0);   // 一闪一闪
        size = aExt.x * (0.75 + 0.45 * front);
        gl_PointSize = size * uDpr;
        vRing = 1.0;
        vCol = vec4(uAura, min(1.0, uAuraA * (0.6 + 0.5 * front) * (0.7 + 0.5 * tw2)));
        return;
      }
      gl_PointSize = size * uDpr;
      float tw = 0.94 + 0.06 * sin(uTime * 2.3 + aExt.y);
      // 一道扫描光从上往下慢慢扫过（很淡）；少数点会一闪
      float scan = smoothstep(18.0, 0.0, abs(aPos.y - mod(uTime * 70.0, uRes.y + 200.0) + 100.0)) * 0.22;
      float glint = step(0.992, fract(aExt.y * 37.7)) * pow(max(0.0, sin(uTime * 1.3 + aExt.y * 5.0)), 24.0);
      float wave = uWave * 0.3 * pow(max(0.0, sin(aPos.y * 0.035 - uTime * 3.0 + aPos.x * 0.01)), 6.0);
      float g = dot(c, vec3(0.299, 0.587, 0.114));
      c = mix(vec3(g), c, uSat);
      c = mix(c, uTint, uTintA) + wave * uTint;
      c = c * tw + (glint * 0.6 + scan) * mix(vec3(1.0), uAura, 0.5);
      c = mix(c, mix(vec3(1.0), uAura, 0.35), uGlow * (0.25 + 0.35 * fract(aExt.y * 13.1)));   // 散开特效：飞着的粒子发亮
      gl_PointSize = (size * (1.0 + uGlow * 0.9) + glint * 1.0) * uDpr;
      vCol = vec4(c, a * uAlpha);
    }`;
  const FS = `
    precision mediump float; varying vec4 vCol; varying float vRing;
    void main() {
      float d = length(gl_PointCoord - 0.5);
      if (vRing > 0.5) {   // 光环粒子：白芯 → 本色 → 深色细边，外面一圈很淡的光晕
        vec3 col = mix(vec3(1.0), vCol.rgb, smoothstep(0.0, 0.35, d));
        float a = vCol.a * smoothstep(0.5, 0.3, d);
        gl_FragColor = vec4(col * a, a);
        return;
      }
      float a = vCol.a * smoothstep(0.5, 0.36, d);
      gl_FragColor = vec4(vCol.rgb * a, a);
    }`;
  function shader(type, src) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  const prog = gl.createProgram();
  gl.attachShader(prog, shader(gl.VERTEX_SHADER, VS)); gl.attachShader(prog, shader(gl.FRAGMENT_SHADER, FS));
  gl.linkProgram(prog); gl.useProgram(prog);
  const U = {};
  for (const n of ["uVid", "uPrev", "uVidOn", "uFade", "uKey", "uKeyPrev", "uRes", "uDpr", "uTime", "uAlpha", "uSat", "uBlink", "uMouth", "uWave", "uTintA", "uAuraA", "uMorph", "uSize", "uTint", "uAura", "uRing", "uFace", "uFaceRect", "uFaceOff", "uSpeak", "uCropY", "uGlow"])
    U[n] = gl.getUniformLocation(prog, n);
  gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  const bufs = {};
  function upload(name, arr, size, type, norm, usage = gl.STATIC_DRAW) {
    if (!bufs[name]) {
      bufs[name] = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, bufs[name]);
      const loc = gl.getAttribLocation(prog, name);
      gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, type, norm, 0, 0);
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, bufs[name]); gl.bufferData(gl.ARRAY_BUFFER, arr, usage);
  }

  function resize() {
    DPR = window.devicePixelRatio || 1;
    cv.width = innerWidth * DPR; cv.height = innerHeight * DPR;
    gl.viewport(0, 0, cv.width, cv.height);
    zoom();
  }
  addEventListener("resize", resize); resize();

  // ---------- 粒子
  const NP = 200000, NA = 22000, N = NP + NA;   // 人用的粒子 + 光环（6000 颗细小的点，没有拖尾；多才在浅色背景上看得清）
  const TAIL = 1;
  const ring = new Float32Array([0, 0, 1]);   // 光环中心和竖半径（着色器用来分前后半圈）
  const pos = new Float32Array(N * 2), vel = new Float32Array(N * 2), phase = new Float32Array(N), drift = new Float32Array(N);
  const rank = new Uint32Array(NP);
  let palette = [], sheet = null, cfg = null;
  const images = {};
  {
    const order = Array.from({ length: NP }, (_, i) => i);
    for (let i = NP - 1; i > 0; i--) { const j = Math.random() * (i + 1) | 0; [order[i], order[j]] = [order[j], order[i]]; }
    order.forEach((p, r) => (rank[p] = r));
    const ext = new Float32Array(N * 3);
    for (let i = 0; i < N; i++) {
      phase[i] = Math.random() * 6.283; drift[i] = Math.random() < .015 ? Math.random() : -1;
      const a = Math.random() * 6.283, d = 250 + Math.random() * 450;   // 一开始从四周聚拢过来
      pos[i * 2] = 190 + Math.cos(a) * d; pos[i * 2 + 1] = 260 + Math.sin(a) * d;
      let sz = 1.55 + Math.random() * .25;
      if (i >= NP) {   // 光环：一组 4 颗，头一颗最大，后面跟着同一个相位、越来越小
        const k = (i - NP) % TAIL;
        phase[i] = Math.random() * 6.283;
        sz = 1.0 + Math.pow(Math.random(), 4) * 1.2;   // 大多是很细的点，偶尔一颗稍大
      }
      ext.set([sz, phase[i], i >= NP ? 1 : 0], i * 3);
    }
    upload("aExt", ext, 3, gl.FLOAT, false);
    upload("aPos", pos, 2, gl.FLOAT, false, gl.DYNAMIC_DRAW);
  }

  // 一个全身像 → 一组点（相对中心）+ 颜色；有脸的再算闭眼、张嘴的颜色
  // 同样大小的画面用同一套点阵（抖动是固定的），站姿和视频之间切换时每个粒子位置不变
  const gridCache = {};
  function sharedGrid(w, h) {
    const k = w.toFixed(1) + "x" + h.toFixed(1);
    if (gridCache[k]) return gridCache[k];
    const step = Math.sqrt(w * h / NP) * 1.02, pts = [];
    let n = 0;
    const rnd = () => { n = (n * 1103515245 + 12345) % 2147483648; return n / 2147483648; };
    for (let y = 0; y < h; y += step) for (let x = 0; x < w; x += step)
      pts.push(Math.min(w - .01, Math.max(0, x + (rnd() - .5) * step * .25)), Math.min(h - .01, Math.max(0, y + (rnd() - .5) * step * .25)));
    return (gridCache[k] = Float32Array.from(pts));
  }
  function figureShape(name, maxH, cropFrac = 1) {
    const f = cfg.figures[name];
    let [bx, by, bw, bh0] = f.box;
    const fcr = name === "bust" && maxH === BIG_H && frameCrop(), im0 = images[f.image || "sheet"];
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
    const STEP = 0.85, grid = f.grid ? sharedGrid(w, h) : null, G = grid ? grid.length / 2 : 0;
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
  function textShape(text) {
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
  function orbShape(R, dim = 1) {   // 用她身上的颜色做的一团光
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
  const BIG_H = PLAY_BOTTOM - PLAY_TOP - 20;
  // 全身那套衣服的取景（在视频/站姿里的范围 x0,y0,x1,y1）：zoomV 0 = 全身，1 = 半身，中间连续。滑轨、＋−、滚轮调，记在 localStorage
  const FAR = [0, 0, 1, 1], NEAR = [.07, .12, .93, .58];
  const oldFrame = localStorage.getItem("frame");   // 以前存的是三档
  let zoomV = Math.min(1, Math.max(0, +(localStorage.getItem("zoom") ?? (oldFrame != null ? oldFrame / 2 : 1))));
  const frameCrop = () => (cfg && cfg.outfit ? FAR.map((v, i) => +(v + (NEAR[i] - v) * zoomV).toFixed(3)) : null);
  let zoomTimer = null, zoomAt = 0, scatterNext = false;
  function setZoom(v, wait = 0) {   // 换取景要重算点阵（约 0.1 秒）；wait：等这么久没再调才换（滚轮、连点 ＋− 时只散开重组一次）
    v = Math.min(1, Math.max(0, Math.round(v * 100) / 100));
    if (v === zoomV || !cfg || !cfg.outfit) return;
    zoomV = v; localStorage.setItem("zoom", String(v));
    clearTimeout(zoomTimer);
    if (wait) { zoomTimer = setTimeout(() => { for (const k of Object.keys(shapeCache)) delete shapeCache[k]; scatterNext = true; if (vidNow) setForm("portrait"); else applyForm(form, formText); }, wait); return; }
    const go = () => {
      zoomAt = performance.now();
      for (const k of Object.keys(shapeCache)) delete shapeCache[k];
      scatterNext = true;   // 换取景：粒子全部散开，再在新的大小上聚拢
      if (vidNow) setForm("portrait"); else applyForm(form, formText);
    };
    const left = 200 - (performance.now() - zoomAt);
    if (left <= 0) go(); else zoomTimer = setTimeout(go, left);
  }
  const videos = {};
  let prevTex = null, fade = 0, keyNow = [0, 0, 0];
  const FADE_MS = 420;
  let faceTex = null, faceAmt = 0, speakAmt = 0;
  const faceOff = [0, 0], FACE_OK = .8;   // 跟脸的分数高于这个才贴眨眼、嘴形
  let vidTex = null, vidNow = null, vidFresh = false, vidNew = false, uvNow = null;
  function clipShape(name) {
    const c = cfg.clips[name], v = videos[name], [x0, y0, x1, y1] = frameCrop() || c.crop || [0, 0, 1, 1];
    const vw = v.videoWidth * (x1 - x0), vh = v.videoHeight * (y1 - y0), sc = BIG_H / vh, w = Math.round(vw * sc), h = BIG_H;   // 和站姿一样取整：同一套点阵，切换时不打散
    const g = sharedGrid(w, h), xy = [], uv = [];
    for (let i = 0; i < g.length; i += 2) {
      const jx = g[i], jy = g[i + 1];
      xy.push(jx - w / 2, jy - h / 2); uv.push(x0 + (x1 - x0) * jx / w, y0 + (y1 - y0) * jy / h);
    }
    return { xy: Float32Array.from(xy), uv: Float32Array.from(uv), rgba: new Uint8Array(xy.length * 2), M: xy.length / 2, w, h, sorted: true, video: name };
  }
  const FIG_ALIAS = { portrait: "bust" };
  const figOf = (f) => cfg && cfg.figures[FIG_ALIAS[f] || f] && f !== "walk" ? (FIG_ALIAS[f] || f) : null;
  const isBig = (f) => !!figOf(f) || !!(cfg && cfg.clips && cfg.clips[f]);
  const shapeCache = {};
  function shapeFor(form, text) {
    const key = form + ":" + (text || "");
    if (shapeCache[key]) return shapeCache[key];
    let s = null;
    const fig = figOf(form);
    if (cfg.clips && cfg.clips[form] && videos[form]) s = clipShape(form);
    else if (fig) s = figureShape(fig, BIG_H, cfg.figures[fig].crop || .74);
    else if (form === "walk") s = figureShape("bust", 170);
    else if (form === "orb") s = orbShape(34);
    else if (form === "sleep") s = orbShape(44, .75);
    else if (form === "heart") s = emoji("💖", 150);
    else if (form === "cat") s = emoji("🐱", 150);
    else if (form === "star") s = emoji("🌟", 150);
    else if (form === "text") s = textShape(text || "♥");
    if (!s || s.M === 0) s = orbShape(34);
    return (shapeCache[key] = s);
  }

  // ---------- 形态切换
  const FORMS = ["portrait", "front", "side", "back", "turn", "walk", "orb", "heart", "cat", "star", "sleep", "text"];
  const POSES = () => Object.keys(cfg.figures).filter((k) => !["quarter", "front", "side", "back", "bust"].includes(k));
  let form = "", formText = "", morph = 1, shape = null, formUntil = 0, revertTo = "portrait", turnQueue = [];
  let colNow = null, target = new Float32Array(NP * 2);
  const pose = { x: 190, y: 250, tx: 190, ty: 250, next: 0, hop: 0, dir: 1 };
  const homeY = () => PLAY_TOP + (10 + BIG_H / 2) * Z;

  let swirlOn = true, scatterT0 = 0, scatterSpin = 1, glow = 0;
  let FX = localStorage.getItem("fx") || "burst";   // 换取景的散法：burst 星尘 / dust 沙化 / vortex 漩涡
  const SC_OUT = 850, SC_IN = 1500;   // 散开飘着多久、聚拢用多久（毫秒）
  // 每个形态分到每个粒子身上的数据（目标位置、颜色、视频取色坐标）只算一次：以前每次切换都现算，主线程卡 30–50ms，画面顿一下
  function perParticle(sh) {
    if (sh.pp) return sh.pp;
    const tgt = new Float32Array(NP * 2), nx = new Uint8Array(N * 4), nb = new Uint8Array(N * 4), nt = new Uint8Array(N * 4), nt2 = new Uint8Array(N * 4);
    const uv = sh.uv ? new Float32Array(N * 2) : null;
    const A = sh.rgba, B = sh.rgbaB || A, T = sh.rgbaT || A, T2 = sh.rgbaT2 || T;
    for (let i = 0; i < NP; i++) {
      const t = sh.sorted ? Math.min(sh.M - 1, Math.floor(rank[i] * sh.M / NP)) : rank[i] % sh.M;
      tgt[i * 2] = sh.xy[t * 2]; tgt[i * 2 + 1] = sh.xy[t * 2 + 1];
      if (uv) { uv[i * 2] = sh.uv[t * 2]; uv[i * 2 + 1] = sh.uv[t * 2 + 1]; }
      if (sh.sorted || rank[i] < sh.M) {
        const o = i * 4, q = t * 4;
        nx[o] = A[q]; nx[o + 1] = A[q + 1]; nx[o + 2] = A[q + 2]; nx[o + 3] = A[q + 3];
        nb[o] = B[q]; nb[o + 1] = B[q + 1]; nb[o + 2] = B[q + 2]; nb[o + 3] = B[q + 3];
        nt[o] = T[q]; nt[o + 1] = T[q + 1]; nt[o + 2] = T[q + 2]; nt[o + 3] = T[q + 3];
        nt2[o] = T2[q]; nt2[o + 1] = T2[q + 1]; nt2[o + 2] = T2[q + 2]; nt2[o + 3] = T2[q + 3];
      }
    }
    return (sh.pp = { tgt, nx, nb, nt, nt2, uv });
  }
  function applyForm(f, text) {
    const wasBig = isBig(form);
    form = f; formText = text || "";
    const prev = shape;
    shape = shapeFor(f, text);
    // 站姿 ↔ 视频用的是同一套点阵、画面首尾一致：直接切，不做淡入淡出（视频没有自己的底色，淡入会从透明开始）
    const seamless = prev && prev.M === shape.M && (prev.video || shape.video);
    const P = perParticle(shape), next = P.nx;
    target.set(P.tgt);
    if (!seamless) upload("aCol", colNow || next, 4, gl.UNSIGNED_BYTE, true);   // 无缝切换时 morph=1，用不到上一个形态的颜色
    const nextB = P.nb, nextT = P.nt;
    upload("aColN", next, 4, gl.UNSIGNED_BYTE, true);
    upload("aColB", nextB, 4, gl.UNSIGNED_BYTE, true);
    upload("aColT", nextT, 4, gl.UNSIGNED_BYTE, true);
    upload("aColT2", P.nt2, 4, gl.UNSIGNED_BYTE, true);
    colNow = next; morph = seamless ? 1 : 0;
    if (vidNow && vidNow !== videos[shape.video]) {
      vidNow.pause();
      if (seamless && vidFresh) {   // 上一段视频的这一帧留着做淡出：两张纹理对调，新视频往另一张上画
        [prevTex, vidTex] = [vidTex, prevTex];
        gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, prevTex); gl.activeTexture(gl.TEXTURE0);
        gl.uniform3f(U.uKeyPrev, keyNow[0], keyNow[1], keyNow[2]);
        fade = 1;
      }
    }
    vidNow = shape.video ? videos[shape.video] : null;
    if (vidNow) {
      if (uvNow !== P.uv) { upload("aUV", P.uv, 2, gl.FLOAT, false); uvNow = P.uv; }   // 视频的点阵都一样大，取色坐标多半不用重传
      const key = cfg.clips[shape.video].bg || cfg.bg;
      keyNow = [key[0] / 255, key[1] / 255, key[2] / 255];
      gl.uniform3f(U.uKey, keyNow[0], keyNow[1], keyNow[2]);
      // 视频刚开始的几帧可能还没解码好（会是一片横条），先放站姿图（每段视频都从这张开始），真出帧了再换
      const still = images[(cfg.figures.bust || {}).image];
      if (still) { gl.bindTexture(gl.TEXTURE_2D, vidTex); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, still); }
      vidFresh = false; vidNew = false;
      const v = vidNow;
      v.currentTime = 0;
      // 视频真出了新的一帧才往显卡传（视频 24 帧、画面 60 帧，以前每一帧都传一整张）
      const onFrame = () => { if (vidNow !== v) return; vidFresh = true; vidNew = true; v.requestVideoFrameCallback(onFrame); };
      v.play().then(() => v.requestVideoFrameCallback(onFrame)).catch(() => {});
    }
    const big = isBig(f);
    if (big) { pose.tx = view().w / 2; pose.ty = homeY(); }
    else if (f === "sleep") { pose.tx = view().w / 2; pose.ty = PB - 60 * Z; }
    else if (f !== "walk" && f !== "orb") { pose.tx = view().w / 2; pose.ty = (PLAY_TOP + PB) / 2 - 30 * Z; }
    pose.next = 0;
    const scatter = scatterNext; scatterNext = false;
    swirlOn = scatter || (!(big && wasBig) && !seamless);
    if (scatter) {   // 换取景的特效：从她身上往外炸开、带着旋转，在空中飘一会儿，再慢慢聚成新的大小（时间线见 SC_OUT / SC_IN）
      scatterT0 = performance.now(); scatterSpin = Math.random() < .5 ? -1 : 1;
      for (let i = 0; i < NP; i++) {
        const dx = pos[i * 2] - pose.x, dy = pos[i * 2 + 1] - pose.y, d = Math.hypot(dx, dy) || 1;
        const j = Math.random() * 6.283;
        if (FX === "dust") {   // 沙化：往右上被风吹走，越靠右越早、越快
          const k = .5 + Math.random() * 1.5 + Math.max(0, dx) * .01;
          vel[i * 2] = 2.5 * k + Math.cos(j) * 1.2; vel[i * 2 + 1] = -1.6 * k + Math.sin(j) * 1.2;
        } else if (FX === "vortex") {   // 漩涡：先绕着转（往里吸在每帧里做）
          vel[i * 2] = -dy / d * 4 * scatterSpin; vel[i * 2 + 1] = dx / d * 4 * scatterSpin;
        } else {   // 星尘：四面八方，速度有快有慢（不是从中心推，不会空出一个圈）
          const sp = Math.pow(Math.random(), 2.2) * 13 + .5;
          vel[i * 2] = Math.cos(j) * sp; vel[i * 2 + 1] = Math.sin(j) * sp;
        }
      }
    } else if (swirlOn) for (let i = 0; i < NP; i++) {   // 打散一下，好看出在变（大人形之间转身不打散）
      const a = Math.random() * 6.283, k = 2 + Math.random() * 5;
      vel[i * 2] += Math.cos(a) * k; vel[i * 2 + 1] += Math.sin(a) * k;
    }
  }
  const view = () => ({ w: innerWidth, h: innerHeight });
  function setForm(f, opts = {}) {
    if (!sheet) return;
    if (!FORMS.includes(f) && !isBig(f)) f = "portrait";
    if (f === "turn") {   // 原地转一圈：3/4 → 侧面 → 背面 → 正面 → 3/4
      turnQueue = ["side", "back", "front", "portrait"]; turnStep = performance.now();
      applyForm("side"); formUntil = 0; return;
    }
    turnQueue = [];
    if (videos[f] && !played.includes(f)) { lastClipAt = performance.now(); }
    if (f !== form || (f === "text" && opts.text !== formText)) applyForm(f, opts.text);
    formUntil = opts.seconds ? performance.now() + opts.seconds * 1000 : 0;
    revertTo = opts.revert || "portrait";
  }
  let turnStep = 0;
  const IDLE_POSES = ["wave", "think", "stretch", "shy", "peek", "listen", "sit"];
  const STATE_POSE = { thinking: "think", working: "write" };   // "在听"不再自动歪头：每说完一句都会进一次在听，太频繁
  const idle = { next: performance.now() + 12000, flip: 1, flipNow: 1, hopT: -1e9, lean: 0, lookT: 0, spot: 0, last: "", cool: {}, pace: 1 };
  // 平时偶尔做的小事。w 权重，cd 冷却秒数；有视频的优先用视频（播一次回到站姿），没有就用静态姿势
  const ACTS = [
    { k: "shift",   w: 3, cd: 15,  run: () => { idle.lean = (Math.random() - .5) * 2; } },
    { k: "hop",     w: 1, cd: 120, run: (n) => { idle.hopT = n; } },
    { k: "stretch", w: 1.5, cd: 240, act: true },
    { k: "think",   w: 1, cd: 180, act: true },
    { k: "peek",    w: 1, cd: 200, act: true },
    { k: "wave",    w: .6, cd: 300, act: true },
    { k: "sit",     w: .6, cd: 400, act: true, hold: [15, 40] },
    { k: "idle",    w: 6, cd: 4, act: true },   // 视频：理理头发、看看四周这类没主题的小动作
    // 小动作（2–4 秒、不起眼）：两段大动作之间多穿插这些，人才像活的
    { k: "glance",   w: 3,  cd: 50,  act: true },   // 往旁边瞟一眼再看回来
    { k: "watch",    w: 1,  cd: 240, act: true },   // 侧过头看看你的屏幕
    { k: "smile",    w: 2.5, cd: 60, act: true },   // 抿嘴笑一下
    { k: "hair",     w: 2,  cd: 90,  act: true },   // 把头发拨到耳后
    { k: "sway",     w: 2,  cd: 70,  act: true },   // 身体轻轻晃一下
    { k: "nod",      w: 1.5, cd: 90, act: true },   // 对你点点头
    { k: "tea",      w: 1,  cd: 300, act: true },   // 喝口茶
    { k: "phone",    w: 1,  cd: 240, act: true },   // 看看手机
    { k: "read",     w: 1,  cd: 240, act: true },   // 翻翻书
    { k: "daydream", w: 1,  cd: 200, act: true },   // 托着腮发呆
    { k: "hum",      w: .8, cd: 300, act: true },   // 轻轻晃着哼歌
  ];
  // 最近播过哪些视频、上一段什么时候播的：避免同一段反复播（像单曲循环），两段之间也留点空
  const played = [], playedAt = {};
  let lastClipAt = -1e9;
  const MIN_GAP = 12000, MIN_GAP_LIVE = 800;   // 全身那套：两段之间只停一下
  const variants = (k) => Object.keys(videos).filter((v) => v === k || new RegExp("^" + k + "\\d+$").test(v));
  function playAct(k, force = false) {   // 同一个动作有好几段（talk、talk1…）挑最久没播的那段
    const now = performance.now();
    if (!force && now - lastClipAt < (cfg.outfit ? MIN_GAP_LIVE : MIN_GAP)) return false;
    let vs = variants(k);
    if (!force) vs = vs.filter((v) => !played.slice(-3).includes(v));
    if (!vs.length) return false;
    vs.sort((a, b) => (playedAt[a] || 0) - (playedAt[b] || 0));
    const pick = vs[0];
    played.push(pick); if (played.length > 8) played.shift();
    playedAt[pick] = lastClipAt = now;
    setForm(pick);
    return true;
  }
  function doSomething(now) {
    if (lipEnv && now < lipEnd + 1500) {   // 正在说话：全身那套接着播说话、待机的动作（脸对得上的帧贴嘴形）；旧的只对嘴型不动
      if (cfg.outfit) { const k = Math.random() < .6 ? "talk" : "idle"; playAct(k) || playAct(k === "talk" ? "idle" : "talk"); }
      return;
    }
    const ok = ACTS.filter((a) => a.k !== idle.last && !(now < (idle.cool[a.k] || 0)) && (!a.act || videos[a.k]));
    let r = Math.random() * ok.reduce((x, a) => x + a.w, 0);
    for (const a of ok) {
      if ((r -= a.w) > 0) continue;
      idle.last = a.k; idle.cool[a.k] = now + a.cd * 1000;
      if (a.act) { if (!playAct(a.k)) continue; } else a.run(now);
      return;
    }
  }
  // 外面来的反应（打招呼、害羞、听你说话）。cd：这个反应多久内不重复；force：你直接逗她的（点她、回来打招呼），不受间隔限制
  const REACT_CD = { listen: 60000, talk: 25000, think: 45000, write: 60000 };
  let moodUntil = 0;   // 她按心情选的动作（〔smile〕这种）正在播：对嘴型等它播完，不把它掐掉
  // 正在放的动作不掐断：要换的动作排在后面，等这段放完接着放（只记最新的一个）。循环播放的动作没有"放完"，照旧直接换
  let queued = null;
  const clipBusy = () => !!(vidNow && isBig(form) && !vidNow.loop && !vidNow.ended);
  function react(k, force = false) {
    if (!sheet || !isBig(form) || (vidNow && !force)) return false;
    const now = performance.now();
    if (force && clipBusy()) {
      if (!variants(k).length) return false;
      queued = k;
      idle.next = Math.max(idle.next, now + 8000 + Math.random() * 10000);
      return true;
    }
    if (!force && lipEnv && now < lipEnd + 1500) return false;   // 正跟着声音对嘴型：不切到动作视频（视频里的嘴是画死的，对不上）
    if (!force && now < (idle.cool["r:" + k] || 0)) return false;
    if (!playAct(k, force)) return false;
    if (force) moodUntil = now + 4200;
    idle.cool["r:" + k] = now + (REACT_CD[k] || 20000);
    idle.next = Math.max(idle.next, now + 8000 + Math.random() * 10000);
    return true;
  }

  // ---------- 交互
  const MOUSE_PUSH = false;   // 鼠标碰到粒子时粒子不动（用户要求）：不被推开、不朝鼠标歪、光球不跟着跑。改成 true 恢复
  let mouseGone = performance.now();
  addEventListener("mousemove", (e) => {
    if (!mouse && performance.now() - mouseGone > 120000) react("wave", true);
    mouse = { x: e.clientX, y: e.clientY };
  });
  addEventListener("mouseleave", () => { mouse = null; mouseGone = performance.now(); });
  // 按住她拖：窗口跟着走（主进程问 Hyprland 鼠标位置）；拖过了就不算点她
  let press = null, dragged = false;
  cv.addEventListener("mousedown", (e) => { if (e.button === 0) { press = { x: e.screenX, y: e.screenY }; dragged = false; } });
  addEventListener("mousemove", (e) => {
    if (press && !dragged && Math.hypot(e.screenX - press.x, e.screenY - press.y) > 5) { dragged = true; window.monika.drag && window.monika.drag(true); }
  });
  addEventListener("mouseup", () => { if (dragged) window.monika.drag && window.monika.drag(false); press = null; });
  // 滚轮：往上 = 拉近（半身），往下 = 拉远（全身）
  cv.addEventListener("wheel", (e) => { setZoom(zoomV + (e.deltaY < 0 ? .1 : -.1), 350); Avatar.onZoom && Avatar.onZoom(zoomV); }, { passive: true });
  cv.addEventListener("click", (e) => {
    if (dragged) { dragged = false; return; }
    const near = Math.abs(e.clientX - pose.x) < 90 && Math.abs(e.clientY - pose.y) < 200;
    if (!(near && isBig(form) && Math.random() < .6 && react("shy", true))) burst({ x: e.clientX, y: e.clientY });
    Avatar.onPoke && Avatar.onPoke();
  });
  cv.addEventListener("dblclick", () => setForm("heart", { seconds: 3, revert: form === "heart" ? "portrait" : form }));
  // 轻轻一抖：每颗点往随机方向弹一下再回来（状态变化、收到新消息时）
  function shimmer(k = 1.5) {
    for (let i = 0; i < NP; i++) {
      const a = Math.random() * 6.283, f = Math.random() * k;
      vel[i * 2] += Math.cos(a) * f; vel[i * 2 + 1] += Math.sin(a) * f;
    }
  }
  function burst(at) {
    at = at || { x: pose.x, y: pose.y };
    for (let i = 0; i < NP; i++) {
      const dx = pos[i * 2] - at.x, dy = pos[i * 2 + 1] - at.y, d = Math.hypot(dx, dy) + 1, f = 5 + Math.random() * 9;
      vel[i * 2] += dx / d * f; vel[i * 2 + 1] += dy / d * f;
    }
  }

  // ---------- 动画
  const lerp = (a, b, t) => a + (b - a) * t;
  let last = performance.now();
  let paused = false;   // 最小化时不画（省 CPU）
  function frame(now) {
    requestAnimationFrame(frame);
    if (paused) { last = now; return; }
    const dt = Math.min(3, (now - last) / 16.67); last = now;
    const t = now / 1000, k = 1 - Math.pow(.93, dt);
    const goal = MOODS[state] || MOODS.idle;
    // 心情慢慢渗进来（比状态切换慢得多：几秒钟）
    const kf = 1 - Math.pow(.985, dt);
    for (const key of ["tintA", "sat", "aura", "sp", "jit"]) feel[key] = lerp(feel[key], feelGoal[key], kf);
    for (let j = 0; j < 3; j++) feel.tint[j] = lerp(feel.tint[j], feelGoal.tint[j], kf);
    const tA = goal.tintA + feel.tintA, wF = tA > 0 ? feel.tintA / tA : 0;
    const want = { tintA: tA, auraA: goal.auraA * feel.aura, auraSp: goal.auraSp * feel.sp, wave: goal.wave, tilt: goal.tilt };
    for (const key of ["tintA", "auraA", "auraSp", "wave", "tilt"]) cur[key] = lerp(cur[key], want[key], k);
    cur.spin += dt / 60 * cur.auraSp;   // 光环转过的角度（累加：换速度、换方向时是慢慢减速再反过来，不会跳）
    for (let j = 0; j < 3; j++) { cur.tint[j] = lerp(cur.tint[j], lerp(goal.tint[j], feel.tint[j], wF), k); cur.aura[j] = lerp(cur.aura[j], goal.aura[j], k); }
    cur.alpha = lerp(cur.alpha, online ? 1 : .45, k); cur.sat = lerp(cur.sat, online ? feel.sat : .25, k);
    if (!shape) return;
    if (turnQueue.length && now - turnStep > 520) { turnStep = now; applyForm(turnQueue.shift()); }
    if (formUntil && now > formUntil) { formUntil = 0; setForm(revertTo); idle.next = Math.max(idle.next, now + 15000 + Math.random() * 30000); }
    morph = Math.min(1, morph + dt / 40);

    if (blinkT < 0 && now > nextBlink) blinkT = now;
    if (blinkT >= 0) {
      const u = (now - blinkT) / blinkMs;
      blink = u < .3 ? 1 - u / .3 : u < .7 ? 0 : u < 1 ? (u - .7) / .3 : 1;
      if (u >= 1) { blinkT = -1; blinkMs = 160; nextBlink = now + 2500 + Math.random() * 4000; if (Math.random() < .18) nextBlink = now + 240; }
    }
    if (!online) blink = 0;
    const talking = now < talkUntil || !!(lipEnv && now < lipEnd);   // 只跟着真的声音/出字动嘴：状态停在"在说话"时不再空张嘴
    if (lipEnv && now < lipEnd + 400) {
      // 有这句朗读的音量曲线：嘴跟着真实的声音张合（响 = 张大，停顿 = 闭上）
      const i = (now - lipStart) / 50, a = lipEnv[Math.floor(i)] || 0, b = lipEnv[Math.floor(i) + 1] || 0;
      const v = i < 0 || now > lipEnd ? 0 : a + (b - a) * (i - Math.floor(i));
      mouth = lerp(mouth, v < .06 ? 0 : .25 + .75 * v, 1 - Math.pow(.45, dt));   // dt 的单位是帧（≈1）：一帧跟上一半多
    } else {
      mouth = lerp(mouth, talking ? .3 + .7 * Math.abs(Math.sin(t * 9.7) * Math.sin(t * 3.9 + 1)) : 0, 1 - Math.pow(.6, dt));
    }

    // 闲着的时候自己找点事做
    if (isBig(form) && !formUntil && !turnQueue.length && !vidNow && now > idle.next) {
      if (form !== "portrait") { setForm("portrait"); idle.next = now + 1500; }
      else if (state === "idle" || (cfg.outfit && lipEnv && now < lipEnd)) { doSomething(now); idle.next = now + (cfg.outfit ? 400 + Math.random() * 1600 : (8000 + Math.random() * 22000) * idle.pace); }
      else idle.next = now + 4000;
    }
    // 鼠标在窗口里：转过来朝着鼠标那边
    if (false) {   // 以前：鼠标在哪边就镜像转过去，看着假，去掉了
      const side = mouse.x < pose.x - 30 ? -1 : mouse.x > pose.x + 30 ? 1 : 0;
      if (side && side !== idle.flip) { idle.flip = side; idle.lookT = now; }   // 设定稿 3/4 像朝左，-1 = 朝左
    }
    idle.flipNow = lerp(idle.flipNow, idle.flip, 1 - Math.pow(.9, dt));

    // 形态的位置和动作
    const W = view().w;
    let scaleX = 1, scale = 1, rot = 0, extraY = 0;
    if (isBig(form)) {
      scaleX = 1;   // 不镜像（左右翻转看着很假）
      const hopU = (now - idle.hopT) / 420;
      if (hopU >= 0 && hopU < 1) { extraY = -Math.sin(Math.PI * hopU) * 16; scale = 1 + Math.sin(Math.PI * hopU) * .015; }
      rot = Math.sin(t * .37) * .012 + idle.lean * .02;
      pose.tx = view().w / 2 + (Math.sin(t * .23) * 3 + idle.lean * 4) * Z;
      pose.ty = homeY();   // 一直站在窗口正中间，只有很轻的晃动（以前会挪到一边去站，看着歪）
      if (MOUSE_PUSH && mouse && mouse.y < PLAY_BOTTOM) rot += Math.max(-1, Math.min(1, (mouse.x - pose.x) / 200)) * .02;
    }
    if (form === "walk" || form === "orb") {
      if (MOUSE_PUSH && form === "orb" && mouse && mouse.y < PLAY_BOTTOM) { pose.tx = mouse.x + 40; pose.ty = mouse.y + 30; }   // 光球跟着鼠标
      else if (now > pose.next) {
        const half = form === "walk" ? 50 : 40;
        pose.tx = half + Math.random() * (W - half * 2);
        pose.ty = form === "walk" ? PB - (130 + Math.random() * 40) * Z : PLAY_TOP + 40 + Math.random() * (PB - PLAY_TOP - 80);
        pose.next = now + 3000 + Math.random() * 4000;
      }
      const moving = Math.abs(pose.tx - pose.x) > 3;
      pose.hop = lerp(pose.hop, moving ? 1 : 0, k);
      if (Math.abs(pose.tx - pose.x) > 6) pose.dir = pose.tx > pose.x ? 1 : -1;   // 侧面像朝右，往左走就镜像
      scaleX = 1;   // 正面像，往哪走都不用翻
      extraY = form === "walk" ? -Math.abs(Math.sin(t * 8)) * 5 * pose.hop : Math.sin(t * 1.6) * 4;
      rot = form === "walk" ? Math.sin(t * 8) * .03 * pose.hop : 0;
    }
    else if (form === "heart") { const beat = Math.pow(Math.max(0, Math.sin(t * 6)), 8); scale = 1 + beat * .1; extraY = Math.sin(t * 1.5) * 4; }
    else if (form === "star") { rot = Math.sin(t * 1.2) * .25; scale = 1 + Math.sin(t * 2.4) * .04; extraY = Math.sin(t * 1.8) * 5; }
    else if (form === "cat") { rot = Math.sin(t * 1.4) * .08; extraY = Math.sin(t * 2) * 4; }
    else if (form === "sleep") { scale = 1 + Math.sin(t * .9) * .05; }
    else if (form === "text") { extraY = Math.sin(t * 1.6) * 4; }
    const follow = form === "walk" ? Math.min(1, .9 / Math.max(1, Math.abs(pose.tx - pose.x))) * dt : 1 - Math.pow(.965, dt);
    pose.x = lerp(pose.x, pose.tx, Math.min(1, follow)); pose.y = lerp(pose.y, pose.ty, 1 - Math.pow(.95, dt));
    const cr = Math.cos(rot), sr = Math.sin(rot);
    const swirl = swirlOn ? Math.sin(Math.PI * morph) * 22 : 0;

    // 大的人形：呼吸、摆头、头发飘（坐标相对中心）
    const body = isBig(form) || form === "walk";
    const fc = shape.face, sh = shape.h || 1;
    const neckY = fc ? fc.mouthY + sh * .045 : -sh / 2 + sh * .2;
    const ang = Math.sin(t * .5) * .02 + cur.tilt + (talking ? Math.sin(t * 2.1) * .01 : 0);
    const ca = Math.cos(ang), sa = Math.sin(ang), breath = Math.sin(t * 1.4);
    const mx = MOUSE_PUSH && mouse ? mouse.x : -1e4, my = MOUSE_PUSH && mouse ? mouse.y : -1e4, damp0 = .84;
    // 散开特效：先不拉（粒子带着速度飘散、慢慢减速），再从很松到正常慢慢收紧
    let pull = .12, dk = damp0, outPhase = false, glowWant = 0;
    if (scatterT0) {
      const u = performance.now() - scatterT0;
      if (u < SC_OUT) { pull = 0; dk = FX === "vortex" ? .9 : .965; outPhase = true; glowWant = 1; }
      else if (u < SC_OUT + SC_IN) { const q = (u - SC_OUT) / SC_IN, e = q * q * (3 - 2 * q); pull = .004 + .116 * e * e; dk = .93 + (damp0 - .93) * e; glowWant = 1 - e; }
      else scatterT0 = 0;
    }
    glow = lerp(glow, glowWant, 1 - Math.pow(.85, dt));
    gl.uniform1f(U.uGlow, glow);
    const fxT = t, fxX = pose.x, fxY = pose.y;
    const damp = Math.pow(dk, dt);
    const axis = 0;

    for (let i = 0; i < N; i++) {
      const i2 = i * 2;
      if (i >= NP) {   // 光环：绕着现在的形态转（颜色、转速、方向看状态，见 MOODS）
        const k = (i - NP) % TAIL, g = (i - NP - k) / TAIL;
        const sp = .35 + (g % 7) * .05;
        const a = phase[i] + cur.spin * sp;
        const big = isBig(form);
        const rx = (big ? 150 : form === "walk" ? 70 : 110) * Z, ry = (big ? 230 : form === "walk" ? 120 : 110) * Z;
        ring[0] = pose.x; ring[1] = pose.y + extraY; ring[2] = ry;
        // 一条中等粗细的粒子带：中间密、两边慢慢变稀，外面还散着一些零星的点；在想/在做事时带子上起波浪
        const u = (phase[i] * 13.7) % 1, v = (phase[i] * 7.3) % 1, spread = (u + v - 1) * (u > .97 ? .22 : .07);
        const band = 1 + spread + Math.sin(t * .8 + phase[i] * 3) * .006 + cur.wave * .035 * Math.sin(a * 6 - t * 4);
        pos[i2] = pose.x + Math.cos(a) * rx * band;
        pos[i2 + 1] = pose.y + extraY + Math.sin(a) * ry * band;
        continue;
      }
      let hx = target[i2], hy = target[i2 + 1];
      if (body && form !== "walk") {
        // 头发、马尾：离身体中线越远、越往下，飘得越多
        const sway = Math.min(1, Math.max(0, (hy - neckY) / (sh * .5))) * Math.min(1, Math.max(0, Math.abs(hx - axis) / 45 - .4));
        hx += Math.sin(t * 1.1 + hy * .02 + phase[i] * .05) * 3 * sway;
        if (hy < neckY + 30) {   // 摆头：脖子以上整体转
          const w = hy < neckY ? 1 : 1 - (hy - neckY) / 30;
          const dx = hx, dy = hy - neckY;
          hx = lerp(hx, dx * ca - dy * sa, w); hy = lerp(hy, neckY + dx * sa + dy * ca, w);
        }
        hy += breath * (hy > neckY ? .7 : 1.2);
        if (drift[i] >= 0 && form !== "walk") {   // 边缘的光点：往上飘走再回来
          const life = (drift[i] + t * .06) % 1;
          hx += Math.sin(t * .9 + phase[i]) * 10 * life; hy -= life * life * 70;
        }
      }
      const sx = (hx * cr - hy * sr) * scale * scaleX * Z, sy = (hx * sr + hy * cr) * scale * Z;
      let gx = pose.x + sx, gy = pose.y + sy + extraY;
      if (feel.jit > .02) { gx += Math.sin(t * 23 + phase[i] * 17) * feel.jit * Z; gy += Math.cos(t * 19 + phase[i] * 11) * feel.jit * Z; }   // 心情的轻微颤动（担心、生气）
      if (swirl > .5) { const a = phase[i] + t * 2; gx += Math.cos(a) * swirl; gy += Math.sin(a) * swirl; }

      let vx = vel[i2], vy = vel[i2 + 1];
      if (outPhase && i < NP) {   // 散开阶段每帧的力
        const px = pos[i2], py = pos[i2 + 1];
        if (FX === "dust") { vx += Math.sin(py * .025 + fxT * 2.3 + phase[i]) * .22 * dt; vy += (Math.cos(px * .02 - fxT * 1.7) * .18 - .04) * dt; }
        else if (FX === "vortex") { const dx = fxX - px, dy = fxY - py, d = Math.hypot(dx, dy) + 8; vx += (dx / d * 1.6 - dy / d * .9 * scatterSpin) * dt; vy += (dy / d * 1.6 + dx / d * .9 * scatterSpin) * dt; }
        else { vx += Math.sin(py * .03 + fxT * 1.5 + phase[i]) * .06 * dt; vy += Math.cos(px * .03 - fxT * 1.3) * .06 * dt; }
      }
      const dx = pos[i2] - mx, dy = pos[i2 + 1] - my, d2 = dx * dx + dy * dy;
      if (d2 < 1600) { const f = (1 - d2 / 1600) * 1.5 / (Math.sqrt(d2) + 1); vx += dx * f * dt; vy += dy * f * dt; }
      vx = (vx + (gx - pos[i2]) * pull * dt) * damp; vy = (vy + (gy - pos[i2 + 1]) * pull * dt) * damp;
      vel[i2] = vx; vel[i2 + 1] = vy; pos[i2] += vx * dt; pos[i2 + 1] += vy * dt;
    }

    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.bindBuffer(gl.ARRAY_BUFFER, bufs.aPos); gl.bufferSubData(gl.ARRAY_BUFFER, 0, pos);
    gl.uniform2f(U.uRes, innerWidth, innerHeight); gl.uniform1f(U.uDpr, DPR); gl.uniform1f(U.uTime, t);
    gl.uniform1f(U.uAlpha, cur.alpha * (form === "sleep" ? .8 : 1)); gl.uniform1f(U.uSat, cur.sat);
    const vClip = vidNow && cfg.clips[shape.video];
    let faceWant = 0;
    if (vClip && vClip.track && faceTex && vidFresh) {   // 视频这一帧的脸和站姿对得上才贴（转头、捂嘴、闭眼笑的帧不贴）
      const tr = vClip.track, tt = tr[Math.min(tr.length - 1, Math.floor(vidNow.currentTime * 24))];
      faceOff[0] = tt[0]; faceOff[1] = tt[1]; faceWant = tt[2] > FACE_OK ? 1 : 0;
    }
    faceAmt = lerp(faceAmt, faceWant, 1 - Math.pow(.6, dt));
    speakAmt = lerp(speakAmt, talking ? 1 : 0, 1 - Math.pow(.8, dt));
    gl.uniform3f(U.uFaceOff, faceOff[0], faceOff[1], fade > .05 ? 0 : faceAmt);
    gl.uniform1f(U.uSpeak, speakAmt);
    { const fc2 = frameCrop() || [0, 0, 1, 1]; gl.uniform2f(U.uCropY, fc2[1], fc2[3]); }
    gl.uniform1f(U.uBlink, fc || vClip ? blink : 1); gl.uniform1f(U.uMouth, fc || vClip ? Math.min(1, mouth) : 0);
    gl.uniform1f(U.uWave, cur.wave); gl.uniform1f(U.uTintA, cur.tintA);
    gl.uniform1f(U.uAuraA, cur.auraA); gl.uniform3fv(U.uTint, cur.tint); gl.uniform3fv(U.uAura, cur.aura); gl.uniform3fv(U.uRing, ring);
    gl.uniform1f(U.uMorph, morph);
    fade = Math.max(0, fade - dt * 16.7 / FADE_MS);
    gl.uniform1f(U.uFade, fade * fade * (3 - 2 * fade));
    const vOn = !!vidNow;
    if (vOn && vidFresh && vidNew && vidNow.readyState >= 2) { vidNew = false; gl.bindTexture(gl.TEXTURE_2D, vidTex); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, vidNow); }
    gl.uniform1f(U.uVidOn, vOn ? 1 : 0);
    // 人放大了（半身取景）点距变大：点跟着变大，不露缝
    const gstep = body && shape.w ? Math.sqrt(shape.w * shape.h / NP) : 1;
    gl.uniform1f(U.uSize, (body ? (form === "walk" ? .8 : 1) : .95) * Math.max(.7, Z) * Math.max(1, gstep / 1.0));
    gl.drawArrays(gl.POINTS, 0, N);
  }

  (async () => {
    const r = await window.monika.portrait();
    if (!r.sheet) throw new Error("没有设定稿：" + r.error);
    cfg = r.face;
    sheet = new Image(); sheet.src = r.sheet; await sheet.decode();
    images.sheet = sheet;
    vidTex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, vidTex);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    gl.uniform1i(U.uVid, 0); gl.uniform3f(U.uKey, cfg.bg[0] / 255, cfg.bg[1] / 255, cfg.bg[2] / 255);
    prevTex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, prevTex);   // 交叉淡化用：上一段视频的最后一帧
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, 1, 1, 0, gl.RGB, gl.UNSIGNED_BYTE, new Uint8Array(3));
    gl.uniform1i(U.uPrev, 1); gl.uniform1f(U.uFade, 0);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, prevTex); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, vidTex);
    upload("aUV", new Float32Array(N * 2), 2, gl.FLOAT, false);
    for (const [k, src] of Object.entries(r.clips || {})) {
      if (!src) continue;
      const v = document.createElement("video");
      v.muted = true; v.playsInline = true; v.loop = !!cfg.clips[k].loop; v.src = src;
      v.addEventListener("ended", () => {
        if (form !== k) return;
        if (queued) {   // 有排着的动作：接着放它（两段之间有淡入淡出）
          const q = queued; queued = null;
          if (playAct(q, true)) { moodUntil = performance.now() + 4200; return; }
        }
        setForm(revertTo || "portrait");
        idle.next = performance.now() + (cfg.outfit ? 500 + Math.random() * 2000 : (8000 + Math.random() * 17000) * idle.pace);   // 做完一个动作歇一会儿（全身那套只停一下）
      });
      await new Promise((ok) => { v.onloadeddata = ok; v.onerror = ok; v.load(); });
      if (v.readyState >= 2) videos[k] = v;
    }
    for (const [k, src] of Object.entries(r.extra || {})) { if (!src) continue; const im = new Image(); im.src = src; await im.decode(); images[k] = im; }
    const fa = cfg.faceAtlas && images[cfg.faceAtlas.image];
    if (fa) {   // 视频里贴眨眼、嘴形用的图集（第 3 张纹理）
      faceTex = gl.createTexture(); gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, faceTex);
      for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, fa);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, vidTex);
      gl.uniform1i(U.uFace, 2); gl.uniform4fv(U.uFaceRect, cfg.faceAtlas.rect);
    }
    pose.x = pose.tx = innerWidth / 2; pose.y = pose.ty = homeY();
    applyForm("portrait"); morph = 1;
    requestAnimationFrame(frame);
    // 空闲时把每段视频的粒子数据先算好，第一次播的时候就不卡
    const warm = Object.keys(videos);
    const step = () => { const k = warm.shift(); if (!k) return; perParticle(shapeFor(k)); requestIdleCallback(step, { timeout: 2000 }); };
    requestIdleCallback(step, { timeout: 2000 });
  })().catch((e) => console.error("avatar:", e.message || e));

  const Avatar = window.Avatar = {
    setState(s) {
      const before = state;
      state = MOODS[s] ? s : "idle";
      if (state !== before && sheet && (state === "thinking" || state === "working")) shimmer(state === "working" ? 2.2 : 1.4);
      if (!sheet || !isBig(form) || formUntil) return;
      const want = STATE_POSE[state];
      if (want && Math.random() < (state === "thinking" ? .35 : .5)) react(want);   // 不是每轮都做，react 自带冷却
      idle.next = performance.now() + 4000;
    },
    pause(v) { paused = !!v; },
    setOnline(v) { if (v && !online) burst(); online = v; },
    // 一句朗读开始：env 是每 50ms 一个 0–1 的音量，seconds 是这句多长。lip(null) = 停（被打断）
    // 流式朗读：这句后面的音量曲线陆续到了，接在后面，总时长按收到的更正
    lipMore(env, seconds) {
      if (!lipEnv) return;
      if (env && env.length) lipEnv = lipEnv.concat(env);
      if (seconds) lipEnd = lipStart + seconds * 1000;
    },
    lip(env, seconds) {
      if (!env || !env.length) { lipEnv = null; return; }
      // 正在放动作视频：不掐断，等它放完（最多 4 秒）回到站姿，嘴就跟上了；排着的动作取消，免得说话时一直在放视频
      if (clipBusy()) queued = null;
      lipEnv = env; lipStart = performance.now() + LIP_DELAY; lipEnd = lipStart + seconds * 1000; talkUntil = 0;
    },
    talk(chars) { const now = performance.now(); talkUntil = Math.min(Math.max(talkUntil, now) + chars * 70, now + 6000); },
    burst,
    shimmer,
    blink(ms = 160) { blinkMs = ms; blinkT = performance.now(); },
    setForm,
    react,
    has(k) { return Object.keys(videos).some((v) => v === k || new RegExp("^" + k + "\\d+$").test(v)); },
    // 小动作的频率：<1 更频繁（对方不在，她自己玩），>1 更安静（对方在干活）
    setPace(p) { basePace = p; p *= feelGoal.pace; if (p !== idle.pace) { idle.pace = p; idle.next = Math.min(idle.next, performance.now() + 20000 * p); } },
    // 她的心情：{tone, level 0–1, valence}。level 0 = 平常
    setFeeling(f) {
      window.__feeling = f;   // 调试用
      const L = Math.max(0, Math.min(1, +(f && f.level) || 0));
      const base = (f && (FEEL[f.tone] || FEEL_BY_VALENCE[f.valence])) || null;
      const m = (x) => (base ? 1 + (x - 1) * L : 1);
      feelGoal.tintA = base ? base.tintA * L : 0; feelGoal.sat = m(base ? base.sat : 1); feelGoal.aura = m(base ? base.aura : 1);
      feelGoal.sp = m(base ? base.sp : 1); feelGoal.jit = base ? base.jit * L : 0; feelGoal.pace = m(base ? base.pace : 1);
      if (base) feelGoal.tint = base.tint.slice();
      Avatar.setPace(basePace);
    },
    get feeling() { return { goal: { ...feelGoal }, now: { ...feel } }; },
    // 打招呼：有挥手视频就挥手，没有就轻轻一跳、转过来看着你
    greet() {
      if (!sheet) return;
      if (!isBig(form)) setForm("portrait");
      if (!videos.wave || vidNow) { idle.hopT = performance.now() + 600; idle.lean = 0; idle.spot = 0; return; }
      setTimeout(() => react("wave", true), 700);
    },
    get form() { return form; },
    get state() { return state; },
    onPoke: null,
    onZoom: null,
    get zoom() { return zoomV; },
    get zoomable() { return !!(cfg && cfg.outfit); },
    setZoom,
    setFx(k) { FX = k; localStorage.setItem("fx", k); },
    get fx() { return FX; },
  };
})();
