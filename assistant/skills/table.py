"""她自己建的记录表（工具 table）：体重、吃药、读书、打卡……一张表一个 CSV，存在数据目录的 tables/（会跟着异地备份走）。

为什么要有：对方要"帮我记着点什么"的新需求，以前得改代码加工具（账本就是这么加的）。现在她自己建表、定列，
记一条、查、筛选、汇总、改都不用确认（只是数据，不运行任何代码）；删一条、删整张表才确认（在 brain 里）。
汇总由代码算（不让模型心算）。记账仍然用 ledger（收支、报销那套专门的规则），这里不建账本。

每张表的列：id、日期（不写就是今天）、她定的列……、记于（什么时候记的）。第一次用到的列名自动加一列（最多 MAX_COLS 列）。
表的用途写在 tables/index.json；删掉的表挪到 tables/_deleted/，不真删。
"""
import datetime as dt
import json
import re
import threading
from decimal import Decimal, InvalidOperation

from config import DATA
from skills import ledger as LG

DIR = DATA / "tables"
FIXED = ["id", "日期"]
TAIL = ["记于"]
MAX_COLS = 20
MAX_TABLES = 50
ACTIONS = ("create", "tables", "add", "list", "sum", "fix", "delete", "drop")
NAME_RE = re.compile(r"^[\w-]{1,20}$")
LEDGER_NAMES = {"账本", "记账", "账单", "ledger", "花销", "开销", "支出", "收支"}
NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
_lock = threading.Lock()


