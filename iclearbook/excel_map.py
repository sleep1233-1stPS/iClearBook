"""다른 양식의 작업일지 엑셀: 사용자가 '이 열은 업체, 이 열은 수량' 하고 맞춰서 불러오기 (사용자 요청 2026-12-31).

우리 작업일지 양식(시트 '생산 작업 이력')은 예전처럼 바로 들어가고, 읽지 못한 파일만 열 맞추기 화면으로 온다.
올린 파일은 읽은 값만 데이터 폴더의 import_tmp 에 잠깐 두었다가 불러오면 지운다. 맞춘 내용은 settings.excel_formats 에
기억해 같은 양식을 다시 넣으면 채워 준다. 관리자(작업일지 불러오기)와 서버 PC(엑셀 불러오기)가 같이 쓴다.
"""
import datetime as dt
import json
import os
import re
import secrets
import time

import openpyxl
from flask import current_app, flash, redirect, render_template, request, url_for

from . import sheetform
from . import worklog as wl
from .db import get_db, get_settings, save_settings
from .importer import FIELDS, SHEET_NAME, ImportError_, _norm, _to_text, make_ledger_name

GROUPS = [
    ("꼭 필요", [("work_date", "일자"), ("client_name", "업체(거래처)"), ("job_name", "작업명(품명)")]),
    ("명세서에 쓰임", [("work_qty", "작업량(수량)"), ("unit", "단위"), ("order_qty", "발주량 (여러 열 가능)"), ("fabric", "원단"),
                 ("print_note", "프린트 특이사항"), ("press_note", "프레스 특이사항"), ("print_done", "인쇄 완료날짜"),
                 ("press_done", "프레스 완료날짜"), ("ledger_status", "장부 입력 ('서비스'면 청구 안 함)")]),
    ("그 밖", [("writer", "작성자(디자인)"), ("print_writer", "작성자(프린트)"), ("equipment", "장비"), ("machine", "호기(프린트)"),
            ("profile", "프로파일"), ("material", "원자재"), ("press_machine", "호기(프레스)"), ("temperature", "온도"),
            ("speed", "속도"), ("note", "특이사항 (여러 열 가능)")]),
]
LABEL = {f: label.split(" (")[0] for _, items in GROUPS for f, label in items}
REQUIRED = ["work_date", "client_name", "job_name"]
MULTI = {"order_qty", "note"}
UNITS = ["야드", "미터", "장", "벌", "개"]
UNIT_ALIAS = {"yd": "야드", "yds": "야드", "yard": "야드", "y": "야드", "마": "야드", "m": "미터", "매": "장", "ea": "개", "pcs": "개"}

# 열 제목(공백·기호 뺀 소문자) → 맞을 만한 칸. 같은 제목이 또 나오면 다음 칸
GUESS = {
    "work_date": "일자 날짜 작업일 작업일자 작업날짜 접수일 접수일자 주문일 주문일자 수주일 발주일 등록일 date",
    "client_name": "업체 업체원청 업체명 거래처 거래처명 고객 고객사 고객명 상호 상호명 원청 발주처 주문처",
    "job_name": "작업명 작업내용 품명 품목 품목명 제품명 제품 상품명 내용 작업 디자인명",
    "work_qty": "작업량 수량 생산량 생산수량 작업수량 출력량 야드 야드수 qty",
    "unit": "단위 unit",
    "order_qty": "발주량 발주수량 주문량 주문수량",
    "fabric": "원단 원단명 소재 원단종류",
    "print_note": "프린트특이사항 인쇄특이사항",
    "press_note": "프레스특이사항",
    "print_done": "인쇄완료날짜 인쇄완료 인쇄완료일 출력완료 출력일 인쇄일",
    "press_done": "프레스완료날짜 프레스완료 프레스완료일 완료일 완료날짜 작업완료일",
    "writer": "작성자 담당자 담당 디자이너",
    "print_writer": "작성자 출력자 프린트담당 인쇄담당",
    "equipment": "장비 장비명 기계 프린터",
    "machine": "호기",
    "profile": "프로파일",
    "material": "원자재 용지 전사지",
    "press_machine": "호기",
    "temperature": "온도",
    "speed": "속도",
    "note": "특이사항 비고 메모 참고 참고사항",
}
TOTAL_WORDS = {"합계", "소계", "총계", "총합계", "계", "누계"}
BLANK_STOP, MAX_COLS, HEADER_SCAN = 200, 80, 30


