"""거래처 원장: 기초 미수 + 매출(확정 명세서) - 수금(은행 입금 연결분 + 직접 입력 수금) = 미수 잔액."""
import datetime as dt

from .statements import totals


def statement_total(db, sid):
    lines = db.execute("SELECT qty, unit_price FROM statement_lines WHERE statement_id = ?", (sid,)).fetchall()
    mode = db.execute("SELECT vat_mode FROM statements WHERE id = ?", (sid,)).fetchone()
    return totals(lines, (mode["vat_mode"] if mode else "") or "")["total"]


def purchase_total(db, pid):
    lines = db.execute("SELECT qty, unit_price FROM purchase_lines WHERE purchase_id = ?", (pid,)).fetchall()
    mode = db.execute("SELECT vat_mode FROM purchases WHERE id = ?", (pid,)).fetchone()
    return totals(lines, (mode["vat_mode"] if mode else "") or "")["total"]


def pb_cutoff(db):
    """판매박사 기준일: 이 날까지는 판매박사 전표, 다음 날부터는 iClearBook 자료로 원장을 만든다. 판매박사 자료가 없으면 None."""
    if not db.execute("SELECT 1 FROM pb_slips LIMIT 1").fetchone():
        return None
    r = db.execute("SELECT value FROM settings WHERE key = 'pb_cutoff'").fetchone()
    return (r["value"] if r else "") or None


_UNSET = object()


PB_MARKS = {"전자": "전자", "세금": "세금", "매입": "계산서"}  # 판매박사 JAE_VAT_SS → 원장 표시


def entries(db, client_id, cutoff=_UNSET):
    """날짜순 원장 항목: {'date','kind','desc','sale','receipt','ref'}"""
    if cutoff is _UNSET:
        cutoff = pb_cutoff(db)
    own = []
    c = db.execute("SELECT opening_balance, opening_date FROM clients WHERE id = ?", (client_id,)).fetchone()
    if c and c["opening_balance"]:
        own.append({"date": c["opening_date"] or "0000-00-00", "kind": "기초", "desc": "기초 미수금",
                    "sale": c["opening_balance"], "receipt": 0, "ref": None})
    for s in db.execute("SELECT * FROM statements WHERE client_id = ? AND status = '확정'", (client_id,)).fetchall():
        marks = (["전자"] if s["tax_status"] == "발급" else []) + (["명세서"] if s["printed_at"] else [])
        own.append({"date": s["issue_date"], "kind": "매출", "ref": ("statement", s["id"]),
                    "desc": s["memo"] or f"{s['period_start'][:7]} 거래명세서", "marks": marks,
                    "sale": statement_total(db, s["id"]), "receipt": 0})
    for t in db.execute(
        "SELECT * FROM bank_transactions WHERE client_id = ? AND match_type IN ('auto', 'manual')", (client_id,)
    ).fetchall():
        own.append({"date": t["tx_date"], "kind": "입금", "desc": f"{t['account']} {t['description']}".strip(),
                    "sale": 0, "receipt": t["deposit"], "ref": ("bank", t["id"])})
    for r in db.execute("SELECT * FROM receipts WHERE client_id = ?", (client_id,)).fetchall():
        own.append({"date": r["rec_date"], "kind": r["method"], "desc": r["memo"] or f"{r['method']} 수금",
                    "sale": 0, "receipt": r["amount"], "ref": ("receipt", r["id"])})
    for p in db.execute("SELECT * FROM purchases WHERE client_id = ?", (client_id,)).fetchall():
        own.append({"date": p["buy_date"], "kind": "구매", "desc": p["memo"] or "구매 전표", "sale": 0, "receipt": 0,
                    "buy": purchase_total(db, p["id"]), "paid": 0, "ref": ("purchase", p["id"])})
    for p in db.execute("SELECT * FROM payments WHERE client_id = ?", (client_id,)).fetchall():
        own.append({"date": p["pay_date"], "kind": "지불", "desc": p["memo"] or f"{p['method']} 지불", "sale": 0,
                    "receipt": 0, "buy": 0, "paid": p["amount"], "ref": ("payment", p["id"])})
    if cutoff:
        own = [e for e in own if e["date"] > cutoff]
        for s in db.execute("SELECT p.*, m.printed_at FROM pb_slips p LEFT JOIN pb_marks m ON m.pb_id = p.id "
                            "WHERE p.client_id = ? AND p.slip_date <= ?", (client_id, cutoff)):
            kind = {"판매": "매출", "수금": s["method"] or "수금"}.get(s["kind"], s["kind"])
            desc, dc = s["title"], s["dc"] or 0
            amount = s["receipt"] or s["paid"] or 0
            if dc and amount:
                desc += f" (DC·할인 {dc:,.0f})" if dc >= amount else f" (입금 {amount - dc:,.0f} + DC·할인 {dc:,.0f})"
            own.append({"date": s["slip_date"], "kind": kind, "desc": desc, "sale": s["sale"], "dc": dc,
                        "receipt": s["receipt"], "buy": s["buy"] or 0, "paid": s["paid"] or 0, "ref": ("pb", s["id"]),
                        "pb": True, "pb_kind": s["kind"], "supply": s["supply"], "vat": s["vat"],
                        "marks": ([PB_MARKS[s["tax_mark"]]] if s["tax_mark"] in PB_MARKS else [])
                        + (["명세서"] if s["printed_at"] else [])})
    out = own
    order = {"기초": 0, "매출": 1}
    out.sort(key=lambda e: (e["date"], order.get(e["kind"], 2)))
    return out


