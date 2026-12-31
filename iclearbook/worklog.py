"""작업일지: 직원이 프로그램 안에서 바로 쓰는 생산 작업일지와 그 기준 목록.

- 기준 목록(work_options): 장비 → 호기 → 프로파일, 장비 → 원자재, 원단, 단위, 프레스 호기.
  직원은 목록에서 고르기만 해서 이름이 어긋나지 않는다 (재고 관리의 전제).
- 직원이 입력한 작업은 work_logs 에 source_file='프로그램' 으로 들어가 거래명세서·작업 목록에 그대로 이어진다.
- 원단은 직원이 목록에 없는 이름을 새로 넣을 수 있지만 '확인 필요' 로 남고, 관리자가 기존 이름으로 합치거나 확정한다.
"""
import datetime as dt
import sqlite3
import uuid
import difflib
import io
import re

import openpyxl

from . import sheetform

PROGRAM_SOURCE = "프로그램"
SEP = "|"  # 프로파일의 부모 = 장비|호기

KINDS = {
    "equipment": "장비",
    "machine": "호기",
    "profile": "프로파일",
    "material": "원자재",
    "fabric": "원단",
    "unit": "단위",
    "press_machine": "프레스 호기",
}
SKIP_VALUES = {"", "-", "추가", "추가할것"}

# 회사 작업일지 '기준정보_지우지말것' 시트(2026년 11월)에서 옮긴 처음 값. 관리자 화면에서 고칠 수 있다.
DEFAULT_OPTIONS = {
    "equipment": ["엡손_승화", "신장비_승화", "엡손_솔벤", "라텍스", "옵셋"],
    "machine": {
        "엡손_승화": ["1호", "2호", "3호", "4호"],
        "신장비_승화": ["1호", "2호"],
        "엡손_솔벤": ["1호", "2호"],
        "라텍스": ["1호"],
        "옵셋": ["UVDTF", "DTF"],
    },
    "profile": {
        "엡손_승화|1호": ["2P RGB_230%", "3P RGB_230%", "4P RGB_230%", "2P RGB_260%", "3P RGB_260%", "4P RGB_260%"],
        "엡손_승화|2호": ["2P RGB_230%", "3P RGB_230%", "4P RGB_230%", "2P RGB_260%", "3P RGB_260%", "4P RGB_260%"],
        "엡손_승화|3호": ["2P RGB_230%", "3P RGB_230%", "4P RGB_230%", "2P RGB_260%", "3P RGB_260%", "4P RGB_260%",
                       "4P RGB 230% HQ"],
        "엡손_승화|4호": ["2P RGB_230%", "3P RGB_230%", "4P RGB_230%", "2P RGB_260%", "3P RGB_260%", "4P RGB_260%",
                       "4P RGB 230% HQ"],
        "신장비_승화|1호": ["508x1200_230%", "600x1200_230%"],
        "신장비_승화|2호": ["720x1200_230%", "720x1200_230%수정3", "720x1200_240%", "720x600_1.5p 290%",
                        "720x600_1.5p 320%"],
        "엡손_솔벤|1호": ["Solvent_6P 200%", "Solvent_6P 240%", "Solvent_6P 150%", "Solvent_6P 100%",
                      "Solvent_12P 240%", "필름_6P", "필름_8P", "Solvent_8P 240%", "Solvent_8P 220%",
                      "Solvent_6P 260%까미", "Solvent_8P 260%까미"],
        "엡손_솔벤|2호": ["Solvent_6P 250%", "Solvent_6P 240%", "Solvent_6P 200%", "Solvent_6P 150%",
                      "Solvent_12P 240%", "필름_6P", "필름_8P", "Solvent_8P 280%까미", "Solvent_8P 220%",
                      "베너_4P 100%", "Solvent_8P 350%"],
        "라텍스|1호": ["6pass 800w", "6pass 570", "8pass"],
        "옵셋|UVDTF": ["6pass", "8pass"],
        "옵셋|DTF": ["6pass", "8pass"],
    },
    "material": {
        "엡손_승화": ["윈텍_70g", "윈텍_70g_스티키", "무림_85g_스티키", "한솔_70g", "윈텍_90g_스티키",
                   "한솔_85g_스티키", "윈텍_110g_스티키"],
        "신장비_승화": ["한솔_58g", "윈텍_70g", "한솔_38g"],
        "엡손_솔벤": ["PU_0.75T", "PU_1.0T", "타포린", "전필름지", "색상 캔버스", "폴리 타포린", "반투명PVC",
                   "까미 전사지(캔버스,면)"],
        "라텍스": ["PU_0.75T", "PU_1.0T", "리유저블", "에코백_코팅", "옥스포드9638", "타이벡", "옥스포드 10S",
                "10수2:2 켄버스", "타포린", "10수2:2 옥스포드"],
        "옵셋": ["화이트", "투명"],
    },
    "unit": ["야드", "미터", "장", "벌", "개"],
    "press_machine": ["1호", "평판대"],
}
DEFAULT_TEMPERATURE = "206"


