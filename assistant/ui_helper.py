#!/usr/bin/python3
"""读桌面程序界面结构的小助手（AT-SPI，无障碍接口）。由 ui.py 用**系统的** python 起（venv 里没有 gi），一行一个 JSON 命令、一行一个 JSON 回答。

命令：
  {"cmd": "apps"}                                   现在把界面报出来的程序
  {"cmd": "read", "pid": 123, "title": "…"}          读这个窗口：能操作的元素带编号
  {"cmd": "act", "id": 7}                            按下 / 选中编号 7（程序自己提供的"动作"）；做不了就回它在窗口里的位置
  {"cmd": "type", "id": 7, "text": "…"}              往编号 7 的输入框里填字（替换原来的）
编号只在最近一次 read 之后有效。密码框的内容不读、不填。
"""
import json
import sys
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

R = Atspi.Role
CLICK = {R.PUSH_BUTTON, R.TOGGLE_BUTTON, R.CHECK_BOX, R.RADIO_BUTTON, R.MENU_ITEM, R.CHECK_MENU_ITEM, R.RADIO_MENU_ITEM,
         R.LINK, R.COMBO_BOX, R.PAGE_TAB, R.MENU, R.SPIN_BUTTON, R.SLIDER}
for _n in ("PUSH_BUTTON_MENU", "SWITCH"):
    if hasattr(R, _n):
        CLICK.add(getattr(R, _n))
ITEM = {R.LIST_ITEM, R.TREE_ITEM, R.TABLE_CELL, R.ICON}          # 列表里的一行：能选中 / 有动作才给编号
ENTRY = {R.ENTRY, R.PASSWORD_TEXT, R.TEXT}
TEXT = {R.LABEL, R.HEADING, R.PARAGRAPH, R.STATIC, R.TEXT, R.STATUS_BAR, R.ALERT, R.NOTIFICATION, R.DOCUMENT_TEXT, R.SECTION, R.TOOL_TIP,
        R.INFO_BAR if hasattr(R, "INFO_BAR") else R.LABEL}
KIND = {R.PUSH_BUTTON: "按钮", R.TOGGLE_BUTTON: "开关按钮", R.CHECK_BOX: "勾选", R.RADIO_BUTTON: "单选", R.MENU_ITEM: "菜单项", R.CHECK_MENU_ITEM: "菜单项",
        R.RADIO_MENU_ITEM: "菜单项", R.LINK: "链接", R.COMBO_BOX: "下拉", R.PAGE_TAB: "标签页", R.MENU: "菜单", R.SPIN_BUTTON: "数字框", R.SLIDER: "滑块",
        R.LIST_ITEM: "条目", R.TREE_ITEM: "条目", R.TABLE_CELL: "格子", R.ICON: "图标", R.ENTRY: "输入框", R.TEXT: "输入框", R.PASSWORD_TEXT: "密码框"}
MAX_NODES, MAX_LINES, MAX_KIDS, MAX_SECONDS, MAX_DEPTH = 8000, 260, 400, 4.0, 40

last: list = []   # 最近一次 read 编了号的元素


def clip(s, n=80):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n] + "…"


def text_of(o, n=80):
    try:
        t = o.get_text_iface()
        if t is not None:
            return clip(Atspi.Text.get_text(t, 0, min(Atspi.Text.get_character_count(t), n * 3)), n)
    except Exception:
        pass
    return ""


def states(o):
    try:
        return o.get_state_set()
    except Exception:
        return None


def describe(o, role):
    name = clip(o.get_name() or o.get_description())
    if role == R.PASSWORD_TEXT:
        return "密码框 " + name + "（内容不读，也不能替对方输入）"
    st = states(o)
    mark = ""
    if st is not None:
        if role in (R.CHECK_BOX, R.CHECK_MENU_ITEM, R.TOGGLE_BUTTON, R.RADIO_BUTTON, R.RADIO_MENU_ITEM) or (hasattr(R, "SWITCH") and role == R.SWITCH):
            mark = "☑ " if st.contains(Atspi.StateType.CHECKED) or st.contains(Atspi.StateType.PRESSED) else "☐ "
        if st.contains(Atspi.StateType.SELECTED) and role in ITEM | {R.PAGE_TAB}:
            mark = "▶ "
        if not st.contains(Atspi.StateType.ENABLED) and not st.contains(Atspi.StateType.SENSITIVE):
            mark += "（灰的，点不了）"
    kind = KIND.get(role, "按钮")
    if role in (R.ENTRY, R.TEXT):
        val = text_of(o, 60)
        return f"输入框 {name}" + (f"（现在填着：{val}）" if val else "")
    if not name:
        name = text_of(o)
    if role in (R.COMBO_BOX, R.SPIN_BUTTON, R.SLIDER):
        try:
            v = o.get_value_iface()
            val = text_of(o, 40) or (f"{Atspi.Value.get_current_value(v):g}" if v is not None else "")
        except Exception:
            val = ""
        return f"{kind} {name}" + (f"（现在：{val}）" if val else "")
    return f"{mark}{kind} {name}".rstrip()