def net(e):
    """잔액 증감: 매출 - 수금 - 구매(매입) + 지불"""
    return e["sale"] - e["receipt"] - e.get("buy", 0) + e.get("paid", 0)


def ledger(db, client_id, start=None, end=None):
    """기간 원장: 이월 잔액, 기간 항목(누적 잔액 포함), 기간 매출·수금·구매·지불 합계, 기말 잔액"""
    carry, rows, sales, recs, buys, pays = 0, [], 0, 0, 0, 0
    for e in entries(db, client_id):
        if start and e["date"] < start:
            carry += net(e)
            continue
        if end and e["date"] > end:
            continue
        sales += e["sale"]
        recs += e["receipt"]
        buys += e.get("buy", 0)
        pays += e.get("paid", 0)
        rows.append({**e, "balance": carry + sales - recs - buys + pays})
    return {"carry": carry, "rows": rows, "sales": sales, "receipts": recs, "buys": buys, "pays": pays,
            "end_balance": carry + sales - recs - buys + pays}


def statement_balances(db, st):
    """명세서 하단 칸: 전미수(기간 시작 전 잔액), 수금액(기간 중 수금), 미수잔액"""
    led = ledger(db, st["client_id"], start=st["period_start"], end=st["period_end"])
    total = statement_total(db, st["id"]) if st["status"] != "확정" else 0  # 대기 명세서는 원장에 없으니 더해 준다
    return {"prev": led["carry"], "received": led["receipts"], "balance": led["end_balance"] + total}


def receivables(db):
    rows = []
    cutoff = pb_cutoff(db)
    for c in db.execute("SELECT id, name FROM clients ORDER BY name").fetchall():
        es = entries(db, c["id"], cutoff)
        if not es:
            continue
        sale = sum(e["sale"] for e in es)
        rec = sum(e["receipt"] for e in es)
        other = sum(e.get("paid", 0) - e.get("buy", 0) for e in es)
        last = max((e["date"] for e in es if e["receipt"]), default=None)
        rows.append({"id": c["id"], "name": c["name"], "billed": sale, "paid": rec, "other": other,
                     "due": sale - rec + other, "last_paid": last})
    rows.sort(key=lambda r: -r["due"])
    return rows


QUARTERS = {"1기 예정 (1~3월)": (1, 3), "1기 확정 (4~6월)": (4, 6), "2기 예정 (7~9월)": (7, 9), "2기 확정 (10~12월)": (10, 12)}


def quarter_range(year, label):
    a, b = QUARTERS[label]
    import calendar
    return dt.date(year, a, 1).isoformat(), dt.date(year, b, calendar.monthrange(year, b)[1]).isoformat()


def tax_summary(db, start, end, only_issued=True):
    """기간(세금계산서 작성일자=명세서 전표일자 기준) 매출처별 공급가액·세액 합계"""
    cond = "AND s.tax_status = '발급'" if only_issued else ""
    rows = db.execute(
        f"SELECT s.*, c.name AS client_name, c.biz_no FROM statements s JOIN clients c ON c.id = s.client_id "
        f"WHERE s.status = '확정' AND s.issue_date BETWEEN ? AND ? {cond} ORDER BY c.name, s.issue_date",
        (start, end),
    ).fetchall()
    by_client = {}
    for s in rows:
        lines = db.execute("SELECT qty, unit_price FROM statement_lines WHERE statement_id = ?", (s["id"],)).fetchall()
        t = totals(lines, s["vat_mode"] or "")
        r = by_client.setdefault(s["client_id"], {"name": s["client_name"], "biz_no": s["biz_no"], "count": 0,
                                                  "supply": 0, "vat": 0, "total": 0, "months": []})
        r["count"] += 1
        r["supply"] += t["supply"]
        r["vat"] += t["vat"]
        r["total"] += t["total"]
        r["months"].append(s["period_start"][:7])
    clients = sorted(by_client.values(), key=lambda r: -r["supply"])
    return {"clients": clients, "count": sum(r["count"] for r in clients),
            "supply": sum(r["supply"] for r in clients), "vat": sum(r["vat"] for r in clients),
            "total": sum(r["total"] for r in clients), "with_biz": sum(1 for r in clients if r["biz_no"])}