# ---------- 파일 읽기·잠깐 두기 ----------

def _cell(v):
    if v is None or (isinstance(v, str) and (not v.strip() or v.strip() in ("#N/A", "#REF!", "#VALUE!", "#DIV/0!", "#NAME?"))):
        return None
    if isinstance(v, dt.datetime):
        v = v.date()
    if isinstance(v, dt.date):
        return ["d", v.isoformat()]
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v).strip()


def _trim(rows):
    """뒤쪽 빈 칸과, 서식만 남아 끝없이 이어지는 빈 줄을 버린다."""
    out, blank = [], 0
    for r in rows:
        r = [_cell(v) for v in list(r)[:MAX_COLS]]
        while r and r[-1] is None:
            r.pop()
        blank = 0 if r else blank + 1
        if blank > BLANK_STOP:
            break
        out.append(r)
    while out and not out[-1]:
        out.pop()
    return out


def read_sheets(path):
    """[(시트 이름, 줄 목록)]. 빈 시트는 뺀다."""
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
        sheets = [(ws.title, _trim(ws.iter_rows(values_only=True))) for ws in wb.worksheets]
    except Exception as exc:
        sheets = _read_xls(path)
        if sheets is None:
            raise ImportError_(f"엑셀 파일을 열 수 없습니다: {exc}") from exc
    sheets = [s for s in sheets if s[1]]
    if not sheets:
        raise ImportError_("엑셀에 내용이 없습니다.")
    return sheets


def _read_xls(path):
    """예전 .xls 형식."""
    try:
        import xlrd
        wb = xlrd.open_workbook(path)

        def value(c):
            if c.ctype == xlrd.XL_CELL_DATE:
                return xlrd.xldate_as_datetime(c.value, wb.datemode)
            return None if c.ctype in (xlrd.XL_CELL_ERROR, xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK) else c.value
        return [(s.name, _trim([value(c) for c in s.row(i)] for i in range(s.nrows))) for s in wb.sheets()]
    except Exception:
        return None


def _folder():
    return os.path.join(os.path.dirname(os.path.abspath(current_app.config["DATABASE"])), "import_tmp")