# ---------- 기준 목록 ----------

def seed_defaults(db):
    """기준 목록이 비어 있을 때만 처음 값을 넣는다."""
    if db.execute("SELECT 1 FROM work_options LIMIT 1").fetchone():
        return False
    save_options(db, DEFAULT_OPTIONS)
    return True


def save_options(db, options):
    """{"equipment": [...], "machine": {부모: [...]}, ...} 모양을 목록에 더한다 (이미 있는 값은 그대로)."""
    added = 0
    for kind, values in options.items():
        groups = values.items() if isinstance(values, dict) else [("", values)]
        for parent, items in groups:
            for value in items:
                added += add_option(db, kind, value, parent)
    db.commit()
    return added


def add_option(db, kind, value, parent="", status="", client_id=None):
    value = clean(value)
    if kind not in KINDS or value in SKIP_VALUES:
        return 0
    if db.execute("SELECT 1 FROM work_options WHERE kind = ? AND parent = ? AND value = ?",
                  (kind, parent, value)).fetchone():
        return 0
    order = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM work_options WHERE kind = ? AND parent = ?",
                       (kind, parent)).fetchone()[0]
    db.execute("INSERT INTO work_options (kind, parent, value, sort_order, status, client_id) VALUES (?, ?, ?, ?, ?, ?)",
               (kind, parent, value, order, status, client_id))
    return 1


def clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def options(db, include_pending=True):
    """화면에 넘길 목록: {"equipment": [...], "machine": {장비: [...]}, "profile": {장비|호기: [...]}, ...}"""
    out = {"equipment": [], "machine": {}, "profile": {}, "material": {}, "fabric": [], "unit": [],
           "press_machine": []}
    cond = "" if include_pending else "AND status = ''"
    for r in db.execute(f"SELECT * FROM work_options WHERE active = 1 {cond} ORDER BY kind, parent, sort_order, id"):
        target = out[r["kind"]]
        if isinstance(target, dict):
            target.setdefault(r["parent"], []).append(r["value"])
        else:
            target.append(r["value"])
    return out


def add_used_values(db, opts):
    """작업 기록(엑셀로 불러온 것 포함)에 실제로 쓰인 값도 목록에 붙인다. 기준 목록 뒤에, 많이 쓴 순."""
    def used(sql):
        return db.execute(sql + " ORDER BY COUNT(*) DESC").fetchall()

    def put(lst, v):
        if v and v not in lst:
            lst.append(v)

    for f in ("unit", "equipment", "press_machine", "fabric"):
        for r in used(f"SELECT {f} FROM work_logs WHERE COALESCE({f}, '') != '' GROUP BY {f}"):
            put(opts[f], r[0])
    for r in used("SELECT equipment, machine FROM work_logs WHERE COALESCE(equipment, '') != '' "
                  "AND COALESCE(machine, '') != '' GROUP BY equipment, machine"):
        put(opts["machine"].setdefault(r[0], []), r[1])
    for r in used("SELECT equipment, machine, profile FROM work_logs WHERE COALESCE(equipment, '') != '' "
                  "AND COALESCE(profile, '') != '' GROUP BY equipment, machine, profile"):
        put(opts["profile"].setdefault(f"{r[0]}|{r[1] or ''}", []), r[2])
    for r in used("SELECT equipment, material FROM work_logs WHERE COALESCE(equipment, '') != '' "
                  "AND COALESCE(material, '') != '' GROUP BY equipment, material"):
        put(opts["material"].setdefault(r[0], []), r[1])
    return opts


