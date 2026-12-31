import datetime as dt
import json
import os
import re
import tempfile

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for

from . import CATEGORIES, UNITS
from . import backup as bk
from . import pbimport
from . import docs
from . import bank as bank_mod
from . import ledger, mailer, pdf
from . import presets as pst
from . import excel_map
from . import pricegrid as grid
from . import sheetform
from . import slip_paste
from . import statements as stm
from . import worklog
from .db import close_db, get_db, get_settings, save_settings
from .importer import import_worklog, save_rows

bp = Blueprint("main", __name__)

CLIENT_FIELDS = ["name", "biz_no", "ceo", "phone", "mobile", "fax", "biz_type", "biz_item", "contact", "email",
                 "address", "payer_names", "opening_date", "memo", "overdue_note"]

SETTING_FIELDS = {
    "company": [
        ("company_name", "상호"), ("company_biz_no", "사업자번호"), ("company_ceo", "대표자"),
        ("company_phone", "전화번호"), ("company_address", "주소"),
        ("company_biz_type", "업태 (세금계산서용)"), ("company_biz_item", "종목 (세금계산서용)"),
        ("company_email", "세금계산서 담당 이메일"),
        ("company_bank_tax", "명세서 하단 1줄: 세금계산서 계좌 (예: 세금포함 - 기업은행 000-000000-00-000 예금주)"),
        ("company_bank_cash", "명세서 하단 2줄: 현금결제 계좌 (예: 현금결제 - 국민은행 000000-00-000000 예금주)"),
    ],
    "mail": [
        ("mail_address", "보내는 메일 주소"), ("mail_password", "메일 비밀번호 / 앱 비밀번호"),
        ("mail_login_id", "로그인 아이디 (보통 비워 두세요)"),
        ("mail_sender_name", "보내는 사람 이름"), ("mail_smtp_host", "SMTP 서버"),
        ("mail_smtp_port", "SMTP 포트"),
        ("mail_subject", "거래명세서 메일 제목 양식"), ("mail_body", "거래명세서 메일 본문 양식"),
        ("mail_attach_format", "거래명세서 첨부 형식"),
    ],
}
SETTING_DEFAULTS = {
    "mail_smtp_port": "465",
    "mail_attach_format": "png",
    "mail_subject": "[전달] 안녕하세요. {회사명} 입니다. {월}월 거래명세서 전달드립니다.",
    "mail_body": "{업체명} 담당자님 안녕하세요.\n{회사명} 입니다.\n\n{월}월 거래명세서를 첨부하여 전달드립니다.\n확인 부탁드립니다.\n\n감사합니다.",
}


def sidebar_context():
    """모든 화면 왼쪽 거래처 목록 (판매박사처럼). 미수 잔액도 함께 보여준다."""
    if request.endpoint in (None, "static", "main.statement_print", "main.statement_pdf", "main.pb_print", "main.pb_pdf",
                            "main.stamp_image", "main.nameplate_image", "main.shutdown") or request.endpoint.startswith("work."):
        return {}
    db = get_db()
    dues = ledger.dues(db)
    clients = [{"id": c["id"], "name": c["name"], "due": dues.get(c["id"], 0), "overdue": c["long_overdue"],
                "note": c["overdue_note"] or ""}
               for c in db.execute("SELECT id, name, long_overdue, overdue_note FROM clients ORDER BY name").fetchall()]
    current = None
    args = request.view_args or {}
    if "cid" in args:
        current = args["cid"]
    elif "sid" in args:
        r = db.execute("SELECT client_id FROM statements WHERE id = ?", (args["sid"],)).fetchone()
        current = r["client_id"] if r else None
    elif request.endpoint == "main.works":
        current = request.args.get("client", type=int)
    return {"side_clients": clients, "current_client": current,
            "side_show_due": get_settings(db).get("side_show_due") == "1",
            "wl_blocked": int(get_settings(db).get("worklog_auto_blocked") or 0),
            "client_docs": lambda cid: docs.month_docs(db, None, cid)}


def _form(fields):
    return {f: request.form.get(f, "").strip() for f in fields}


@bp.route("/")
def home():
    db = get_db()
    stats = {
        "clients": db.execute("SELECT COUNT(*) FROM clients").fetchone()[0],
        "works": db.execute("SELECT COUNT(*) FROM work_logs").fetchone()[0],
        "presets": db.execute("SELECT COUNT(*) FROM presets").fetchone()[0],
    }
    months = db.execute(
        "SELECT substr(work_date, 1, 7) AS month, COUNT(*) AS n FROM work_logs "
        "WHERE work_date IS NOT NULL GROUP BY month ORDER BY month DESC LIMIT 6"
    ).fetchall()
    return render_template("home.html", stats=stats, months=months)


# ---------- 거래처 ----------

@bp.route("/clients")
def clients():
    q = request.args.get("q", "").strip()
    rows = get_db().execute(
        "SELECT c.*, (SELECT COUNT(*) FROM presets p WHERE p.client_id = c.id) AS preset_count, "
        "(SELECT COUNT(*) FROM work_logs w WHERE w.client_id = c.id) AS work_count "
        "FROM clients c WHERE c.name LIKE ? ORDER BY c.name",
        (f"%{q}%",),
    ).fetchall()
    return render_template("clients.html", clients=rows, q=q)


@bp.route("/clients/new", methods=["GET", "POST"])
def client_new():
    if request.method == "POST":
        data = _form(CLIENT_FIELDS)
        if not data["name"]:
            flash("상호를 입력해 주세요.", "error")
            return render_template("client_form.html", client=data)
        db = get_db()
        if db.execute("SELECT 1 FROM clients WHERE name = ?", (data["name"],)).fetchone():
            flash("같은 상호의 거래처가 이미 있습니다.", "error")
            return render_template("client_form.html", client=data)
        cid = db.execute(
            f"INSERT INTO clients ({', '.join(CLIENT_FIELDS)}) VALUES ({', '.join('?' * len(CLIENT_FIELDS))})",
            [data[f] for f in CLIENT_FIELDS],
        ).lastrowid
        _save_opening(db, cid)
        _save_flags(db, cid)
        db.commit()
        flash("거래처를 추가했습니다.")
        return redirect(url_for("main.client_detail", cid=cid))
    return render_template("client_form.html", client={})


@bp.route("/clients/<int:cid>", methods=["GET", "POST"])
def client_detail(cid):
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    if client is None:
        flash("거래처를 찾을 수 없습니다.", "error")
        return redirect(url_for("main.clients"))
    if request.method == "POST":
        data = _form(CLIENT_FIELDS)
        if not data["name"]:
            flash("상호를 입력해 주세요.", "error")
        elif db.execute("SELECT 1 FROM clients WHERE name = ? AND id != ?", (data["name"], cid)).fetchone():
            flash("같은 상호의 거래처가 이미 있습니다.", "error")
        else:
            db.execute(
                f"UPDATE clients SET {', '.join(f + ' = ?' for f in CLIENT_FIELDS)} WHERE id = ?",
                [data[f] for f in CLIENT_FIELDS] + [cid],
            )
            db.execute("UPDATE work_logs SET client_name = ? WHERE client_id = ?", (data["name"], cid))
            _save_opening(db, cid)
            _save_flags(db, cid)
            db.commit()
            flash("저장했습니다.")
        return redirect(url_for("main.client_detail", cid=cid))
    return render_template("client_detail.html", client=client)


@bp.route("/clients/<int:cid>/totals")
def client_totals(cid):
    """거래처 합계 탭: 기간 매출·수금·구매·지불 합계와 해마다 합계 (원장 화면에서는 뺐다)"""
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    if client is None:
        return redirect(url_for("main.clients"))
    start, end = request.args.get("start") or "", request.args.get("end") or ""
    led = ledger.ledger(db, cid, start or None, end or None)
    def blank():
        return {"sales": 0, "receipts": 0, "buys": 0, "pays": 0, "dc": 0}

    years, months = {}, {}
    for e in led["rows"]:
        for bucket in (years.setdefault(e["date"][:4], blank()), months.setdefault(e["date"][:7], blank())):
            bucket["sales"] += e["sale"]
            bucket["receipts"] += e["receipt"]
            bucket["buys"] += e.get("buy", 0)
            bucket["pays"] += e.get("paid", 0)
            bucket["dc"] += e.get("dc", 0) if e.get("receipt") else 0
    for v in list(years.values()) + list(months.values()):
        v["net"] = v["sales"] - v["receipts"] - v["buys"] + v["pays"]
    by_year = [(y, v, sorted(((m, mv) for m, mv in months.items() if m[:4] == y)))
               for y, v in sorted(years.items(), reverse=True)]
    dc = sum(v["dc"] for v in years.values())
    return render_template("client_totals.html", client=client, led=led, start=start, end=end, years=by_year, dc=dc)


@bp.route("/clients/<int:cid>/prices")
def client_prices(cid):
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    if client is None:
        flash("거래처를 찾을 수 없습니다.", "error")
        return redirect(url_for("main.clients"))
    presets = _presets(db, cid)
    others = db.execute(
        "SELECT c.id, c.name FROM clients c WHERE c.id != ? AND EXISTS "
        "(SELECT 1 FROM presets p WHERE p.client_id = c.id) ORDER BY c.name",
        (cid,),
    ).fetchall()
    return render_template("client_prices.html", client=client, presets=presets, others=others,
                           unmapped=stm.unmapped_order_names(db, cid), rules=stm.order_name_rules(db, cid),
                           all_presets=db.execute("SELECT * FROM presets WHERE client_id = ? AND category != '인쇄' "
                                                  "ORDER BY category, sort_order, id", (cid,)).fetchall(),
                           CATS=[c for c in CATEGORIES if c != "인쇄"], CATEGORIES=CATEGORIES,
                           grid=grid.state(db, cid), used_fabrics=grid.used_fabrics(db, cid))


@bp.route("/clients/<int:cid>/prices/sheet", methods=["POST"])
def client_price_sheet(cid):
    """단가표(시트) 저장. 화면은 data 칸에 표 전체를 JSON 으로 보낸다."""
    db = get_db()
    if db.execute("SELECT 1 FROM clients WHERE id = ?", (cid,)).fetchone() is None:
        return jsonify(ok=False, error="거래처를 찾을 수 없습니다."), 404
    try:
        grid.save(db, cid, json.loads(request.form.get("data") or "{}"))
    except grid.GridError as exc:
        db.rollback()
        return jsonify(ok=False, error=str(exc)), 409
    except (ValueError, TypeError, KeyError, AttributeError):
        db.rollback()
        return jsonify(ok=False, error="단가표 내용을 읽을 수 없습니다."), 400
    db.commit()
    return jsonify(ok=True)


@bp.route("/clients/<int:cid>/prices/draft", methods=["POST"])
def client_price_draft(cid):
    """최근 1년 청구 내역으로 만든 단가 초안. 화면의 빈칸에만 채우고, 저장은 사용자가 확인한 뒤 누른다."""
    try:
        data = json.loads(request.form.get("data") or "{}")
        axes = [[{"id": int(a["id"]), "name": str(a["name"]), "keys": str(a.get("keys") or "")} for a in data.get(k) or []]
                for k in ("fabrics", "specials")]
    except (ValueError, TypeError, KeyError, AttributeError):
        return jsonify(ok=False, error="단가표 내용을 읽을 수 없습니다."), 400
    return jsonify(ok=True, **grid.draft(get_db(), cid, *axes))


@bp.route("/clients/<int:cid>/order-names", methods=["POST"])
def client_order_names(cid):
    """발주량 이름 정리: 새 단가로 등록 / 있는 단가로 연결 / 청구 안 함 / 정한 것 되돌리기 (이 거래처에만)."""
    db = get_db()
    f = request.form
    act, name = f.get("act", ""), f.get("name", "").strip()
    if act == "new" and name:
        try:
            price = _parse_price(f.get("unit_price") or "0")
        except ValueError:
            flash("단가는 숫자로 입력해 주세요.", "error")
            return redirect(url_for("main.client_prices", cid=cid) + "#order-names")
        cat = f.get("category") if f.get("category") in CATEGORIES else "유니폼"
        order = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM presets").fetchone()[0]
        db.execute("INSERT INTO presets (client_id, category, name, unit, unit_price, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
                   (cid, cat, name, f.get("unit") or "장", price, order))
        flash(f"'{name}' 을(를) 단가로 등록했습니다. 다음 명세서부터 따로 줄로 들어갑니다.")
    elif act == "link" and name and f.get("preset_id", type=int):
        db.execute("INSERT OR REPLACE INTO order_names (client_id, name, preset_id, skip) VALUES (?, ?, ?, 0)",
                   (cid, name, f.get("preset_id", type=int)))
        flash(f"'{name}' 을(를) 단가에 연결했습니다.")
    elif act == "skip" and name:
        db.execute("INSERT OR REPLACE INTO order_names (client_id, name, preset_id, skip) VALUES (?, ?, NULL, 1)", (cid, name))
        flash(f"'{name}' 은(는) 청구하지 않습니다. (아래에서 되돌릴 수 있음)")
    elif act == "undo":
        db.execute("DELETE FROM order_names WHERE id = ? AND client_id = ?", (f.get("rid", type=int), cid))
        flash("되돌렸습니다.")
    db.commit()
    return redirect(url_for("main.client_prices", cid=cid) + "#order-names")


