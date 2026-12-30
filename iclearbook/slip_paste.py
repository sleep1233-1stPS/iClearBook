"""예전 작업일지 엑셀(시트 '생산 작업 이력')의 줄을 복사해 판매 입력에 붙여 넣기 (사용자 요청 2026-12-30).

엑셀은 칸을 탭으로 나눈 글자로 준다. '장부 복사본' 칸("12/3-작업명")의 자리를 찾아 나머지 칸을 맞추므로
No. 부터 복사해도, 업체부터 복사해도 된다. 줄·단가는 명세서 자동 작성과 같은 규칙(statements.guess_lines)으로 만들고,
커팅 수량(프린트 특이사항 "커팅 …", 없으면 발주량 "소_9, 대_1")도 따로 줄로 넣는다.
짐작한 것은 ask 에 적어 화면에서 확인하게 하고, 저장은 하지 않는다.
"""
import collections
import csv
import datetime as dt
import io
import re

from . import statements as stm
from . import worklog as wl
from .pricegrid import load_book, squash

LEDGER_RE = re.compile(r"^\d{1,2}/\d{1,2}-")
UNITS = {"야드", "미터", "장", "벌", "개"}
# '장부 복사본' 칸에서 몇 칸 떨어져 있는지
OFFSETS = {"ledger_status": -5, "work_date": -4, "client_name": -2, "job_name": -1, "ledger_name": 0, "order_qty": 1,
           "work_qty": 3, "unit": 4, "print_note": 10, "fabric": 11, "press_note": 16, "note": 17}

_NUM = r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
_NAME = r"([가-힣A-Za-z]+(?:_[가-힣A-Za-z]+)*)"
# 커팅 뒤의 '대16 소30', '2433', '270set'
CUT_RE = re.compile(r"([가-힣A-Za-z]+\d+종|" + _NAME[1:] + r"?\s*[_\-:=]?\s*" + _NUM + r"\s*(세트|set|장|벌|개|컷)?", re.I)
# 발주량의 '소_9, 대_1'. 장·벌·개가 붙은 것은 guess_lines 가 읽고, 야드·미터는 커팅 수량이 아니다
ORDER_RE = re.compile(r"([가-힣A-Za-z]+(?:[_ ][가-힣A-Za-z]+)*)" + r"\s*[_\-:=]?\s*" + _NUM + r"(?![\d.,]*\d)(?!\s*(?:장|벌|개|야드|미터|차|번|종|호))", re.I)
PLAIN_WORDS = {"", "포함", "출고", "추가", "수량", "총", "합계", "잘림", "커팅"}  # 품목 이름이 아닌 말
BARE_RE = re.compile(r"^\s*" + _NUM + r"\s*(세트|set|장|벌|개)", re.I)


def _n(text):
    return float(text.replace(",", ""))


def _unit(text):
    text = (text or "").lower()
    return {"set": "세트", "컷": "장"}.get(text, text)


