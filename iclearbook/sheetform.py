"""작업일지 양식 새로 만들기: 업체마다 표의 열을 직접 정한다 (사용자 요청 2026-12-31).

양식을 만들지 않으면(기본) 우리 회사 작업일지 그대로다. 만들면 settings.sheet_form 에 열 순서대로
{"f": 저장 칸, "label": 열 이름, "type": 종류} 를 적어 두고 표·한 건 입력·목록·엑셀이 이것을 따른다.
- 열마다 '하는 일'을 고른다. 일자·거래처·품명·수량처럼 명세서가 읽는 일은 원래 있던 칸에 저장하므로 명세서 쪽은 그대로 쓴다.
- 그 밖의 열은 빈 칸(x1~x20)에 저장한다. 뺀 열의 자료는 지우지 않고, 자료가 남은 칸은 새 열에 다시 쓰지 않는다.
- '품목별 수량' 열(열 이름 = 품목)은 저장할 때 발주량 '소 9장, 대 1장' 으로도 적어 명세서가 품목마다 한 줄을 만든다.
"""
import json

from .db import get_settings, save_settings

CUSTOM = [f"x{i}" for i in range(1, 21)]
CUSTOM_TYPES = ("text", "num", "date", "item")
UNITS = ["야드", "미터", "장", "벌", "개"]
KEY = "sheet_form"
LAYOUT = "layout_sheet_form"  # 새 양식의 열 순서·너비 (원래 작업일지의 layout_sheet 와 따로)

# (하는 일, 이름, 명세서와의 관계)
ROLES = [
    ("꼭 필요", [
        ("work_date", "일자", "그 달 명세서에 들어가고, 품명 앞에 날짜로 붙어요"),
        ("client_name", "거래처", "이 거래처의 명세서로 들어가요"),
        ("job_name", "품명", "명세서 품명이 돼요 (예: 12/3-현수막)")]),
    ("수량 (하나 이상)", [
        ("work_qty", "수량", "명세서 수량이 돼요"),
        ("item", "품목별 수량 (열 이름 = 품목)", "숫자를 적으면 이 품목이 명세서 한 줄이 돼요. 열 이름과 같은 단가를 찾아요"),
        ("order_qty", "주문 내용 (글로 적기)", "'반팔세트 21벌' 같은 글에서 품목과 수량을 읽어요")]),
    ("완료 날짜 (하나 이상)", [
        ("press_done", "완료 날짜", "날짜를 적은 작업만 명세서에 들어가요"),
        ("print_done", "중간 완료 날짜", "이 날짜만 적어도 명세서에 들어가요")]),
    ("명세서에 쓰임", [
        ("unit", "단위", "명세서 단위가 되고, 같은 단위의 단가를 찾아요"),
        ("fabric", "원단·재질", "원단별 단가가 있으면 그 단가를 써요"),
        ("sample", "샘플 표시", "명세서 줄에 '청구할지 확인'이 붙어요"),
        ("print_note", "인쇄 특이사항", "'언더지'라고 적으면 언더지 단가를 써요"),
        ("press_note", "프레스 특이사항", "'언더지'라고 적으면 언더지 단가를 써요")]),
    ("새 칸 (자유롭게)", [
        ("text", "글자", ""), ("num", "숫자", ""), ("date", "날짜", "")]),
    ("작업 기록용", [
        ("writer", "작성자", ""), ("print_writer", "작성자 (프린트)", ""), ("equipment", "장비", ""), ("machine", "호기", ""),
        ("profile", "프로파일", ""), ("material", "원자재", ""), ("press_machine", "호기 (프레스)", ""),
        ("temperature", "온도", ""), ("speed", "속도", ""), ("note", "특이사항·비고", ""), ("folder", "작업 폴더", "")]),
]
ROLE_NAME = {r: n for _, items in ROLES for r, n, _ in items}
REQUIRED = ("work_date", "client_name", "job_name")