def _save_flags(db, cid):
    vm = request.form.get("vat_mode", "")
    bb = request.form.get("bill_basis", "")
    db.execute("UPDATE clients SET mail_excel = ?, long_overdue = ?, vat_mode = ?, bill_basis = ? WHERE id = ?",
               (1 if request.form.get("mail_excel") else 0, 1 if request.form.get("long_overdue") else 0,
                vm if vm in stm.VAT_MODES else "", bb if bb in stm.BILL_BASIS else "", cid))


@bp.route("/clients/<int:cid>/overdue", methods=["POST"])
def client_overdue(cid):
    """장기미수(관리대상) 켜고 끄기·현재 상황 메모 (거래처 화면 위에서 바로)"""
    db = get_db()
    if "on" in request.form:
        db.execute("UPDATE clients SET long_overdue = ? WHERE id = ?", (1 if request.form["on"] == "1" else 0, cid))
    if "note" in request.form:
        db.execute("UPDATE clients SET overdue_note = ? WHERE id = ?", (request.form["note"].strip(), cid))
    db.commit()
    flash("장기미수 상황을 저장했습니다.")
    return redirect(request.referrer or url_for("main.client_ledger", cid=cid))


def _save_opening(db, cid):
    try:
        amount = _parse_price(request.form.get("opening_balance"))
    except ValueError:
        amount = 0
        flash("기초 미수금은 숫자로 입력해 주세요.", "error")
    db.execute("UPDATE clients SET opening_balance = ? WHERE id = ?", (amount, cid))


@bp.route("/clients/<int:cid>/statements")
def client_statements(cid):
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    if client is None:
        return redirect(url_for("main.clients"))
    rows = db.execute("SELECT * FROM statements WHERE client_id = ? ORDER BY period_start DESC, id DESC", (cid,)).fetchall()
    items = [{"s": r, **stm.totals(db.execute("SELECT qty, unit_price FROM statement_lines WHERE statement_id = ?",
                                              (r["id"],)).fetchall(), r["vat_mode"] or "")} for r in rows]
    return render_template("client_statements.html", client=client, items=items)


@bp.route("/clients/<int:cid>/ledger")
def client_ledger(cid):
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    if client is None:
        return redirect(url_for("main.clients"))
    start = request.args.get("start") or ""
    end = request.args.get("end") or ""
    led = ledger.ledger(db, cid, start or None, end or None)
    for e in led["rows"]:  # 판매박사처럼 전표를 누르면 아래에 품목이 보이게
        if e["ref"] and e["ref"][0] == "pb" and e.get("pb_kind") in ("판매", "구매"):
            e["lines"] = db.execute("SELECT item_name, spec, qty, unit, unit_price, amount FROM pb_lines "
                                    "WHERE slip_id = ? ORDER BY no, id", (e["ref"][1],)).fetchall()
        elif e["ref"] and e["ref"][0] == "statement":
            e["lines"] = db.execute("SELECT * FROM statement_lines WHERE statement_id = ? ORDER BY sort_order, id",
                                    (e["ref"][1],)).fetchall()
            t = stm.totals(e["lines"], db.execute("SELECT vat_mode FROM statements WHERE id = ?",
                                                  (e["ref"][1],)).fetchone()["vat_mode"] or "")
            e["supply"], e["vat"] = t["supply"], t["vat"]
        elif e["ref"] and e["ref"][0] == "purchase":
            e["lines"] = db.execute("SELECT * FROM purchase_lines WHERE purchase_id = ? ORDER BY sort_order, id",
                                    (e["ref"][1],)).fetchall()
            t = stm.totals(e["lines"], db.execute("SELECT vat_mode FROM purchases WHERE id = ?",
                                                  (e["ref"][1],)).fetchone()["vat_mode"] or "")
            e["supply"], e["vat"] = t["supply"], t["vat"]
    receipts = db.execute("SELECT * FROM receipts WHERE client_id = ? ORDER BY rec_date DESC, id DESC", (cid,)).fetchall()
    payments = db.execute("SELECT * FROM payments WHERE client_id = ? ORDER BY pay_date DESC, id DESC", (cid,)).fetchall()
    return render_template("client_ledger.html", client=client, led=led, start=start, end=end,
                           receipts=receipts, payments=payments, today=dt.date.today().isoformat())


@bp.route("/clients/<int:cid>/receipts", methods=["POST"])
def receipt_add(cid):
    """수금·지불 저장. 한 창에 왼쪽 수금·오른쪽 지불이 같이 있고, 금액을 넣은 쪽만 저장한다."""
    db = get_db()
    f = request.form
    if "r_amount" in f or "p_amount" in f:
        raw = [(k, f.get(p + "_date", ""), f.get(p + "_method", ""), f.get(p + "_amount", ""), f.get(p + "_memo", ""))
               for p, k in (("r", "수금"), ("p", "지불")) if f.get(p + "_amount", "").strip()]
    else:  # 예전 방식 (방향 하나)
        raw = [(f.get("direction") or "수금", f.get("rec_date", ""), f.get("method", ""), f.get("amount", ""), f.get("memo", ""))]
    sides, bad = [], not raw
    for kind, date, method, amount, memo in raw:
        try:
            amount = _parse_price(amount)
        except ValueError:
            amount = 0
        if amount <= 0 or not date:
            bad = True
        sides.append((kind, date, method or "통장", amount, memo.strip()))
    eid = f.get("edit_id", type=int)
    is_pb = bool(f.get("pb"))
    if bad:
        flash("날짜와 금액을 입력해 주세요.", "error")
    else:
        done = []
        for kind, date, method, amount, memo in sides:
            if eid and is_pb:
                pbimport.save_edit(db, eid, {"slip_date": date, "method": method, "title": memo or f"{method} {kind}",
                                             ("receipt" if kind == "수금" else "paid"): amount})
            elif eid:
                table, dcol = ("payments", "pay_date") if kind == "지불" else ("receipts", "rec_date")
                db.execute(f"UPDATE {table} SET {dcol} = ?, amount = ?, method = ?, memo = ? WHERE id = ? AND client_id = ?",
                           (date, amount, method, memo, eid, cid))
            elif kind == "지불":
                db.execute("INSERT INTO payments (client_id, pay_date, amount, method, memo) VALUES (?, ?, ?, ?, ?)",
                           (cid, date, amount, method, memo))
            else:
                db.execute("INSERT INTO receipts (client_id, rec_date, amount, method, memo) VALUES (?, ?, ?, ?, ?)",
                           (cid, date, amount, method, memo))
            done.append(f"{kind} {amount:,}원")
        db.commit()
        flash(("고쳤습니다: " if eid else "기록했습니다: ") + ", ".join(done))
    if f.get("popup"):
        if bad:
            kind = sides[0][0] if sides else "수금"
            return redirect(url_for("main.money_new", cid=cid, kind=kind if eid else None, popup=1,
                                    edit=eid or None, pb=1 if is_pb else None))
        return render_template("popup_done.html", print_url="")
    return redirect(url_for("main.client_ledger", cid=cid))


def _auto_memo(lines):
    if not lines:
        return ""
    first = lines[0]["item_name"] or lines[0]["spec"]
    return first + (f" 외 {len(lines) - 1}건" if len(lines) > 1 else "")


def _slip_get(db, kind, sid, cid, pb=False):
    """고칠 판매(명세서)·구매 전표. 작업일지에서 만든 명세서(작업 연결 줄 있음)는 여기서 고치지 않는다.
    pb=True 면 판매박사에서 가져온 전표."""
    if pb:
        h = db.execute("SELECT id, slip_date AS date, vat_mode, vat, title AS memo FROM pb_slips "
                       "WHERE id = ? AND client_id = ? AND kind = ?", (sid, cid, kind)).fetchone()
        if h is None:
            return None
        rows = db.execute("SELECT item_name, spec, unit, qty, unit_price, amount FROM pb_lines WHERE slip_id = ? "
                          "ORDER BY no, id", (sid,)).fetchall()
        vm = pbimport.OUR_VAT.get(h["vat_mode"] or "", "" if h["vat"] else "없음")
        return {"id": h["id"], "date": h["date"], "vat_mode": vm, "memo": h["memo"], "pb": True,
                "lines": [pbimport.editable_line(r) for r in rows]}
    if kind == "판매":
        h = db.execute("SELECT id, issue_date AS date, vat_mode, memo FROM statements WHERE id = ? AND client_id = ? "
                       "AND status = '확정'", (sid, cid)).fetchone()
        rows = db.execute("SELECT item_name, spec, unit, qty, unit_price, work_log_id FROM statement_lines "
                          "WHERE statement_id = ? ORDER BY sort_order, id", (sid,)).fetchall() if h else []
        if any(r["work_log_id"] for r in rows):
            return None
    else:
        h = db.execute("SELECT id, buy_date AS date, vat_mode, memo FROM purchases WHERE id = ? AND client_id = ?",
                       (sid, cid)).fetchone()
        rows = db.execute("SELECT item_name, spec, unit, qty, unit_price FROM purchase_lines WHERE purchase_id = ? "
                          "ORDER BY sort_order, id", (sid,)).fetchall() if h else []
    if h is None:
        return None
    return {**dict(h), "lines": [{k: r[k] for k in ("item_name", "spec", "unit", "qty", "unit_price")} for r in rows]}


def _slip_form_again(db, client, kind, f):
    """입력 오류 때 적은 내용을 그대로 다시 보여 준다."""
    lines = [{"item_name": a, "spec": b, "unit": c, "qty": d, "unit_price": e}
             for a, b, c, d, e in zip(*(f.getlist(k) for k in ("item_name", "spec", "unit", "qty", "unit_price")))
             if any(x.strip() for x in (a, b, c, d, e))]
    eid = f.get("edit_id", type=int)
    return render_template("slip_form.html", client=client, kind=kind, form=f, presets=_slip_presets(db, client["id"]),
                           today_iso=dt.date.today().isoformat(), popup=bool(f.get("popup")), init_lines=lines,
                           edit={"id": eid, "pb": bool(f.get("pb"))} if eid else None)


