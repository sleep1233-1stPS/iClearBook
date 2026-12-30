"""작업 목록 -> 거래명세서 자동 작성과 금액 계산."""
import calendar
import datetime as dt
import difflib
import re

from .pricegrid import load_book

VAT_RATE = 0.1
GARMENT_RE = re.compile(r"(\D+?)\s*(\d+(?:\.\d+)?)\s*(장|벌|개)")
# 발주량 안의 '이름 숫자 단위' 하나 (이름은 띄어쓰기·기호 없는 한 덩어리, 앞의 '샘플' 같은 말은 따로 떨어짐)
ORDER_ITEM_RE = re.compile(r"([^\d\s,/+()\[\]&·]+?)\s*(\d+(?:\.\d+)?)\s*(장|벌|개)")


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


BILL_BASIS = {"": "인쇄(야드)·유니폼(장·벌) 둘 다", "yard": "인쇄(야드)만", "garment": "유니폼(장·벌)만"}


def _word_before(text, pos):
    """이름 바로 앞에 띄어 쓴 낱말: '양면 농구상의 7장'의 '양면' (숫자·단위가 붙은 말은 빼고)."""
    m = re.search(r"(?<![\d.가-힣A-Za-z])([가-힣A-Za-z]+)\s+$", text[:pos])
    return m.group(1) if m else ""


def apply_basis(lines, basis):
    """거래처 청구 기준(인쇄만/유니폼만)에 맞는 줄만 남긴다."""
    if basis in ("yard", "garment") and lines:
        is_print = [bool(l.get("print")) for l in lines]
        kept = [l for l, pr in zip(lines, is_print) if pr == (basis == "yard")]
        if not kept:  # 청구 기준에 맞는 수량이 없는 작업도 말없이 빠지지 않게
            want = "인쇄(야드)" if basis == "yard" else "유니폼(장·벌)"
            l = dict(lines[0])
            l["flag"] = (f"이 거래처 청구 기준은 {want}인데 그 수량이 없어 다른 줄을 넣었습니다 / " + (l["flag"] or "")).rstrip(" /")
            kept = [l]
        lines = kept
    return lines