STARTS = {
    "simple": ("간단한 양식", "개", [("work_date", "일자"), ("client_name", "거래처"), ("job_name", "품명"), ("work_qty", "수량"),
                                ("unit", "단위"), ("press_done", "완료일"), ("note", "비고")]),
    "items": ("품목별 수량 양식", "장", [("work_date", "일자"), ("client_name", "거래처"), ("job_name", "작업명"), ("item", "소"),
                                 ("item", "중"), ("item", "대"), ("press_done", "완료일"), ("note", "비고")]),
    "ours": ("인쇄·프레스 양식", "야드", [
        ("folder", "작업 폴더"), ("work_date", "일자"), ("writer", "작성자"), ("client_name", "업체(원청)"), ("job_name", "작업명"),
        ("order_qty", "발주량"), ("print_note", "프린트 특이사항"), ("print_writer", "프린트 작성자"), ("work_qty", "작업량"),
        ("unit", "단위"), ("equipment", "장비"), ("machine", "호기"), ("profile", "프로파일"), ("material", "원자재"),
        ("print_done", "인쇄 완료"), ("fabric", "원단"), ("press_machine", "프레스 호기"), ("temperature", "온도"),
        ("speed", "속도"), ("press_done", "프레스 완료"), ("press_note", "프레스 특이사항"), ("note", "특이사항"),
        ("sample", "샘플")]),
}


def role(col):
    return col["type"] if col["f"] in CUSTOM else col["f"]


def _read(db):
    try:
        v = json.loads(get_settings(db).get(KEY) or "{}")
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def get_form(db):
    """지금 쓰는 새 양식. 없으면 None (우리 회사 작업일지 그대로)."""
    v = _read(db)
    return v if v.get("cols") and v.get("on") else None


def saved_form(db):
    return _read(db)


def labels(form):
    return {c["f"]: c["label"] for c in form["cols"]} if form else {}


def customs(form):
    return [c for c in form["cols"] if c["f"] in CUSTOM] if form else []


def has(form, field):
    return form is None or any(c["f"] == field for c in form["cols"])


def _used(db, slot):
    return db.execute(f"SELECT 1 FROM work_logs WHERE COALESCE({slot}, '') != '' LIMIT 1").fetchone() is not None


def save_form(db, rows, unit):
    """rows = [(열 이름, 하는 일, 전에 쓰던 칸 또는 '')]. 잘못된 것 목록을 돌려준다 (비었으면 저장됨)."""
    old = _read(db)
    before = {c["f"]: c for c in customs(old if old.get("cols") else None) + old.get("gone", [])}
    rows = [(" ".join((label or "").split())[:30], r, slot) for label, r, slot in rows]
    errors, roles, names = [], [r for _, r, _ in rows], [label for label, _, _ in rows]
    if any(not n for n in names):
        errors.append("이름이 빈 열이 있습니다.")
    for n in sorted({n for n in names if n and names.count(n) > 1}):
        errors.append(f"열 이름 '{n}'이(가) 두 번 있습니다. 서로 다르게 적어 주세요.")
    if any(r not in ROLE_NAME for r in roles):
        errors.append("하는 일을 고르지 않은 열이 있습니다.")
    for r in REQUIRED:
        if r not in roles:
            errors.append(f"'{ROLE_NAME[r]}' 열이 꼭 필요합니다.")
    for r in ROLE_NAME:
        if r not in CUSTOM_TYPES and roles.count(r) > 1:
            errors.append(f"하는 일이 '{ROLE_NAME[r]}'인 열은 하나만 둘 수 있습니다.")
    if not {"work_qty", "item", "order_qty"} & set(roles):
        errors.append("명세서에 넣을 수량 열이 하나 필요합니다 (수량, 품목별 수량, 주문 내용 중 하나).")
    if {"item", "order_qty"} <= set(roles):
        errors.append("'품목별 수량'과 '주문 내용'은 같이 쓸 수 없습니다. 하나만 골라 주세요.")
    if not {"press_done", "print_done"} & set(roles):
        errors.append("완료 날짜 열이 하나 필요합니다. 완료 날짜를 적은 작업만 명세서에 들어갑니다.")
    if errors:
        return errors
    kept = {slot for _, r, slot in rows if r in CUSTOM_TYPES and slot in before}
    free = [s for s in CUSTOM if s not in before and s not in kept and not _used(db, s)]
    # 뺀 열 중 자료가 없는 칸은 다시 쓴다
    free += [s for s in CUSTOM if s in before and s not in kept and not _used(db, s)]
    cols, taken = [], set()
    for label, r, slot in rows:
        if r not in CUSTOM_TYPES:
            cols.append({"f": r, "label": label})
            continue
        if slot not in kept or slot in taken:
            if not free:
                return [f"새 칸은 {len(CUSTOM)}개까지 만들 수 있습니다 (뺀 열이라도 적어 둔 자료가 있으면 칸을 차지합니다)."]
            slot = free.pop(0)
        taken.add(slot)
        cols.append({"f": slot, "label": label, "type": r})
    gone = [c for s, c in before.items() if s not in taken and _used(db, s)]
    save_settings(db, {KEY: json.dumps({"on": True, "cols": cols, "gone": gone,
                                        "unit": unit if unit in UNITS else ""}, ensure_ascii=False)})
    # 열 순서는 새 양식대로 (너비·줄 높이는 그대로)
    try:
        lay = json.loads(get_settings(db).get(LAYOUT) or "{}")
    except ValueError:
        lay = {}
    if isinstance(lay, dict) and lay.pop("order", None):
        save_settings(db, {LAYOUT: json.dumps(lay, ensure_ascii=False) if lay else ""})
    return []