@bp.route("/clients/<int:cid>/slip", methods=["GET", "POST"])
def slip_new(cid):
    """판매박사처럼 판매·구매 전표를 손으로 입력한다. 판매는 확정된 거래명세서로, 구매는 매입 전표로 저장."""
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    if client is None:
        return redirect(url_for("main.clients"))
    kind = request.values.get("kind", "판매")
    if kind not in ("판매", "구매"):
        kind = "판매"
    if request.method == "POST":
        f = request.form
        date = f.get("date", "")
        vat_mode = f.get("vat_mode", "")
        vat_mode = vat_mode if vat_mode in stm.VAT_MODES else ""
        lines = []
        for item, spec, unit, qty, price in zip(*(f.getlist(k) for k in ("item_name", "spec", "unit", "qty", "unit_price"))):
            if not (item.strip() or spec.strip()):
                continue
            try:
                lines.append({"item_name": item.strip(), "spec": spec.strip(), "unit": unit.strip(),
                              "qty": float(qty.replace(",", "") or 0), "unit_price": _parse_price(price)})
            except ValueError:
                flash(f"'{item or spec}' 줄의 수량·단가를 숫자로 넣어 주세요.", "error")
                return _slip_form_again(db, client, kind, f)
        if not date or not lines:
            flash("날짜와 품목을 한 줄 이상 넣어 주세요.", "error")
            return _slip_form_again(db, client, kind, f)
        memo = f.get("memo", "").strip() or _auto_memo(lines)
        eid = f.get("edit_id", type=int)
        is_pb = bool(f.get("pb"))
        if eid:
            if _slip_get(db, kind, eid, cid, pb=is_pb) is None:
                flash("고칠 전표를 찾지 못했습니다.", "error")
                return redirect(url_for("main.client_ledger", cid=cid))
            pid = eid
            if is_pb:
                orig = _slip_get(db, kind, eid, cid, pb=True)
                key_of = lambda ls: [(l["item_name"], l["spec"], l["unit"], round(float(l["qty"] or 0), 4),  # noqa: E731
                                      round(float(l["unit_price"] or 0), 2)) for l in ls]
                slip = {"slip_date": date, "title": memo}
                if key_of(orig["lines"]) != key_of(lines) or orig["vat_mode"] != vat_mode:
                    # 품목이 바뀌었을 때만 금액을 다시 계산 (판매박사 줄별 부가세 반올림 1원 차이를 건드리지 않게)
                    t = stm.totals(lines, vat_mode)
                    slip.update({"supply": t["supply"], "vat": t["vat"], "vat_mode": pbimport.PB_VAT.get(vat_mode, ""),
                             ("sale" if kind == "판매" else "buy"): t["total"]})
                    pbimport.save_edit(db, pid, slip, lines)
                else:
                    pbimport.save_edit(db, pid, slip)
            elif kind == "판매":
                start, end = stm.month_range(date[:7])
                db.execute("UPDATE statements SET period_start = ?, period_end = ?, issue_date = ?, memo = ?, vat_mode = ? "
                           "WHERE id = ?", (start, end, date, memo, vat_mode, pid))
                table, key = "statement_lines", "statement_id"
            else:
                db.execute("UPDATE purchases SET buy_date = ?, vat_mode = ?, memo = ? WHERE id = ?", (date, vat_mode, memo, pid))
                table, key = "purchase_lines", "purchase_id"
            if not is_pb:
                db.execute(f"DELETE FROM {table} WHERE {key} = ?", (pid,))
        elif kind == "판매":
            start, end = stm.month_range(date[:7])
            pid = db.execute(
                "INSERT INTO statements (client_id, period_start, period_end, issue_date, status, memo, vat_mode, confirmed_at) "
                "VALUES (?, ?, ?, ?, '확정', ?, ?, datetime('now', 'localtime'))",
                (cid, start, end, date, memo, vat_mode)).lastrowid
            table, key = "statement_lines", "statement_id"
        else:
            pid = db.execute("INSERT INTO purchases (client_id, buy_date, vat_mode, memo) VALUES (?, ?, ?, ?)",
                             (cid, date, vat_mode, memo)).lastrowid
            table, key = "purchase_lines", "purchase_id"
        for i, l in enumerate([] if eid and is_pb else lines, 1):
            db.execute(f"INSERT INTO {table} ({key}, item_name, spec, unit, qty, unit_price, sort_order) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", (pid, l["item_name"], l["spec"], l["unit"], l["qty"], l["unit_price"], i))
        db.commit()
        total = stm.totals(lines, vat_mode)["total"]
        flash(f"{kind} 전표를 {'고쳤습니다' if eid else '저장했습니다'}: {memo} {total:,}원")
        dropped = f.getlist("dropped")  # 작업일지 붙여넣기에서 짐작한 줄 중 단가 없이 남겨 둔 것 (화면에서 뺌)
        if dropped:
            flash(f"단가를 넣지 않은 짐작 줄 {len(dropped)}개는 전표에 넣지 않았습니다: " + ", ".join(d[:60] for d in dropped[:10]))
        if f.get("popup"):
            if f.get("then") == "more":
                return redirect(url_for("main.slip_new", cid=cid, kind=kind, popup=1, dirty=1))
            print_url = url_for("main.statement_print", sid=pid) if kind == "판매" and f.get("then") == "print" and not (eid and is_pb) else ""
            return render_template("popup_done.html", print_url=print_url)
        if kind == "판매" and f.get("then") == "print" and not (eid and is_pb):
            return redirect(url_for("main.statement_print", sid=pid))
        if f.get("then") == "more":
            return redirect(url_for("main.slip_new", cid=cid, kind=kind))
        return redirect(url_for("main.client_ledger", cid=cid))
    form, init_lines, edit = {}, [], None
    eid = request.args.get("edit", type=int)
    if eid:
        edit = _slip_get(db, kind, eid, cid, pb=bool(request.args.get("pb")))
        if edit is None:
            flash("고칠 전표를 찾지 못했습니다.", "error")
            return redirect(url_for("main.client_ledger", cid=cid))
        init_lines = edit["lines"]
        auto = _auto_memo(init_lines)
        form = {"date": edit["date"], "vat_mode": edit["vat_mode"] or "",
                "memo": "" if edit["memo"] == auto else edit["memo"]}
    if not edit and kind == "판매":
        form["vat_mode"] = client["vat_mode"] or ""  # 거래처 기본 부가세
    return render_template("slip_form.html", client=client, kind=kind, form=form, presets=_slip_presets(db, cid),
                           today_iso=dt.date.today().isoformat(), popup=bool(request.args.get("popup")),
                           dirty=bool(request.args.get("dirty")), init_lines=init_lines, edit=edit)


@bp.route("/clients/<int:cid>/slip/paste", methods=["POST"])
def slip_paste_worklog(cid):
    """작업일지 엑셀에서 복사한 줄 → 판매 입력 줄 (저장하지 않고 화면에 채울 내용만)."""
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    if client is None:
        return jsonify({"worklog": False}), 404
    return jsonify(slip_paste.build(db, client, request.form.get("text", ""), request.form.get("as_client", "")))


@bp.route("/clients/<int:cid>/money")
def money_new(cid):
    """수금·지불 입력 (팝업 하나: 왼쪽 수금, 오른쪽 지불). 고칠 때는 고치는 쪽만 보인다."""
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    if client is None:
        return redirect(url_for("main.clients"))
    kind = request.args.get("kind") if request.args.get("kind") in ("수금", "지불") else ""
    edit = None
    eid = request.args.get("edit", type=int)
    if eid and kind:
        if request.args.get("pb"):
            r = db.execute("SELECT id, slip_date AS date, receipt, paid, method, title FROM pb_slips "
                           "WHERE id = ? AND client_id = ? AND kind = ?", (eid, cid, kind)).fetchone()
            if r:
                method = r["method"] or "통장"
                edit = {"id": r["id"], "date": r["date"], "method": method, "pb": True,
                        "amount": round(r["receipt"] if kind == "수금" else r["paid"]),
                        "memo": "" if r["title"] in (f"{method} {kind}", kind) else r["title"]}
        else:
            sql = ("SELECT id, pay_date AS date, amount, method, memo FROM payments" if kind == "지불"
                   else "SELECT id, rec_date AS date, amount, method, memo FROM receipts")
            r = db.execute(sql + " WHERE id = ? AND client_id = ?", (eid, cid)).fetchone()
            edit = dict(r) if r else None
    return render_template("money_form.html", client=client, kind=kind, popup=bool(request.args.get("popup")),
                           today=dt.date.today().isoformat(), edit=edit)


@bp.route("/slips/search")
def slip_search():
    """이전 전표 불러오기: 기본은 지금 거래처, q 가 있으면 상호로 다른 거래처 전표를 찾는다."""
    db = get_db()
    kind = "구매" if request.args.get("kind") == "구매" else "판매"
    q = request.args.get("q", "").strip()
    if q:
        cids = [r["id"] for r in db.execute("SELECT id FROM clients WHERE name LIKE ? ORDER BY name LIMIT 30",
                                            (f"%{q}%",))]
    else:
        cids = [request.args.get("cid", type=int)]
    names = {r["id"]: r["name"] for r in db.execute(
        f"SELECT id, name FROM clients WHERE id IN ({','.join('?' * len(cids))})", cids)} if cids else {}
    slips = []
    for cid in cids:
        if kind == "판매":
            for st in db.execute("SELECT * FROM statements WHERE client_id = ? ORDER BY issue_date DESC, id DESC LIMIT 20",
                                 (cid,)):
                lines = db.execute("SELECT item_name, spec, qty, unit, unit_price FROM statement_lines "
                                   "WHERE statement_id = ? ORDER BY sort_order, id", (st["id"],)).fetchall()
                slips.append({"date": st["issue_date"], "title": st["memo"] or f"{st['period_start'][:7]} 거래명세서",
                              "vat_mode": st["vat_mode"] or "", "lines": [dict(l) for l in lines],
                              "total": stm.totals(lines, st["vat_mode"] or "")["total"], "client": names.get(cid, "")})
        else:
            for pu in db.execute("SELECT * FROM purchases WHERE client_id = ? ORDER BY buy_date DESC, id DESC LIMIT 20",
                                 (cid,)):
                lines = db.execute("SELECT item_name, spec, qty, unit, unit_price FROM purchase_lines "
                                   "WHERE purchase_id = ? ORDER BY sort_order, id", (pu["id"],)).fetchall()
                slips.append({"date": pu["buy_date"], "title": pu["memo"], "vat_mode": pu["vat_mode"] or "",
                              "lines": [dict(l) for l in lines], "client": names.get(cid, ""),
                              "total": stm.totals(lines, pu["vat_mode"] or "")["total"]})
        modes = {"부가세처리": "", "부가세없음": "없음", "상품에세액": "포함"}
        for ps in db.execute("SELECT * FROM pb_slips WHERE client_id = ? AND kind = ? ORDER BY slip_date DESC, id DESC "
                             "LIMIT 20", (cid, kind)):
            lines = db.execute("SELECT item_name, spec, qty, unit, unit_price FROM pb_lines WHERE slip_id = ? "
                               "ORDER BY no, id", (ps["id"],)).fetchall()
            slips.append({"date": ps["slip_date"], "title": ps["title"] + " (판매박사)", "lines": [dict(l) for l in lines],
                          "vat_mode": modes.get(ps["vat_mode"]), "client": names.get(cid, ""),
                          "total": ps["sale"] if kind == "판매" else ps["buy"]})
    slips = [s for s in slips if s["lines"]]
    slips.sort(key=lambda s: s["date"], reverse=True)
    return jsonify({"slips": slips[:60]})


def _slip_presets(db, cid):
    rows = grid.variants(db, cid) + db.execute(
        "SELECT name, unit, unit_price, category FROM presets WHERE client_id IS NULL ORDER BY sort_order, id").fetchall()
    seen, out = set(), []
    for r in rows:
        if r["name"] not in seen:
            seen.add(r["name"])
            out.append(dict(r))
    return out


@bp.route("/purchases/<int:pid>/delete", methods=["POST"])
def purchase_delete(pid):
    db = get_db()
    r = db.execute("SELECT client_id FROM purchases WHERE id = ?", (pid,)).fetchone()
    db.execute("DELETE FROM purchase_lines WHERE purchase_id = ?", (pid,))
    db.execute("DELETE FROM purchases WHERE id = ?", (pid,))
    db.commit()
    flash("구매 전표를 지웠습니다.")
    return redirect(url_for("main.client_ledger", cid=r["client_id"]) if r else url_for("main.clients"))


@bp.route("/payments/<int:pid>/delete", methods=["POST"])
def payment_delete(pid):
    db = get_db()
    r = db.execute("SELECT client_id FROM payments WHERE id = ?", (pid,)).fetchone()
    db.execute("DELETE FROM payments WHERE id = ?", (pid,))
    db.commit()
    return redirect(url_for("main.client_ledger", cid=r["client_id"]) if r else url_for("main.clients"))


@bp.route("/receipts/<int:rid>/delete", methods=["POST"])
def receipt_delete(rid):
    db = get_db()
    r = db.execute("SELECT client_id FROM receipts WHERE id = ?", (rid,)).fetchone()
    db.execute("DELETE FROM receipts WHERE id = ?", (rid,))
    db.commit()
    return redirect(url_for("main.client_ledger", cid=r["client_id"]) if r else url_for("main.clients"))


@bp.route("/clients/<int:cid>/memo", methods=["POST"])
def client_memo(cid):
    db = get_db()
    db.execute("UPDATE clients SET memo = ? WHERE id = ?", (request.form.get("memo", "").strip(), cid))
    db.commit()
    flash("메모를 저장했습니다.")
    return redirect(request.referrer or url_for("main.client_detail", cid=cid))


@bp.route("/clients/<int:cid>/delete", methods=["POST"])
def client_delete(cid):
    db = get_db()
    used = db.execute("SELECT COUNT(*) FROM work_logs WHERE client_id = ?", (cid,)).fetchone()[0]
    if used:
        flash(f"작업 {used}건이 연결된 거래처라 삭제할 수 없습니다.", "error")
        return redirect(url_for("main.client_detail", cid=cid))
    db.execute("DELETE FROM clients WHERE id = ?", (cid,))
    db.commit()
    flash("거래처를 삭제했습니다.")
    return redirect(url_for("main.clients"))


# ---------- 단가 프리셋 ----------

def _presets(db, client_id):
    if client_id is None:
        sql, args = "SELECT * FROM presets WHERE client_id IS NULL", ()
    else:
        sql, args = "SELECT * FROM presets WHERE client_id = ?", (client_id,)
    rows = db.execute(sql + " ORDER BY sort_order, id", args).fetchall()
    grouped = {c: [] for c in CATEGORIES}
    for r in rows:
        item = dict(r)
        item["parts"] = pst.parts_of(db, r["id"]) if r["category"] == "유니폼" else []
        grouped.setdefault(r["category"], []).append(item)
    return grouped


def _back(client_id):
    if client_id:
        return redirect(url_for("main.client_prices", cid=client_id))
    return redirect(url_for("main.common_presets"))


def _parse_price(text):
    text = (text or "").replace(",", "").strip()
    return int(float(text)) if text else 0


@bp.route("/presets")
def common_presets():
    return render_template("presets.html", presets=_presets(get_db(), None))


@bp.route("/presets/add", methods=["POST"])
def preset_add():
    client_id = request.form.get("client_id", type=int)
    category, name, unit = (request.form.get(k, "").strip() for k in ("category", "name", "unit"))
    try:
        price = _parse_price(request.form.get("unit_price"))
    except ValueError:
        flash("단가는 숫자로 입력해 주세요.", "error")
        return _back(client_id)
    if category not in CATEGORIES or not name or not unit:
        flash("분류, 품목명, 단위를 모두 입력해 주세요.", "error")
        return _back(client_id)
    db = get_db()
    order = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM presets").fetchone()[0]
    db.execute(
        "INSERT INTO presets (client_id, category, name, unit, unit_price, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
        (client_id, category, name, unit, price, order),
    )
    db.commit()
    return _back(client_id)


@bp.route("/presets/<int:pid>/update", methods=["POST"])
def preset_update(pid):
    db = get_db()
    row = db.execute("SELECT * FROM presets WHERE id = ?", (pid,)).fetchone()
    if row is None:
        return redirect(url_for("main.common_presets"))
    name, unit = request.form.get("name", "").strip(), request.form.get("unit", "").strip()
    try:
        price = _parse_price(request.form.get("unit_price"))
    except ValueError:
        flash("단가는 숫자로 입력해 주세요.", "error")
        return _back(row["client_id"])
    if name and unit:
        db.execute("UPDATE presets SET name = ?, unit = ?, unit_price = ? WHERE id = ?", (name, unit, price, pid))
        pst.recompute_sets(db, row["client_id"])
        db.commit()
        flash("프리셋을 저장했습니다.")
    return _back(row["client_id"])