def receivables_asof(db, asof=None):
    """기준일(포함)까지의 거래처별 청구·입금·미수 (판매박사 '기간내 미수금 집계')."""
    rows = []
    cutoff = pb_cutoff(db)
    for c in db.execute("SELECT id, name FROM clients ORDER BY name").fetchall():
        es = [e for e in entries(db, c["id"], cutoff) if not asof or e["date"] <= asof]
        if not es:
            continue
        sale = sum(e["sale"] for e in es)
        rec = sum(e["receipt"] for e in es)
        other = sum(e.get("paid", 0) - e.get("buy", 0) for e in es)
        last = max((e["date"] for e in es if e["receipt"]), default=None)
        rows.append({"id": c["id"], "name": c["name"], "billed": sale, "paid": rec, "other": other,
                     "due": sale - rec + other, "last_paid": last})
    rows.sort(key=lambda r: -r["due"])
    return rows


def monthly(db, year):
    """한 해의 거래처별 월별 매출(확정 명세서 합계, 부가세 포함)과 수금. 기초 미수금은 넣지 않는다."""
    prefix = f"{int(year):04d}-"
    out = {}
    cutoff = pb_cutoff(db)
    for c in db.execute("SELECT id, name FROM clients ORDER BY name").fetchall():
        sale, rec = [0] * 12, [0] * 12
        for e in entries(db, c["id"], cutoff):
            if e["kind"] == "기초" or not e["date"].startswith(prefix):
                continue
            m = int(e["date"][5:7]) - 1
            sale[m] += e["sale"]
            rec[m] += e["receipt"]
        if any(sale) or any(rec):
            out[c["id"]] = {"id": c["id"], "name": c["name"], "sale": sale, "receipt": rec,
                            "sale_total": sum(sale), "receipt_total": sum(rec)}
    rows = sorted(out.values(), key=lambda r: -r["sale_total"])
    sums = {"sale": [sum(r["sale"][i] for r in rows) for i in range(12)],
            "receipt": [sum(r["receipt"][i] for r in rows) for i in range(12)]}
    sums["sale_total"], sums["receipt_total"] = sum(sums["sale"]), sum(sums["receipt"])
    return {"rows": rows, "sums": sums}


def dues(db):
    """거래처별 미수 잔액만 빠르게 (왼쪽 거래처 목록용). entries() 와 같은 규칙."""
    cutoff = pb_cutoff(db)
    after = "AND {col} > ?" if cutoff else ""
    args = (cutoff,) if cutoff else ()
    due = {}

    def add(rows, sign=1):
        for cid, amount in rows:
            due[cid] = due.get(cid, 0) + sign * (amount or 0)

    add(db.execute("SELECT id, opening_balance FROM clients WHERE opening_balance != 0 "
                   + after.format(col="COALESCE(NULLIF(opening_date, ''), '0000-00-00')"), args).fetchall())
    sts = db.execute("SELECT id, client_id FROM statements WHERE status = '확정' " + after.format(col="issue_date"),
                     args).fetchall()
    add([(s["client_id"], statement_total(db, s["id"])) for s in sts])
    add(db.execute("SELECT client_id, SUM(deposit) FROM bank_transactions WHERE client_id IS NOT NULL "
                   "AND match_type IN ('auto', 'manual') " + after.format(col="tx_date") + " GROUP BY client_id",
                   args).fetchall(), -1)
    add(db.execute("SELECT client_id, SUM(amount) FROM receipts WHERE 1 = 1 " + after.format(col="rec_date")
                   + " GROUP BY client_id", args).fetchall(), -1)
    pus = db.execute("SELECT id, client_id FROM purchases WHERE 1 = 1 " + after.format(col="buy_date"), args).fetchall()
    add([(p["client_id"], purchase_total(db, p["id"])) for p in pus], -1)
    add(db.execute("SELECT client_id, SUM(amount) FROM payments WHERE 1 = 1 " + after.format(col="pay_date")
                   + " GROUP BY client_id", args).fetchall())
    if cutoff:
        add(db.execute("SELECT client_id, SUM(sale - receipt - COALESCE(buy, 0) + COALESCE(paid, 0)) FROM pb_slips WHERE slip_date <= ? GROUP BY client_id",
                       (cutoff,)).fetchall())
    return due