def _index() -> dict:
    try:
        d = json.loads((DIR / "index.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_index(d: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = DIR / "index.json.tmp"
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(DIR / "index.json")


def _path(name: str):
    return DIR / f"{name}.csv"


def _name(args: dict, must_exist: bool = True) -> str:
    name = LG._clean(args.get("name"))
    if not NAME_RE.match(name):
        raise ValueError(f"表名「{name}」不行（1–20 个字，只用中文、字母、数字、短横线）")
    if must_exist and not _path(name).exists():
        have = "、".join(sorted(_index())) or "还没有表"
        raise ValueError(f"没有「{name}」这张表（现有：{have}；要新建用 create）")
    return name


def _load(name: str) -> tuple[list[dict], list[str]]:
    import csv
    with open(_path(name), encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        rows = [{k: (v or "") for k, v in r.items() if k} for r in rd if r.get("id")]
        cols = [c for c in (rd.fieldnames or []) if c and c not in FIXED + TAIL]
    return rows, cols


def _save(name: str, rows: list[dict], cols: list[str]) -> None:
    import csv
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = _path(name).with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, FIXED + cols + TAIL, extrasaction="ignore", restval="")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(_path(name))


def _col(c) -> str:
    c = LG._clean(c)
    if not c or len(c) > 12 or "," in c or c in FIXED + TAIL:
        raise ValueError(f"列名「{c}」不行（1–12 个字，不带逗号，不能叫 id / 日期 / 记于）")
    return c


def _values(raw, cols: list[str]) -> tuple[dict, list[str]]:
    """values（列名 → 值）；新列名加进 cols。返回 (值, 新加的列)。"""
    if not raw:
        return {}, []
    if not isinstance(raw, dict):
        raise ValueError("values 要写成 {列名: 值}")
    out, new = {}, []
    for k, v in raw.items():
        k = _col(k)
        if k not in cols:
            if len(cols) >= MAX_COLS:
                raise ValueError(f"这张表已经有 {MAX_COLS} 列了，用现有的列（{'、'.join(cols)}）")
            cols.append(k)
            new.append(k)
        out[k] = LG._clean(v)
    return out, new


def _num(v: str) -> Decimal | None:
    m = NUM_RE.search(v.replace(",", "")) if v else None
    if not m:
        return None
    try:
        return Decimal(m.group())
    except InvalidOperation:
        return None


def _line(r: dict, cols: list[str]) -> str:
    vals = "，".join(f"{c}：{r[c]}" for c in cols if r.get(c))
    return f"#{r['id']} {r['日期']} {vals or '（空）'}"


def _ids(v) -> list[str]:
    return LG._ids(v)


def _pick(rows, cols, args, today):
    args = dict(args)
    if not (args.get("month") or args.get("from") or args.get("to")):
        args["month"] = "全部"
    a, b, label = LG._range(args, today)
    where = args.get("where") or {}
    if not isinstance(where, dict):
        raise ValueError("where 要写成 {列名: 值}")
    where = {LG._clean(k): LG._clean(v) for k, v in where.items()}
    for k in where:
        if k not in cols and k not in FIXED:
            raise ValueError(f"没有「{k}」这一列（有：{'、'.join(cols)}）")
    out = [r for r in rows if a.isoformat() <= r["日期"] <= b.isoformat()
           and all(r.get(k, "") == ("" if v == LG.EMPTY else v) for k, v in where.items())]
    return out, label + "".join(f"「{k}：{v or LG.EMPTY}」" for k, v in where.items())


def describe(args: dict) -> str:
    """删之前给对方确认的话。"""
    name = LG._clean(args.get("name"))
    if args.get("action") == "drop":
        n = len(_load(name)[0]) if NAME_RE.match(name) and _path(name).exists() else 0
        return f"删掉整张表「{name}」（{n} 条记录）"
    try:
        rows, cols = _load(name)
    except (OSError, ValueError):
        return f"删掉表「{name}」里的第 {args.get('id')} 条"
    hit = [r for r in rows if r["id"] in _ids(args.get("id"))]
    return f"从表「{name}」里删掉：" + "；".join(_line(r, cols) for r in hit) if hit else f"删掉表「{name}」里的第 {args.get('id')} 条"


def overview() -> str:
    """放进 system 会变的那一块：她建过哪些表（一张一行）。"""
    idx = _index()
    lines = []
    for name in sorted(idx):
        if not _path(name).exists():
            continue
        try:
            rows, cols = _load(name)
        except (OSError, ValueError):
            continue
        last = max((r["日期"] for r in rows), default="")
        lines.append(f"- {name}：{idx[name].get('desc', '')}（列：{'、'.join(cols) or '无'}；{len(rows)} 条" + (f"，最近 {last}）" if last else "）"))
    return "\n".join(lines)


def tool(args: dict, today: dt.date | None = None) -> str:
    act = str(args.get("action") or "")
    if act not in ACTIONS:
        return f"没做成：action 只能是 {' / '.join(ACTIONS)}"
    try:
        with _lock:
            return _do(act, args, today)
    except ValueError as e:
        return f"没做成：{e}"
    except OSError as e:
        return f"没做成：读写表格出错（{e}）"


def _do(act: str, args: dict, today) -> str:
    """按动作分派。建表、删表只看名字；别的动作先读出那张表。"""
    idx = _index()
    if act == "tables":
        return overview() or "还没有建过表。"
    if act == "create":
        return _create(args, idx)
    if act == "drop":
        return _drop(args, idx)
    name = _name(args)
    rows, cols = _load(name)
    if act == "add":
        return _add(name, rows, cols, args, idx, today)
    if act in ("fix", "delete"):
        return _change(act, name, rows, cols, args, today)
    picked, label = _pick(rows, cols, args, today)
    if not picked:
        return f"「{name}」{label}没有记录。（列：{'、'.join(cols)}）"
    picked.sort(key=lambda r: (r["日期"], int(r["id"]) if r["id"].isdigit() else 0))
    if act == "list":
        more = f"（共 {len(picked)} 条，只列最近 50 条）\n" if len(picked) > 50 else ""
        return f"「{name}」{label}：\n" + more + "\n".join(_line(r, cols) for r in picked[-50:])
    return _stats(name, cols, picked, label, args)


def _create(args: dict, idx: dict) -> str:
    name = _name(args, must_exist=False)
    if name.lower() in LEDGER_NAMES:
        raise ValueError("记账用 ledger 工具（收支、报销都在那里），不用另建表")
    if _path(name).exists():
        rows, cols = _load(name)
        return f"「{name}」已经有了（列：{'、'.join(cols)}；{len(rows)} 条），直接 add 就行。"
    if len(idx) >= MAX_TABLES:
        raise ValueError(f"表已经有 {MAX_TABLES} 张了，先用现有的")
    raw = args.get("columns") or []
    if not isinstance(raw, list) or not raw:
        raise ValueError("columns 要给列名的列表（日期会自动有，不用写）")
    cols = []
    for c in raw:
        c = _col(c)
        if c not in cols:
            cols.append(c)
    if len(cols) > MAX_COLS:
        raise ValueError(f"最多 {MAX_COLS} 列")
    _save(name, [], cols)
    idx[name] = {"desc": LG._clean(args.get("description")) or name, "created": dt.date.today().isoformat()}
    _save_index(idx)
    return f"建好了表「{name}」：日期、{'、'.join(cols)}。"


def _drop(args: dict, idx: dict) -> str:
    name = _name(args)
    trash = DIR / "_deleted"
    trash.mkdir(parents=True, exist_ok=True)
    _path(name).replace(trash / f"{name}-{dt.datetime.now():%Y%m%d-%H%M%S}.csv")
    idx.pop(name, None)
    _save_index(idx)
    return f"删掉了表「{name}」（挪到了 tables/_deleted/，要找回还在）。"


def _add(name: str, rows: list, cols: list, args: dict, idx: dict, today) -> str:
    vals, new = _values(args.get("values"), cols)
    if not any(vals.values()):
        raise ValueError("values 里至少要有一列有值")
    r = {"id": str(max((int(x["id"]) for x in rows if x["id"].isdigit()), default=0) + 1),
         "日期": LG._date(args.get("date"), today).isoformat(), **vals,
         "记于": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
    rows.append(r)
    _save(name, rows, cols)
    if name not in idx:   # 对方手动放进来的表
        idx[name] = {"desc": name, "created": dt.date.today().isoformat()}
        _save_index(idx)
    note = f"（新加了一列：{'、'.join(new)}）" if new else ""
    return f"记下了（{name}）：{_line(r, cols)}{note}"


def _change(act: str, name: str, rows: list, cols: list, args: dict, today) -> str:
    """fix / delete：按编号改或删（删记录要确认，确认在 tool 外面做）。"""
    want = _ids(args.get("id"))
    hit = [r for r in rows if r["id"] in want]
    if not want or len(hit) < len(set(want)):
        raise ValueError(f"「{name}」里没有第 {args.get('id')} 条（先 list 看编号）")
    if act == "delete":
        _save(name, [r for r in rows if r not in hit], cols)
        return "删掉了：" + "；".join(_line(r, cols) for r in hit)
    vals, new = _values(args.get("values"), cols)
    for r in hit:
        if args.get("date"):
            r["日期"] = LG._date(args["date"], today).isoformat()
        r.update(vals)
    _save(name, rows, cols)
    return "改好了：\n" + "\n".join(_line(r, cols) for r in hit)


def _stats(name: str, cols: list, picked: list, label: str, args: dict) -> str:
    """sum：条数、按某列分组计数；给了 column 就算合计、平均、最小、最大（代码算，不让模型算）。"""
    col = LG._clean(args.get("column"))
    by = LG._clean(args.get("by"))
    for c in (col, by):
        if c and c not in cols and c != "日期":
            raise ValueError(f"没有「{c}」这一列（有：{'、'.join(cols)}）")
    head = f"「{name}」{label}：共 {len(picked)} 条"
    if not col:
        if not by:
            return head + "。"
        groups: dict = {}
        for r in picked:
            g = r.get(by) or LG.EMPTY
            groups[g] = groups.get(g, 0) + 1
        return head + f"。按{by}：" + "；".join(f"{k} {v} 条" for k, v in sorted(groups.items(), key=lambda kv: -kv[1]))
    nums = [(r, _num(r.get(col, ""))) for r in picked]
    nums = [(r, n) for r, n in nums if n is not None]
    if not nums:
        return head + f"，「{col}」这一列没有数字。"
    vs = [n for _, n in nums]
    q = Decimal("0.01")
    out = [head + f"；「{col}」有数字的 {len(vs)} 条：合计 {LG._yuan(sum(vs))}，平均 {LG._yuan((sum(vs) / len(vs)).quantize(q))}，"
           f"最小 {LG._yuan(min(vs))}，最大 {LG._yuan(max(vs))}；第一条 {nums[0][0]['日期']} {LG._yuan(vs[0])}，"
           f"最近一条 {nums[-1][0]['日期']} {LG._yuan(vs[-1])}。"]
    if by:
        groups = {}
        for r, n in nums:
            g = r.get(by) or LG.EMPTY
            s, k = groups.get(g, (Decimal(0), 0))
            groups[g] = (s + n, k + 1)
        out.append(f"按{by}：" + "；".join(f"{g} 合计 {LG._yuan(s)}（{k} 条）" for g, (s, k) in sorted(groups.items(), key=lambda kv: -kv[1][0])))
    return "\n".join(out)
