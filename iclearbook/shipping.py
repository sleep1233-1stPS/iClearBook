"""작업일지 › 거래처 연락처·택배 이력 (직원이 입력·관리, 사용자 요청 2026-12-21).

회사에서 쓰던 엑셀 양식과 칸 순서를 맞춰, 엑셀에서 복사한 줄을 그대로 붙여 넣을 수 있게 했다.
- 연락처: No.|상호|전화번호|주소|기타|택배사(경기·일신·로젠)|기본배송(착불·선불)
- 택배 이력: No.|출고일|거래처명|수량(EA)|택배 업체|배송 지불|받는 업체|입력|장부입력|날짜|패킹|택배비
  '입력'이 '서비스'면 회사 자부담(거래처에 청구 안 함). 서비스여도 선불·착불은 따로 적는다.
  '장부입력'은 예전 판매박사 복사용 글자라 직접 적지 않고 자동으로 보여 준다 (예: 1/2 - 택배선불 - 리리스).
라우트는 직원 PC에서도 열려야 하므로 작업일지 블루프린트(work.*)에 붙인다.
"""
import datetime as dt
import re

import io

import openpyxl
from flask import flash, jsonify, redirect, render_template, request, send_file, url_for

from .db import get_db
from .work_views import _ALIGN, _COLOR, _FX, _load_meta, bp, get_align, get_layout

SCHEMA = """
CREATE TABLE IF NOT EXISTS wl_contacts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    phone TEXT DEFAULT '',
    address TEXT DEFAULT '',
    note TEXT DEFAULT '',
    courier TEXT DEFAULT '',
    pay TEXT DEFAULT '',
    meta TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS wl_shipments (
    id INTEGER PRIMARY KEY,
    ship_date TEXT DEFAULT '',
    client_name TEXT DEFAULT '',
    qty TEXT DEFAULT '',
    courier TEXT DEFAULT '',
    pay TEXT DEFAULT '',
    receiver TEXT DEFAULT '',
    charge TEXT DEFAULT '',
    memo_date TEXT DEFAULT '',
    packing TEXT DEFAULT '',
    fee TEXT DEFAULT '',
    meta TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);
"""

COURIERS = ["경기", "일신", "로젠"]
PAYS = ["선불", "착불"]
CHARGES = ["", "서비스"]

# (칸, 머리글, 종류, 폭)  종류: text / date / num / list(목록에서 고르거나 직접 적기) / auto(자동, 못 고침)
CONTACT_COLS = [
    ("name", "상호", "client", 160), ("phone", "전화번호", "text", 130), ("address", "주소", "text", 300),
    ("note", "기타", "text", 200), ("courier", "택배사", "courier", 80), ("pay", "기본배송", "pay", 80),
]
SHIP_COLS = [
    ("ship_date", "출고일", "date", 100), ("client_name", "거래처명", "client", 150), ("qty", "수량(EA)", "num", 70),
    ("courier", "택배 업체", "courier", 80), ("pay", "배송 지불", "pay", 80), ("receiver", "받는 업체", "client", 150),
    ("charge", "입력", "charge", 70), ("ledger", "장부입력", "auto", 200), ("memo_date", "날짜", "text", 90),
    ("packing", "패킹", "text", 110), ("fee", "택배비", "num", 80),
]
TABLES = {"contacts": ("wl_contacts", CONTACT_COLS), "ship": ("wl_shipments", SHIP_COLS)}


def norm_courier(v):
    """'경기택배' → '경기' (엑셀마다 '택배'를 붙이기도 하고 안 붙이기도 해서)."""
    v = (v or "").strip()
    return v[:-2].strip() if v.endswith("택배") and len(v) > 2 else v


def norm_date(v, today=None):
    """2026-1-2 / 2026.1.2 / 26-1-2 / 1/2 / 0102 / 260102 → 2026-01-02. 못 읽으면 그대로."""
    v = (v or "").strip()
    if not v:
        return ""
    today = today or dt.date.today()
    parts = [p for p in re.split(r"[-./\s]+", v) if p]
    try:
        if len(parts) == 1 and parts[0].isdigit():
            s = parts[0]
            if len(s) == 8:
                parts = [s[:4], s[4:6], s[6:]]
            elif len(s) == 6:
                parts = [s[:2], s[2:4], s[4:]]
            elif len(s) == 4:
                parts = [s[:2], s[2:]]
            elif len(s) <= 2:
                parts = [str(today.month), s]
        if len(parts) == 2:
            y, m, d = today.year, int(parts[0]), int(parts[1])
        elif len(parts) == 3:
            y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
            if y < 100:
                y += 2000
        else:
            return v
        return dt.date(y, m, d).isoformat()
    except ValueError:
        return v