def read(pid, title):
    global last
    desk = Atspi.get_desktop(0)
    frames = []
    for i in range(desk.get_child_count()):
        app = desk.get_child_at_index(i)
        try:
            if app is None or (pid and app.get_process_id() != pid):
                continue
            for j in range(app.get_child_count()):
                f = app.get_child_at_index(j)
                if f is not None:
                    frames.append((app, f))
        except Exception:
            continue
    if not frames:
        return {"ok": False, "why": "noapp"}
    t = (title or "").strip().lower()

    def score(pair):
        nm = (pair[1].get_name() or "").lower()
        st = states(pair[1])
        return (bool(t) and (nm == t), bool(t) and (t in nm or nm in t and bool(nm)), bool(st and st.contains(Atspi.StateType.ACTIVE)))
    app, frame = max(frames, key=score)
    lines, found, t0, seen = [], [], time.time(), [0]
    prev = [""]

    def say(s):
        if s and s != prev[0]:
            lines.append(s)
            prev[0] = s

    def walk(o, depth):
        if depth > MAX_DEPTH or seen[0] > MAX_NODES or len(lines) >= MAX_LINES or time.time() - t0 > MAX_SECONDS:
            return
        seen[0] += 1
        try:
            role = o.get_role()
            st = states(o)
        except Exception:
            return
        if depth and st is not None and not st.contains(Atspi.StateType.SHOWING):
            return
        editable = st is not None and st.contains(Atspi.StateType.EDITABLE)
        if role in CLICK or role == R.ENTRY or role == R.PASSWORD_TEXT or (role == R.TEXT and editable):
            d = describe(o, role)
            if d.split(" ", 1)[-1].strip() or role in (R.ENTRY, R.TEXT, R.PASSWORD_TEXT, R.COMBO_BOX):
                found.append(o)
                say(f"[{len(found)}] {d}")
            if role not in (R.MENU, R.COMBO_BOX, R.PAGE_TAB):
                return
        elif role in ITEM:
            sel = st is not None and (st.contains(Atspi.StateType.SELECTABLE) or st.contains(Atspi.StateType.FOCUSABLE))
            nm = clip(o.get_name()) or text_of(o)
            if nm and sel:
                found.append(o)
                say(f"[{len(found)}] {describe(o, role)}")
                return
            if nm:
                say(nm)
        elif role in TEXT:
            nm = clip(o.get_name(), 300) or text_of(o, 300)
            if nm:
                say(("# " if role == R.HEADING else "") + nm)
            if role in (R.LABEL, R.STATIC, R.HEADING):
                return
        try:
            n = min(o.get_child_count(), MAX_KIDS)
        except Exception:
            return
        for k in range(n):
            try:
                c = o.get_child_at_index(k)
            except Exception:
                c = None
            if c is not None:
                walk(c, depth + 1)

    walk(frame, 0)
    last = found
    return {"ok": True, "app": app.get_name() or "", "frame": frame.get_name() or "", "text": "\n".join(lines), "n": len(found),
            "cut": seen[0] > MAX_NODES or len(lines) >= MAX_LINES or time.time() - t0 > MAX_SECONDS, "nodes": seen[0]}


def pick(i):
    try:
        o = last[int(i) - 1]
        if int(i) < 1:
            raise IndexError
        o.get_role()   # 元素已经没了会抛异常
        return o
    except Exception:
        return None


def info(o):
    role = o.get_role()
    d = {"label": clip(o.get_name() or o.get_description()) or text_of(o), "password": role == R.PASSWORD_TEXT,
         "entry": role in (R.ENTRY, R.TEXT, R.PASSWORD_TEXT), "kind": KIND.get(role, "按钮")}
    try:
        e = o.get_extents(Atspi.CoordType.WINDOW)
        d["box"] = [e.x, e.y, e.width, e.height]
    except Exception:
        d["box"] = None
    return d


def act(i, dry=False):
    o = pick(i)
    if o is None:
        return {"ok": False, "why": "gone"}
    d = info(o)
    if dry:
        return {"ok": True, **d}
    try:
        a = o.get_action_iface()
        if a is not None and Atspi.Action.get_n_actions(a) > 0:
            return {"ok": True, "done": bool(Atspi.Action.do_action(a, 0)), **d}
    except Exception as e:
        d["err"] = str(e)[:100]
    try:   # 列表里的一行：没有"动作"就选中它
        p = o.get_parent()
        s = p.get_selection_iface() if p is not None else None
        if s is not None:
            return {"ok": True, "done": bool(Atspi.Selection.select_child(s, o.get_index_in_parent())), **d}
    except Exception:
        pass
    return {"ok": True, "done": False, **d}


def type_(i, text):
    o = pick(i)
    if o is None:
        return {"ok": False, "why": "gone"}
    d = info(o)
    if d["password"]:
        return {"ok": False, "why": "password", **d}
    if not d["entry"]:
        return {"ok": False, "why": "notentry", **d}
    done = focused = False
    try:
        e = o.get_editable_text_iface()
        if e is not None:
            done = bool(Atspi.EditableText.set_text_contents(e, text))
            if done and text and text_of(o, len(text) + 5) == "":   # 有的程序说成功了其实没填进去
                done = False
    except Exception as ex:
        d["err"] = str(ex)[:100]
    try:
        c = o.get_component_iface()
        focused = bool(c is not None and Atspi.Component.grab_focus(c))
    except Exception:
        pass
    return {"ok": True, "done": done, "focused": focused, **d}


def apps():
    desk, out = Atspi.get_desktop(0), []
    for i in range(desk.get_child_count()):
        a = desk.get_child_at_index(i)
        try:
            out.append({"name": a.get_name(), "pid": a.get_process_id(), "windows": a.get_child_count()})
        except Exception:
            pass
    return {"ok": True, "apps": out}


def main():
    for line in sys.stdin:
        try:
            q = json.loads(line)
            c = q.get("cmd")
            r = (apps() if c == "apps" else read(q.get("pid") or 0, q.get("title") or "") if c == "read"
                 else act(q.get("id"), bool(q.get("dry"))) if c == "act" else type_(q.get("id"), str(q.get("text") or "")) if c == "type"
                 else {"ok": False, "why": "badcmd"})
        except Exception as e:
            r = {"ok": False, "why": "error", "err": f"{type(e).__name__}: {e}"[:200]}
        sys.stdout.write(json.dumps(r, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