@bp.route("/presets/<int:pid>/delete", methods=["POST"])
def preset_delete(pid):
    db = get_db()
    row = db.execute("SELECT client_id FROM presets WHERE id = ?", (pid,)).fetchone()
    db.execute("DELETE FROM presets WHERE id = ?", (pid,))
    if row:
        pst.recompute_sets(db, row["client_id"])
    db.commit()
    return _back(row["client_id"] if row else None)


@bp.route("/clients/<int:cid>/presets/copy", methods=["POST"])
def preset_copy(cid):
    """다른 업체(또는 공통) 프리셋을 세트 구성까지 이 업체로 복사한다."""
    src = request.form.get("source", "")
    db = get_db()
    copied = pst.copy_presets(db, None if src == "common" else int(src or 0), cid)
    db.commit()
    flash(f"프리셋 {copied}개를 복사했습니다.")
    return _back(cid)


@bp.route("/presets/<int:pid>/parts/add", methods=["POST"])
def preset_part_add(pid):
    db = get_db()
    st = db.execute("SELECT * FROM presets WHERE id = ?", (pid,)).fetchone()
    part = db.execute("SELECT * FROM presets WHERE id = ?", (request.form.get("part_id", type=int),)).fetchone()
    qty = max(request.form.get("qty", 1, type=int) or 1, 1)
    if st and part and part["client_id"] == st["client_id"] and part["category"] == "재단":
        db.execute("INSERT INTO preset_parts (set_id, part_id, qty) VALUES (?, ?, ?)", (pid, part["id"], qty))
        pst.recompute_sets(db, st["client_id"])
        db.commit()
    return _back(st["client_id"] if st else None)


@bp.route("/presets/parts/<int:ppid>/delete", methods=["POST"])
def preset_part_delete(ppid):
    db = get_db()
    row = db.execute(
        "SELECT p.client_id FROM preset_parts pp JOIN presets p ON p.id = pp.set_id WHERE pp.id = ?", (ppid,)
    ).fetchone()
    db.execute("DELETE FROM preset_parts WHERE id = ?", (ppid,))
    if row:
        pst.recompute_sets(db, row["client_id"])
    db.commit()
    return _back(row["client_id"] if row else None)


# ---------- 작업 목록 ----------

@bp.route("/works/live")
def works_live():
    """작업일지 입력 화면을 관리자 프로그램 안에서 (사용자 요청 2026-12-22: 새 창 대신 같은 메뉴 안에서).
    서버 PC에 연결 코드로 이어져 있으면 서버 PC의 작업일지를 그대로 띄운다 → 고친 내용은 서버에 저장되고
    1분마다 가져오기로 이 PC에도 들어온다. 서버가 따로 없으면(이 PC가 작업일지 서버) 이 PC 화면."""
    from . import wlsync
    db = get_db()
    folder = wlsync.folder_of(db)
    page = request.args.get("page", "sheet")
    path = {"sheet": "/work/sheet", "list": "/work/", "ship": "/work/ship", "contacts": "/work/contacts"}.get(page, "/work/sheet")
    if folder and wlsync.is_url(folder):
        src, where = wlsync.server_base(folder) + path, "server"
    else:
        src, where = path, ("folder" if folder else "local")
    return render_template("works_live.html", src=src, where=where, page=page)


@bp.route("/works")
def works():
    db = get_db()
    month = request.args.get("month", "")
    client_id = request.args.get("client", type=int)
    status = request.args.get("status", "")
    where, args = ["1 = 1"], []
    if month:
        where.append("substr(w.work_date, 1, 7) = ?")
        args.append(month)
    if client_id:
        where.append("w.client_id = ?")
        args.append(client_id)
    if status:
        where.append("w.ledger_status = ?" if status != "없음" else "w.ledger_status = ''")
        if status != "없음":
            args.append(status)
    rows = db.execute(
        f"SELECT w.* FROM work_logs w WHERE {' AND '.join(where)} ORDER BY w.work_date, w.source_no", args
    ).fetchall()
    months = [r[0] for r in db.execute(
        "SELECT DISTINCT substr(work_date, 1, 7) FROM work_logs WHERE work_date IS NOT NULL ORDER BY 1 DESC"
    )]
    clients = db.execute("SELECT id, name FROM clients ORDER BY name").fetchall()
    totals = {}
    for r in rows:
        if r["work_qty"] is not None:
            totals[r["unit"] or "(단위 없음)"] = totals.get(r["unit"] or "(단위 없음)", 0) + r["work_qty"]
    wl_pending = db.execute(
        "SELECT (SELECT COUNT(*) FROM work_options WHERE kind = 'fabric' AND status != '') + "
        "(SELECT COUNT(DISTINCT client_name) FROM work_logs WHERE client_id IS NULL AND client_name != '')"
    ).fetchone()[0]
    return render_template(
        "works.html", works=rows, months=months, clients=clients, totals=totals,
        month=month, client_id=client_id, status=status, wl_pending=wl_pending,
        form_labels=sheetform.labels(sheetform.get_form(db)), form_extra=sheetform.customs(sheetform.get_form(db)),
    )


@bp.route("/works/import", methods=["GET", "POST"])
def works_import():
    def done(result):
        flash(
            f"{result['rows']}건을 읽었습니다. 새로 추가 {result['added']}건, 갱신 {result['updated']}건, "
            f"새 거래처 {result['new_clients']}곳."
        )
        return redirect(url_for("main.works"))

    if request.args.get("f"):  # 다른 양식: 열 맞추기
        def save(works, source, keep):
            db = get_db()
            works = [worklog.apply_aliases(db, w) for w in works]
            return done(save_rows(db, excel_map.number_rows(db, works, source), source, keep))
        return excel_map.page(request.args["f"], "main.works_import", save)
    if request.method == "POST":
        file = request.files.get("file")
        if not file or not file.filename:
            flash("엑셀 파일을 골라 주세요.", "error")
            return redirect(url_for("main.works_import"))
        if not file.filename.lower().endswith((".xlsx", ".xlsm", ".xls")):
            flash("엑셀 파일(.xlsx, .xlsm, .xls)만 불러올 수 있습니다.", "error")
            return redirect(url_for("main.works_import"))
        name = os.path.basename(file.filename)
        return excel_map.receive(file, "main.works_import", lambda tmp: done(import_worklog(get_db(), tmp, source_name=name)))
    return render_template("import.html")


@bp.route("/works/<int:wid>/delete", methods=["POST"])
def work_delete(wid):
    db = get_db()
    db.execute("DELETE FROM work_logs WHERE id = ?", (wid,))
    db.commit()
    flash("작업을 삭제했습니다.")
    return redirect(request.referrer or url_for("main.works"))


# ---------- 설정 ----------

@bp.route("/settings", methods=["GET", "POST"])
def settings():
    db = get_db()
    keys = [k for group in SETTING_FIELDS.values() for k, _ in group]
    if request.method == "POST":
        save_settings(db, {**{k: request.form.get(k, "") for k in keys},
                           "show_balance": "1" if request.form.get("show_balance") else "",
                           "side_show_due": "1" if request.form.get("side_show_due") else ""})
        stamp = request.files.get("stamp")
        if stamp and stamp.filename:
            if not stamp.filename.lower().endswith(".png"):
                flash("도장 이미지는 PNG 파일만 올릴 수 있습니다.", "error")
                return redirect(url_for("main.settings"))
            stamp.save(_stamp_path())
        if request.form.get("stamp_delete") and os.path.exists(_stamp_path()):
            os.remove(_stamp_path())
        plate = request.files.get("nameplate")  # 명판: 증명서·확인서에 인감과 함께 찍힘
        if plate and plate.filename:
            if not plate.filename.lower().endswith(".png"):
                flash("명판 이미지는 PNG 파일만 올릴 수 있습니다.", "error")
                return redirect(url_for("main.settings"))
            plate.save(_plate_path())
        if request.form.get("nameplate_delete") and os.path.exists(_plate_path()):
            os.remove(_plate_path())
        flash("설정을 저장했습니다.")
        return redirect(url_for("main.settings"))
    values = {**SETTING_DEFAULTS, **get_settings(db)}
    if not (values.get("company_bank_tax") or values.get("company_bank_cash")) and values.get("company_bank_note"):
        old = (values["company_bank_note"].splitlines() + ["", ""])[:2]  # 예전 한 칸짜리 안내를 두 칸으로 옮겨 보여 줌
        values["company_bank_tax"], values["company_bank_cash"] = old[0].strip(), old[1].strip()
    return render_template("settings.html", fields=SETTING_FIELDS, values=values, attach_formats=ATTACH_FORMATS,
                           has_stamp=os.path.exists(_stamp_path()), has_plate=os.path.exists(_plate_path()))


# ---------- 백업·복원 ----------

@bp.route("/backup")
def backup_page():
    db_path = current_app.config["DATABASE"]
    opts = bk.read_options(db_path)
    return render_template("backup.html", opts=opts, backups=bk.list_backups(opts["dir"]),
                           default_dir=bk.default_dir(db_path))


@bp.route("/backup/settings", methods=["POST"])
def backup_settings():
    folder = request.form.get("backup_dir", "").strip().strip('"')
    keep = request.form.get("backup_keep", "").strip() or str(bk.DEFAULT_KEEP)
    if not keep.isdigit() or int(keep) < 1:
        flash("보관 개수는 1 이상의 숫자로 넣어 주세요.", "error")
        return redirect(url_for("main.backup_page"))
    if folder:
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            flash(f"백업 폴더를 만들 수 없습니다: {folder} ({exc})", "error")
            return redirect(url_for("main.backup_page"))
    save_settings(get_db(), {"backup_dir": folder, "backup_keep": keep,
                             "backup_on_exit": "1" if request.form.get("backup_on_exit") else "0"})
    flash("백업 설정을 저장했습니다.")
    return redirect(url_for("main.backup_page"))


@bp.route("/backup/now", methods=["POST"])
def backup_now():
    try:
        path = bk.make_backup(current_app.config["DATABASE"])
        flash(f"백업했습니다: {path}")
    except bk.BackupError as exc:
        flash(str(exc), "error")
    return redirect(url_for("main.backup_page"))


@bp.route("/backup/restore", methods=["POST"])
def backup_restore():
    db_path = current_app.config["DATABASE"]
    tmp = None
    name = request.form.get("name", "")
    upload = request.files.get("file")
    if name:
        found = [b for b in bk.list_backups(bk.read_options(db_path)["dir"]) if b["name"] == name]
        if not found:
            flash("그 백업 파일을 찾을 수 없습니다.", "error")
            return redirect(url_for("main.backup_page"))
        src = found[0]["path"]
    elif upload and upload.filename:
        fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(upload.filename)[1])
        os.close(fd)
        upload.save(tmp)
        src = tmp
    else:
        flash("복원할 백업 파일을 고르세요.", "error")
        return redirect(url_for("main.backup_page"))
    close_db()
    try:
        safety = bk.restore(db_path, src)
        flash(f"복원했습니다 ({name or upload.filename}). 복원 전 장부는 {os.path.basename(safety)} 로 남겨 두었습니다.")
    except bk.BackupError as exc:
        flash(str(exc), "error")
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
    return redirect(url_for("main.backup_page"))


@bp.route("/shutdown", methods=["POST"])
def shutdown():
    """백업하고 프로그램을 끈다."""
    db_path = current_app.config["DATABASE"]
    msg, error = "", False
    if bk.read_options(db_path)["on_exit"]:
        try:
            msg = f"백업했습니다: {bk.make_backup(db_path)}"
        except bk.BackupError as exc:
            msg, error = str(exc), True
    if not current_app.testing:
        import threading
        from . import tray
        threading.Timer(1.0, tray.exit_now).start()
    return render_template("shutdown.html", msg=msg, error=error)


# ---------- 판매박사 가져오기 ----------

def _rawdata_dir():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(current_app.config["DATABASE"]))), "rawdata")


def _pb_files():
    folder = _rawdata_dir()
    if not os.path.isdir(folder):
        return []
    files = [f for f in os.listdir(folder) if f.lower().endswith(".fdb")]
    files.sort(key=lambda f: os.path.getmtime(os.path.join(folder, f)), reverse=True)
    return [{"name": f, "mtime": dt.datetime.fromtimestamp(os.path.getmtime(os.path.join(folder, f))),
             "size": os.path.getsize(os.path.join(folder, f))} for f in files]


