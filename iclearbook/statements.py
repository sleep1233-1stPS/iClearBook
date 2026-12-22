"""작업 목록 -> 거래명세서 자동 작성과 금액 계산."""
import calendar
import datetime as dt
import re

VAT_RATE = 0.1
GARMENT_RE = re.compile(r"(\D+?)\s*(\d+(?:\.\d+)?)\s*(장|벌|개)")


def line_amount(qty, unit_price):
    return int(round((qty or 0) * (unit_price or 0)))


VAT_MODES = ["", "없음", "포함"]  # '' = 부가세 별도(10% 더함), 없음 = 부가세 없음, 포함 = 단가에 부가세 포함


def totals(lines, vat_mode=""):
    amount = sum(line_amount(l["qty"], l["unit_price"]) for l in lines)
    if vat_mode == "없음":
        supply, vat = amount, 0
    elif vat_mode == "포함":
        supply = int(round(amount / (1 + VAT_RATE)))
        vat = amount - supply
    else:
        supply, vat = amount, int(amount * VAT_RATE)  # 원 미만 절사
    qty_sum = round(sum(l["qty"] or 0 for l in lines), 2)
    return {"supply": supply, "vat": vat, "total": supply + vat, "qty_sum": qty_sum}


def month_range(month):
    """'2026-11' -> ('2026-11-01', '2026-11-30')"""
    y, m = (int(x) for x in month.split("-"))
    last = calendar.monthrange(y, m)[1]
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last:02d}"


def default_issue_date(period_end, today=None):
    today = today or dt.date.today()
    end = dt.date.fromisoformat(period_end)
    return min(today, end).isoformat() if today >= dt.date.fromisoformat(period_end[:8] + "01") else period_end


def _client_presets(db, client_id):
    return db.execute(
        "SELECT * FROM presets WHERE client_id = ? ORDER BY sort_order, id", (client_id,)
    ).fetchall()


def guess_lines(work, presets):
    """작업 1건에서 명세서 줄 후보를 만든다.

    - 작업량·단위가 있으면: 같은 단위의 '인쇄' 프리셋(없으면 같은 단위 아무 프리셋) 단가로 1줄
    - 발주량에 유니폼/재단 프리셋 이름과 숫자가 있으면 (예: '반팔세트 21벌') 그 프리셋으로 1줄 추가
    """
    lines = []
    item = work["ledger_name"]
    if work["work_qty"] is not None and work["work_qty"] >= 0:
        # 작업량 '-'(0으로 저장) = 수량을 다른 줄에 합쳐 적은 줄. 명세서에서 빼지 않고 칸은 맞춰 넣되 수량은 비워 둔다 (사용자 요청 2026-12-22)
        dash = work["work_qty"] == 0
        unit = work["unit"] or "야드"
        same_unit = [p for p in presets if p["unit"] == unit]
        preset = next((p for p in same_unit if p["category"] == "인쇄"), None) or (same_unit[0] if same_unit else None)
        lines.append({
            "item_name": item,
            "spec": preset["name"] if preset else "인쇄",
            "unit": unit,
            "qty": work["work_qty"],
            "unit_price": preset["unit_price"] if preset else 0,
            "preset_id": preset["id"] if preset else None,
            "flag": ("작업량 '-': 수량을 직접 넣어 주세요 (빈 칸 그대로 두려면 그냥 확정)" if dash else "")
            + ("" if preset else (" / " if dash else "") + f"단가 없음: 이 업체에 '{unit}' 단위 프리셋이 없습니다"),
        })
    order = work["order_qty"] or ""
    for p in presets:
        if p["category"] not in ("유니폼", "재단"):
            continue
        m = re.search(re.escape(p["name"]) + r"\s*(\d+(?:\.\d+)?)\s*(" + re.escape(p["unit"]) + ")?", order)
        if m:
            qty = float(m.group(1))
            lines.append({
                "item_name": item,
                "spec": f"{p['name']} {qty:g}{p['unit']}",
                "unit": p["unit"],
                "qty": qty,
                "unit_price": p["unit_price"],
                "preset_id": p["id"],
                "flag": f"수량 추정: 발주량 '{order}'에서 읽음",
            })
    if not lines and work["work_qty"] is None:
        # 작업량 없이 '긴바지 3장', '반팔상의 1장' 처럼 의류 수량만 적힌 줄
        for seg in re.split(r"[,\n]", order):
            m = GARMENT_RE.fullmatch(seg.strip())
            if not m:
                continue
            name, qty, unit = m.group(1).strip(), float(m.group(2)), m.group(3)
            preset = next((p for p in presets if p["name"] == name), None)
            lines.append({
                "item_name": item,
                "spec": f"{name} {qty:g}{unit}",
                "unit": preset["unit"] if preset else unit,
                "qty": qty,
                "unit_price": preset["unit_price"] if preset else 0,
                "preset_id": preset["id"] if preset else None,
                "flag": f"수량 추정: 발주량 '{order}'에서 읽음"
                + ("" if preset else f" / 단가 없음: '{name}' 프리셋이 없습니다"),
            })
    if not lines:
        lines.append({
            "item_name": item, "spec": "", "unit": work["unit"] or "", "qty": 0, "unit_price": 0,
            "preset_id": None, "flag": "작업량이 없어 수량·단가를 직접 넣어야 합니다",
        })
    return lines