def used_names(db, base, fields):
    """기준 이름(직원·거래처) 뒤에 작업 기록에 쓰인 이름을 붙인다 (서버 PC엔 직원·거래처가 없을 수 있음)."""
    out = list(base)
    union = " UNION ALL ".join(f"SELECT {f} AS v FROM work_logs WHERE COALESCE({f}, '') != ''" for f in fields)
    for r in db.execute(f"SELECT v FROM ({union}) GROUP BY v ORDER BY COUNT(*) DESC, v"):
        v = r[0].strip()
        if v and v not in out:
            out.append(v)
    return out


def client_fabrics(db):
    """거래처별 원단 프리셋: 그 거래처 작업에 쓴 원단(많이 쓴 순) + 그 거래처 소유로 등록된 원단."""
    out = {}
    for r in db.execute(
            """SELECT client_name, fabric, COUNT(*) AS n FROM work_logs
               WHERE client_name != '' AND fabric != '' GROUP BY client_name, fabric ORDER BY n DESC, fabric"""):
        out.setdefault(r["client_name"], []).append(r["fabric"])
    for r in db.execute("""SELECT c.name, o.value FROM work_options o JOIN clients c ON c.id = o.client_id
                           WHERE o.kind = 'fabric' ORDER BY o.value"""):
        lst = out.setdefault(r["name"], [])
        if r["value"] not in lst:
            lst.append(r["value"])
    return out


def fabric_rows(db):
    """원단 목록 + 각 원단이 쓰인 작업 수, 소유 거래처 이름."""
    return db.execute(
        """SELECT o.*, c.name AS client_name,
                  (SELECT COUNT(*) FROM work_logs w WHERE w.fabric = o.value) AS used
           FROM work_options o LEFT JOIN clients c ON c.id = o.client_id
           WHERE o.kind = 'fabric' ORDER BY o.status DESC, o.value""").fetchall()


def unlisted_fabrics(db):
    """작업일지에 쓰였지만 원단 목록에 없는 이름 (예전 엑셀에서 불러온 것 등) + 비슷한 기준 이름 추천."""
    listed = [r["value"] for r in db.execute(
        "SELECT value FROM work_options WHERE kind = 'fabric' AND status = ''")]
    rows = db.execute(
        """SELECT fabric, COUNT(*) AS n, MAX(client_name) AS client FROM work_logs
           WHERE fabric != '' AND fabric NOT IN (SELECT value FROM work_options WHERE kind = 'fabric')
           GROUP BY fabric ORDER BY n DESC, fabric""").fetchall()
    out = []
    for r in rows:
        s = suggest(r["fabric"], listed)
        out.append({"name": r["fabric"], "n": r["n"], "client": r["client"] or "", "suggest": s,
                     "same": bool(s) and _key(s) == _key(r["fabric"])})  # 띄어쓰기만 다른 같은 이름
    return out


def _key(text):
    """비교용: 띄어쓰기·괄호 무시, 자주 쓰는 줄임말을 맞춘다 (벌집↔벌, 뒷면↔뒷)."""
    t = re.sub(r"[\s()\[\],]", "", text or "").lower()
    for a, b in (("벌집", "벌"), ("뒷면", "뒷"), ("3단", "삼단")):
        t = t.replace(a, b)
    return t


def suggest(name, listed):
    """목록에서 가장 비슷한 기준 이름 하나 (없으면 '')."""
    if not listed:
        return ""
    keys = {_key(v): v for v in listed}
    k = _key(name)
    if k in keys:
        return keys[k]
    best = difflib.get_close_matches(k, list(keys), n=1, cutoff=0.75)
    return keys[best[0]] if best else ""


def alias_of(db, kind, name):
    """관리자가 정리해 둔 새 이름(없으면 그대로)."""
    if not name:
        return name
    try:
        r = db.execute("SELECT new FROM name_alias WHERE kind = ? AND old = ?", (kind, clean(name))).fetchone()
    except sqlite3.Error:  # 표가 없는 예전 DB
        return name
    return r[0] if r else name


def set_alias(db, kind, old, new):
    """old 를 new 로 바꾸라고 기억한다. 예전에 old 로 가던 것도 new 로 (이어진 바꾸기를 한 번에)."""
    old, new = clean(old), clean(new)
    if not old or not new:
        return
    db.execute("DELETE FROM name_alias WHERE kind = ? AND old = ?", (kind, new))  # 거꾸로 가는 기억은 지움
    if old != new:
        db.execute("INSERT OR REPLACE INTO name_alias (kind, old, new) VALUES (?, ?, ?)", (kind, old, new))
    db.execute("UPDATE name_alias SET new = ? WHERE kind = ? AND new = ?", (new, kind, old))