@bp.route("/pb", methods=["GET", "POST"])
def pb_import():
    db = get_db()
    data_dir = os.path.dirname(os.path.abspath(current_app.config["DATABASE"]))
    if request.method == "POST":
        cutoff = request.form.get("cutoff", "").strip() or None
        name = request.form.get("name", "")
        upload = request.files.get("file")
        tmp = None
        if name:
            if name not in {f["name"] for f in _pb_files()}:
                flash("그 파일을 찾을 수 없습니다.", "error")
                return redirect(url_for("main.pb_import"))
            src = os.path.join(_rawdata_dir(), name)
        elif upload and upload.filename:
            fd, tmp = tempfile.mkstemp(suffix=".fdb")
            os.close(fd)
            upload.save(tmp)
            src, name = tmp, upload.filename
        else:
            flash("가져올 판매박사 백업 파일을 고르세요.", "error")
            return redirect(url_for("main.pb_import"))
        try:
            reader = current_app.config.get("PB_READER") or pbimport.read_fdb
            data = reader(src, data_dir)
            try:
                bk.make_backup(current_app.config["DATABASE"], label="판매박사가져오기전")
            except bk.BackupError:
                pass
            r = pbimport.import_data(db, data, cutoff=cutoff, source_name=name)
            flash(f"판매박사 자료를 가져왔습니다: 거래처 {r['clients']}곳 (새로 {r['new_clients']}, 기존과 연결 {r['linked']}), "
                  f"판매 {r['sales']:,}건·품목 {r['lines']:,}줄, 수금 {r['receipts']:,}건, 구매 {r.get('buys', 0):,}건, 지불 {r.get('pays', 0):,}건. "
                  f"원장은 {r['cutoff']}까지 판매박사, 그 다음 날부터 iClearBook 자료를 씁니다."
                  + (f" (거래처가 없어 뺀 전표 {r['skipped']}건)" if r["skipped"] else ""))
        except pbimport.PBError as exc:
            flash(str(exc), "error")
        finally:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
        return redirect(url_for("main.pb_import"))
    co = get_settings(db)
    stats = db.execute("SELECT COUNT(*) AS n, MIN(slip_date) AS a, MAX(slip_date) AS b, "
                       "SUM(kind = '판매') AS sales, SUM(kind = '수금') AS recs, SUM(kind = '구매') AS buys, "
                       "SUM(kind = '지불') AS pays FROM pb_slips").fetchone()
    return render_template("pb_import.html", files=_pb_files(), co=co, stats=stats, rawdata=_rawdata_dir())


@bp.route("/pb/cutoff", methods=["POST"])
def pb_cutoff():
    cutoff = request.form.get("cutoff", "").strip()
    try:
        dt.date.fromisoformat(cutoff)
    except ValueError:
        flash("날짜를 바르게 넣어 주세요.", "error")
        return redirect(url_for("main.pb_import"))
    save_settings(get_db(), {"pb_cutoff": cutoff})
    flash(f"판매박사 기준일을 {cutoff}로 바꿨습니다.")
    return redirect(url_for("main.pb_import"))


# ---------- 거래명세서 ----------


def _statement_rows(db, month, status):
    start, end = stm.month_range(month)
    rows = db.execute(
        "SELECT s.*, c.name AS client_name, c.biz_no, c.email FROM statements s JOIN clients c ON c.id = s.client_id "
        "WHERE s.period_start = ? AND s.period_end = ? AND s.status = ?",
        (start, end, status),
    ).fetchall()
    result = []
    for s in rows:
        lines = db.execute("SELECT * FROM statement_lines WHERE statement_id = ?", (s["id"],)).fetchall()
        t = stm.totals(lines, s["vat_mode"] or "")
        result.append({
            "s": s, "count": len(lines), "flags": sum(1 for l in lines if l["flag"]), **t,
            "missing": [x for x, ok in (("사업자번호", s["biz_no"]), ("메일", s["email"])) if not ok],
        })
    # 확인할 것이 많은 명세서를 위로
    result.sort(key=lambda r: (-r["flags"], r["s"]["client_name"]))
    return result


@bp.route("/statements")
def statements():
    db = get_db()
    work_months = [r[0] for r in db.execute(
        "SELECT DISTINCT substr(work_date, 1, 7) FROM work_logs WHERE work_date IS NOT NULL ORDER BY 1 DESC"
    )]
    months = sorted(set(work_months) | set(docs.months(db)), reverse=True)
    month = request.args.get("month") or (work_months[0] if work_months else months[0])
    start, end = stm.month_range(month)
    pending_works = db.execute(
        "SELECT COUNT(*) FROM work_logs w WHERE w.work_date BETWEEN ? AND ? AND w.client_id IS NOT NULL "
        "AND w.ledger_status != '서비스' AND NOT EXISTS (SELECT 1 FROM statement_lines l WHERE l.work_log_id = w.id)",
        (start, end),
    ).fetchone()[0]
    return render_template(
        "statements.html", month=month, months=months, pending_works=pending_works,
        name_todo=[(c["id"], c["name"], u) for c in db.execute(
            "SELECT DISTINCT c.id, c.name FROM clients c JOIN work_logs w ON w.client_id = c.id "
            "WHERE substr(w.work_date, 1, 7) = ? ORDER BY c.name", (month,)).fetchall()
            for u in [stm.unmapped_order_names(db, c["id"], month)] if u],
        waiting=_statement_rows(db, month, "대기"), confirmed=_statement_rows(db, month, "확정"),
        pb_docs=[d for d in docs.month_docs(db, month) if d["kind"] == "pb"],
    )


@bp.route("/statements/generate", methods=["POST"])
def statements_generate():
    month = request.form.get("month", "")
    try:
        stm.month_range(month)
    except ValueError:
        flash("월을 골라 주세요.", "error")
        return redirect(url_for("main.statements"))
    r = stm.generate_for_month(get_db(), month, include_service=bool(request.form.get("include_service")))
    if r["works"] == 0 and not r.get("ships"):
        flash("명세서에 새로 넣을 작업이 없습니다.")
    else:
        flash(f"작업 {r['works']}건" + (f"·택배비 {r['ships']}건" if r.get("ships") else "")
              + f"으로 명세서 줄 {r['lines']}개를 만들었습니다 (새 명세서 {r['statements']}장).")
    if r.get("dups"):
        flash(f"이미 발행된 것과 겹칠 수 있는 줄 {r['dups']}개에 ⚠ 표시를 했습니다. 명세서를 열어 '겹침 의심'으로 골라 확인·지워 주세요.", "error")
    if r.get("ship_unknown"):
        flash("택배비를 넣지 못한 거래처(장부 거래처 이름과 다름): " + ", ".join(r["ship_unknown"][:10])
              + " — 거래처 이름을 맞춘 뒤 다시 만들면 들어갑니다.", "error")
    return redirect(url_for("main.statements", month=month))


def _get_statement(sid):
    st, lines = stm.load(get_db(), sid)
    if st is None:
        flash("명세서를 찾을 수 없습니다.", "error")
    return st, lines


@bp.route("/statements/<int:sid>")
def statement_detail(sid):
    st, lines = _get_statement(sid)
    if st is None:
        return redirect(url_for("main.statements"))
    db = get_db()
    presets = _presets(db, st["client_id"])
    items = sorted({l["item_name"] for l in lines})
    kinds = {}
    for l in lines:
        kinds.setdefault(stm.line_kind(l), []).append(l["id"])
    skips = db.execute("SELECT * FROM statement_skips WHERE statement_id = ? ORDER BY id", (sid,)).fetchall()
    book = grid.load_book(db, st["client_id"])
    works = {l["item_name"]: l["work_log_id"] for l in lines if l["work_log_id"]}
    calc_prices = {"": {}}  # 재단 계산기: 작업(품명)마다 그 원단·팀에 맞는 단가
    for name in [""] + items:
        w = db.execute("SELECT * FROM work_logs WHERE id = ?", (works[name],)).fetchone() if works.get(name) else None
        ctx = book.context(w) if w else {"special": [], "fabric": 0}
        calc_prices[name] = {p["id"]: book.price(p, ctx["special"], ctx["fabric"]) or 0
                             for c in ("유니폼", "재단", "부속") for p in presets.get(c, [])}
    return render_template("statement_detail.html", st=st, lines=lines, t=stm.totals(lines, st["vat_mode"] or ""),
                           kinds=kinds, line_kind=stm.line_kind, skips=skips,
                           presets=presets, items=items, amount=stm.line_amount, calc_prices=calc_prices,
                           price_opts={p["id"]: book.options(p) for c in presets.values() for p in c})


def _editable(st):
    if st["status"] != "대기":
        flash("확정된 명세서는 먼저 '확정 취소'를 해야 고칠 수 있습니다.", "error")
        return False
    return True


@bp.route("/statements/<int:sid>/save", methods=["POST"])
def statement_save(sid):
    st, _ = _get_statement(sid)
    if st is None or not _editable(st):
        return redirect(url_for("main.statements") if st is None else url_for("main.statement_detail", sid=sid))
    db = get_db()
    f = request.form
    ids = f.getlist("line_id", type=int)
    fields = [f.getlist(k) for k in ("item_name", "spec", "unit", "qty", "unit_price")]
    bad = 0
    old = {r["id"]: r for r in db.execute("SELECT * FROM statement_lines WHERE statement_id = ?", (sid,))}
    for lid, item, spec, unit, qty, price in zip(ids, *fields):
        try:
            q = float(qty.replace(",", "") or 0)
            p = _parse_price(price)
        except ValueError:
            bad += 1
            continue
        # 임시저장(사용자 요청 2026-12-22): 고친 줄의 ⚠ 만 지우고, 안 본 줄의 ⚠ 는 남긴다. 이동·끼워넣기 때는 그대로
        o = old.get(lid)
        changed = o is None or (item.strip(), spec.strip(), unit.strip(), q, p) != (
            o["item_name"] or "", o["spec"] or "", o["unit"] or "", o["qty"] or 0, o["unit_price"] or 0)
        clear = ", flag = ''" if changed and not f.get("op") else ""
        db.execute(
            f"UPDATE statement_lines SET item_name = ?, spec = ?, unit = ?, qty = ?, unit_price = ?{clear} "
            "WHERE id = ? AND statement_id = ?",
            (item.strip(), spec.strip(), unit.strip(), q, p, lid, sid),
        )
    issue = f.get("issue_date", "")
    if issue:
        vat_mode = f.get("vat_mode", st["vat_mode"] or "")
        db.execute("UPDATE statements SET issue_date = ?, memo = ?, vat_mode = ? WHERE id = ?",
                   (issue, f.get("memo", ""), vat_mode if vat_mode in stm.VAT_MODES else "", sid))
    op = f.get("op", "")
    if op == "delmany":  # 종류로 걸러 고른 줄 한꺼번에 지우기
        n = stm.remove_lines(db, sid, f.getlist("pick", type=int))
        _renumber(db, sid)
        db.commit()
        flash(f"{n}줄을 지웠습니다. 명세서 만들기를 다시 눌러도 이 줄들은 들어가지 않습니다 (아래 '뺀 줄'에서 다시 넣을 수 있음).")
        return redirect(url_for("main.statement_detail", sid=sid) + "#lines")
    if op.startswith("sort:"):
        stm.sort_lines(db, sid, op[5:])
        db.commit()
        return redirect(url_for("main.statement_detail", sid=sid) + "#lines")
    if op:
        _line_op(db, sid, op)
        db.commit()
        return redirect(url_for("main.statement_detail", sid=sid) + "#lines")
    db.commit()
    left = db.execute("SELECT COUNT(*) FROM statement_lines WHERE statement_id = ? AND flag != ''", (sid,)).fetchone()[0]
    flash(("저장했습니다." + (f" 확인할 줄 {left}개가 남아 있습니다." if left else "")) if not bad else f"저장했습니다. 숫자가 아닌 값이 있는 {bad}줄은 건너뛰었습니다.",
          "error" if bad else "message")
    return redirect(url_for("main.statement_detail", sid=sid))


def _renumber(db, sid):
    for order, (lid,) in enumerate(db.execute(
            "SELECT id FROM statement_lines WHERE statement_id = ? ORDER BY sort_order, id", (sid,)).fetchall(), start=1):
        db.execute("UPDATE statement_lines SET sort_order = ? WHERE id = ?", (order, lid))


@bp.route("/statements/<int:sid>/skips/restore", methods=["POST"])
def statement_skips_restore(sid):
    """뺀 줄 다시 넣기: 기억을 지우고 이 거래처만 명세서 만들기를 다시 한다."""
    st, _ = _get_statement(sid)
    if st is None or not _editable(st):
        return redirect(url_for("main.statements") if st is None else url_for("main.statement_detail", sid=sid))
    db = get_db()
    db.execute("DELETE FROM statement_skips WHERE statement_id = ?", (sid,))
    r = stm.generate_for_month(db, st["period_start"][:7], only_client=st["client_id"])
    flash(f"뺀 줄을 다시 넣었습니다 ({r['lines']}줄).")
    return redirect(url_for("main.statement_detail", sid=sid) + "#lines")


@bp.route("/statements/dupcheck", methods=["POST"])
def statements_dupcheck():
    """이 달 발행 대기 명세서 전부를 이미 발행한 것(판매박사·확정·판매 입력)과 견줘 겹침 의심 표시."""
    db = get_db()
    month = request.form.get("month", "")
    start, end = stm.month_range(month)
    n = sum(stm.check_dups(db, r[0]) for r in db.execute(
        "SELECT id FROM statements WHERE status = '대기' AND period_start = ? AND period_end = ?", (start, end)).fetchall())
    flash(f"겹칠 수 있는 줄 {n}개에 ⚠ 표시를 했습니다. 명세서를 열어 '겹침 의심'으로 골라 확인해 주세요." if n
          else "이미 발행된 것과 겹치는 줄을 찾지 못했습니다.", "error" if n else "message")
    return redirect(url_for("main.statements", month=month))