# ---------- 택배비 청구 (사용자 요청 2026-12-21) ----------
# 택배 이력(서버 작업일지에서 가져온 wl_shipments)의 택배비를 그 달 거래처 명세서에 "12/2-택배비" 줄로 넣는다.
# 입력이 '서비스'(회사 자부담)면 빼고, 설정 ship_bill: prepaid(기본, 선불만, 사용자 선택) / all(선불·착불) / off(안 넣음).
# 택배비 칸이 비어 있는 선불 줄도 금액 0 으로 넣고 '금액을 넣어 주세요' 표시 (사용자 요청: 일단 들어가게, 나중에 고침).

def ship_bill_mode(db):
    row = db.execute("SELECT value FROM settings WHERE key = 'ship_bill'").fetchone()
    return row[0] if row and row[0] in ("prepaid", "all", "off") else "prepaid"


def _fee(v):
    t = re.sub(r"[,\s원]", "", str(v or ""))
    try:
        return int(round(float(t)))
    except ValueError:
        return 0


def ship_key(r):
    return f"{r['id']}|{r['ship_date']}|{r['client_name']}"


def billable_shipments(db, month):
    """이 달에 청구할 택배 줄: [(client_id, 행, 금액)]. 거래처 이름이 장부 거래처와 같아야 한다."""
    mode = ship_bill_mode(db)
    have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'wl_shipments'")}
    if mode == "off" or not have:
        return [], []
    start, end = month_range(month)
    done = {r[0] for r in db.execute("SELECT ship_key FROM statement_lines WHERE COALESCE(ship_key, '') != ''")}
    clients = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM clients")}
    out, unknown = [], []
    for r in db.execute("SELECT * FROM wl_shipments WHERE ship_date BETWEEN ? AND ? ORDER BY ship_date, id", (start, end)):
        fee = _fee(r["fee"])
        if (r["charge"] or "").strip() == "서비스" or ship_key(r) in done:
            continue
        if fee <= 0 and mode == "all" and (r["pay"] or "").strip() != "선불":
            continue  # 착불인데 금액도 없으면 넣지 않음
        if mode == "prepaid" and (r["pay"] or "").strip() != "선불":
            continue
        cid = clients.get((r["client_name"] or "").strip())
        if cid is None:
            unknown.append(r["client_name"] or "(거래처 없음)")
            continue
        out.append((cid, r, fee))
    return out, unknown