def apply_aliases(db, row):
    """작업 한 건(dict)의 업체·원단 이름을 정리해 둔 이름으로 바꾼다."""
    if row.get("client_name"):
        row["client_name"] = alias_of(db, "client", row["client_name"])
    if row.get("fabric"):
        row["fabric"] = alias_of(db, "fabric", row["fabric"])
    return row


def merge_fabric(db, old, new):
    """원단 이름 old 를 new 로 합친다: 작업일지의 이름을 바꾸고 old 는 목록에서 뺀다."""
    old, new = clean(old), clean(new)
    if not old or not new:
        return 0
    if old == new:  # 예전 이름을 그대로 기준 이름으로 쓴다
        add_option(db, "fabric", new)
        db.execute("UPDATE work_options SET status = '' WHERE kind = 'fabric' AND value = ?", (new,))
        return 1
    add_option(db, "fabric", new)
    db.execute("UPDATE work_options SET status = '' WHERE kind = 'fabric' AND value = ?", (new,))
    set_alias(db, "fabric", old, new)  # 서버에서 다시 가져와도 되돌아가지 않게
    n = db.execute("UPDATE work_logs SET fabric = ? WHERE fabric = ?", (new, old)).rowcount
    db.execute("DELETE FROM work_options WHERE kind = 'fabric' AND value = ?", (old,))
    return n


def options_from_workbook(wb):
    """회사 작업일지 엑셀의 '이름 정의'(엡손_승화, 엡손_승화_1호, 엡손_승화_원자재 …)에서 기준 목록을 읽는다."""
    names = {}
    for name, dn in wb.defined_names.items():
        try:
            dests = list(dn.destinations)
        except Exception:  # 수식 등 범위가 아닌 이름
            continue
        values = []
        for sheet, ref in dests:
            if sheet not in wb.sheetnames:
                continue
            cells = wb[sheet][ref.replace("$", "")]
            if not isinstance(cells, tuple):
                cells = ((cells,),)
            for row in cells:
                for c in (row if isinstance(row, tuple) else (row,)):
                    v = clean(c.value)
                    if v not in SKIP_VALUES and v not in values:
                        values.append(v)
        names[name] = values
    equipments = [n for n in names if f"{n}_원자재" in names]
    out = {"equipment": equipments, "machine": {}, "profile": {}, "material": {}}
    for eq in equipments:
        machines = names.get(eq, [])
        out["machine"][eq] = machines
        out["material"][eq] = names.get(f"{eq}_원자재", [])
        for m in machines:
            if f"{eq}_{m}" in names:
                out["profile"][f"{eq}{SEP}{m}"] = names[f"{eq}_{m}"]
    return out


# ---------- 작업 ----------

WORK_FIELDS = ["work_date", "writer", "client_name", "job_name", "order_qty", "print_writer", "work_qty", "unit",
               "equipment", "machine", "profile", "material", "print_done", "print_note", "fabric",
               "press_machine", "temperature", "speed", "press_done", "press_note", "note", "folder"] + sheetform.CUSTOM


def parse_date(text, base=None):
    """'2026-12-03', '12/3', '12-03', '12월 3일', '3'(그달 3일), 엑셀 '2026.12.3' 등을 YYYY-MM-DD 로. 못 읽으면 None."""
    t = clean(text)
    if not t:
        return None
    base = base or dt.date.today()
    nums = [int(n) for n in re.findall(r"\d+", t)]
    if len(nums) == 1 and len(t.strip()) in (4, 6, 8) and t.strip().isdigit():
        s = t.strip()  # 1220 (월일), 261220 (연월일), 20261220
        nums = [int(s[:-4]) if len(s) > 4 else base.year, int(s[-4:-2]), int(s[-2:])]
    try:
        if len(nums) >= 3:
            y = nums[0] + (2000 if nums[0] < 100 else 0)
            return dt.date(y, nums[1], nums[2]).isoformat()
        if len(nums) == 2:
            return dt.date(base.year, nums[0], nums[1]).isoformat()
        if len(nums) == 1 and 1 <= nums[0] <= 31:
            return dt.date(base.year, base.month, nums[0]).isoformat()
    except ValueError:
        return None
    return None