@bp.route("/statements/cancel", methods=["POST"])
def statements_cancel():
    """발행 대기 명세서를 골라서(또는 그 달 전부) 지운다. 확정된 명세서는 건드리지 않는다."""
    db = get_db()
    month = request.form.get("month", "")
    if request.form.get("all") == "1":
        start, end = stm.month_range(month)
        ids = [r[0] for r in db.execute("SELECT id FROM statements WHERE status = '대기' AND period_start = ? "
                                        "AND period_end = ?", (start, end))]
    else:
        ids = request.form.getlist("sid", type=int)
    n = 0
    for sid in ids:
        n += db.execute("DELETE FROM statements WHERE id = ? AND status = '대기'", (sid,)).rowcount
    db.commit()
    flash(f"발행 대기 명세서 {n}장을 취소했습니다. 들어 있던 작업·택배비는 다시 명세서 만들기에 쓸 수 있습니다."
          if n else "취소할 명세서를 골라 주세요.", "message" if n else "error")
    return redirect(url_for("main.statements", month=month))


def _line_op(db, sid, op):
    """줄 이동·끼워넣기·삭제. 입력 중이던 수정은 먼저 저장된 뒤 실행된다. op 예: 'up:12', 'insert:12'"""
    action, _, lid_text = op.partition(":")
    ids = [r["id"] for r in db.execute(
        "SELECT id FROM statement_lines WHERE statement_id = ? ORDER BY sort_order, id", (sid,))]
    try:
        pos = ids.index(int(lid_text))
    except ValueError:
        return
    if action == "up" and pos > 0:
        ids[pos - 1], ids[pos] = ids[pos], ids[pos - 1]
    elif action == "down" and pos < len(ids) - 1:
        ids[pos + 1], ids[pos] = ids[pos], ids[pos + 1]
    elif action == "insert":
        new_id = db.execute(
            "INSERT INTO statement_lines (statement_id, item_name, spec, unit, qty, unit_price, flag) "
            "VALUES (?, '', '', '', 0, 0, '새로 끼워 넣은 줄: 품명·수량·단가를 입력하세요')", (sid,)
        ).lastrowid
        ids.insert(pos + 1, new_id)
    elif action == "delete":
        stm.remove_lines(db, sid, [ids.pop(pos)])  # 명세서 만들기를 다시 눌러도 되살아나지 않게 기억
    for order, lid in enumerate(ids, start=1):
        db.execute("UPDATE statement_lines SET sort_order = ? WHERE id = ?", (order, lid))


@bp.route("/statements/<int:sid>/lines/add", methods=["POST"])
def statement_line_add(sid):
    st, lines = _get_statement(sid)
    if st is None or not _editable(st):
        return redirect(url_for("main.statements") if st is None else url_for("main.statement_detail", sid=sid))
    db = get_db()
    preset = db.execute("SELECT * FROM presets WHERE id = ?", (request.form.get("preset_id", type=int),)).fetchone()
    item = request.form.get("item_name", "").strip()
    work = db.execute(
        "SELECT work_log_id FROM statement_lines WHERE statement_id = ? AND item_name = ? AND work_log_id IS NOT NULL",
        (sid, item),
    ).fetchone()
    # 같은 품명의 줄 바로 뒤에 넣는다
    after = max([l["sort_order"] for l in lines if l["item_name"] == item] or [max([l["sort_order"] for l in lines] or [0])])
    db.execute("UPDATE statement_lines SET sort_order = sort_order + 1 WHERE statement_id = ? AND sort_order > ?", (sid, after))
    db.execute(
        "INSERT INTO statement_lines (statement_id, work_log_id, preset_id, item_name, spec, unit, qty, unit_price, sort_order) "
        "VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)",
        (sid, work["work_log_id"] if work else None, preset["id"] if preset else None, item,
         preset["name"] if preset else "", preset["unit"] if preset else "",
         grid.price_for_work(db, st["client_id"], preset, work["work_log_id"] if work else None) if preset else 0, after + 1),
    )
    db.commit()
    return redirect(url_for("main.statement_detail", sid=sid) + "#lines")


@bp.route("/statements/<int:sid>/lines/calc", methods=["POST"])
def statement_line_calc(sid):
    """재단 계산기: 세트/부위 + 부속 추가금을 한 줄로 넣는다. 예) 반팔세트+주머니 8벌 x 2,000"""
    st, lines = _get_statement(sid)
    if st is None or not _editable(st):
        return redirect(url_for("main.statements") if st is None else url_for("main.statement_detail", sid=sid))
    db = get_db()
    base = db.execute("SELECT * FROM presets WHERE id = ? AND client_id = ?",
                      (request.form.get("base_id", type=int), st["client_id"])).fetchone()
    if base is None:
        flash("세트나 재단 부위를 골라 주세요.", "error")
        return redirect(url_for("main.statement_detail", sid=sid) + "#calc")
    extras = [db.execute("SELECT * FROM presets WHERE id = ? AND client_id = ?", (i, st["client_id"])).fetchone()
              for i in request.form.getlist("extra_id", type=int)]
    extras = [e for e in extras if e]
    try:
        qty = float((request.form.get("qty") or "0").replace(",", ""))
    except ValueError:
        qty = 0
    spec = " + ".join([base["name"]] + [e["name"] for e in extras]) + (f" {qty:g}{base['unit']}" if qty else "")
    item = request.form.get("item_name", "").strip()
    work = db.execute(
        "SELECT work_log_id FROM statement_lines WHERE statement_id = ? AND item_name = ? AND work_log_id IS NOT NULL",
        (sid, item),
    ).fetchone()
    base_price, *extra_prices = [grid.price_for_work(db, st["client_id"], p, work["work_log_id"] if work else None)
                                 for p in [base] + extras]
    price = base_price + sum(extra_prices)
    after = max([l["sort_order"] for l in lines if l["item_name"] == item] or [max([l["sort_order"] for l in lines] or [0])])
    db.execute("UPDATE statement_lines SET sort_order = sort_order + 1 WHERE statement_id = ? AND sort_order > ?", (sid, after))
    db.execute(
        "INSERT INTO statement_lines (statement_id, work_log_id, preset_id, item_name, spec, unit, qty, unit_price, sort_order) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, work["work_log_id"] if work else None, base["id"], item, spec, base["unit"], qty, price, after + 1),
    )
    db.commit()
    flash(f"'{spec}' 줄을 넣었습니다. 단가 {price:,}원 (기본 {base_price:,} + 부속 {price - base_price:,})")
    return redirect(url_for("main.statement_detail", sid=sid) + "#lines")


@bp.route("/statements/<int:sid>/lines/<int:lid>/ok", methods=["POST"])
def statement_line_ok(sid, lid):
    """⚠ 확인 표시 하나 지우기 ('확인함')."""
    st, _ = _get_statement(sid)
    if st is not None and _editable(st):
        db = get_db()
        db.execute("UPDATE statement_lines SET flag = '' WHERE id = ? AND statement_id = ?", (lid, sid))
        db.commit()
    return redirect(url_for("main.statement_detail", sid=sid) + "#lines")


@bp.route("/statements/<int:sid>/lines/<int:lid>/delete", methods=["POST"])
def statement_line_delete(sid, lid):
    st, _ = _get_statement(sid)
    if st is not None and _editable(st):
        db = get_db()
        db.execute("DELETE FROM statement_lines WHERE id = ? AND statement_id = ?", (lid, sid))
        db.commit()
    return redirect(url_for("main.statement_detail", sid=sid) + "#lines")


@bp.route("/statements/<int:sid>/status", methods=["POST"])
def statement_status(sid):
    st, lines = _get_statement(sid)
    if st is None:
        return redirect(url_for("main.statements"))
    db = get_db()
    action = request.form.get("action")
    if action == "confirm":
        if not lines:
            flash("품목이 없는 명세서는 확정할 수 없습니다.", "error")
            return redirect(url_for("main.statement_detail", sid=sid))
        db.execute("UPDATE statement_lines SET flag = '' WHERE statement_id = ?", (sid,))
        db.execute("UPDATE statements SET status = '확정', confirmed_at = datetime('now', 'localtime') WHERE id = ?", (sid,))
        flash(f"{st['client_name']} 명세서를 확정했습니다.")
    elif action == "unconfirm":
        db.execute("UPDATE statements SET status = '대기', confirmed_at = NULL WHERE id = ?", (sid,))
        flash("확정을 취소했습니다. 다시 고칠 수 있습니다.")
    elif action == "delete":
        if st["status"] != "대기":
            flash("확정된 명세서는 지울 수 없습니다. 먼저 확정을 취소하세요.", "error")
            return redirect(url_for("main.statement_detail", sid=sid))
        db.execute("DELETE FROM statements WHERE id = ?", (sid,))
        db.commit()
        flash("명세서를 지웠습니다. 들어 있던 작업은 다시 명세서 만들기에 쓸 수 있습니다.")
        return redirect(url_for("main.statements", month=st["period_start"][:7]))
    db.commit()
    if action == "confirm" and request.form.get("next") == "list":
        return redirect(url_for("main.statements", month=st["period_start"][:7]))
    return redirect(url_for("main.statement_detail", sid=sid))


ROWS_PER_PAGE = 30


@bp.route("/statements/<int:sid>/print")
def statement_print(sid):
    st, lines = _get_statement(sid)
    if st is None:
        return redirect(url_for("main.statements"))
    _mark_printed(sid)
    return _render_print(st, lines, stm.totals(lines, st["vat_mode"] or ""), url_for("main.statement_pdf", sid=sid))


@bp.route("/pb/slips/<int:pid>/print")
def pb_print(pid):
    """판매박사 판매 전표를 거래명세서 양식으로 인쇄"""
    db = get_db()
    st, lines, t = docs.load_pb(db, pid)
    if st is None:
        flash("판매 전표를 찾을 수 없습니다.", "error")
        return redirect(url_for("main.statements"))
    docs.mark_pb(db, pid, printed=True)
    db.commit()
    return _render_print(st, lines, t, url_for("main.pb_pdf", pid=pid))


def _render_print(st, lines, t, pdf_url):
    pages = [lines[i:i + ROWS_PER_PAGE] for i in range(0, max(len(lines), 1), ROWS_PER_PAGE)] or [[]]
    co = get_settings(get_db())
    balances = ledger.statement_balances(get_db(), st) if co.get("show_balance") == "1" else None
    return render_template("statement_print.html", st=st, pages=pages, rows=ROWS_PER_PAGE, balances=balances,
                           t=t, co=co, amount=stm.line_amount, pdf_url=pdf_url, bank_lines=pdf.bank_lines(co),
                           has_stamp=os.path.exists(_stamp_path()))


def _mark_printed(sid):
    """명세서 출력(인쇄 화면·PDF)을 한 때를 처음 한 번만 남긴다 → 원장에 '명세서' 표시."""
    db = get_db()
    db.execute("UPDATE statements SET printed_at = ? WHERE id = ? AND printed_at IS NULL",
               (dt.datetime.now().strftime("%Y-%m-%d %H:%M"), sid))
    db.commit()


@bp.route("/statements/<int:sid>/marks", methods=["POST"])
def statement_marks(sid):
    """원장에서 '전자'(세금계산서 발급)·'명세서'(출력) 표시를 직접 켜고 끈다."""
    db = get_db()
    st = db.execute("SELECT * FROM statements WHERE id = ?", (sid,)).fetchone()
    if st is None:
        return redirect(url_for("main.clients"))
    what, on = request.form.get("what"), request.form.get("on") == "1"
    today = dt.date.today().isoformat()
    if what == "tax":
        if on:
            db.execute("UPDATE statements SET tax_status = '발급', tax_issued_at = COALESCE(tax_issued_at, ?) WHERE id = ?",
                       (today, sid))
        else:
            db.execute("UPDATE statements SET tax_status = '', tax_issued_at = NULL, tax_approval_no = '' WHERE id = ?",
                       (sid,))
    elif what == "printed":
        if on:
            db.execute("UPDATE statements SET printed_at = COALESCE(printed_at, ?) WHERE id = ?", (today, sid))
        else:
            db.execute("UPDATE statements SET printed_at = NULL WHERE id = ?", (sid,))
    db.commit()
    back = request.form.get("back") or ""
    return redirect(back if back.startswith("/") else url_for("main.client_ledger", cid=st["client_id"]))


@bp.route("/pb/slips/<int:sid>/delete", methods=["POST"])
def pb_slip_delete(sid):
    """판매박사에서 가져온 전표를 지운다. 다시 가져와도 지운 상태로 둔다."""
    db = get_db()
    r = db.execute("SELECT client_id FROM pb_slips WHERE id = ?", (sid,)).fetchone()
    if r is None:
        return redirect(url_for("main.clients"))
    pbimport.save_edit(db, sid, deleted=True)
    db.commit()
    flash("판매박사 전표를 지웠습니다.")
    return redirect(url_for("main.client_ledger", cid=r["client_id"]))