def generate_for_month(db, month, include_service=False, today=None):
    """해당 월에 아직 명세서에 들어가지 않은 작업을 거래처별 '대기' 명세서로 만든다.

    직원이 작업일지 프로그램에 입력한 작업은 인쇄나 프레스 완료 날짜가 있어야(작업이 끝나야) 들어간다.

    이미 '대기' 명세서가 있으면 거기에 줄을 더하고, '확정'된 명세서는 건드리지 않는다.
    돌려주는 값: {'statements': 새로 만든 명세서 수, 'lines': 추가된 줄 수, 'works': 처리한 작업 수}
    """
    start, end = month_range(month)
    status_cond = "" if include_service else "AND w.ledger_status != '서비스'"
    works = db.execute(
        f"""SELECT w.* FROM work_logs w
            WHERE w.work_date BETWEEN ? AND ? AND w.client_id IS NOT NULL {status_cond}
              AND (w.source_file != '프로그램' OR w.print_done IS NOT NULL OR w.press_done IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM statement_lines l WHERE l.work_log_id = w.id)
            ORDER BY w.client_id, w.work_date, w.source_no""",
        (start, end),
    ).fetchall()
    made = added = 0
    by_client = {}
    for w in works:
        by_client.setdefault(w["client_id"], []).append(w)
    ships, unknown = billable_shipments(db, month)
    ship_by = {}
    for cid, r, fee in ships:
        ship_by.setdefault(cid, []).append((r, fee))
        by_client.setdefault(cid, [])
    for client_id, items in by_client.items():
        st = db.execute(
            "SELECT id FROM statements WHERE client_id = ? AND period_start = ? AND period_end = ? AND status = '대기'",
            (client_id, start, end),
        ).fetchone()
        if st:
            sid = st["id"]
        else:
            sid = db.execute(
                "INSERT INTO statements (client_id, period_start, period_end, issue_date) VALUES (?, ?, ?, ?)",
                (client_id, start, end, default_issue_date(end, today)),
            ).lastrowid
            made += 1
        presets = _client_presets(db, client_id)
        order = db.execute(
            "SELECT COALESCE(MAX(sort_order), 0) FROM statement_lines WHERE statement_id = ?", (sid,)
        ).fetchone()[0]
        for w in items:
            for line in guess_lines(w, presets):
                if "sample" in w.keys() and w["sample"]:
                    line["flag"] = ("샘플·테스트 작업: 청구할지 확인 / " + (line["flag"] or "")).rstrip(" /")
                order += 1
                db.execute(
                    """INSERT INTO statement_lines
                       (statement_id, work_log_id, preset_id, item_name, spec, unit, qty, unit_price, flag, sort_order)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (sid, w["id"], line["preset_id"], line["item_name"], line["spec"], line["unit"],
                     line["qty"], line["unit_price"], line["flag"], order),
                )
                added += 1
        for r, fee in ship_by.get(client_id, []):
            order += 1
            d = r["ship_date"]
            name = f"{int(d[5:7])}/{int(d[8:10])}-택배비" if len(d) == 10 else "택배비"
            spec = r["receiver"] if r["receiver"] and r["receiver"] != r["client_name"] else ""
            db.execute(
                """INSERT INTO statement_lines
                   (statement_id, item_name, spec, unit, qty, unit_price, flag, sort_order, ship_key)
                   VALUES (?, ?, ?, '건', 1, ?, ?, ?, ?)""",
                (sid, name, spec, fee, "" if fee > 0 else "택배비 금액이 비어 있습니다: 단가에 금액을 넣어 주세요",
                 order, ship_key(r)),
            )
            added += 1
    db.commit()
    return {"statements": made, "lines": added, "works": len(works), "ships": len(ships),
            "ship_unknown": sorted(set(unknown))}


def load(db, sid):
    st = db.execute(
        "SELECT s.*, c.name AS client_name, c.biz_no, c.ceo, c.phone, c.address, c.email "
        "FROM statements s JOIN clients c ON c.id = s.client_id WHERE s.id = ?",
        (sid,),
    ).fetchone()
    if st is None:
        return None, []
    lines = db.execute(
        "SELECT * FROM statement_lines WHERE statement_id = ? ORDER BY sort_order, id", (sid,)
    ).fetchall()
    return st, lines