def ledger_text(r):
    """예전 '장부입력' 칸 글자: 1/2 - 택배선불 - 리리스."""
    d = r.get("ship_date") or ""
    try:
        day = dt.date.fromisoformat(d)
        d = f"{day.month}/{day.day}"
    except ValueError:
        pass
    who = r.get("receiver") or r.get("client_name") or ""
    if not (d or who):
        return ""
    return f"{d} - 택배{r.get('pay') or ''} - {who}"


def clean_meta(kind, m):
    """표 꾸밈 정보(표로 입력과 같음): fx 칸별 수식, bg/fg 칸별 또는 줄 전체('_row') 색, al 정렬."""
    import json
    if not isinstance(m, dict):
        return ""
    keys = {f for f, *_ in TABLES[kind][1]}
    out = {}
    for part, ok in (("fx", _FX), ("bg", _COLOR), ("fg", _COLOR), ("al", _ALIGN)):
        d = m.get(part)
        if isinstance(d, dict):
            good = {k: v for k, v in d.items()
                    if (k in keys or (part != "fx" and k == "_row")) and isinstance(v, str) and ok.fullmatch(v)}
            if good:
                out[part] = good
    return json.dumps(out, ensure_ascii=False) if out else ""


def _clean(kind, field, value):
    value = str(value if value is not None else "").strip()
    if field in ("courier",):
        return norm_courier(value)
    if field == "ship_date":
        return norm_date(value)
    if field in ("qty", "fee"):
        return value.replace(",", "")
    if field == "charge":
        return "서비스" if value in ("서비스", "자부담", "회사 자부담", "Y", "y", "1") else value
    return value


def _rows(db, kind, month=""):
    table, cols = TABLES[kind]
    if kind == "ship":
        if month and month != "all":
            rs = db.execute(f"SELECT * FROM {table} WHERE ship_date LIKE ? OR ship_date = '' "
                            "ORDER BY ship_date = '', ship_date, id", (month + "%",)).fetchall()
        else:
            rs = db.execute(f"SELECT * FROM {table} ORDER BY ship_date = '', ship_date, id").fetchall()
    else:
        rs = db.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
    out = []
    for r in rs:
        d = {f: (r[f] if f in r.keys() else "") or "" for f, *_ in cols if f != "ledger"}
        d["id"] = r["id"]
        d["meta"] = _load_meta(r["meta"] if "meta" in r.keys() else "")
        if kind == "ship":
            d["ledger"] = ledger_text(d)
        out.append(d)
    return out


def contact_map(db):
    """거래처명 → 기본 택배사·배송 (택배 이력에서 거래처를 고르면 자동으로 채움)."""
    return {r["name"]: {"courier": r["courier"] or "", "pay": r["pay"] or ""}
            for r in db.execute("SELECT name, courier, pay FROM wl_contacts WHERE name != '' ORDER BY id")}


def _client_names(db):
    names = {r["name"] for r in db.execute("SELECT name FROM wl_contacts WHERE name != ''")}
    names |= {r[0] for r in db.execute("SELECT DISTINCT client_name FROM wl_shipments WHERE client_name != ''")}
    names |= {r[0] for r in db.execute("SELECT DISTINCT receiver FROM wl_shipments WHERE receiver != ''")}
    names |= {r[0] for r in db.execute("SELECT DISTINCT client_name FROM work_logs WHERE client_name != ''")}
    return sorted(names)


def readonly(db=None):
    """관리자 PC에서는 서버 PC에서 가져온 택배·연락처를 보기만 한다 (고치기는 서버 작업일지에서).
    서버 폴더를 안 쓰는 관리자(한 PC로 다 쓰는 경우)는 그대로 고칠 수 있다."""
    from flask import current_app
    if current_app.config.get("WORKLOG_ONLY"):
        return False
    from . import wlsync
    return bool(wlsync.folder_of(db or get_db()))


def mirror_from(db, src):
    """서버 작업일지 파일(src, 읽기 전용)의 택배·연락처를 관리자 DB에 그대로 옮긴다 (통째로 바꿈).
    반환: {"contacts": n, "ship": n} 또는 서버에 표가 아직 없으면 None."""
    have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"wl_contacts", "wl_shipments"} <= have:
        return None
    out = {}
    for kind, (table, _) in TABLES.items():
        mine = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
        theirs = {r[1] for r in src.execute(f"PRAGMA table_info({table})")}
        cols = [c for c in mine if c in theirs]
        rows = src.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()
        db.execute(f"DELETE FROM {table}")
        db.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                       [tuple(r) for r in rows])
        out[kind] = len(rows)
    db.commit()
    return out