def parse(text, today=None):
    """붙여 넣은 글자 → 작업 목록. 작업일지 모양이 아니면 None."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    try:
        rows = [[" ".join(c.split()) for c in r] for r in csv.reader(io.StringIO(text), delimiter="\t")]
    except csv.Error:
        return None
    votes = collections.Counter(i for r in rows for i, c in enumerate(r) if LEDGER_RE.match(c))
    if not votes:
        return None
    at = max(votes, key=lambda i: (votes[i], i))

    def cell(r, name):
        i = at + OFFSETS[name]
        return r[i] if 0 <= i < len(r) else ""

    has_unit = any(cell(r, "unit") in UNITS for r in rows)
    if not has_unit and (at < 2 or max(map(len, rows)) > at + OFFSETS["unit"]):
        return None  # 품명·규격·수량 …을 복사한 것 (예전 방식으로 붙여 넣는다)
    has_note = max(map(len, rows)) > at + OFFSETS["print_note"]
    works = []
    for r in rows:
        w = {k: cell(r, k) for k in OFFSETS}
        if not LEDGER_RE.match(w["ledger_name"]) or w["ledger_name"].startswith("1/0-"):
            continue  # 머리글·빈 줄
        w["has_note"], w["bad_qty"], w["sample"] = has_note, "", 0
        w["work_date"] = _near(w["ledger_name"].split("-")[0], today)
        w["raw_qty"] = w["work_qty"]
        try:
            w["work_qty"] = wl.parse_qty(w["work_qty"])
        except ValueError:  # '####' (엑셀 칸이 좁을 때) 등
            w["bad_qty"], w["work_qty"] = w["work_qty"], None
        works.append(w)
    return works


def _near(text, today=None):
    """'12/3' → 오늘과 가장 가까운 해의 날짜 (1월에 12월 작업을 붙여 넣는 경우)."""
    today = today or dt.date.today()
    m, d = (int(x) for x in text.split("/"))
    days = []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            days.append(dt.date(y, m, d))
        except ValueError:
            pass
    return min(days, key=lambda x: abs((x - today).days)).isoformat() if days else ""


class _Prices:
    """거래처 단가·이름 규칙에서 커팅 이름('소')의 단가 찾기."""

    def __init__(self, db, cid):
        self.presets = db.execute("SELECT * FROM presets WHERE client_id = ? ORDER BY sort_order, id", (cid,)).fetchall()
        self.rules = stm.order_name_rules(db, cid)
        self.book = load_book(db, cid)
        self.names = {squash(p["name"]): p for p in self.presets if p["category"] != "인쇄" and squash(p["name"])}
        self.skips = {squash(r["name"]) for r in self.rules if r["skip"]}
        self.names.update({squash(r["name"]): r["preset"] for r in self.rules if r["preset"] and not r["skip"]})
        cuts = [p for p in self.presets if p["category"] == "재단" and squash(p["name"]) in ("커팅", "재단", "커팅비", "재단비")]
        self.cut = cuts[0] if len(cuts) == 1 else None

    def known(self, name):
        """단가나 이름 규칙에 있는 이름인지. '샘플 소'처럼 앞말이 붙어도 끝 낱말로 본다 (guess_lines 와 같게)."""
        return any(squash(x) in self.names or squash(x) in self.skips for x in (name, re.split(r"[_ ]", name)[-1]))

    def line(self, work, name, qty, unit, why):
        """커팅 줄 하나. '청구 안 함'으로 정한 이름이면 None."""
        if squash(name) in self.skips:
            return None
        p = self.names.get(squash(name)) if name else self.cut
        price, asks = self.book.pick(p, self.book.context(work)) if p else (0, [])
        if not p:
            asks = [f"단가 없음: 거래처 단가에 '{name or '커팅'}'을(를) 등록하면 단가까지 들어갑니다"]
        return {"item_name": work["ledger_name"], "spec": p["name"] if p else (name.replace("_", " ") or "커팅"),
                "unit": (p["unit"] if p else "") or _unit(unit) or "장", "qty": qty, "unit_price": price or 0,
                "flag": " / ".join([why] * bool(why) + asks), "print": False}


def _cut_items(text):
    """특이사항 글자에서 (이름, 수량, 단위) 읽기. 날짜·차수·길이·색 설정 숫자와 괄호 안은 수량이 아니다."""
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\d{1,2}/\d{1,2}(?!\d)", " ", text)
    text = re.sub(r"\d+(?:\.\d+)?\s*(?:번|차|회|호|월|일|도|%|야드|미터|cm|mm|pass)", " ", text, flags=re.I)
    text = re.sub(r"(?:채도|농도|명도|밝기|온도|속도)\s*[_\-:=+]?\s*\d+(?:\.\d+)?", " ", text)
    out = []
    for m in CUT_RE.finditer(text):
        name = "" if (m.group(1) or "") in PLAIN_WORDS else m.group(1)
        if _n(m.group(2)):
            out.append((name, _n(m.group(2)), m.group(3)))
    return out


def _work_lines(work, pr, basis):
    note, order = work["print_note"], work["order_qty"]
    cutting = "커팅" in note
    guess = lambda o: stm.guess_lines(dict(work, order_qty=o), pr.presets, "", pr.rules, pr.book)  # noqa: E731
    if (work["unit"] or "") in ("장", "벌", "개") and work["work_qty"] is not None or basis == "yard":
        return stm.guess_lines(work, pr.presets, basis, pr.rules, pr.book), False

    in_note = _cut_items(note.split("커팅", 1)[1]) if cutting else []
    named, plain = [x for x in in_note if x[0]], [x for x in in_note if not x[0]]
    src = order  # '커팅 특대 357': 같은 이름은 발주량보다 실제 커팅 수량이 우선. 커팅에 없는 이름은 발주량 그대로 남긴다
    for n, _, _ in named:
        src = re.sub(r"(?<![가-힣A-Za-z])" + re.escape(n) + r"\s*[_\-:=]?\s*" + _NUM + r"\s*(?:장|벌|개)?(?![\d.])", "", src)
    spans = [m for m in ORDER_RE.finditer(src) if (cutting or not work["has_note"]) and not pr.known(m.group(1))]
    rest = src
    for m in reversed(spans):
        rest = rest[:m.start()] + rest[m.end():]
    lines = guess(rest if re.search(r"\d", rest) else "")
    from_note = f"커팅 수량은 프린트 특이사항 '{note}'에서 읽음" + (f" (발주량 '{order}')" if order else "")
    bare = BARE_RE.match(order)
    cuts = [pr.line(work, n, q, u, from_note) for n, q, u in named]
    cuts += [pr.line(work, m.group(1), _n(m.group(2)), "", f"발주량 '{order}'에서 읽음") for m in spans]
    in_order = ORDER_RE.findall(src)
    counted = [l for l in lines if not l.get("print") and l["qty"]] + [c for c in cuts if c]
    found = bool(counted or cuts) or bool(in_order and all(re.split(r"[_ ]", x[0])[-1] in pr.skips for x in in_order))
    # '커팅 10'처럼 이름 없는 수량은 따로 한 줄 (그림만 나가는 것과 잘라 나가는 것이 섞인 작업, 사용자 확인 2026-12-30).
    # 발주량 합과 같으면 이미 나눠 넣은 것과 같은 수량이라 더하지 않는다
    if plain and (not counted or abs(sum(q for _, q, _ in plain) - sum(l["qty"] for l in counted)) > 0.001):
        cuts += [pr.line(work, "", q, u or (bare.group(2) if bare else ""), from_note) for _, q, u in plain]
        found = True
    elif cutting and not found and bare:  # '100개' + '커팅 포함'
        cuts = [pr.line(work, "", _n(bare.group(1)), bare.group(2), f"커팅 수량은 발주량 '{order}'에서 읽음")]
        found = True
    cuts = [c for c in cuts if c]
    if cuts and work["work_qty"] is None:  # '작업량이 없어 직접 …' 자리 줄은 필요 없음
        lines = [l for l in lines if l["qty"]]
    lines = stm.apply_basis(lines + cuts, basis)
    if note and not cutting and re.search(r"\d", note):
        maybe = [x for x in (pr.line(work, n, q, u, "") for n, q, u in _cut_items(note)) if x]
        for x in maybe:  # '커팅' 글자가 없어 짐작한 줄: 단가를 비워 두고, 손대지 않고 저장하면 화면에서 뺀다 (사용자 요청 2026-12-30)
            x["flag"] = f"프린트 특이사항 '{note}'의 숫자로 짐작한 줄" + (f" (등록 단가 {x['unit_price']:,}원)" if x["unit_price"] else "")
            x["unit_price"], x["guess"] = 0, True
        if not maybe and lines:
            lines[-1]["flag"] = " / ".join(x for x in (lines[-1]["flag"], f"프린트 특이사항에 숫자가 있습니다: '{note}'") if x)
        lines += maybe
    return lines, cutting and not found


def build(db, client, text, as_client="", today=None):
    """붙여 넣은 글자로 이 거래처 전표에 넣을 줄을 만든다. as_client: 그 업체 이름으로 적힌 줄을 이 거래처 것으로 보고 넣기."""
    works = parse(text, today)
    if works is None:
        return {"worklog": False}
    want = squash(as_client or client["name"])
    others, mine, service = collections.Counter(), [], []
    for w in works:
        raw = w["client_name"]
        wl.apply_aliases(db, w)
        if raw and want not in (squash(raw), squash(w["client_name"])):
            others[raw] += 1
        elif w["ledger_status"] == "서비스":
            service.append(w["ledger_name"])
        else:
            mine.append(w)
    pr = _Prices(db, client["id"])
    issued, out = {}, []
    for w in mine:
        month = w["work_date"][:7]
        if month and month not in issued:
            issued[month] = stm.issued_items(db, client["id"], month, waiting=True)
        label = stm.dup_of(w["ledger_name"], issued.get(month, []))
        lines, room = _work_lines(w, pr, client["bill_basis"] or "")
        asks = []
        if w["bad_qty"]:
            asks.append(f"작업량 '{w['bad_qty']}'을(를) 읽지 못했습니다" + (" (엑셀에서 칸을 넓힌 뒤 다시 복사)" if "#" in w["bad_qty"] else ""))
        if w["ledger_status"] and not w["ledger_status"].endswith("완료"):
            asks.append(f"엑셀 장부 칸 메모: '{w['ledger_status']}'")
        special = next((l["sample_ask"] for l in lines if l.get("sample_ask")), None)
        if pr.book.is_sample(w):
            asks.append("샘플 작업: 청구할지" + (f", {special} 단가인지" if special else "") + " 확인")
        for n, l in enumerate(lines):
            if l.get("preset_id") and l["unit_price"] and l["flag"].startswith("수량 추정: 발주량 '") \
                    and l["flag"].endswith("'에서 읽음"):
                l["flag"] = ""  # 단가에 등록한 이름 그대로 적힌 '소_9' 는 확인할 것이 없음
            l["flag"] = l["flag"].replace("그냥 확정)", "그냥 저장)")
            qty = l["qty"]
            out.append({"item_name": l["item_name"], "spec": l["spec"], "unit": l["unit"], "unit_price": l["unit_price"] or "",
                        "qty": f"{qty:g}" if qty and qty < 100000 else (qty or ""),
                        "ask": " / ".join((asks if n == 0 else []) + [l["flag"]] * bool(l["flag"])),
                        "dup": f"{stm.DUP_MARK}: {label}" if label else "", "guess": bool(l.get("guess"))})
        if room:  # 커팅은 있는데 수량을 모름: 빈 줄 하나 (비워 두면 저장되지 않음)
            out.append({"room": w["ledger_name"]})
    return {"worklog": True, "works": len(mine), "lines": out, "service": service,
            "others": [{"name": k, "n": n} for k, n in others.most_common()],
            "short": bool(mine) and not mine[0]["has_note"]}
