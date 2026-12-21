"""거래명세서로 쓸 수 있는 판매 전표를 한 모양으로 다룬다.

- 'statement': iClearBook에서 만든 확정 명세서
- 'pb': 판매박사에서 가져온 판매 전표 (판매박사 기준일까지)

인쇄·PDF·메일·세금계산서 화면이 둘을 같은 방식으로 쓴다.
"""
import datetime as dt

from . import statements as stm
from .ledger import pb_cutoff, statement_total
from .pbimport import OUR_VAT, editable_line

TAX_DONE = ("전자", "세금")


def load_pb(db, pid):
    """판매박사 판매 전표 → (명세서 모양 dict, 품목 줄, 합계). 금액은 판매박사에 저장된 값 그대로."""
    s = db.execute(
        "SELECT p.*, c.name AS client_name, c.biz_no, c.ceo, c.phone, c.address, c.email, "
        "m.printed_at, m.sent_at FROM pb_slips p JOIN clients c ON c.id = p.client_id "
        "LEFT JOIN pb_marks m ON m.pb_id = p.id WHERE p.id = ? AND p.kind = '판매'", (pid,)).fetchone()
    if s is None:
        return None, [], None
    start, end = stm.month_range(s["slip_date"][:7])
    vat_mode = OUR_VAT.get(s["vat_mode"] or "", "" if s["vat"] else "없음")
    st = {"id": s["id"], "client_id": s["client_id"], "client_name": s["client_name"], "biz_no": s["biz_no"],
          "ceo": s["ceo"], "phone": s["phone"], "address": s["address"], "email": s["email"],
          "period_start": start, "period_end": end, "issue_date": s["slip_date"], "status": "확정",
          "vat_mode": vat_mode, "memo": s["title"], "tax_status": "발급" if s["tax_mark"] in TAX_DONE else "",
          "tax_mark": s["tax_mark"] or "", "tax_issued_at": "", "tax_approval_no": "",
          "printed_at": s["printed_at"], "sent_at": s["sent_at"], "pb": True}
    lines = [editable_line(r) for r in db.execute(
        "SELECT item_name, spec, unit, qty, unit_price, amount FROM pb_lines WHERE slip_id = ? ORDER BY no, id", (pid,))]
    t = stm.totals(lines, vat_mode)
    t.update(supply=s["supply"] or t["supply"], vat=s["vat"] or 0, total=s["sale"])
    if not s["supply"] and not s["vat"]:
        t.update(supply=s["sale"], vat=0)
    return st, lines, t


def mark_pb(db, pid, printed=None, sent=None):
    """판매박사 전표의 명세서 출력·메일 보낸 때 (다시 가져와도 남도록 따로 보관)."""
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    db.execute("INSERT OR IGNORE INTO pb_marks (pb_id) VALUES (?)", (pid,))
    if printed is True:
        db.execute("UPDATE pb_marks SET printed_at = COALESCE(printed_at, ?) WHERE pb_id = ?", (now, pid))
    elif printed is False:
        db.execute("UPDATE pb_marks SET printed_at = NULL WHERE pb_id = ?", (pid,))
    if sent:
        db.execute("UPDATE pb_marks SET sent_at = ?, printed_at = COALESCE(printed_at, ?) WHERE pb_id = ?", (now, now, pid))


def months(db, client_id=None):
    """명세서·판매박사 판매 전표가 있는 달 (최근 달부터). 이번 달은 늘 넣는다."""
    cond, args = ("AND client_id = ?", [client_id]) if client_id else ("", [])
    cutoff = pb_cutoff(db)
    found = {r[0] for r in db.execute(
        f"SELECT DISTINCT substr(period_start, 1, 7) FROM statements WHERE status = '확정' {cond}", args)}
    if cutoff:
        found |= {r[0] for r in db.execute(
            f"SELECT DISTINCT substr(slip_date, 1, 7) FROM pb_slips WHERE kind = '판매' AND slip_date <= ? {cond}",
            [cutoff] + args)}
    found.add(dt.date.today().strftime("%Y-%m"))
    return sorted(found, reverse=True)