@bp.route("/pb/slips/<int:pid>/marks", methods=["POST"])
def pb_marks(pid):
    """판매박사 판매 전표의 '전자'(세금계산서)·'명세서'(출력) 표시 켜고 끄기"""
    db = get_db()
    r = db.execute("SELECT client_id, slip_date FROM pb_slips WHERE id = ?", (pid,)).fetchone()
    if r is None:
        return redirect(url_for("main.clients"))
    what, on = request.form.get("what"), request.form.get("on") == "1"
    if what == "tax":
        pbimport.save_edit(db, pid, {"tax_mark": "전자" if on else ""})
    elif what == "printed":
        docs.mark_pb(db, pid, printed=on)
    db.commit()
    back = request.form.get("back") or ""
    return redirect(back if back.startswith("/") else url_for("main.client_ledger", cid=r["client_id"]))


@bp.route("/statements/<int:sid>/remove", methods=["POST"])
def statement_remove(sid):
    """원장에서 판매 전표(명세서)를 지운다. 들어 있던 작업은 다시 명세서 만들기에 쓸 수 있다."""
    db = get_db()
    st = db.execute("SELECT client_id FROM statements WHERE id = ?", (sid,)).fetchone()
    if st is None:
        return redirect(url_for("main.clients"))
    db.execute("DELETE FROM statements WHERE id = ?", (sid,))
    db.commit()
    flash("판매 전표를 지웠습니다.")
    return redirect(url_for("main.client_ledger", cid=st["client_id"]))


def _stamp_path():
    from flask import current_app
    return os.path.join(os.path.dirname(current_app.config["DATABASE"]), "stamp.png")


def _plate_path():
    from flask import current_app
    return os.path.join(os.path.dirname(current_app.config["DATABASE"]), "nameplate.png")


@bp.route("/nameplate.png")
def nameplate_image():
    from flask import send_file
    path = _plate_path()
    if not os.path.exists(path):
        return ("", 404)
    return send_file(path, mimetype="image/png", max_age=0)


@bp.route("/stamp.png")
def stamp_image():
    from flask import send_file
    path = _stamp_path()
    if not os.path.exists(path):
        return ("", 404)
    return send_file(path, mimetype="image/png", max_age=0)


# ---------- PDF · 메일 ----------

def _statement_pdf(db, st, lines, t=None):
    co = get_settings(db)
    balances = ledger.statement_balances(db, st) if co.get("show_balance") == "1" else None
    return pdf.render_statement(st, lines, t or stm.totals(lines, st["vat_mode"] or ""), co, _stamp_path(), balances)


def _pdf_name(st):
    return f"거래명세서_{st['client_name']}_{st['period_start'][:7]}.pdf"


ATTACH_FORMATS = [("png", "그림 PNG (선명, 추천)"), ("jpg", "그림 JPG (용량 작음)"), ("pdf", "PDF")]


def _attachments(db, st, lines, t):
    """메일 첨부: 설정에 따라 그림(PNG/JPG, 쪽마다 한 장) 또는 PDF. [(파일이름, bytes, mime)]"""
    files = _main_attachments(db, st, lines, t)
    row = db.execute("SELECT mail_excel FROM clients WHERE id = ?", (st["client_id"],)).fetchone()
    if row and row["mail_excel"]:
        files.append(_excel_attachment(db, st, lines, t))
    return files


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _excel_attachment(db, st, lines, t):
    co = get_settings(db)
    balances = ledger.statement_balances(db, st) if co.get("show_balance") == "1" else None
    return (_pdf_name(st)[:-4] + ".xlsx", pdf.statement_xlsx(st, lines, t, co, balances), XLSX_MIME)


def _main_attachments(db, st, lines, t):
    data = _statement_pdf(db, st, lines, t)
    fmt = get_settings(db).get("mail_attach_format") or SETTING_DEFAULTS["mail_attach_format"]
    base = _pdf_name(st)[:-4]
    if fmt in pdf.IMAGE_FORMATS:
        images = pdf.to_images(data, fmt)
        if images:
            ext, mime = pdf.IMAGE_FORMATS[fmt]
            if len(images) == 1:
                return [(f"{base}.{ext}", images[0], mime)]
            return [(f"{base}_{i}.{ext}", b, mime) for i, b in enumerate(images, 1)]
    return [(f"{base}.pdf", data, "application/pdf")]


def _image_response(st, lines, t):
    """첨부 미리 보기: 설정한 형식의 첫 장(쪽 ?page=N)"""
    from flask import Response
    files = _attachments(get_db(), st, lines, t)
    n = max(1, min(request.args.get("page", 1, type=int), len(files)))
    name, data, mime = files[n - 1]
    from urllib.parse import quote
    how = "attachment" if mime == XLSX_MIME else "inline"
    return Response(data, mimetype=mime, headers={"Content-Disposition": f"{how}; filename*=UTF-8''{quote(name)}"})


@bp.route("/statements/<int:sid>/attach")
def statement_attach(sid):
    st, lines = _get_statement(sid)
    if st is None:
        return redirect(url_for("main.statements"))
    return _image_response(st, lines, stm.totals(lines, st["vat_mode"] or ""))


@bp.route("/pb/slips/<int:pid>/attach")
def pb_attach(pid):
    st, lines, t = docs.load_pb(get_db(), pid)
    if st is None:
        return redirect(url_for("main.statements"))
    return _image_response(st, lines, t)


def _pdf_response(data, st):
    from flask import Response
    from urllib.parse import quote
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(_pdf_name(st))}"})


@bp.route("/statements/<int:sid>/pdf")
def statement_pdf(sid):
    st, lines = _get_statement(sid)
    if st is None:
        return redirect(url_for("main.statements"))
    data = _statement_pdf(get_db(), st, lines)
    _mark_printed(sid)
    return _pdf_response(data, st)


@bp.route("/pb/slips/<int:pid>/pdf")
def pb_pdf(pid):
    db = get_db()
    st, lines, t = docs.load_pb(db, pid)
    if st is None:
        return redirect(url_for("main.statements"))
    data = _statement_pdf(db, st, lines, t)
    docs.mark_pb(db, pid, printed=True)
    db.commit()
    return _pdf_response(data, st)


def _mail_values(co, st, db, total=None):
    y, m = st["period_start"][:4], int(st["period_start"][5:7])
    total = ledger.statement_total(db, st["id"]) if total is None else total
    return {"회사명": co.get("company_name", ""), "업체명": st["client_name"], "월": m, "년": y,
            "합계": f"{round(total):,}"}


def _months(db):
    return docs.months(db)


@bp.route("/mail")
def mail_list():
    db = get_db()
    months = _months(db)
    month = request.args.get("month") or (months[0] if months else dt.date.today().strftime("%Y-%m"))
    items = sorted(docs.month_docs(db, month), key=lambda d: (bool(d["sent_at"]), d["client"], d["date"]))
    co = get_settings(db)
    ready = bool(co.get("mail_address") and co.get("mail_password"))
    return render_template("mail_list.html", items=items, month=month, months=months, ready=ready)


@bp.route("/mail/<int:sid>", methods=["GET", "POST"])
def mail_compose(sid):
    st, lines = _get_statement(sid)
    if st is None:
        return redirect(url_for("main.mail_list"))
    if st["status"] != "확정":
        flash("확정된 명세서만 메일로 보낼 수 있습니다.", "error")
        return redirect(url_for("main.statement_detail", sid=sid))
    return _mail_page(st, lines, stm.totals(lines, st["vat_mode"] or ""), "statement")


@bp.route("/mail/pb/<int:pid>", methods=["GET", "POST"])
def mail_compose_pb(pid):
    """판매박사 판매 전표를 거래명세서 PDF로 메일 보내기"""
    st, lines, t = docs.load_pb(get_db(), pid)
    if st is None:
        flash("판매 전표를 찾을 수 없습니다.", "error")
        return redirect(url_for("main.mail_list"))
    return _mail_page(st, lines, t, "pb")


def _mail_page(st, lines, t, kind):
    db = get_db()
    sid = st["id"]
    co = {**SETTING_DEFAULTS, **get_settings(db)}
    values = _mail_values(co, st, db, t["total"])
    pdf_url = url_for("main.pb_attach", pid=sid) if kind == "pb" else url_for("main.statement_attach", sid=sid)
    files = [(name, i) for i, (name, _, _) in enumerate(_attachments(db, st, lines, t), 1)]
    logs = _mail_logs(db, sid, kind)
    if request.method == "POST":
        to_addr = request.form.get("to", "").strip()
        subject = request.form.get("subject", "").strip()
        body = request.form.get("body", "")
        col = "pb_slip_id" if kind == "pb" else "statement_id"
        try:
            mailer.send(co, to_addr, subject, body, _attachments(db, st, lines, t),
                        smtp_factory=current_app.config.get("SMTP_FACTORY"))
        except mailer.MailError as exc:
            db.execute(f"INSERT INTO mail_log ({col}, to_addr, subject, ok, error) VALUES (?, ?, ?, 0, ?)",
                       (sid, to_addr, subject, str(exc)))
            db.commit()
            flash(str(exc), "error")
            return render_template("mail_compose.html", st=st, to=to_addr, subject=subject, body=body,
                                   logs=_mail_logs(db, sid, kind), files=files, pdf_url=pdf_url,
                                   popup=bool(request.form.get("popup")))
        db.execute(f"INSERT INTO mail_log ({col}, to_addr, subject, ok) VALUES (?, ?, ?, 1)", (sid, to_addr, subject))
        if kind == "pb":
            docs.mark_pb(db, sid, sent=True)
        else:
            db.execute("UPDATE statements SET sent_at = datetime('now', 'localtime'), "
                       "printed_at = COALESCE(printed_at, datetime('now', 'localtime')) WHERE id = ?", (sid,))
        if not st["email"] and request.form.get("save_email"):
            db.execute("UPDATE clients SET email = ? WHERE id = ?", (to_addr, st["client_id"]))
        db.commit()
        flash(f"{st['client_name']}({to_addr})에 보냈습니다.")
        if request.form.get("popup"):
            return render_template("popup_done.html", print_url="")
        back = request.form.get("back") or ""
        return redirect(back if back.startswith("/") else url_for("main.mail_list", month=st["period_start"][:7]))
    return render_template("mail_compose.html", st=st, to=st["email"] or "",
                           subject=mailer.fill(co.get("mail_subject"), values),
                           body=mailer.fill(co.get("mail_body"), values),
                           logs=logs, files=files, pdf_url=pdf_url, back=request.args.get("back", ""),
                           popup=bool(request.args.get("popup")))


def _mail_logs(db, sid, kind="statement"):
    col = "pb_slip_id" if kind == "pb" else "statement_id"
    return db.execute(f"SELECT * FROM mail_log WHERE {col} = ? ORDER BY id DESC", (sid,)).fetchall()


@bp.route("/settings/mail-test", methods=["POST"])
def mail_test():
    db = get_db()
    if request.form:  # 설정 화면의 버튼: 입력한 값을 먼저 저장
        keys = [k for group in SETTING_FIELDS.values() for k, _ in group]
        save_settings(db, {**{k: request.form.get(k, "") for k in keys},
                           "show_balance": "1" if request.form.get("show_balance") else "",
                           "side_show_due": "1" if request.form.get("side_show_due") else ""})
    co = get_settings(db)
    try:
        mailer.send(co, co.get("mail_address", ""), "[iClearBook] 메일 발송 테스트",
                    "이 메일이 보이면 메일 설정이 맞습니다.", smtp_factory=current_app.config.get("SMTP_FACTORY"))
        flash(f"{co.get('mail_address')} 로 테스트 메일을 보냈습니다. 받은편지함을 확인해 주세요.")
    except mailer.MailError as exc:
        flash(str(exc), "error")
    return redirect(url_for("main.settings"))


# ---------- 세금계산서 ----------

@bp.route("/tax")
def tax_list():
    db = get_db()
    months = _months(db)
    month = request.args.get("month") or (months[0] if months else dt.date.today().strftime("%Y-%m"))
    items = docs.month_docs(db, month)
    from .hometax import problems
    for d in items:
        d["item"] = f"{int(month[5:])}월 {d['first']}" + (f" 외 {d['count'] - 1}건" if d["count"] > 1 else "")
        d["problems"] = problems(d)
    items.sort(key=lambda d: (d["tax"], d["client"], d["date"]))
    return render_template("tax_list.html", items=items, month=month, months=months,
                           pending=sum(1 for i in items if not i["tax"]))