def _page(kind):
    db = get_db()
    month = request.args.get("month") or dt.date.today().isoformat()[:7]
    table, cols = TABLES[kind]
    months = []
    if kind == "ship":
        months = sorted({r[0][:7] for r in db.execute("SELECT ship_date FROM wl_shipments WHERE ship_date != ''")}
                        | {dt.date.today().isoformat()[:7]}, reverse=True)
    lists = {"courier": COURIERS, "pay": PAYS, "charge": CHARGES, "client": _client_names(db)}
    return render_template("work_ship.html", kind=kind, month=month, months=months,
                           cols=[{"f": f, "label": lb, "type": t, "w": w} for f, lb, t, w in cols],
                           rows=_rows(db, kind, month), lists=lists, contacts=contact_map(db),
                           today=dt.date.today().isoformat(), readonly=readonly(db),
                           layout=get_layout(db, kind), align=get_align(db, kind))


@bp.route("/contacts")
def contacts():
    return _page("contacts")


@bp.route("/ship")
def ship():
    return _page("ship")


@bp.route("/contacts/save", methods=["POST"])
def contacts_save():
    return _save("contacts")


@bp.route("/ship/save", methods=["POST"])
def ship_save():
    return _save("ship")


def _save(kind):
    """바뀐 줄만 받아 저장: {rows: [{id 또는 없음, 칸...}], deleted: [id...]} → 저장 뒤 전체 줄."""
    if readonly():
        return jsonify(error="관리자 PC에서는 볼 수만 있습니다. 서버 PC 작업일지에서 고쳐 주세요."), 403
    table, cols = TABLES[kind]
    fields = [f for f, _, t, _ in cols if t != "auto"]
    data = request.get_json(silent=True) or {}
    db = get_db()
    now = dt.datetime.now().isoformat(timespec="seconds")
    saved = 0
    for r in data.get("rows") or []:
        vals = {f: _clean(kind, f, r.get(f)) for f in fields}
        rid = r.get("id")
        meta = clean_meta(kind, r.get("meta"))
        if not any(vals.values()):
            if rid:  # 내용을 다 지운 줄 = 지우기
                db.execute(f"DELETE FROM {table} WHERE id = ?", (rid,))
            continue
        if kind == "ship" and not vals["receiver"]:
            vals["receiver"] = vals["client_name"]
        if rid:
            sets = ", ".join(f"{f} = :{f}" for f in fields)
            db.execute(f"UPDATE {table} SET {sets}, meta = :meta, updated_at = :t WHERE id = :id",
                       {**vals, "meta": meta, "t": now, "id": rid})
        else:
            db.execute(f"INSERT INTO {table} ({', '.join(fields)}, meta, updated_at) "
                       f"VALUES ({', '.join(':' + f for f in fields)}, :meta, :t)", {**vals, "meta": meta, "t": now})
        saved += 1
    deleted = [int(i) for i in data.get("deleted") or [] if str(i).isdigit()]
    if deleted:
        db.executemany(f"DELETE FROM {table} WHERE id = ?", [(i,) for i in deleted])
    db.commit()
    month = data.get("month") or ""
    return jsonify(ok=True, saved=saved, deleted=len(deleted), rows=_rows(db, kind, month),
                   contacts=contact_map(db), clients=_client_names(db))


# ---------- 엑셀 내려받기·올리기 (회사 엑셀과 같은 칸 순서) ----------

def _key(label):
    """머리글 맞추기용: 괄호 안 설명·띄어쓰기는 빼고 본다 (택배사(경기,일신,로젠) → 택배사)."""
    return re.sub(r"\s", "", re.sub(r"[(（].*?[)）]", "", str(label or "")))