def month_docs(db, month=None, client_id=None):
    """한 달(또는 전체)의 판매 전표 목록. 각 항목: kind, id, client, date, title, supply, vat, total, 표시들."""
    out = []
    conds, args = [], []
    if month:
        start, end = stm.month_range(month)
        conds.append("s.period_start = ? AND s.period_end = ?")
        args += [start, end]
    if client_id:
        conds.append("s.client_id = ?")
        args.append(client_id)
    where = " AND ".join(["s.status = '확정'"] + conds)
    for s in db.execute(
        "SELECT s.*, c.name AS client_name, c.email, c.biz_no, c.ceo, c.address FROM statements s "
        f"JOIN clients c ON c.id = s.client_id WHERE {where}", args).fetchall():
        lines = db.execute("SELECT qty, unit_price, item_name, spec FROM statement_lines WHERE statement_id = ? "
                           "ORDER BY sort_order, id", (s["id"],)).fetchall()
        t = stm.totals(lines, s["vat_mode"] or "")
        first = (lines[0]["spec"] or lines[0]["item_name"]) if lines else ""
        out.append({"kind": "statement", "id": s["id"], "client_id": s["client_id"], "client": s["client_name"],
                    "email": s["email"], "biz_no": s["biz_no"], "ceo": s["ceo"], "date": s["issue_date"],
                    "title": s["memo"] or f"{s['period_start'][:7]} 거래명세서", "first": first, "count": len(lines),
                    "tax": s["tax_status"] == "발급", "tax_issued_at": s["tax_issued_at"],
                    "tax_approval_no": s["tax_approval_no"], "printed": bool(s["printed_at"]),
                    "sent_at": s["sent_at"], **t})
    cutoff = pb_cutoff(db)
    if cutoff:
        conds, args = ["p.kind = '판매'", "p.slip_date <= ?"], [cutoff]
        if month:
            start, end = stm.month_range(month)
            conds.append("p.slip_date BETWEEN ? AND ?")
            args += [start, end]
        if client_id:
            conds.append("p.client_id = ?")
            args.append(client_id)
        for s in db.execute(
            "SELECT p.*, c.name AS client_name, c.email, c.biz_no, c.ceo, m.printed_at, m.sent_at, "
            "(SELECT COUNT(*) FROM pb_lines l WHERE l.slip_id = p.id) AS cnt, "
            "(SELECT COALESCE(NULLIF(l.spec, ''), l.item_name) FROM pb_lines l WHERE l.slip_id = p.id ORDER BY no, id LIMIT 1) AS first "
            "FROM pb_slips p JOIN clients c ON c.id = p.client_id LEFT JOIN pb_marks m ON m.pb_id = p.id "
            f"WHERE {' AND '.join(conds)}", args).fetchall():
            supply = s["supply"] or (s["sale"] if not s["vat"] else 0)
            out.append({"kind": "pb", "id": s["id"], "client_id": s["client_id"], "client": s["client_name"],
                        "email": s["email"], "biz_no": s["biz_no"], "ceo": s["ceo"], "date": s["slip_date"],
                        "title": s["title"], "first": s["first"] or "", "count": s["cnt"],
                        "tax": s["tax_mark"] in TAX_DONE, "tax_mark": s["tax_mark"] or "", "tax_issued_at": "",
                        "tax_approval_no": "", "printed": bool(s["printed_at"]), "sent_at": s["sent_at"],
                        "supply": round(supply), "vat": round(s["vat"] or 0), "total": round(s["sale"])})
    out.sort(key=lambda d: (d["date"], d["client"]))
    return out


def doc_total(db, kind, did):
    if kind == "pb":
        r = db.execute("SELECT sale FROM pb_slips WHERE id = ?", (did,)).fetchone()
        return round(r["sale"]) if r else 0
    return statement_total(db, did)
