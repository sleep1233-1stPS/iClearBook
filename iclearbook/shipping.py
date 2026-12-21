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

from flask import jsonify, render_template, request

from .db import get_db
from .work_views import bp

SCHEMA = """
CREATE TABLE IF NOT EXISTS wl_contacts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    phone TEXT DEFAULT '',
    address TEXT DEFAULT '',
    note TEXT DEFAULT '',
    courier TEXT DEFAULT '',
    pay TEXT DEFAULT '',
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
                           today=dt.date.today().isoformat())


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
    table, cols = TABLES[kind]
    fields = [f for f, _, t, _ in cols if t != "auto"]
    data = request.get_json(silent=True) or {}
    db = get_db()
    now = dt.datetime.now().isoformat(timespec="seconds")
    saved = 0
    for r in data.get("rows") or []:
        vals = {f: _clean(kind, f, r.get(f)) for f in fields}
        rid = r.get("id")
        if not any(vals.values()):
            if rid:  # 내용을 다 지운 줄 = 지우기
                db.execute(f"DELETE FROM {table} WHERE id = ?", (rid,))
            continue
        if kind == "ship" and not vals["receiver"]:
            vals["receiver"] = vals["client_name"]
        if rid:
            sets = ", ".join(f"{f} = :{f}" for f in fields)
            db.execute(f"UPDATE {table} SET {sets}, updated_at = :t WHERE id = :id", {**vals, "t": now, "id": rid})
        else:
            db.execute(f"INSERT INTO {table} ({', '.join(fields)}, updated_at) "
                       f"VALUES ({', '.join(':' + f for f in fields)}, :t)", {**vals, "t": now})
        saved += 1
    deleted = [int(i) for i in data.get("deleted") or [] if str(i).isdigit()]
    if deleted:
        db.executemany(f"DELETE FROM {table} WHERE id = ?", [(i,) for i in deleted])
    db.commit()
    month = data.get("month") or ""
    return jsonify(ok=True, saved=saved, deleted=len(deleted), rows=_rows(db, kind, month),
                   contacts=contact_map(db), clients=_client_names(db))