QTY_DASH = ("-", "–", "—", "_")


def parse_qty(text):
    """작업량: '41.6', '1,200', '41.6+10'(엑셀 수식처럼 더하기) → 숫자. 빈 칸은 None, 못 읽으면 ValueError."""
    t = clean(text).replace(",", "").lstrip("=")
    if not t:
        return None
    if t in QTY_DASH:  # '-' = 수량은 다른 줄에 합쳐 적음 → 0 으로 저장(명세서에 안 들어가고, 발주량으로 추정도 안 함), 화면엔 '-'
        return 0.0
    if not re.fullmatch(r"[\d.+\-*/() ]+", t):
        raise ValueError(t)
    import ast
    import operator as op
    ops = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv, ast.USub: op.neg, ast.UAdd: op.pos}

    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in ops:
            return ops[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in ops:
            return ops[type(n.op)](ev(n.operand))
        raise ValueError(t)
    try:
        return round(float(ev(ast.parse(t, mode="eval").body)), 4)
    except (SyntaxError, ZeroDivisionError) as exc:
        raise ValueError(t) from exc


SAMPLE_WORDS = {"1", "o", "y", "v", "✓", "√", "샘플", "서비스", "테스트", "샘플·테스트", "예"}


def is_sample(text):
    return clean(text).lower() in SAMPLE_WORDS


def ledger_name(work_date, job_name):
    if work_date:
        d = dt.date.fromisoformat(work_date)
        return f"{d.month}/{d.day}-{job_name}"
    return job_name


def stage(w):
    """진행 단계: 접수 → 인쇄 완료 → 완료(프레스까지)."""
    if w["press_done"]:
        return "완료"
    if w["print_done"]:
        return "인쇄 완료"
    return "접수"


def in_statement(db, wid):
    return db.execute("SELECT 1 FROM statement_lines WHERE work_log_id = ? LIMIT 1", (wid,)).fetchone() is not None


def next_no(db):
    return db.execute("SELECT COALESCE(MAX(source_no), 0) + 1 FROM work_logs WHERE source_file = ?",
                      (PROGRAM_SOURCE,)).fetchone()[0]


def client_id_for(db, name):
    r = db.execute("SELECT id FROM clients WHERE name = ?", (name,)).fetchone()
    return r["id"] if r else None


class Conflict(ValueError):
    """고치는 사이에 다른 사람이 같은 작업을 먼저 저장함."""


def save_work(db, values, wid=None, who="", expect=None):
    """직원 입력을 저장하고 작업 id 를 돌려준다. 목록에 없는 원단은 '확인 필요' 로 목록에 더한다."""
    v = apply_aliases(db, {f: values.get(f) for f in WORK_FIELDS})
    v = sheetform.fill(db, v, wid)
    v["client_id"] = client_id_for(db, v["client_name"])
    v["ledger_name"] = ledger_name(v["work_date"], v["job_name"])
    v["sample"] = 1 if values.get("sample") else 0  # 샘플·테스트는 표시만 (명세서에는 들어가고 청구 여부를 확인)
    v["updated_by"] = who
    v["updated_at"] = dt.datetime.now().isoformat(timespec="milliseconds")
    if v["fabric"] and not db.execute(
            "SELECT 1 FROM work_options WHERE kind = 'fabric' AND value = ?", (v["fabric"],)).fetchone():
        add_option(db, "fabric", v["fabric"], status="확인 필요", client_id=v["client_id"])  # 그 거래처 원단으로 바로 추가
    cols = list(v)
    if wid:
        sql = f"UPDATE work_logs SET {', '.join(c + ' = :' + c for c in cols)} WHERE id = :id"
        if expect is not None:  # 읽었을 때와 같은 판일 때만 고친다 (동시에 저장해도 덮어쓰지 않게)
            sql += " AND COALESCE(updated_at, '') = :expect"
        if db.execute(sql, {**v, "id": wid, "expect": expect}).rowcount == 0 and expect is not None:
            db.rollback()
            raise Conflict(wid)
    else:
        v.update(source_file=PROGRAM_SOURCE, source_no=next_no(db), created_by=who, uid=uuid.uuid4().hex)
        cols = list(v)
        wid = db.execute(f"INSERT INTO work_logs ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                         v).lastrowid
    db.commit()
    return wid


# ---------- 엑셀 내보내기 (회사 작업일지와 같은 모양) ----------

EXPORT_HEADERS = [None, "No.", "장부\n입력", "일자", "작성자", "업체(원청)", "작업명", "장부 복사본", "발주량",
                  "작성자", "작업량", "단위", "장비", "호기", "프로파일", "원자재", "인쇄\n완료날짜", "프린트 특이사항",
                  "원단", "호기", "온도", "속도", "프레스\n완료날짜", "프레스 특이사항", "특이사항"]


def export_excel(rows, title):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "생산 작업 이력"
    notes = ["※ iClearBook 작업일지에서 내보낸 파일입니다. " + title,
             "※ 셈플 및 테스트는 빨간색으로 표시했습니다.",
             "※ 작업량에 따라 야드,미터,매,벌,개 입력",
             ""]
    for n in notes:
        ws.append([None, None, None, n])
    ws.append([None, None, None, "날짜", None, "디자인 파트", None, None, None, "프린트 파트", None, None, None, None,
               None, None, None, None, "프레스 파트"])
    ws.append(EXPORT_HEADERS)
    head_fill = PatternFill("solid", fgColor="DDE6F0")
    thin = Side(style="thin", color="B7C2CE")
    for c in ws[6][1:]:
        c.font = Font(bold=True)
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = Border(top=thin, bottom=thin, left=thin, right=thin)
    red = Font(color="C00000")
    for i, w in enumerate(rows, 1):
        def d(x):
            return dt.date.fromisoformat(x) if x else None
        sample = "sample" in w.keys() and w["sample"]
        ws.append([None, i, "샘플" if sample and not w["ledger_status"] else w["ledger_status"], d(w["work_date"]), w["writer"], w["client_name"], w["job_name"],
                   w["ledger_name"], w["order_qty"], w["print_writer"], w["work_qty"], w["unit"], w["equipment"],
                   w["machine"], w["profile"], w["material"], d(w["print_done"]), w["print_note"], w["fabric"],
                   w["press_machine"], _num_or_text(w["temperature"]), _num_or_text(w["speed"]), d(w["press_done"]),
                   w["press_note"], w["note"]])
        r = ws.max_row
        for col in (4, 17, 23):
            ws.cell(r, col).number_format = "yyyy-mm-dd"
        if w["ledger_status"] == "서비스" or sample:
            for c in ws[r][1:]:
                c.font = red
    widths = {"B": 5, "C": 7, "D": 11, "E": 8, "F": 16, "G": 26, "H": 30, "I": 14, "J": 8, "K": 8, "L": 6,
              "M": 12, "N": 7, "O": 18, "P": 16, "Q": 11, "R": 18, "S": 24, "T": 7, "U": 6, "V": 6, "W": 11,
              "X": 18, "Y": 18}
    for col, width in widths.items():
        ws.column_dimensions[col].width = width
    ws.row_dimensions[6].height = 30
    ws.freeze_panes = "D7"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_form(rows, form):
    """새로 만든 양식대로 내보내기: 열 이름 줄 + 작업."""
    from openpyxl.styles import Alignment, Font, PatternFill

    dates = {"work_date", "print_done", "press_done"} | {c["f"] for c in form["cols"] if c.get("type") == "date"}
    nums = {"work_qty"} | {c["f"] for c in form["cols"] if c.get("type") in ("num", "item")}
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "작업일지"
    ws.append(["No."] + [c["label"] for c in form["cols"]])
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="DDE6F0")
        c.alignment = Alignment(horizontal="center")
    for i, w in enumerate(rows, 1):
        line = [i]
        for c in form["cols"]:
            v = w[c["f"]]
            if c["f"] in dates and v:
                try:
                    v = dt.date.fromisoformat(v)
                except ValueError:
                    pass
            elif c["f"] in nums:
                v = _num_or_text(v)
            elif c["f"] == "sample":
                v = "샘플" if v else None
            line.append(v if v != "" else None)
        ws.append(line)
    for i, c in enumerate(form["cols"], 2):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 26 if c["f"] == "job_name" else 14
    ws.freeze_panes = "B2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _num_or_text(v):
    if v in (None, ""):
        return None
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return v