def guess_lines(work, presets, basis="", rules=(), book=None):
    """작업 1건에서 명세서 줄 후보를 만든다.

    - 작업량·단위가 있으면: 같은 단위의 '인쇄' 프리셋(없으면 같은 단위 아무 프리셋) 단가로 1줄
    - 발주량에 유니폼/재단 프리셋 이름과 숫자가 있으면 (예: '반팔세트 21벌') 그 프리셋으로 1줄 추가
    - book(단가표, pricegrid.Book)이 있으면 작업일지의 원단·작업명을 보고 그 칸의 단가를 넣는다
    """
    lines = []
    ctx = book.context(work) if book else None

    def pick(p):
        return book.pick(p, ctx) if book else (p["unit_price"], [])

    def add_flag(line, asks):
        line["flag"] = " / ".join([x for x in [line["flag"]] + asks if x])

    item = work["ledger_name"]
    if work["work_qty"] is not None and work["work_qty"] >= 0:
        # 작업량 '-'(0으로 저장) = 수량을 다른 줄에 합쳐 적은 줄. 명세서에서 빼지 않고 칸은 맞춰 넣되 수량은 비워 둔다 (사용자 요청 2026-12-22)
        dash = work["work_qty"] == 0
        unit = work["unit"] or "야드"
        same_unit = [p for p in presets if p["unit"] == unit]
        # 특이사항에 '언더지 포함'이면 이름에 '언더'가 든 인쇄 단가를 쓴다
        notes = " ".join(str(work[k] or "") for k in ("press_note", "print_note") if k in work.keys())
        under = "언더" in notes
        prints = [p for p in same_unit if p["category"] == "인쇄"]
        preset = (next((p for p in prints if ("언더" in p["name"]) == under), None) or (prints[0] if prints else None)
                  or (same_unit[0] if same_unit else None))
        value, asks = pick(preset) if preset else (0, [])
        if under and preset and "언더" not in preset["name"]:
            asks = asks + ["언더지 작업인데 언더지 인쇄 단가가 없어 일반 단가로 넣음"]
        lines.append({
            "item_name": item,
            "spec": preset["name"] if preset else "인쇄",
            "unit": unit,
            "qty": work["work_qty"],
            "unit_price": value or 0,
            "preset_id": preset["id"] if preset else None,
            "flag": ("작업량 '-': 수량을 직접 넣어 주세요 (빈 칸 그대로 두려면 그냥 확정)" if dash else "")
            + ("" if preset else (" / " if dash else "") + f"단가 없음: 이 업체에 '{unit}' 단위 프리셋이 없습니다"),
        })
        add_flag(lines[-1], asks)
        # 거래처마다 정한 인쇄 추가 단가: 샘플비 / 수량 구간 (사용자 요청 2026-12-30)
        tier = book.tier(work["work_qty"], book.is_sample(work)) if book and preset and preset["category"] == "인쇄" and not dash else None
        if tier:
            line = lines[-1]
            line["unit_price"] = book.tier_price(tier, under, unit)
            line["flag"] = ""
            if tier["kind"] == "sample":
                line["spec"] += " 샘플"
                add_flag(line, ["샘플비로 넣음: 금액 확인"])
            if tier["per"] == "job":
                line["spec"] += f" {work['work_qty']:g}{unit}"
                line["unit"], line["qty"] = "건", 1
    garment_unit = (work["unit"] or "") in ("장", "벌", "개")  # 작업량 자체가 장·벌이면 그 줄이 곧 의류 줄
    for l in lines:
        l["print"] = not garment_unit
    n_print = len(lines)
    order = work["order_qty"] or ""
    if not garment_unit or not n_print:
        # 발주량의 의류 수량을 모두 읽는다: '반팔세트 4벌, 하의 1장', '반팔상의1장/하의1장', '하의 1장(샘플)' …
        # 프리셋이 있으면 그 단가, 없으면 단가 0 + 표시. 읽지 못한 숫자가 남으면 표시 (말없이 빠지지 않게, 2026-12-22)
        by_name = {re.sub(r"\s+", "", p["name"]): p for p in presets if p["category"] in ("유니폼", "재단")}
        left = order
        # 1) 거래처 단가에 등록한 이름 + 숫자: '소_9, 대_1', '소9 대1', '소-9/대-1', '소:9' 처럼 단위 없이 적어도 읽는다
        #    (이름 앞이 글자면 다른 낱말의 일부라 안 읽음: '아센소 9'). 인쇄 단가는 빼고 모든 분류 (사용자 요청 2026-12-22)
        # 거래처마다 정한 이름 규칙(order_names): 다른 이름으로 적힌 것을 그 단가로, 또는 청구 안 함
        named = [(p["name"], p) for p in presets if p["category"] != "인쇄" and (p["name"] or "").strip()]
        named += [(r["name"], r["preset"]) for r in rules if r["name"].strip() and (r["skip"] or r["preset"])]
        named.sort(key=lambda x: -len(x[0]))
        for nm, p in named:
            pat = re.compile(r"(?<![가-힣A-Za-z0-9])" + r"\s*".join(map(re.escape, re.sub(r"\s+", "", nm)))
                             + r"\s*[_\-:=]?\s*(\d+(?:\.\d+)?)\s*(?:" + re.escape((p["unit"] if p else "") or "장")
                             + r"|장|벌|개)?(?![\d.])")
            for m in pat.finditer(left):
                qty = float(m.group(1))
                before = _word_before(m.string, m.start())
                left = left.replace(m.group(0), " ", 1)
                if p is None:
                    continue  # 청구 안 함으로 정한 이름
                value, asks = pick(p)
                if before:
                    asks = asks + [f"'{before} {nm}'을(를) '{p['name']}' 단가로 넣음(이름이 달라 확인)"]
                # 단가표로 만들 때, '반팔세트 8벌'처럼 등록한 이름·단위가 그대로 적힌 줄은 확인할 것이 없으므로 표시하지 않는다
                sure = book and re.search(r"(?:장|벌|개)$", m.group(0).strip()) and re.sub(r"\s+", "", nm) == re.sub(r"\s+", "", p["name"])
                lines.append({
                    "item_name": item, "spec": f"{p['name']} {qty:g}{p['unit']}", "unit": p["unit"], "qty": qty,
                    "unit_price": value or 0, "preset_id": p["id"],
                    "flag": "" if sure else f"수량 추정: 발주량 '{order}'에서 읽음",
                })
                add_flag(lines[-1], asks)
                if book:
                    lines[-1]["sample_ask"] = book.sample_special(p, ctx, work)
        # 2) 등록 안 된 이름은 '반팔상의 1장' 처럼 단위(장·벌·개)가 있을 때 읽는다
        for m in ORDER_ITEM_RE.finditer(left):
            name, qty, unit = m.group(1), float(m.group(2)), m.group(3)
            preset = by_name.get(name) or next((p for k, p in by_name.items() if k.endswith(name) or name.endswith(k)), None)
            left = left.replace(m.group(0), " ", 1)
            value, asks = pick(preset) if preset else (0, [])
            lines.append({
                "item_name": item,
                "spec": f"{name} {qty:g}{unit}",
                "unit": preset["unit"] if preset else unit,
                "qty": qty,
                "unit_price": value or 0,
                "preset_id": preset["id"] if preset else None,
                "flag": f"수량 추정: 발주량 '{order}'에서 읽음"
                + ("" if preset else f" / 단가 없음: '{name}' 프리셋이 없습니다")
                + (f" / '{preset['name']}' 단가로 넣음(이름이 달라 확인)" if preset and re.sub(r"\s+", "", preset["name"]) != name else ""),
            })
            add_flag(lines[-1], asks)
        if re.search(r"\d", left) and len(lines) > n_print:
            add_flag(lines[-1], [f"발주량에 읽지 못한 부분이 있습니다: '{left.strip(' ,/')}'"])
        elif lines and re.search(r"[가-힣A-Za-z]\s*[_\-:=]?\s*\d", left):
            # '소_9, 대_1' 처럼 이름+숫자인데 단위도 등록된 단가도 없어 못 읽음 → 말없이 넘기지 않고 알림
            names = sorted(set(re.findall(r"([가-힣A-Za-z]+)\s*[_\-:=]?\s*\d", left)))[:4]
            lines[-1]["flag"] = (lines[-1]["flag"] + " / " if lines[-1]["flag"] else "") + (
                f"발주량 '{order}'의 수량을 따로 읽지 못했습니다 (거래처 단가에 "
                + "·".join(f"'{n}'" for n in names) + " 를 등록하면 따로 줄이 생깁니다)")
    lines = apply_basis(lines, basis)
    if not lines:
        lines.append({
            "item_name": item, "spec": "", "unit": work["unit"] or "", "qty": 0, "unit_price": 0,
            "preset_id": None, "flag": "작업량이 없어 수량·단가를 직접 넣어야 합니다"
            + (f" (발주량: '{work['order_qty']}')" if work["order_qty"] else ""),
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
    done |= {r[0] for r in db.execute("SELECT ship_key FROM statement_skips WHERE COALESCE(ship_key, '') != ''")}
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


def generate_for_month(db, month, include_service=False, today=None, only_client=None):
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
              AND NOT EXISTS (SELECT 1 FROM statement_skips k WHERE k.work_log_id = w.id)
              AND (? IS NULL OR w.client_id = ?)
            ORDER BY w.client_id, w.work_date, w.source_no""",
        (start, end, only_client, only_client),
    ).fetchall()
    made = added = 0
    by_client = {}
    for w in works:
        by_client.setdefault(w["client_id"], []).append(w)
    ships, unknown = billable_shipments(db, month)
    if only_client is not None:
        ships, unknown = [s for s in ships if s[0] == only_client], []
    ship_by = {}
    for cid, r, fee in ships:
        ship_by.setdefault(cid, []).append((r, fee))
        by_client.setdefault(cid, [])
    touched = []
    for client_id, items in by_client.items():
        st = db.execute(
            "SELECT id FROM statements WHERE client_id = ? AND period_start = ? AND period_end = ? AND status = '대기'",
            (client_id, start, end),
        ).fetchone()
        if st:
            sid = st["id"]
        else:
            vm = db.execute("SELECT vat_mode FROM clients WHERE id = ?", (client_id,)).fetchone()
            vm = (vm[0] if vm else "") or ""
            sid = db.execute(
                "INSERT INTO statements (client_id, period_start, period_end, issue_date, vat_mode) VALUES (?, ?, ?, ?, ?)",
                (client_id, start, end, default_issue_date(end, today), vm if vm in VAT_MODES else ""),
            ).lastrowid
            made += 1
        presets = _client_presets(db, client_id)
        book = load_book(db, client_id)
        cb = db.execute("SELECT bill_basis FROM clients WHERE id = ?", (client_id,)).fetchone()
        basis = (cb[0] if cb else "") or ""
        rules = order_name_rules(db, client_id)
        order = db.execute(
            "SELECT COALESCE(MAX(sort_order), 0) FROM statement_lines WHERE statement_id = ?", (sid,)
        ).fetchone()[0]
        for w in items:
            for line in guess_lines(w, presets, basis, rules, book):
                ask = line.get("sample_ask")  # 그냥 '샘플'이라고만 적힌 작업: 지점샘플 단가인지 확인 (사용자 결정 2026-12-30)
                if ("sample" in w.keys() and w["sample"]) or ask:
                    what = " · ".join((["청구할지"] if w["sample"] else []) + ([f"{ask} 단가인지"] if ask else []))
                    line["flag"] = (f"샘플·테스트 작업: {what} 확인 / " + (line["flag"] or "")).rstrip(" /")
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
        touched.append(sid)
    db.commit()
    dups = sum(check_dups(db, sid) for sid in touched)
    return {"dups": dups, "statements": made, "lines": added, "works": len(works), "ships": len(ships),
            "ship_unknown": sorted(set(unknown))}


DUP_MARK = "이미 발행된 것과 겹칠 수 있음"
_DATE_NAME = re.compile(r"^\s*(\d{1,2})\s*/\s*(\d{1,2})\s*-?\s*(.*)$")


def _split_name(name):
    """'12/9-바람막이 인쇄' → ('12/9', '바람막이인쇄'). 날짜 없으면 ('', 이름)."""
    m = _DATE_NAME.match(name or "")
    if not m:
        return "", re.sub(r"\s+", "", (name or "").lower())
    return f"{int(m.group(1))}/{int(m.group(2))}", re.sub(r"\s+", "", m.group(3).lower())


def _similar(a, b):
    return bool(a and b) and (a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.75)


def issued_items(db, client_id, month, exclude_sid=None, waiting=False):
    """이 거래처에 이미 발행한 품목들: 판매박사 판매 전표, 판매 입력·확정 명세서(작업일지와 연결 안 된 줄 포함).
    [(날짜 'M/D', 이름, 설명)]. 그 달 ~ 다음 달 말 전표까지 본다 (12월 작업을 1월 전표로 끊은 경우).
    waiting=True 면 발행 대기 명세서에 들어간 작업일지 줄도 (손으로 넣는 전표와 견줄 때)."""
    start, end = month_range(month)
    y, m = int(month[:4]), int(month[5:7])
    nxt = f"{y + (m == 12)}-{1 if m == 12 else m + 1:02d}"
    end2 = month_range(nxt)[1]
    out = []
    try:
        for r in db.execute("SELECT l.item_name, s.slip_date FROM pb_lines l JOIN pb_slips s ON s.id = l.slip_id "
                            "WHERE s.client_id = ? AND s.kind = '판매' AND s.slip_date BETWEEN ? AND ?",
                            (client_id, start, end2)):
            d, n = _split_name(r["item_name"])
            out.append((d, n, f"판매박사 {r['slip_date'][5:].replace('-', '/')} 전표 '{r['item_name']}'"))
    except Exception:  # 판매박사 표가 없는 DB
        pass
    for r in db.execute("SELECT l.item_name, l.work_log_id, l.ship_key, s.id AS sid, s.status, s.issue_date FROM statement_lines l "
                        "JOIN statements s ON s.id = l.statement_id WHERE s.client_id = ? "
                        "AND s.issue_date BETWEEN ? AND ?", (client_id, start, end2)):
        if r["sid"] == exclude_sid and (r["work_log_id"] or r["ship_key"]):
            continue  # 같은 명세서 안의 작업일지 줄끼리는 비교하지 않음 (같은 날 같은 작업 여러 건일 수 있음)
        if not waiting and r["sid"] != exclude_sid and r["status"] == "대기" and r["work_log_id"]:
            continue  # 다른 대기 명세서의 작업일지 줄은 이미 '작업으로' 걸러짐
        d, n = _split_name(r["item_name"])
        what = "확정 명세서" if r["status"] == "확정" else "이 명세서에 직접 넣은 줄" if r["sid"] == exclude_sid else "대기 명세서"
        out.append((d, n, f"{what}({r['issue_date'][5:].replace('-', '/')}) '{r['item_name']}'"))
    return out


def dup_of(name, issued):
    """이 품목 이름과 겹치는 발행 품목 설명(없으면 None). 날짜가 같고 이름이 비슷해야 한다."""
    d, n = _split_name(name)
    if not d:
        return None
    for d2, n2, label in issued:
        if d2 == d and _similar(n, n2):
            return label
    return None


def dup_flag(label):
    return f"{DUP_MARK}: {label} — 같은 것이면 이 줄을 지우세요"


def check_dups(db, sid):
    """대기 명세서 줄을 이미 발행한 것과 견줘 겹침 의심 표시를 붙인다. 새로 표시한 줄 수."""
    st = db.execute("SELECT * FROM statements WHERE id = ?", (sid,)).fetchone()
    if st is None or st["status"] != "대기":
        return 0
    n = 0
    lines = db.execute("SELECT * FROM statement_lines WHERE statement_id = ?", (sid,)).fetchall()
    issued = issued_items(db, st["client_id"], st["period_start"][:7], exclude_sid=sid)
    for l in lines:
        if not l["work_log_id"] and not l["ship_key"]:
            continue  # 직접 넣은 줄은 검사 대상이 아님
        if DUP_MARK in (l["flag"] or ""):
            continue
        label = dup_of(l["item_name"], issued)
        if label:
            db.execute("UPDATE statement_lines SET flag = ? WHERE id = ?",
                       ((dup_flag(label) + " / " + (l["flag"] or "")).rstrip(" /"), l["id"]))
            n += 1
    db.commit()
    return n


ORDER_NAME_RE = re.compile(r"([가-힣A-Za-z]+)\s*[_\-:=]?\s*\d")


def order_name_rules(db, client_id):
    out = []
    for r in db.execute("SELECT o.*, p.name AS p_name FROM order_names o LEFT JOIN presets p ON p.id = o.preset_id "
                        "WHERE o.client_id = ? ORDER BY o.name", (client_id,)):
        pr = db.execute("SELECT * FROM presets WHERE id = ?", (r["preset_id"],)).fetchone() if r["preset_id"] else None
        out.append({"id": r["id"], "name": r["name"], "skip": r["skip"], "preset": pr, "p_name": r["p_name"]})
    return out


def unmapped_order_names(db, client_id, month=None):
    """발주량에 '이름+숫자'로 적혔는데 단가에도 규칙에도 없는 이름: [{name, n, example}] (많이 쓴 순)."""
    known = {re.sub(r"\s+", "", r[0]) for r in db.execute(
        "SELECT name FROM presets WHERE client_id = ? AND category != '인쇄'", (client_id,))}
    known |= {r[0] for r in db.execute("SELECT name FROM order_names WHERE client_id = ?", (client_id,))}
    q, args = "SELECT order_qty FROM work_logs WHERE client_id = ? AND COALESCE(order_qty, '') != ''", [client_id]
    if month:
        q += " AND substr(work_date, 1, 7) = ?"
        args.append(month)
    found = {}
    for (order,) in db.execute(q, args):
        for m in ORDER_NAME_RE.finditer(order):
            nm = m.group(1)
            if nm in known or any(nm.endswith(k) and len(k) >= 2 for k in known):
                continue
            f = found.setdefault(nm, {"name": nm, "n": 0, "example": order})
            f["n"] += 1
    return sorted(found.values(), key=lambda x: (-x["n"], x["name"]))


def line_kind(line):
    """줄 종류 (걸러 지우기용): 택배비 / 인쇄 / 재단 / 그 밖은 단위 이름."""
    name, unit = line["item_name"] or "", (line["unit"] or "").strip()
    if DUP_MARK in (line["flag"] or ""):
        return "겹침 의심"
    if (line["ship_key"] if "ship_key" in line.keys() else "") or name.endswith("택배비"):
        return "택배비"
    if "재단" in name:
        return "재단"
    if "인쇄" in name or unit in ("야드", "y", "Y", "yd", "마"):
        return "인쇄"
    return unit or "단위 없음"


KIND_ORDER = {"인쇄": 0, "재단": 2, "택배비": 8, "겹침 의심": 9}


def sort_lines(db, sid, how):
    """명세서 줄 순서 정렬(저장됨 → 인쇄·PDF·메일도 같은 순서). how = date / kind / name.
    품명 앞 'M/D' 는 날짜로 비교(12/9 < 12/10, 12월 명세서의 1/5 는 다음 해). 날짜 없는 줄은 맨 뒤. 같으면 지금 순서 유지."""
    st = db.execute("SELECT period_start FROM statements WHERE id = ?", (sid,)).fetchone()
    pm = int(st["period_start"][5:7]) if st else 1
    rows = db.execute("SELECT * FROM statement_lines WHERE statement_id = ? ORDER BY sort_order, id", (sid,)).fetchall()

    def date_key(l):
        d, _ = _split_name(l["item_name"])
        if not d:
            return (1, 0, 0)
        m, day = (int(x) for x in d.split("/"))
        return (0, 1 if m < pm - 6 else (-1 if m > pm + 6 else 0), m * 100 + day)

    def kind_key(l):
        k = line_kind(l)
        return KIND_ORDER.get(k, 5)

    keys = {
        "date": lambda il: (date_key(il[1]), il[0]),
        "kind": lambda il: (kind_key(il[1]), line_kind(il[1]), date_key(il[1]), il[0]),
        "name": lambda il: (_split_name(il[1]["item_name"])[1], date_key(il[1]), il[0]),
    }
    if how not in keys:
        return
    for order, (_, l) in enumerate(sorted(enumerate(rows), key=keys[how]), start=1):
        db.execute("UPDATE statement_lines SET sort_order = ? WHERE id = ?", (order, l["id"]))


def remove_lines(db, sid, line_ids):
    """명세서 줄을 지우고, 작업·택배 줄이면 기억해 둬서 명세서 만들기를 다시 눌러도 안 들어가게 한다."""
    now = dt.datetime.now().isoformat(timespec="seconds")
    n = 0
    for lid in line_ids:
        l = db.execute("SELECT * FROM statement_lines WHERE id = ? AND statement_id = ?", (lid, sid)).fetchone()
        if l is None:
            continue
        db.execute("DELETE FROM statement_lines WHERE id = ?", (lid,))
        n += 1
        wid, sk = l["work_log_id"], l["ship_key"] or ""
        if sk or (wid and not db.execute("SELECT 1 FROM statement_lines WHERE work_log_id = ?", (wid,)).fetchone()):
            db.execute("INSERT INTO statement_skips (statement_id, work_log_id, ship_key, item_name, unit, qty, at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", (sid, wid if not sk else None, sk or None, l["item_name"],
                                                        l["unit"], l["qty"], now))
    db.commit()
    return n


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