def turn(db, on):
    """새 양식을 끄고 원래 작업일지로, 또는 만들어 둔 양식을 다시 켜기."""
    v = _read(db)
    if v.get("cols"):
        save_settings(db, {KEY: json.dumps({**v, "on": bool(on)}, ensure_ascii=False)})


def clean_values(form, v, base=None):
    """새 칸의 숫자·날짜를 정리한다. 읽지 못한 것 설명 목록."""
    from . import worklog as wl
    from .importer import _to_text
    errs = []
    for c in customs(form):
        t = wl.clean(v.get(c["f"]))
        if t and c["type"] in ("num", "item"):
            try:
                t = _to_text(wl.parse_qty(t))
            except ValueError:
                errs.append(f"{c['label']} '{t}' 은(는) 숫자가 아닙니다")
        elif t and c["type"] == "date":
            d = wl.parse_date(t, base)
            if d is None:
                errs.append(f"{c['label']} '{t}' 을(를) 날짜로 읽지 못했습니다")
            t = d or t
        v[c["f"]] = t
    return errs


def items_text(form, v):
    """품목별 수량 → '소 9장, 대 1장'. 품목 이름은 띄어쓰기를 붙인다 (명세서가 한 낱말로 읽게)."""
    unit = form.get("unit") if form.get("unit") in ("장", "벌", "개") else "장"
    out = []
    for c in customs(form):
        n = str(v.get(c["f"]) or "").strip()
        if c["type"] == "item" and n not in ("", "0", "-"):
            out.append(f"{''.join(c['label'].split())} {n}{unit}")
    return ", ".join(out)


def fill(db, v, wid=None):
    """저장 직전: 품목별 수량을 발주량으로도 적고, 단위 빈 칸은 양식의 단위로."""
    form = get_form(db)
    if not form:
        return v
    items = [c["f"] for c in customs(form) if c["type"] == "item"]
    if items:
        text = items_text(form, v)
        old = db.execute(f"SELECT {', '.join(items)} FROM work_logs WHERE id = ?", (wid,)).fetchone() if wid else None
        if text or (old is not None and any(old)):  # 다른 양식일 때 적은 발주량은 지우지 않는다
            v["order_qty"] = text
    if v.get("work_qty") is not None and not v.get("unit") and form.get("unit"):
        v["unit"] = form["unit"]
    return v


def mirror(db, src):
    """관리자 PC: 서버 작업일지의 양식을 그대로 따른다 (작업 가져오기 때)."""
    r = src.execute("SELECT value FROM settings WHERE key = ?", (KEY,)).fetchone()
    new = (r[0] if r else "") or ""
    if new != (get_settings(db).get(KEY) or ""):
        save_settings(db, {KEY: new})
