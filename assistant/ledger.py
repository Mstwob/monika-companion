"""对方的账本（工具 ledger）：一笔一行，存在数据目录的 ledger.csv（会跟着异地备份走）。

为什么要有：以前要记账只能写进记忆（一条一个文件，没法汇总）或者 run_shell 往文件里追加（每笔都弹确认、文件位置每次可能不一样）。
现在固定一个文件、固定几列，记一笔不确认，删一笔才确认（在 brain 里），汇总由代码算（不让模型心算）。
CSV 用 utf-8-sig 写，LibreOffice / Excel 直接打开不乱码；对方也可以自己改这个文件。

自定义栏目：固定的几列以外，她可以用 fields 给一笔加任意栏目（比如「报销：待报销」「支付：信用卡」「项目：搬家」），
第一次用到的栏目名自动成为新的一列（最多 MAX_EXTRA 列）；list / sum 可以用 where 按任意栏目筛，sum 可以用 by 按任意栏目分组。
这样对方要新的记法（报销、按项目记、按付款方式记），她自己就能做，不用改代码。
"""
import csv
import datetime as dt
import threading
from decimal import Decimal, InvalidOperation

from config import DATA

FILE = DATA / "ledger.csv"
COLS = ["id", "日期", "收支", "金额", "类别", "备注", "记于"]
KINDS = {"支出": "支出", "收入": "收入", "expense": "支出", "income": "收入"}
ACTIONS = ("add", "list", "sum", "fix", "delete")
MAX_EXTRA = 8      # 自定义栏目最多这么多列
NAME_LEN, VALUE_LEN = 10, 40
EMPTY = "（没填）"
_lock = threading.Lock()


def _load() -> tuple[list[dict], list[str]]:
    """返回 (各笔, 自定义栏目名)。"""
    try:
        with open(FILE, encoding="utf-8-sig", newline="") as f:
            rd = csv.DictReader(f)
            rows = [r for r in rd if r.get("id")]
            extra = [c for c in (rd.fieldnames or []) if c and c not in COLS]
    except OSError:
        return [], []
    for r in rows:
        for k in list(r):
            r[k] = r[k] or ""   # 手改过的文件可能少列（值是 None）
    return rows, extra


def _save(rows: list[dict], extra: list[str]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, COLS + extra, extrasaction="ignore", restval="")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(FILE)


def _clean(v) -> str:
    return str(v if v is not None else "").strip().replace("\n", " ").replace("\r", " ")[:VALUE_LEN]


def _fields(raw, extra: list[str]) -> dict:
    """检查 fields（自定义栏目 → 值），新栏目名加进 extra。"""
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("fields 要写成 {栏目名: 值}")
    out = {}
    for k, v in raw.items():
        k = _clean(k)
        if not k or len(k) > NAME_LEN or "," in k:
            raise ValueError(f"栏目名「{k}」不行（1–{NAME_LEN} 个字，不带逗号）")
        if k in COLS:
            raise ValueError(f"「{k}」是固定的列，用 amount / kind / category / note / date 改")
        if k not in extra:
            if len(extra) >= MAX_EXTRA:
                raise ValueError(f"自定义栏目已经有 {MAX_EXTRA} 个了（{'、'.join(extra)}），用现有的")
            extra.append(k)
        out[k] = _clean(v)
    return out


def _date(s, today: dt.date | None = None) -> dt.date:
    today = today or dt.date.today()
    s = str(s or "").strip()
    rel = {"": 0, "今天": 0, "昨天": 1, "前天": 2, "大前天": 3}
    if s in rel:
        return today - dt.timedelta(days=rel[s])
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"日期看不懂：{s}（写 YYYY-MM-DD，或 今天/昨天/前天）") from None


def _amount(v) -> Decimal:
    try:
        a = Decimal(str(v).replace(",", "").replace("元", "").strip())
    except InvalidOperation:
        raise ValueError(f"金额看不懂：{v}") from None
    if not a.is_finite() or a <= 0:
        raise ValueError("金额要是正数（收入还是支出用 kind 说）")
    return a.quantize(Decimal("0.01"))


def _range(args: dict, today: dt.date | None = None) -> tuple[dt.date, dt.date, str]:
    """从 month（YYYY-MM / 本月 / 上月 / 全部）或 from/to 得出日期范围；都没给就是本月。"""
    today = today or dt.date.today()
    if args.get("from") or args.get("to"):
        a = _date(args.get("from") or "1970-01-01", today)
        b = _date(args.get("to") or today.isoformat(), today)
        return a, b, f"{a} 到 {b}"
    m = str(args.get("month") or "本月").strip()
    if m in ("全部", "所有", "all"):
        return dt.date(1970, 1, 1), dt.date(9999, 12, 31), "所有"
    first = today.replace(day=1)
    if m == "本月":
        start = first
    elif m == "上月":
        start = (first - dt.timedelta(days=1)).replace(day=1)
    else:
        try:
            start = dt.date.fromisoformat(m + "-01")
        except ValueError:
            raise ValueError(f"月份看不懂：{m}（写 YYYY-MM，或 本月/上月/全部）") from None
    end = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    return start, end, f"{start:%Y 年 %-m 月}"


