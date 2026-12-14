// Monika 形象窗口：透明、无边框、置顶的粒子小人。
// WebSocket 在主进程里连（带 token、不带 Origin），事件通过 preload 转给页面；页面本身不碰网络和文件。
const { app, BrowserWindow, ipcMain, screen } = require("electron");
const { execFile } = require("child_process");
const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "../../assistant");
const PORT = process.env.MONIKA_PORT || 8765;
const W = 380, H = 640;
// 三种大小：full = 完整界面；compact = 隐藏界面时只留她（窗口小一圈，少挡后面的东西）；mini = 最小化成角落里的小圆球
const SIZES = { full: [W, H], compact: [280, 480], mini: [150, 150] };
// 你拖出来的大小和放的位置记在这里，下次打开照这个摆（compact 按 full 等比例算）
const SAVED = path.join(app.getPath("userData"), "layout.json");
const RATIO = [280 / 380, 480 / 640];
let saved = {};
try { saved = JSON.parse(fs.readFileSync(SAVED, "utf8")) || {}; } catch {}
// 完整界面最小这么大：再窄对话框就挤坏了（用户拉到 240 宽时字一个一个竖着排）
const MIN_FULL = [320, 520];
function setFull(w, h) {
  w = Math.max(MIN_FULL[0], Math.min(1600, Math.round(w))); h = Math.max(MIN_FULL[1], Math.min(2000, Math.round(h)));
  SIZES.full = [w, h]; SIZES.compact = [Math.round(w * RATIO[0]), Math.round(h * RATIO[1])];
}
if (Array.isArray(saved.full)) setFull(saved.full[0], saved.full[1]);
function save() { try { fs.writeFileSync(SAVED, JSON.stringify(saved)); } catch {} }
let win = null, ws = null, retry = null, linked = false, mode = "full", placed = false, moving = Promise.resolve();

app.setName("monika-avatar");
if (!app.requestSingleInstanceLock()) app.quit();
app.on("second-instance", () => win && win.show());

let hello = null;
function toPage(ev) {
  if (win && !win.isDestroyed()) win.webContents.send("ev", ev);
}

function later() {
  clearTimeout(retry);
  retry = setTimeout(connect, 2000);
}

function connect() {
  let token;
  try {
    // 数据目录和 assistant/config.py 的 DATA 一致：MONIKA_DATA，默认 ~/.local/share/monika
    const data = process.env.MONIKA_DATA || path.join(require("os").homedir(), ".local/share/monika");
    token = fs.readFileSync(path.join(data, ".runtime/token"), "utf8").trim();
  } catch {
    toPage({ type: "link", up: false });
    return later();
  }
  ws = new WebSocket(`ws://127.0.0.1:${PORT}/ws`, { headers: { "X-Monika-Token": token } });
  ws.onopen = () => { linked = true; toPage({ type: "link", up: true }); };
  ws.onmessage = (e) => {
    try {
      const ev = JSON.parse(String(e.data));
      if (ev.type === "hello") hello = ev;   // 里面有最近的对话；页面还没加载完时先留着
      toPage(ev);
    } catch {}
  };
  ws.onclose = () => { linked = false; toPage({ type: "link", up: false }); later(); };
  ws.onerror = () => {};
}

const ALLOWED = new Set(["say", "confirm", "stop", "tts", "model", "speak_typed"]);
ipcMain.on("out", (_e, msg) => {
  if (!msg || !ALLOWED.has(msg.type)) return;
  if (ws && ws.readyState === 1) ws.send(JSON.stringify(msg));
});
ipcMain.on("quit", () => app.quit());
ipcMain.on("layout", (_e, m) => { if (SIZES[m]) moving = moving.then(() => relayout(m)).catch(() => {}); });
// 点 ✕ 选「全部关掉」：用 monika.sh stop 停掉服务（连带麦克风、回声消除），它也会关掉形象窗口；
// 万一脚本没关到这个窗口，过一会儿自己退出。MONIKA_NO_STOP=1 时只关窗口（测试用，不碰正在用的服务）
ipcMain.on("quit-all", () => {
  if (!process.env.MONIKA_NO_STOP) {
    const { spawn } = require("child_process");
    spawn("bash", [path.join(ROOT, "monika.sh"), "stop"], { detached: true, stdio: "ignore" }).unref();
  }
  setTimeout(() => app.quit(), 1500);
});
// 立绘：读成 data URL 给页面（页面不碰文件；data: 图片取像素不会被当成跨域）
ipcMain.handle("portrait", () => {
  try {
    const face = JSON.parse(fs.readFileSync(path.join(__dirname, "img/face.json"), "utf8"));
    const load = (name) => {
      try { return name ? "data:image/png;base64," + fs.readFileSync(path.join(__dirname, "img", name)).toString("base64") : null; }
      catch { return null; }
    };
    const extra = {};
    for (const [k, f] of Object.entries(face.images || {})) extra[k] = load(f);
    const clips = {};
    for (const [k, c] of Object.entries(face.clips || {})) {
      try { clips[k] = "data:video/mp4;base64," + fs.readFileSync(path.join(__dirname, "img", c.file)).toString("base64"); } catch {}
    }
    return { sheet: load(face.sheet), extra, clips, face };
  } catch (e) {
    return { image: null, face: null, error: String(e) };
  }
});