def _xlsx(kind, rows):
    _, cols = TABLES[kind]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "택배 이력" if kind == "ship" else "거래처 연락처"
    ws.append(["No."] + [lb for _, lb, _, _ in cols])
    for i, r in enumerate(rows, 1):
        vals = []
        for f, _, t, _ in cols:
            v = r.get(f, "")
            if t == "num" and re.fullmatch(r"-?\d+(\.\d+)?", str(v or "")):
                v = float(v) if "." in str(v) else int(v)
            vals.append(v)
        ws.append([i] + vals)
    for i, (_, _, _, w) in enumerate(cols, 2):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(8, w // 7)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


@bp.route("/contacts/excel")
def contacts_excel():
    buf = _xlsx("contacts", _rows(get_db(), "contacts"))
    return send_file(buf, as_attachment=True, download_name="거래처 연락처.xlsx")


@bp.route("/ship/excel")
def ship_excel():
    month = request.args.get("month") or dt.date.today().isoformat()[:7]
    rows = [r for r in _rows(get_db(), "ship", month) if any(r.get(f) for f in ("ship_date", "client_name"))]
    name = "택배 이력 전체.xlsx" if month == "all" else f"택배 이력 {month}.xlsx"
    return send_file(_xlsx("ship", rows), as_attachment=True, download_name=name)


def read_excel(kind, data):
    """엑셀에서 머리글 줄을 찾아(상호·출고일 등) 칸 이름으로 맞춰 읽는다. 시트 이름·칸 위치가 달라도 된다."""
    _, cols = TABLES[kind]
    want = {_key(lb): f for f, lb, t, _ in cols if t != "auto"}
    want.update({"택배업체": "courier", "택배사": "courier", "배송지불": "pay", "기본배송": "pay", "업체명": "name"}
                if kind == "contacts" else {"택배사": "courier", "배송": "pay", "업체": "client_name"})
    if kind == "contacts":
        want.pop("업체", None)
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    out = []
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        for hi, row in enumerate(rows[:20]):
            m = {i: want[_key(v)] for i, v in enumerate(row) if _key(v) in want}
            if len(set(m.values())) >= 3:
                break
        else:
            continue
        for row in rows[hi + 1:]:
            rec = {}
            for i, f in m.items():
                v = row[i] if i < len(row) else None
                if isinstance(v, (dt.datetime, dt.date)):
                    v = v.strftime("%Y-%m-%d")
                elif isinstance(v, float) and v.is_integer():
                    v = int(v)
                rec[f] = _clean(kind, f, "" if v is None else v)
            if any(rec.values()):
                out.append(rec)
        if out:
            break
    return out


def _upload(kind):
    f = request.files.get("file")
    back = url_for("work.ship" if kind == "ship" else "work.contacts", month=request.form.get("month") or None)
    if readonly():
        flash("관리자 PC에서는 볼 수만 있습니다. 엑셀 올리기는 서버 PC 작업일지에서 해 주세요.", "error")
        return redirect(back)
    if not f or not f.filename:
        flash("엑셀 파일을 골라 주세요.", "error")
        return redirect(back)
    try:
        recs = read_excel(kind, f.read())
    except Exception as exc:
        flash(f"엑셀을 읽지 못했습니다: {exc}", "error")
        return redirect(back)
    if not recs:
        flash("엑셀에서 머리글(" + ("상호·전화번호" if kind == "contacts" else "출고일·거래처명") + " 등) 줄을 찾지 못했습니다.", "error")
        return redirect(back)
    table, cols = TABLES[kind]
    fields = [c for c, _, t, _ in cols if t != "auto"]
    db = get_db()
    have = {tuple((r[c] or "") for c in fields) for r in db.execute(f"SELECT * FROM {table}")}
    now = dt.datetime.now().isoformat(timespec="seconds")
    added = skipped = 0
    for rec in recs:
        vals = {c: rec.get(c, "") for c in fields}
        if kind == "ship" and not vals["receiver"]:
            vals["receiver"] = vals["client_name"]
        if kind == "contacts" and not vals["name"]:
            skipped += 1
            continue
        key = tuple(vals[c] for c in fields)
        if key in have:  # 같은 엑셀을 다시 올려도 두 번 들어가지 않게
            skipped += 1
            continue
        have.add(key)
        db.execute(f"INSERT INTO {table} ({', '.join(fields)}, updated_at) "
                   f"VALUES ({', '.join(':' + c for c in fields)}, :t)", {**vals, "t": now})
        added += 1
    db.commit()
    flash(f"엑셀에서 {added}줄을 넣었습니다." + (f" (이미 있거나 빈 줄 {skipped}줄은 건너뜀)" if skipped else ""))
    if kind == "ship" and added:
        months = sorted({r.get("ship_date", "")[:7] for r in recs if r.get("ship_date")})
        if len(months) > 1:
            back = url_for("work.ship", month="all")
        elif months:
            back = url_for("work.ship", month=months[0])
    return redirect(back)


@bp.route("/contacts/upload", methods=["POST"])
def contacts_upload():
    return _upload("contacts")


@bp.route("/ship/upload", methods=["POST"])
def ship_upload():
    return _upload("ship")