def _pick(rows, args, today=None):
    a, b, label = _range(args, today)
    where = dict(args.get("where") or {})
    if args.get("category"):
        where["类别"] = args["category"]
    if not isinstance(where, dict):
        raise ValueError("where 要写成 {栏目名: 值}")
    where = {_clean(k): _clean(v) for k, v in where.items()}
    out = [r for r in rows if a.isoformat() <= r["日期"] <= b.isoformat()
           and all(r.get(k, "") == ("" if v == EMPTY else v) for k, v in where.items())]
    return out, label + "".join(f"「{k}：{v or EMPTY}」" for k, v in where.items())


def _yuan(d: Decimal) -> str:
    return f"{d:.2f}".rstrip("0").rstrip(".")


def _line(r: dict, extra: list[str] = ()) -> str:
    note = f"，{r['备注']}" if r.get("备注") else ""
    more = "".join(f" ｜{k}：{r[k]}" for k in extra if r.get(k))
    return f"#{r['id']} {r['日期']} {r['收支']} {_yuan(Decimal(r['金额']))} 元 [{r['类别']}]{note}{more}"


def _ids(v) -> list[str]:
    vs = v if isinstance(v, list) else [v]
    return [str(int(x)) for x in vs if str(x).strip().lstrip("#").isdigit()] if vs else []


def describe(args: dict) -> str:
    """删之前给对方确认的话。"""
    rows, extra = _load()
    want = _ids(args.get("id"))
    hit = [r for r in rows if r["id"] in want]
    return "从账本里删掉：" + "；".join(_line(r, extra) for r in hit) if hit else f"从账本里删掉第 {args.get('id')} 笔"


def tool(args: dict, today: dt.date | None = None) -> str:
    act = str(args.get("action") or "")
    if act not in ACTIONS:
        return f"没做成：action 只能是 {' / '.join(ACTIONS)}"
    try:
        with _lock:
            return _do(act, args, today)
    except ValueError as e:
        return f"没做成：{e}"


def _do(act: str, args: dict, today) -> str:
    rows, extra = _load()
    if act == "add":
        kind = KINDS.get(str(args.get("kind") or "支出"))
        if not kind:
            raise ValueError("kind 只能是 支出 / 收入")
        r = {"id": str(max((int(x["id"]) for x in rows if x["id"].isdigit()), default=0) + 1),
             "日期": _date(args.get("date"), today).isoformat(), "收支": kind, "金额": str(_amount(args.get("amount"))),
             "类别": _clean(args.get("category")) or "其他", "备注": _clean(args.get("note")),
             "记于": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
        r.update(_fields(args.get("fields"), extra))
        rows.append(r)
        _save(rows, extra)
        return f"记下了：{_line(r, extra)}"
    if act in ("fix", "delete"):
        want = _ids(args.get("id"))
        hit = [r for r in rows if r["id"] in want]
        if not want or len(hit) < len(set(want)):
            raise ValueError(f"没有第 {args.get('id')} 笔（先 list 看编号）")
        if act == "delete":
            rows = [r for r in rows if r not in hit]
            _save(rows, extra)
            return "删掉了：" + "；".join(_line(r, extra) for r in hit)
        fields = _fields(args.get("fields"), extra)
        for r in hit:
            if args.get("amount") is not None:
                r["金额"] = str(_amount(args["amount"]))
            if args.get("date"):
                r["日期"] = _date(args["date"], today).isoformat()
            if args.get("kind"):
                r["收支"] = KINDS.get(str(args["kind"])) or r["收支"]
            if args.get("category"):
                r["类别"] = _clean(args["category"])
            if args.get("note") is not None:
                r["备注"] = _clean(args["note"])
            r.update(fields)
        _save(rows, extra)
        return "改好了：\n" + "\n".join(_line(r, extra) for r in hit)
    picked, label = _pick(rows, args, today)
    if not picked:
        cols = f"（现有的自定义栏目：{'、'.join(extra)}）" if extra else ""
        return f"{label}没有记账。{cols}"
    if act == "list":
        picked.sort(key=lambda r: (r["日期"], int(r["id"]) if r["id"].isdigit() else 0))
        more = f"（共 {len(picked)} 笔，只列最近 50 笔）\n" if len(picked) > 50 else ""
        return f"{label}的账：\n" + more + "\n".join(_line(r, extra) for r in picked[-50:])
    by = _clean(args.get("by")) or "类别"
    if by not in COLS and by not in extra:
        raise ValueError(f"没有「{by}」这个栏目（有：{'、'.join(COLS[1:6] + extra)}）")
    out, inc, groups = Decimal(0), Decimal(0), {}
    for r in picked:
        a = Decimal(r["金额"])
        if r["收支"] == "收入":
            inc += a
        else:
            out += a
            g = r.get(by) or EMPTY
            groups[g] = groups.get(g, Decimal(0)) + a
    lines = [f"{label}：支出 {_yuan(out)} 元，收入 {_yuan(inc)} 元，共 {len(picked)} 笔。"]
    if groups:
        lines.append(f"支出按{by}：" + "；".join(f"{k} {_yuan(v)}" for k, v in sorted(groups.items(), key=lambda kv: -kv[1])))
    return "\n".join(lines)