def stash(path, name):
    """읽은 값을 잠깐 저장하고 찾을 번호를 준다. 하루 지난 것은 지운다."""
    data = {"name": name, "sheets": read_sheets(path)}
    folder = _folder()
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        p = os.path.join(folder, f)
        try:
            if time.time() - os.path.getmtime(p) > 86400:
                os.remove(p)
        except OSError:
            pass
    token = secrets.token_hex(16)
    with open(os.path.join(folder, token + ".json"), "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False)
    return token


def _token_path(token):
    return os.path.join(_folder(), token + ".json") if re.fullmatch(r"[0-9a-f]{32}", token or "") else None


def _load(token):
    try:
        with open(_token_path(token) or "", encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return None


# ---------- 제목 줄·열 짐작 ----------

def _word(text):
    return re.sub(r"[\W_]+", "", str(text or "")).lower()


_BY_WORD = {}
for _f, _words in GUESS.items():
    for _w in _words.split():
        _BY_WORD.setdefault(_w, []).append(_f)


def letter(i):
    return (chr(64 + i // 26) if i >= 26 else "") + chr(65 + i % 26)


def col_keys(rows, header):
    """열마다 기억할 이름: 제목(같은 제목이 또 나오면 #2), 제목이 없으면 열 글자."""
    width = max((len(r) for r in rows[header:]), default=0)
    head, seen, out = rows[header] if header < len(rows) else [], {}, []
    for i in range(width):
        label = _norm(_text(head[i])) if i < len(head) else ""
        if not label:
            out.append(f"({letter(i)}열)")
            continue
        seen[label] = seen.get(label, 0) + 1
        out.append(label + (f"#{seen[label]}" if seen[label] > 1 else ""))
    return out


def _formats(db):
    try:
        return json.loads(get_settings(db).get("excel_formats") or "[]")
    except ValueError:
        return []


def _known(keys, formats):
    """전에 맞춘 양식 중 열 제목이 70% 넘게 같은 것."""
    names = {k for k in keys if not k.startswith("(")}
    best = (0, None)
    for f in formats:
        old = {k for k in f["keys"] if not k.startswith("(")}
        same = len(names & old) / len(names | old) if names | old else 0
        if same > max(best[0], 0.7 - 1e-9):
            best = (same, f)
    return best[1]


def guess_header(rows, formats=()):
    """제목 줄 (번째, 점수). 아는 제목이 많은 줄, 없으면 글자가 세 칸 넘게 찬 첫 줄."""
    best, first = (0, 0), None
    for i, r in enumerate(rows[:HEADER_SCAN]):
        texts = [c for c in r if isinstance(c, str)]
        score = len({_word(c) for c in texts} & set(_BY_WORD))
        if formats and len(texts) >= 3 and _known(col_keys(rows, i), formats):
            score += 100
        if score > best[1]:
            best = (i, score)
        if first is None and len(texts) >= 3:
            first = i
    return best if best[1] >= 2 or first is None else (first, best[1])


def guess_map(keys, form=None):
    own = {_word(label): f for f, label in sheetform.labels(form).items() if f in FIELDS}  # 새로 만든 양식의 열 이름이 먼저
    left = {w: list(fs) for w, fs in _BY_WORD.items()}
    used, out = set(), {}
    for i, k in enumerate(keys):
        f = own.get(_word(k))
        if f and f not in used:
            used.add(f)
            out[i] = f
    for i, k in enumerate(keys):
        if i in out:
            continue
        word = _word(re.sub(r"#\d+$", "", k))
        fields = ["ledger_status"] if word.startswith("장부") and word != "장부복사본" else left.get(word, [])
        for f in fields:
            if f not in used:
                used.add(f)
                out[i] = f
                break
    return out


# ---------- 값 바꾸기 ----------

def _text(v):
    return v[1] if isinstance(v, list) else _to_text(v)


def to_date(v, today=None):
    """날짜 칸 → YYYY-MM-DD. 해가 없으면 오늘과 가장 가까운 해. 못 읽으면 None."""
    if isinstance(v, list):
        return v[1]
    if isinstance(v, (int, float)):
        if 36526 <= v < 73051:  # 날짜 서식이 빠진 엑셀 날짜 번호 (2000~2099년)
            return (dt.date(1899, 12, 30) + dt.timedelta(days=int(v))).isoformat()
        v = _to_text(v)
    t = re.sub(r"\([^)]*\)", "", str(v or "")).strip()
    t = re.sub(r"[T\s]+\d{1,2}:\d{2}(:\d{2})?(\.\d+)?$", "", t)
    m = (re.fullmatch(r"(\d{4}|\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*[일.]?", t)
         or re.fullmatch(r"(\d{4}|\d{2})(\d{2})(\d{2})", t))
    try:
        if m:
            y, mo, d = (int(x) for x in m.groups())
            return dt.date(y + (2000 if y < 100 else 0), mo, d).isoformat()
    except ValueError:
        return None
    m = re.fullmatch(r"(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?", t)
    if not m:
        return None
    today, days = today or dt.date.today(), []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            days.append(dt.date(y, int(m.group(1)), int(m.group(2))))
        except ValueError:
            pass
    return min(days, key=lambda x: abs((x - today).days)).isoformat() if days else None


def to_unit(text):
    text = _text(text)
    return UNIT_ALIAS.get(text.lower().rstrip("."), text)


def to_qty(v):
    """수량 칸 → (숫자 또는 None, 붙어 있던 단위). 못 읽으면 ValueError."""
    if v is None:
        return None, ""
    if isinstance(v, (int, float)):
        return float(v), ""
    t = _text(v)
    m = re.fullmatch(r"([\d.,]+)\s*([가-힣A-Za-z]+)\.?", t)
    if m:
        return wl.parse_qty(m.group(1)), to_unit(m.group(2))
    return wl.parse_qty(t), ""


def build(rows, header, mapping, unit="", fill=False, today=None, form=None):
    """맞춘 열대로 작업 목록을 만든다. (작업 목록, 문제 {설명: [엑셀 줄 번호]})"""
    keys = col_keys(rows, header)
    cols = {}
    for i, f in sorted(mapping.items()):
        cols.setdefault(f, []).append(i)
    works, bad, last = [], {}, {}

    def problem(what, n):
        bad.setdefault(what, []).append(n)

    for n, r in enumerate(rows[header + 1:], header + 2):
        def cells(f):
            return [(i, r[i]) for i in cols.get(f, []) if i < len(r) and r[i] is not None]

        def one(f):
            c = cells(f)
            return c[0][1] if c else None

        got = {f: one(f) for f in REQUIRED}
        if any(_norm(_text(got[f])) in TOTAL_WORDS for f in REQUIRED):
            continue  # 합계 줄
        if fill:  # 날짜·업체를 첫 줄에만 적었거나 칸을 합친 양식
            if got["job_name"] is not None:
                for f in ("work_date", "client_name"):
                    if got[f] is None:
                        got[f] = last.get(f)
            for f in ("work_date", "client_name"):
                if got[f] is not None:
                    last[f] = got[f]
        if got["client_name"] is None and got["job_name"] is None:
            if one("work_qty") is not None or cells("order_qty"):
                problem("업체와 작업명이 없어 뺀 줄 (수량만 있음)", n)
            continue
        rec = {f: "" for f in FIELDS}
        rec["source_no"], rec["row"] = None, n
        for f in cols:
            if f in MULTI or f in REQUIRED:
                continue
            rec[f] = _text(one(f))
        rec["work_date"] = to_date(got["work_date"], today)
        rec["client_name"], rec["job_name"] = wl.clean(_text(got["client_name"])), wl.clean(_text(got["job_name"]))
        for f in ("print_done", "press_done"):
            v = one(f)
            rec[f] = to_date(v, today)
            if v is not None and rec[f] is None:
                problem(f"{LABEL[f]}를 날짜로 읽지 못해 비워 둔 줄", n)
        for c in sheetform.customs(form):
            v = one(c["f"])
            if v is None:
                continue
            if c["type"] == "date":
                rec[c["f"]] = to_date(v, today) or ""
            elif c["type"] in ("num", "item"):
                try:
                    rec[c["f"]] = _to_text(to_qty(v)[0])
                except ValueError:
                    rec[c["f"]] = ""
            if not rec[c["f"]]:
                problem(f"'{c['label']}'을(를) 읽지 못해 비워 둔 줄", n)
        missing = [LABEL[f] for f in REQUIRED if not rec[f]]
        if missing:
            problem("·".join(missing) + "이(가) 없거나 읽지 못해 뺀 줄", n)
            continue
        rec["unit"], with_unit = to_unit(rec["unit"]), ""
        try:
            rec["work_qty"], with_unit = to_qty(one("work_qty"))
        except ValueError:
            rec["work_qty"] = None
            problem("작업량을 숫자로 읽지 못해 비워 둔 줄", n)
        if rec["work_qty"] is not None:
            rec["unit"] = rec["unit"] or with_unit or unit
            if not rec["unit"]:
                problem("단위가 없는 줄 (명세서에서 야드로 계산)", n)
        many = len(cols.get("note", [])) > 1
        rec["note"] = " / ".join((f"{_label(keys[i])}: " if many else "") + _text(v) for i, v in cells("note"))
        rec["order_qty"] = ", ".join(x for x in (_order(keys[i], v) for i, v in cells("order_qty")) if x)
        if form and not rec["order_qty"]:
            rec["order_qty"] = sheetform.items_text(form, rec)
        rec["ledger_name"] = make_ledger_name(rec["work_date"], rec["job_name"])
        works.append(rec)
    return works, bad


def _label(key):
    return re.sub(r"#\d+$", "", key)


def _order(key, v):
    """발주량 칸: '소'·'대'처럼 품목이 제목인 열에 숫자만 있으면 '소_9' 로 적어 명세서가 품목별로 읽게 한다."""
    if not isinstance(v, (int, float)):
        return _text(v)
    if not v:
        return ""
    generic = key.startswith("(") or {"order_qty", "work_qty"} & set(_BY_WORD.get(_word(_label(key)), []))
    return _text(v) if generic else f"{_label(key)}_{_text(v)}"


# ---------- 화면 ----------

def _match_key(r):
    return tuple(_norm(r[f]) for f in ("work_date", "client_name", "job_name", "order_qty"))


def number_rows(db, works, source):
    """No. 를 붙인다: 같은 파일에서 전에 넣은 같은 작업(일자·업체·작업명·발주량)이면 그 번호, 아니면 새 번호.
    똑같은 줄이 여러 개면 개수대로 짝짓는다."""
    old, top = {}, 0
    for r in db.execute("SELECT * FROM work_logs WHERE source_file = ? ORDER BY source_no", (source,)):
        old.setdefault(_match_key(r), []).append(r["source_no"])
        top = max(top, r["source_no"])
    for w in works:
        same = old.get(_match_key(w))
        if same:
            w["source_no"] = same.pop(0)
        else:
            top += 1
            w["source_no"] = top
    return works


def source_name(name, sheet):
    """시트마다 따로 기억한다 (한 파일에 달마다 시트가 있는 양식)."""
    return name if sheet == SHEET_NAME else f"{name} [{sheet}]"


def _remember(db, keys, mapping, unit, fill):
    kept = [f for f in _formats(db) if f["keys"] != keys]
    new = {"keys": keys, "map": {keys[i]: f for i, f in mapping.items()}, "unit": unit, "fill": fill}
    save_settings(db, {"excel_formats": json.dumps([new] + kept[:19], ensure_ascii=False)})


def receive(file, endpoint, load_ours):
    """올린 파일: 우리 양식이면 load_ours(경로) 결과를 그대로, 아니면(또는 '열 직접 맞추기') 열 맞추기 화면으로."""
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(file.filename)[1] or ".xlsx")
    os.close(fd)
    try:
        file.save(tmp)
        if request.form.get("map") != "1":
            try:
                return load_ours(tmp)
            except ImportError_:
                pass
        try:
            token = stash(tmp, re.split(r"[\\/]", file.filename)[-1])
        except ImportError_ as exc:
            flash(str(exc), "error")
            return redirect(url_for(endpoint))
        return redirect(url_for(endpoint, f=token))
    finally:
        os.remove(tmp)


def page(token, endpoint, save, server=False, **ctx):
    """열 맞추기 화면. save(works, source, keep) 가 저장하고 돌려준 화면으로 간다."""
    db, data = get_db(), _load(token)
    if data is None:
        flash("올린 엑셀을 찾을 수 없습니다. 파일을 다시 골라 주세요.", "error")
        return redirect(url_for(endpoint))
    form, sheets, formats = request.form, dict(data["sheets"]), _formats(db)
    sf = sheetform.get_form(db)
    own = [(c["f"], c["label"]) for c in sheetform.customs(sf)]  # 새로 만든 양식의 자유 칸
    groups = GROUPS + ([("새로 만든 열", own)] if own else [])
    names_of = {**LABEL, **dict(own)}
    sheet = form.get("sheet")
    if sheet not in sheets:
        sheet = max(data["sheets"], key=lambda s: guess_header(s[1], formats)[1])[0]
    rows = sheets[sheet]
    header = form.get("header", "")
    same_sheet = form.get("was_sheet") == sheet
    header = int(header) if same_sheet and header.isdigit() and int(header) < len(rows) else guess_header(rows, formats)[0]
    keys = col_keys(rows, header)
    known = None
    if same_sheet and form.get("was_header") == str(header):  # 사용자가 고른 그대로
        fields = {f for _, items in groups for f, _ in items}
        mapping = {i: form.get(f"c{i}") for i in range(len(keys)) if form.get(f"c{i}") in fields}
        unit, fill = form.get("unit", ""), form.get("fill") == "1"
    else:
        known = _known(keys, formats)
        if known:
            mapping = {i: known["map"][k] for i, k in enumerate(keys) if k in known["map"]}
            unit, fill = known["unit"], known["fill"]
        else:
            mapping, unit, fill = guess_map(keys, sf), (sf or {}).get("unit", ""), False
    unit = unit if unit in UNITS else ""

    chosen = list(mapping.values())
    errors = [f"'{LABEL[f]}' 열을 골라 주세요." for f in REQUIRED if f not in chosen]
    errors += [f"'{names_of[f]}'을(를) 여러 열에 골랐습니다. 하나만 남겨 주세요."
               for f in names_of if chosen.count(f) > 1 and f not in MULTI]
    works, bad = ([], {}) if errors else build(rows, header, mapping, unit, fill, form=sf)
    if request.method == "POST" and form.get("action") == "import" and works:
        # 다시 불러올 때, 고르지 않은 열 때문에 이미 있는 값이 지워지지 않게
        keep = set(FIELDS) - set(chosen) - {"source_no", "ledger_name"} - ({"unit"} if "work_qty" in chosen else set())
        if any(c["type"] == "item" and c["f"] in chosen for c in sheetform.customs(sf)):
            keep -= {"order_qty"}
        out = save(works, source_name(data["name"], sheet), keep)
        _remember(db, keys, mapping, unit, fill)
        try:
            os.remove(_token_path(token))
        except OSError:
            pass
        return out

    have = {r[0] for r in db.execute("SELECT name FROM clients")}
    names = sorted({wl.alias_of(db, "client", w["client_name"]) for w in works} - have)
    columns = []
    for i, k in enumerate(keys):
        vals = [_text(r[i]) for r in rows[header + 1:] if i < len(r) and r[i] is not None]
        if vals or not k.startswith("("):
            columns.append({"i": i, "letter": letter(i), "label": "" if k.startswith("(") else _label(k),
                            "samples": list(dict.fromkeys(vals))[:3], "field": mapping.get(i, "")})
    heads = [(i, " · ".join(_text(c) for c in r if c is not None)[:60]) for i, r in enumerate(rows[:HEADER_SCAN]) if r]
    if header not in [i for i, _ in heads]:
        heads.append((header, ""))
    shown = [f for f in names_of if f in chosen]
    return render_template("excel_map.html", endpoint=endpoint, token=token, data=data, sheet=sheet,
                           sheet_names=list(sheets), header=header, heads=heads, columns=columns, groups=groups,
                           unit=unit, units=UNITS, fill=fill, errors=errors, works=works, bad=bad, shown=shown,
                           labels=names_of, new_names=names, known=bool(known), server=server, **ctx)
