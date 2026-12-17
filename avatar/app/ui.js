// 对话面板：把服务推来的事件显示出来，输入框发 say，确认卡片发 confirm。
(() => {
  const $ = (id) => document.getElementById(id);
  const bubble = $("bubble"), you = $("you"), chip = $("chip"), input = $("input");
  const STATUS = { idle: "", listening: "在听…", thinking: "在想…", working: "在做事…", speaking: "在说话…" };
  const TOOL = {
    look_screen: "👀 看屏幕", list_windows: "🪟 看窗口", click: "🖱️ 点击", scroll: "🖱️ 滚动",
    press_keys: "⌨️ 按键", type_text: "⌨️ 打字", window: "🪟 窗口", run_shell: "💻 命令",
    web_search: "🔎 搜索", search_memory: "🔎 翻记忆", read_memory: "📖 想起", write_memory: "📝 记下",
    forget_memory: "🫧 忘掉", schedule_task: "⏰ 设任务", list_tasks: "⏰ 看任务", cancel_task: "⏰ 取消任务",
  };
  let said = "", acted = false, phoneTurn = false;
  let online = false, fadeTimer = null, chipTimer = null, pending = null, fresh = true;

  // 闲着的时候：对方离开 15 分钟就睡觉，回来了醒过来打招呼；离开不久她自己玩（小动作多一点），
  // 对方在干活时安静一点；深夜还在电脑前，她偶尔伸伸胳膊犯困。聊得久了没动静，偶尔变小在窗口里溜达
  let autoSlept = false;
  let lastActive = Date.now(), pres = { active: true, idle: 0, app: "", hour: new Date().getHours() }, lastYawn = 0;
  const WORK_APP = /code|kitty|alacritty|foot|terminal|konsole|jetbrains|idea|pycharm|nvim|emacs|obsidian|libreoffice|wps/i;
  const active = () => {
    lastActive = Date.now();
    if (["walk", "sleep", "orb"].includes(Avatar.form)) Avatar.setForm("portrait");
  };
  function onPresence(ev) {
    const wasAway = !pres.active;
    window.__presence = ev;   // 调试用：最近一次收到的 presence
    pres = ev;
    if (ev.back_after > 0 || (wasAway && ev.active)) {   // 回来了
      if (Avatar.form === "sleep") Avatar.setForm("portrait");
      Avatar.greet();
    }
    Avatar.setPace(!ev.active ? .5 : WORK_APP.test(ev.app || "") ? 1.8 : 1);
    if (ev.active && ev.hour < 5 && Date.now() - lastYawn > 20 * 60000) { lastYawn = Date.now(); Avatar.react(Avatar.has("yawn") ? "yawn" : "stretch"); }
  }
  setInterval(() => {
    setStatus();
    if (!online || (!pres.active && pres.idle > 900)) { if (Avatar.form !== "sleep") { Avatar.setForm("sleep"); autoSlept = true; } return; }
    if (autoSlept) { autoSlept = false; if (Avatar.form === "sleep") Avatar.setForm("portrait"); return; }   // 只叫醒自己哄睡的（她自己要睡的不管）
    // 不再缩小走来走去（工具里也去掉了）
  }, 2000);
  Avatar.onPoke = () => { if (Avatar.form === "sleep") active(); else lastActive = Date.now(); };

  // 她这句话的情绪 → 做哪个动作（按顺序找第一个有视频的）。只看关键词和表情，不额外调模型
  // 她回答里的〔动作〕（大模型按心情选的）→ 动作视频；还没有的视频找相近的代替，都没有就不动
  const MOOD_CLIPS = {
    smile: ["smile"], laugh: ["laugh", "smile"], shy: ["shy", "smile"], think: ["think"],
    nod: ["nod"], listen: ["listen"], glance: ["glance", "watch"], wave: ["wave"], sad: ["sad", "glance"],
    pout: ["sulk", "sad"], warm: ["warm", "smile"], gift: ["gift"], watch: ["watch", "glance"],
    write: ["write"], stretch: ["stretch"], yawn: ["yawn", "stretch"],
  };
  // 同一个动作多久内不重播：她每段话都可能写同一个标记，照播的话一个动作会反复出现
  const moodAt = {}, MOOD_GAP = { listen: 180000, think: 60000, glance: 60000 };
  const moodClip = (m) => (MOOD_CLIPS[m] || [m]).find((k) => Avatar.has(k)) || null;

  function setChip(text, err = false, ms = 5000) {
    chip.textContent = text; chip.className = err ? "err" : "";
    clearTimeout(chipTimer); chipTimer = setTimeout(() => (chip.textContent = ""), ms);
  }
  // 气泡 = 聊天记录（往上滚能看）+ 她正在说的这句。记录最多留 60 条
  const logEl = document.createElement("div"), curEl = document.createElement("div");
  logEl.id = "log"; curEl.id = "cur"; bubble.append(logEl, curEl);
  const refresh = () => { bubble.classList.toggle("empty", !logEl.childElementCount && !curEl.textContent); bubble.scrollTop = bubble.scrollHeight; };
  function addLog(who, text) {
    if (!text || !text.trim()) return;
    const d = document.createElement("div");
    d.className = who; d.textContent = text.trim();
    logEl.append(d);
    while (logEl.childElementCount > 60) logEl.firstChild.remove();
    refresh();
  }
  function archive() {   // 她刚才那句收进记录，气泡下面空出来给新的
    addLog("her", curEl.textContent); curEl.textContent = ""; refresh();
  }
  function show(text, append) {
    clearTimeout(fadeTimer); bubble.classList.remove("faded");
    curEl.textContent = append ? curEl.textContent + text : text;
    refresh();
  }
  refresh();
  // 跟着声音出字：一句话在它的朗读时长里匀速打出来；下一句来了，上一句没出完的立刻补齐
  let typing = null, spoken = null;
  function typeFlush(showRest = true) {
    if (!typing) return;
    clearInterval(typing.timer);
    if (showRest) show(typing.text.slice(typing.i), true);
    typing = null;
  }
  function typeOut(text, seconds) {
    typeFlush();
    const chars = Array.from(text);
    if (!chars.length) return;
    const t0 = performance.now();
    const job = typing = { text: "", i: 0, timer: 0, total: Math.max(300, seconds * 1000 * .92) };
    job.text = text;
    let shown = 0;
    job.timer = setInterval(() => {
      const want = Math.min(chars.length, Math.ceil((performance.now() - t0) / job.total * chars.length));
      if (want > shown) { show(chars.slice(shown, want).join(""), true); shown = want; job.i = chars.slice(0, shown).join("").length; }
      if (shown >= chars.length) { clearInterval(job.timer); if (typing === job) typing = null; }
    }, 40);
  }
  function fadeLater() {
    clearTimeout(fadeTimer); fadeTimer = setTimeout(() => bubble.classList.add("faded"), 20000);
  }
  // 状态牌：文字 + 颜色（body 的 data-state，和光环同一套颜色），忙的时候显示「打断」按钮
  let stateNow = "idle";
  function setStatus(s) {
    if (s) stateNow = s;
    const sleeping = online && stateNow === "idle" && Avatar.form === "sleep";
    $("status").textContent = !online ? "没连上服务" : sleeping ? "睡着了" : STATUS[stateNow] || "";
    document.body.dataset.state = online ? stateNow : "offline";
    $("btn-stop").hidden = !online || stateNow === "idle";
  }
  const panel = $("panel");
  function openChat() { panel.classList.remove("hidden"); input.focus(); }
  function foldChat() { input.blur(); panel.classList.add("hidden"); }

  window.monika.on((ev) => {
    switch (ev.type) {
      case "link":
        online = ev.up; $("dot").className = ev.up ? "up" : "";
        Avatar.setOnline(ev.up); setStatus("idle");
        if (ev.up) active();
        break;
      case "tts":
        showTts(ev, true);
        break;
      case "model":
        showModel(ev, true);
        break;
      case "speak_typed":
        showSpeak(ev.on, true);
        break;
      case "hello":
        if ("speak_typed" in ev) showSpeak(ev.speak_typed, false);
        if (ev.tts) showTts(ev.tts, false);
        if (ev.model) showModel(ev.model, false);
        if (!logEl.childElementCount && !curEl.textContent) (ev.recent || []).forEach((m) => addLog(m.role === "user" ? "me" : "her", m.content));
        if (ev.busy) { Avatar.setState("thinking"); setStatus("thinking"); }
        if (ev.feeling) Avatar.setFeeling(ev.feeling);
        break;
      case "feeling":   // 她的心情：颜色、亮度、颤动、小动作多少慢慢跟着变（几秒钟渗进来）
        Avatar.setFeeling(ev);
        break;
      case "state":
        if (ev.state !== stateNow && ev.state !== "idle" && window.Fx) Fx.pulse(innerWidth / 2, 240, .6);
        Avatar.setState(ev.state); setStatus(ev.state);
        if (ev.state !== "idle") active();
        if (ev.state === "idle") fadeLater();
        break;
      case "presence":
        onPresence(ev);
        break;
      case "avatar":
        lastActive = Date.now();
        if (ev.mood) {   // 同一个心情 6 秒内不重播（她一段话里可能写两次一样的）
          const k = moodClip(ev.form), t = Date.now();
          if (k && t - (moodAt[k] || 0) > (MOOD_GAP[k] || 30000)) { Avatar.react(k, true); moodAt[k] = t; }
          break;
        }
        Avatar.setForm(ev.form, { text: ev.text, seconds: ev.seconds === 0 ? 0 : ev.seconds || 6 });
        break;
      case "user":
        active(); said = ""; acted = false;
        // 手机（Telegram）发来的这轮：电脑上不写聊天文字，特效照常（状态、动作、嘴动、小圆、点阵）
        phoneTurn = ev.origin === "phone";
        if (window.Fx) Fx.pulse(innerWidth / 2, innerHeight - 40, 1);
        Avatar.shimmer(1.2);
        if (phoneTurn) { fresh = true; setChip("📱 在手机上和你聊"); break; }
        you.textContent = (ev.origin === "task" ? "⏰ " : ev.origin === "voice" ? "🎤 你：" : "你：") + ev.text;
        typeFlush(); archive(); addLog("me", (ev.origin === "task" ? "⏰ " : ev.origin === "voice" ? "🎤 " : ev.origin === "phone" ? "📱 " : "") + ev.text);
        fresh = true;
        break;
      case "speak_more":   // 流式朗读：嘴型曲线接着来，字幕按真实时长调速
        Avatar.lipMore(ev.env, ev.seconds);
        if (typing && ev.seconds) typing.total = Math.max(typing.total, ev.seconds * 1000 * .92);
        break;
      case "ack":     // 她先应的一声（"嗯……"）：只动嘴，不出字，回答的字还是等 speak
        Avatar.lip(ev.env, ev.seconds); Mini.voice(ev.env, ev.seconds);
        break;
      case "speak":   // 一句朗读开始出声：嘴型照音量曲线走，字按这句话的时长一个个出
        if (fresh) { archive(); fresh = false; }
        Avatar.lip(ev.env, ev.seconds); Mini.voice(ev.env, ev.seconds);
        typeOut(ev.text, ev.seconds);
        spoken = ev.text;
        break;
      case "delta":
        if (phoneTurn) { Avatar.talk(ev.text.length); Mini.talk(ev.text.length); break; }
        if (fresh) { archive(); fresh = false; }
        if (ev.text === spoken) spoken = null;                 // 这句已经在跟着声音出字了
        else { show(ev.text, true); Avatar.talk(ev.text.length); Mini.talk(ev.text.length); }
        said += ev.text;
        break;
      case "message_end":
        if (phoneTurn) break;
        if (!fresh && curEl.textContent && !curEl.textContent.endsWith("\n")) show("\n", true);
        break;
      case "reply":
        if (phoneTurn) { Mini.ping(); if (window.Fx) Fx.pulse(40, innerHeight - 200, .8); break; }
        typeFlush(false);
        if (fresh) archive();
        if (ev.text) { show(ev.text, false); Mini.ping(); if (window.Fx) Fx.pulse(40, innerHeight - 200, .8); }
        fresh = true;
        break;
      case "tool":
        setChip(`${TOOL[ev.name] || "🔧 " + ev.name} ${ev.detail || ""}`.slice(0, 90));
        break;
      case "memory":
        if (ev.action === "write") { setChip(`📝 记住了：${ev.description || ev.name}`); Avatar.react("write"); }
        break;
      case "confirm":
        pending = ev.id; $("confirm-text").textContent = "⚠️ " + ev.description;
        $("confirm").hidden = false; panel.classList.remove("hidden");
        // 小球时不自己变大：小球上亮一个「!」，你点开才看到确认。隐藏界面时照旧临时恢复成完整界面（不改记住的设置）
        if (body.classList.contains("mini")) Mini.setAsk(true);
        else { body.classList.remove("ui-off"); layout(); }
        break;
      case "confirm_done":
        if (ev.id === pending) {
          pending = null; $("confirm").hidden = true; Mini.setAsk(false);
          if (localStorage.getItem("ui-off")) { document.body.classList.add("ui-off"); layout(); }   // 确认完了：回到原来隐藏界面的样子
        }
        break;
      case "interrupted":
        typeFlush(false); Avatar.lip(null);
        setChip("（被打断了）");
        break;
      case "budget":
        setChip("💸 " + ev.text, true, 10000);
        break;
      case "error":
        setChip("出错了：" + ev.text, true, 10000);
        break;
    }
  });

  $("form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    if (text === "/stop") window.monika.send({ type: "stop" });
    else window.monika.send({ type: "say", text });
    input.value = ""; grow();
  });
  input.addEventListener("input", () => { lastActive = Date.now(); });   // 不再每次打字就歪头听（歪头太频繁）
  input.addEventListener("keydown", (e) => { if (e.key === "Escape") foldChat(); });
  addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !quitAsk.hidden) { quitAsk.hidden = true; return; }
    if (e.key === "Enter" && document.activeElement !== input && quitAsk.hidden) { setUi(true); openChat(); }
  });
  const answer = (ok) => { if (pending) window.monika.send({ type: "confirm", id: pending, ok }); };
  $("yes").onclick = () => answer(true);
  $("no").onclick = () => answer(false);
  // 朗读引擎：点一下换成下一个能用的（自动 → 豆包 → MiniMax → edge）
  let tts = null;
  function showTts(t, changed) {
    tts = t;
    const name = (t.labels || {})[t.engine] || t.engine;
    $("tts-name").textContent = name.replace(/（.*）/, "");
    $("btn-tts").title = `朗读：${name}（点一下换下一个）`;
    $("btn-tts").hidden = false;
    if (changed) setChip(`🔊 朗读换成 ${name}`);
  }
  $("btn-tts").onclick = () => {
    if (!tts || !tts.options || !tts.options.length) return;
    const next = tts.options[(tts.options.indexOf(tts.engine) + 1) % tts.options.length];
    window.monika.send({ type: "tts", engine: next });
  };
  // 模型：点一下换下一个（默认 → Haiku → Sonnet → Opus → Fable）
  let model = null;
  const MODEL_NOTE = { default: "闲聊 Haiku、动手前 Sonnet 想一遍", haiku: "最快最便宜", sonnet: "慢一些", opus: "更聪明，贵 40 倍", fable: "最强，贵 80 倍，也最慢" };
  function showModel(m, changed) {
    model = m;
    const name = (m.labels || {})[m.key] || m.key;
    $("model-name").textContent = name;
    $("btn-model").title = `模型：${name}（${MODEL_NOTE[m.key] || ""}；点一下换下一个）`;
    $("btn-model").hidden = false;
    if (changed) setChip(`🧠 换成 ${name}${MODEL_NOTE[m.key] ? "（" + MODEL_NOTE[m.key] + "）" : ""}`);
  }
  $("btn-model").onclick = () => {
    if (!model || !model.options || !model.options.length) return;
    window.monika.send({ type: "model", key: model.options[(model.options.indexOf(model.key) + 1) % model.options.length] });
  };
  // 打字聊天要不要念出来（默认不念：纯文字聊天）
  let speakTyped = false;
  function showSpeak(on, changed) {
    speakTyped = !!on;
    const b = $("btn-speak");
    b.hidden = false; b.classList.toggle("on", speakTyped);
    b.textContent = speakTyped ? "🔊 也念出来" : "🔇 只回文字";
    if (changed) setChip(speakTyped ? "🔊 打字聊天时她也会念出来" : "🔇 打字聊天时她只回文字");
  }
  $("btn-speak").onclick = () => window.monika.send({ type: "speak_typed", on: !speakTyped });
  // 输入框：Enter 发送，Shift+Enter 换行，高度跟着内容长（最多五六行）
  const grow = () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 110) + "px"; };
  input.addEventListener("input", grow);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("form").requestSubmit(); }
  });
  $("btn-stop").onclick = () => window.monika.send({ type: "stop" });
  $("btn-chat").onclick = () => (panel.classList.contains("hidden") ? openChat() : foldChat());
  $("btn-fold").onclick = foldChat;
  // 隐藏整个对话界面（记住设置）；有要确认的事时自动显示回来
  // 窗口大小跟着走：完整界面 full；隐藏界面 compact（只留她，窗口小一圈）；最小化 mini（角落里的小球）
  const body = document.body;
  // 拉近/拉远：滑轨、＋−（全身那套衣服才有）
  {
    const box = $("zoom"), range = $("zoom-range");
    const sync = (v) => { range.value = Math.round(v * 100); };
    const show = () => { if (Avatar.zoomable) { box.hidden = false; sync(Avatar.zoom); } else setTimeout(show, 500); };
    show();
    Avatar.onZoom = sync;
    range.addEventListener("change", () => Avatar.setZoom(range.value / 100));   // 松手才换（拖的过程中不反复散开）
    $("zoom-in").addEventListener("click", () => { Avatar.setZoom(Avatar.zoom + .1, 350); sync(Avatar.zoom); });
    $("zoom-out").addEventListener("click", () => { Avatar.setZoom(Avatar.zoom - .1, 350); sync(Avatar.zoom); });
  }
  const layout = () => window.monika.layout(body.classList.contains("mini") ? "mini" : body.classList.contains("ui-off") ? "compact" : "full");
  const setUi = (on) => { body.classList.toggle("ui-off", !on); localStorage.setItem("ui-off", on ? "" : "1"); layout(); };
  setUi(!localStorage.getItem("ui-off"));
  $("btn-ui").onclick = () => setUi(body.classList.contains("ui-off"));
  const setMini = (on) => {
    body.classList.toggle("mini", on); Avatar.pause(on); Mini.show(on); layout();
    if (!on && pending) { body.classList.remove("ui-off"); layout(); }   // 点开小球时有事等着确认：直接给完整界面
  };
  $("btn-min").onclick = () => setMini(true);
  Mini.onOpen = () => setMini(false);
  $("btn-open").onclick = openChat;
  // ✕：问一下是全部关掉（连服务一起停）还是只关窗口
  const quitAsk = $("quit-ask");
  $("btn-quit").onclick = () => { quitAsk.hidden = false; $("quit-all").focus(); };
  $("quit-no").onclick = () => (quitAsk.hidden = true);
  $("quit-win").onclick = () => window.monika.quit();
  $("quit-all").onclick = () => { $("quit-all").textContent = "正在关…"; window.monika.quitAll(); };
  setStatus("idle");
})();