// Hyprland：设成浮动 + 钉在所有工作区 + 放到右下角（不改用户的配置文件）
function hypr(args) {
  return new Promise((res) => execFile("hyprctl", args, { timeout: 3000 }, (err, out) => res(err ? "" : out)));
}
async function findMe() {
  let me = null;
  for (let i = 0; i < 20 && !me; i++) {
    try { me = JSON.parse(await hypr(["clients", "-j"])).find((c) => c.pid === process.pid); } catch {}
    if (!me) await new Promise((r) => setTimeout(r, 150));
  }
  return me;
}
const d = (lua) => hypr(["dispatch", lua]);
// 换大小时让她在屏幕上不挪地方：full ↔ compact 去掉的是下面的对话框和两边的空白（顶边不动、左右各收一半）；
// mini 缩到原来窗口的右下角，恢复时从小球的右下角往回展开
function anchor(from, to, at, size) {
  const [fw, fh] = size, [tw, th] = SIZES[to];
  if (from === "mini" || to === "mini") return [at[0] + fw - tw, at[1] + fh - th];
  return [Math.round(at[0] + (fw - tw) / 2), at[1]];
}
// 窗口所在屏幕里能用的那块（逻辑像素，去掉状态栏占的边）
async function area(at) {
  try {
    const ms = JSON.parse(await hypr(["monitors", "-j"])).map((s) => {
      const r = s.reserved || [0, 0, 0, 0];   // 左、上、右、下
      const w = s.width / s.scale, h = s.height / s.scale;
      return { f: s.focused, x0: s.x + r[0], y0: s.y + r[1], x1: s.x + w - r[2], y1: s.y + h - r[3], mx: s.x, my: s.y, mw: w, mh: h };
    });
    return ms.find((s) => at[0] >= s.mx && at[0] < s.mx + s.mw && at[1] >= s.my && at[1] < s.my + s.mh) || ms.find((s) => s.f) || ms[0];
  } catch { return null; }
}
// 小球整个留在屏幕里（她被拖到下半身出屏幕时，原来窗口的右下角在屏幕外面，小球就找不到了）
function inside(x, y, w, h, a, gap = 12) {
  if (!a) return [x, y];
  return [Math.round(Math.max(a.x0 + gap, Math.min(x, a.x1 - w - gap))), Math.round(Math.max(a.y0 + gap, Math.min(y, a.y1 - h - gap)))];
}
let back = null;   // 缩成小球之前：{ from 当时的大小, at 当时的位置, ball 小球放在哪 }
async function relayout(m) {
  if (m === mode) return;
  const from = mode;
  mode = m;
  if (!placed) return;   // 还没摆好：place() 会按 mode 摆
  const me = await findMe();
  if (!me) return;
  const [w, h] = SIZES[m];
  let [x, y] = anchor(from, m, me.at, me.size);
  if (m === "mini") {
    [x, y] = inside(x, y, w, h, await area(me.at));
    back = { from, at: me.at, ball: [x, y] };
  } else if (from === "mini") {
    const still = back && Math.abs(me.at[0] - back.ball[0]) <= 2 && Math.abs(me.at[1] - back.ball[1]) <= 2;
    // 小球没被挪过：回到缩小之前的位置；被拖走了：从小球那里展开
    if (still) [x, y] = back.from === m ? back.at : anchor(back.from, m, back.at, SIZES[back.from]);
    else [x, y] = inside(x, y, w, h, await area(me.at), 0);   // 小球被拖到别处了：从那里展开，整个窗口留在屏幕里
    back = null;
  }
  quietUntil = Date.now() + 2500;   // 自己换大小的这一会儿，别当成是你拖的
  win.setResizable(true); win.setMinimumSize(1, 1); win.setSize(w, h);
  const who = `window = "address:${me.address}"`;
  await d(`hl.dsp.window.resize({ x = ${w}, y = ${h}, "exact", ${who} })`);
  await d(`hl.dsp.window.move({ x = ${x}, y = ${y}, "exact", ${who} })`);
}
// 每隔几秒看一眼窗口：你拖了大小、挪了位置，就记下来
let quietUntil = 0;
setInterval(async () => {
  if (!placed || mode === "mini" || Date.now() < quietUntil) return;
  let me;
  try { me = JSON.parse(await hypr(["clients", "-j"])).find((c) => c.pid === process.pid); } catch { return; }
  if (!me || Date.now() < quietUntil || mode === "mini") return;
  const [w, h] = me.size, base = SIZES[mode];
  let changed = false;
  if (Math.abs(w - base[0]) > 2 || Math.abs(h - base[1]) > 2) {
    if (mode === "full") setFull(w, h); else setFull(w / RATIO[0], h / RATIO[1]);
    saved.full = SIZES.full; changed = true;
    const [nw, nh] = SIZES[mode];
    if (nw > w + 2 || nh > h + 2) {   // 拉得比最小还小：弹回最小
      quietUntil = Date.now() + 2500;
      win.setSize(nw, nh);
      await d(`hl.dsp.window.resize({ x = ${nw}, y = ${nh}, "exact", window = "address:${me.address}" })`);
    }
  }
  // 位置按完整界面的左上角记（隐藏界面时换算回去）
  const at = mode === "full" ? me.at : anchor("compact", "full", me.at, me.size);
  if (!saved.at || Math.abs(saved.at[0] - at[0]) > 2 || Math.abs(saved.at[1] - at[1]) > 2) { saved.at = at; changed = true; }
  if (changed) save();
}, 3000);
// 拖小球：页面说"开始拖"，这里让窗口跟着鼠标走，直到页面说松手（透明窗口自己不知道鼠标在屏幕上的位置，问 Hyprland）
const cursor = async () => { const m = /(-?\d+),\s*(-?\d+)/.exec(await hypr(["cursorpos"])); return m ? [+m[1], +m[2]] : null; };
let dragging = null;
ipcMain.on("drag", async (_e, on) => {
  if (!on) { if (dragging) dragging.stop = true; return; }
  if (dragging || !placed) return;   // 小球、完整界面都能拖（拖她本人）
  const job = dragging = { stop: false };
  try {
    const me = await findMe(), c0 = await cursor();
    if (!me || !c0) return;
    const off = [c0[0] - me.at[0], c0[1] - me.at[1]], who = `window = "address:${me.address}"`, t0 = Date.now();
    let last = "", x = me.at[0], y = me.at[1];
    while (!job.stop && Date.now() - t0 < 20000) {
      const c = await cursor();
      if (!c) break;
      x = c[0] - off[0]; y = c[1] - off[1];
      if (x + "," + y !== last) { last = x + "," + y; await d(`hl.dsp.window.move({ x = ${x}, y = ${y}, "exact", ${who} })`); }
      else await new Promise((r) => setTimeout(r, 10));
    }
    if (mode !== "mini") return;   // 完整界面拖到哪放到哪（位置由上面的定时检查记下来）
    const [w, h] = SIZES.mini, [ix, iy] = inside(x, y, w, h, await area([x + w / 2, y + h / 2]), 2);   // 松手时拖出屏幕了：拉回来
    if (ix !== x || iy !== y) await d(`hl.dsp.window.move({ x = ${ix}, y = ${iy}, "exact", ${who} })`);
  } finally { dragging = null; }
});
async function place() {
  quietUntil = Date.now() + 4000;
  const me = await findMe();
  if (!me) return;
  const m0 = mode, [w, h] = SIZES[mode];
  await d(`hl.dsp.focus({ window = "address:${me.address}" })`);
  if (!me.floating) await d(`hl.dsp.window.float({ action = "toggle" })`);
  win.setResizable(true); win.setMinimumSize(1, 1); win.setSize(w, h);
  await d(`hl.dsp.window.resize({ x = ${w}, y = ${h}, "exact" })`);
  const wa = screen.getPrimaryDisplay().workArea, [FW, FH] = SIZES.full;
  // 上次放的位置（还在屏幕里的话）；没有就放右下角。按完整界面的位置算，再换成现在这个大小
  let home = [wa.x + wa.width - FW - 16, wa.y + wa.height - FH - 70];
  if (Array.isArray(saved.at)) { const a = await area(saved.at); if (a) home = inside(saved.at[0], saved.at[1], FW, FH, a, 0); }
  const [x, y] = anchor("full", m0, home, SIZES.full);
  await d(`hl.dsp.window.move({ x = ${x}, y = ${y}, "exact" })`);
  placed = true;
  if (!me.pinned) await d(`hl.dsp.window.pin()`);
  const who = `window = "address:${me.address}"`;
  await d(`hl.dsp.window.set_prop({ prop = "border_size", value = "0", ${who} })`);
  await d(`hl.dsp.window.set_prop({ prop = "no_shadow", value = "1", ${who} })`);
  if (mode !== m0) { const want = mode; mode = m0; await relayout(want); }   // 摆的过程中页面又换了大小
}

app.whenReady().then(() => {
  win = new BrowserWindow({
    width: W, height: H, title: "Monika",
    transparent: true, frame: false, backgroundColor: "#00000000", hasShadow: false,
    alwaysOnTop: true, skipTaskbar: true, resizable: false,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (e) => e.preventDefault());
  win.loadFile(path.join(__dirname, "index.html"));
  win.webContents.on("did-finish-load", () => { toPage({ type: "link", up: linked }); if (linked && hello) toPage(hello); });  // 页面晚于连接就绪时补发
  win.setSize(SIZES.full[0], SIZES.full[1]);
  win.once("ready-to-show", () => { win.show(); setTimeout(place, 300); });
  connect();
});
app.on("window-all-closed", () => app.quit());