@bp.route("/tax/hometax", methods=["POST"])
def tax_hometax():
    """골라 둔 명세서들 → 홈택스 일괄발급 엑셀, 또는 골라 둔 것 한꺼번에 '발급 완료' 표시"""
    from . import hometax
    db = get_db()
    month = request.form.get("month", "")
    keys = set(request.form.getlist("pick"))
    cid = request.form.get("client", type=int)
    items = [d for d in docs.month_docs(db, month or None, cid) if f"{d['kind']}:{d['id']}" in keys]
    back = request.form.get("back") or ""
    back = back if back.startswith("/") else url_for("main.tax_list", month=month)
    if not items:
        flash("발급할 명세서를 골라 주세요.", "error")
        return redirect(back)
    if request.form.get("action") == "mark":
        for d in items:
            if d["kind"] == "pb":
                pbimport.save_edit(db, d["id"], {"tax_mark": "전자"})
            else:
                db.execute("UPDATE statements SET tax_status = '발급', tax_issued_at = ? WHERE id = ?",
                           (dt.date.today().isoformat(), d["id"]))
        db.commit()
        flash(f"{len(items)}건을 발급 완료로 표시했습니다.")
        return redirect(back)
    if len(items) > hometax.MAX_ROWS:
        flash(f"홈택스는 한 파일에 {hometax.MAX_ROWS}건까지 받습니다. 나눠서 골라 주세요.", "error")
        return redirect(back)
    co = get_settings(db)
    if len(hometax._digits(co.get("company_biz_no"))) != 10:
        flash("설정 → 회사 정보에 우리 회사 사업자번호를 먼저 넣어 주세요.", "error")
        return redirect(back)
    for d in items:
        d["item"] = f"{int(d['date'][5:7])}월 {d['first']}" + (f" 외 {d['count'] - 1}건" if d["count"] > 1 else "")
    clients = {r["id"]: r for r in db.execute(
        f"SELECT id, address, biz_type, biz_item FROM clients WHERE id IN ({','.join('?' * len(items))})",
        [d["client_id"] for d in items])}
    from flask import Response
    from urllib.parse import quote
    name = f"홈택스_일괄발급_{month}.xlsx" if month else f"홈택스_{items[0]['client']}_{items[0]['date']}.xlsx"
    return Response(hometax.build(items, co, clients), mimetype=XLSX_MIME,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@bp.route("/tax/summary")
def tax_summary():
    db = get_db()
    year = request.args.get("year", type=int) or dt.date.today().year
    quarter = request.args.get("quarter", "")
    start, end = request.args.get("start", ""), request.args.get("end", "")
    if quarter in ledger.QUARTERS:
        start, end = ledger.quarter_range(year, quarter)
    if not start or not end:
        start, end = ledger.quarter_range(year, list(ledger.QUARTERS)[(dt.date.today().month - 1) // 3])
        quarter = quarter or next(q for q in ledger.QUARTERS if ledger.quarter_range(year, q)[0] == start)
    only_issued = request.args.get("all") != "1"
    summary = ledger.tax_summary(db, start, end, only_issued)
    return render_template("tax_summary.html", s=summary, start=start, end=end, year=year, quarter=quarter,
                           quarters=list(ledger.QUARTERS), only_issued=only_issued)


@bp.route("/tax/<int:sid>", methods=["POST"])
def tax_mark(sid):
    db = get_db()
    st = db.execute("SELECT * FROM statements WHERE id = ?", (sid,)).fetchone()
    if st is None:
        return redirect(url_for("main.tax_list"))
    if request.form.get("action") == "undo":
        db.execute("UPDATE statements SET tax_status = '', tax_issued_at = NULL, tax_approval_no = '' WHERE id = ?", (sid,))
        flash("발급 표시를 취소했습니다.")
    else:
        db.execute("UPDATE statements SET tax_status = '발급', tax_issued_at = ?, tax_approval_no = ? WHERE id = ?",
                   (request.form.get("issued_at") or dt.date.today().isoformat(), request.form.get("approval_no", "").strip(), sid))
        flash("발급 완료로 표시했습니다.")
    db.commit()
    return redirect(url_for("main.tax_list", month=st["period_start"][:7]))


@bp.route("/tax/doc/<kind>/<int:did>", methods=["GET", "POST"])
def tax_doc(kind, did):
    """세금계산서 팝업: 홈택스에 옮겨 적을 값 보기(📋 복사) → 홈택스에서 발급 → '발급 완료' 표시 (취소 가능)"""
    db = get_db()
    table = {"statement": "statements", "pb": "pb_slips"}.get(kind)
    r = db.execute(f"SELECT client_id FROM {table} WHERE id = ?", (did,)).fetchone() if table else None
    d = next((x for x in docs.month_docs(db, None, r["client_id"]) if x["kind"] == kind and x["id"] == did), None) \
        if r else None
    if d is None:
        flash("판매 전표를 찾을 수 없습니다.", "error")
        return redirect(url_for("main.tax_list"))
    if request.method == "POST":
        undo = request.form.get("action") == "undo"
        if kind == "pb":
            pbimport.save_edit(db, did, {"tax_mark": "" if undo else "전자"})
        elif undo:
            db.execute("UPDATE statements SET tax_status = '', tax_issued_at = NULL, tax_approval_no = '' WHERE id = ?", (did,))
        else:
            db.execute("UPDATE statements SET tax_status = '발급', tax_issued_at = ?, tax_approval_no = ? WHERE id = ?",
                       (request.form.get("issued_at") or dt.date.today().isoformat(),
                        request.form.get("approval_no", "").strip(), did))
        db.commit()
        flash("발급 표시를 취소했습니다." if undo else "발급 완료로 표시했습니다.")
        if request.form.get("popup"):
            return render_template("popup_done.html", print_url="")
        return redirect(url_for("main.tax_list", month=d["date"][:7]))
    d["item"] = f"{int(d['date'][5:7])}월 {d['first']}" + (f" 외 {d['count'] - 1}건" if d["count"] > 1 else "")
    c = db.execute("SELECT address, biz_type, biz_item FROM clients WHERE id = ?", (d["client_id"],)).fetchone()
    return render_template("tax_popup.html", d=d, c=c, popup=bool(request.args.get("popup")))


# ---------- 은행 · 미수 ----------

@bp.route("/bank", methods=["GET", "POST"])
def bank():
    db = get_db()
    if request.method == "POST":
        file = request.files.get("file")
        account = request.form.get("account", "").strip()
        if not file or not file.filename or not account:
            flash("계좌 이름을 적고 거래내역 파일을 골라 주세요.", "error")
            return redirect(url_for("main.bank"))
        suffix = os.path.splitext(file.filename)[1].lower() or ".xlsx"
        fd, tmp = tempfile.mkstemp(suffix=suffix)
        os.close(fd)
        try:
            file.save(tmp)
            r = bank_mod.import_file(db, tmp, account, os.path.basename(file.filename))
        except bank_mod.BankImportError as exc:
            flash(str(exc), "error")
            return redirect(url_for("main.bank"))
        finally:
            os.remove(tmp)
        flash(f"{r['rows']}건을 읽었습니다. 새로 추가 {r['added']}건, 이미 있던 거래 {r['skipped']}건, 거래처 자동 연결 {r['matched']}건.")
        return redirect(url_for("main.bank", account=account))
    account = request.args.get("account", "")
    month = request.args.get("month", "")
    view = request.args.get("view", "입금")
    where, args = ["1 = 1"], []
    if account:
        where.append("t.account = ?")
        args.append(account)
    if month:
        where.append("substr(t.tx_date, 1, 7) = ?")
        args.append(month)
    if view == "입금":
        where.append("t.deposit > 0")
    elif view == "미연결":
        where.append("t.deposit > 0 AND t.match_type = ''")
    rows = db.execute(
        f"SELECT t.*, c.name AS client_name FROM bank_transactions t LEFT JOIN clients c ON c.id = t.client_id "
        f"WHERE {' AND '.join(where)} ORDER BY t.tx_date DESC, t.tx_time DESC, t.id DESC LIMIT 1000", args
    ).fetchall()
    accounts = [r[0] for r in db.execute("SELECT DISTINCT account FROM bank_transactions ORDER BY 1")]
    months = [r[0] for r in db.execute("SELECT DISTINCT substr(tx_date, 1, 7) FROM bank_transactions ORDER BY 1 DESC")]
    unmatched = db.execute("SELECT COUNT(*) FROM bank_transactions WHERE deposit > 0 AND match_type = ''").fetchone()[0]
    clients = db.execute("SELECT id, name FROM clients ORDER BY name").fetchall()
    return render_template("bank.html", rows=rows, accounts=accounts, months=months, clients=clients,
                           account=account, month=month, view=view, unmatched=unmatched)


@bp.route("/bank/<int:tid>/match", methods=["POST"])
def bank_match(tid):
    db = get_db()
    tx = db.execute("SELECT * FROM bank_transactions WHERE id = ?", (tid,)).fetchone()
    value = request.form.get("client", "")
    if tx is None:
        return redirect(url_for("main.bank"))
    if value == "ignore":
        db.execute("UPDATE bank_transactions SET client_id = NULL, match_type = 'ignore' WHERE id = ?", (tid,))
    elif value == "":
        db.execute("UPDATE bank_transactions SET client_id = NULL, match_type = '' WHERE id = ?", (tid,))
    else:
        cid = int(value)
        db.execute("UPDATE bank_transactions SET client_id = ?, match_type = 'manual' WHERE id = ?", (cid, tid))
        if request.form.get("remember"):
            payer = re.sub(r"\s+", " ", tx["description"].split(" | ")[0]).strip()
            c = db.execute("SELECT payer_names FROM clients WHERE id = ?", (cid,)).fetchone()
            names = [n.strip() for n in (c["payer_names"] or "").split(",") if n.strip()]
            if payer and payer not in names:
                db.execute("UPDATE clients SET payer_names = ? WHERE id = ?", (", ".join(names + [payer]), cid))
                n = bank_mod.auto_match(db)
                if n:
                    flash(f"같은 입금자명으로 들어온 입금 {n}건도 함께 연결했습니다.")
    db.commit()
    return redirect(request.referrer or url_for("main.bank"))


@bp.route("/receivables")
def receivables():
    db = get_db()
    rows = ledger.receivables(db)
    flags = {r["id"]: r for r in db.execute("SELECT id, long_overdue, overdue_note FROM clients")}
    for r in rows:
        r["overdue"], r["note"] = flags[r["id"]]["long_overdue"], flags[r["id"]]["overdue_note"] or ""
    rows.sort(key=lambda r: (not r["overdue"], -r["due"]))
    hide_zero = request.args.get("hide_zero", "1") == "1"  # 기본: 미수 0원인 거래처 숨김
    shown = [r for r in rows if abs(r["due"]) >= 1] if hide_zero else rows
    return render_template("receivables.html", rows=shown, total=sum(r["due"] for r in rows),
                           hide_zero=hide_zero, hidden=len(rows) - len(shown))


# ---------- 집계 (판매박사 '자료 기간별 집계') ----------

@bp.route("/reports")
def reports():
    db = get_db()
    view = request.args.get("view", "monthly")
    today = dt.date.today()
    if view == "due":
        asof = request.args.get("asof") or today.isoformat()
        hide_zero = request.args.get("hide_zero", "1") == "1"
        rows = ledger.receivables_asof(db, asof)
        if hide_zero:
            rows = [r for r in rows if r["due"] != 0]
        ctx = {"asof": asof, "hide_zero": hide_zero, "rows": rows, "total": sum(r["due"] for r in rows)}
        if request.args.get("format") == "xlsx":
            return _xlsx(f"미수금집계_{asof}.xlsx", ["거래처", "청구", "입금", "구매·지불", "미수", "마지막 수금"],
                         [[r["name"], r["billed"], r["paid"], r["other"], r["due"], r["last_paid"] or ""] for r in rows]
                         + [["합계", sum(r["billed"] for r in rows), sum(r["paid"] for r in rows),
                             sum(r["other"] for r in rows), ctx["total"], ""]])
    elif view == "daily":
        start = request.args.get("start") or today.replace(day=1).isoformat()
        end = request.args.get("end") or today.isoformat()
        rows = []
        cutoff = ledger.pb_cutoff(db)
        for c in db.execute("SELECT id, name FROM clients").fetchall():
            for e in ledger.entries(db, c["id"], cutoff):
                if start <= e["date"] <= end and e["kind"] != "기초":
                    rows.append({**e, "client": c["name"], "cid": c["id"]})
        rows.sort(key=lambda e: (e["date"], e["client"]))
        ctx = {"start": start, "end": end, "rows": rows,
               "sales": sum(e["sale"] for e in rows), "receipts": sum(e["receipt"] for e in rows)}
        if request.args.get("format") == "xlsx":
            return _xlsx(f"기간거래내역_{start}_{end}.xlsx", ["날짜", "거래처", "구분", "내용", "매출", "수금", "구매", "지불"],
                         [[e["date"], e["client"], e["kind"], e["desc"], e["sale"], e["receipt"], e.get("buy", 0),
                           e.get("paid", 0)] for e in rows]
                         + [["합계", "", "", "", ctx["sales"], ctx["receipts"], sum(e.get("buy", 0) for e in rows),
                             sum(e.get("paid", 0) for e in rows)]])
    else:
        view = "monthly"
        year = int(request.args.get("year") or today.year)
        kind = request.args.get("kind", "sale")
        if kind not in ("sale", "receipt"):
            kind = "sale"
        data = ledger.monthly(db, year)
        ctx = {"year": year, "kind": kind, **data}
        if request.args.get("format") == "xlsx":
            label = "매출" if kind == "sale" else "수금"
            return _xlsx(f"월별{label}집계_{year}.xlsx", ["거래처"] + [f"{m}월" for m in range(1, 13)] + ["합계"],
                         [[r["name"]] + r[kind] + [r[kind + "_total"]] for r in data["rows"]]
                         + [["합계"] + data["sums"][kind] + [data["sums"][kind + "_total"]]])
    return render_template("reports.html", view=view, **ctx)


def _xlsx(filename, header, rows):
    import io

    import openpyxl
    from flask import send_file
    from openpyxl.styles import Font
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(r)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            if isinstance(c.value, (int, float)):
                c.number_format = "#,##0"
    ws.column_dimensions["A"].width = 24
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=filename,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
