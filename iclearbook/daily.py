"""ERP: 월별 일용직 정리 (회사에서 쓰던 '일용직 급여 지급명세서' 엑셀과 같은 모양).

날짜별 근무 시간 → 근무일수(시간/8)·급여총액(정상시간 x 시급 + 연장시간 x 시급 x 배율) → 공제 → 차인지급액.
"""
import calendar
import datetime as dt
import io
import re

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

from .db import get_db, get_settings
from .erp import BANKS

bp = Blueprint("daily", __name__, url_prefix="/erp/daily")

WORKER_FIELDS = ["name", "rrn_front", "phone", "bank", "account", "address", "job", "hire_date", "memo"]
DEDUCTIONS = [("pension", "국민연금"), ("health", "건강보험"), ("care", "요양보험"), ("income_tax", "소득세등"),
              ("employment", "고용보험"), ("other", "기타공제")]
DAILY_TAX_FREE = 150000      # 일용근로소득 하루 비과세(근로소득공제) 금액
DAILY_TAX_RATE = 0.027       # 6% x (1 - 55% 세액공제)
EMPLOYMENT_RATE = 0.009      # 고용보험 근로자 부담
# 연도별 최저시급 (고용노동부 고시). 프로그램 업데이트 때 새 해 값을 더한다. 설정(min_wage_YYYY)에 넣은 값이 우선.
MIN_WAGE = {2023: 9620, 2024: 9860, 2025: 10030, 2026: 10320, 2027: 10700}
MIN_WAGE_URL = "https://www.minimumwage.go.kr/"


def min_wage(db, year):
    """(시급, 확실한 값인지). 모르는 해면 가장 최근 값을 임시로 쓰고 False."""
    v = get_settings(db).get(f"min_wage_{year}")
    if v and v.isdigit():
        return int(v), True
    if year in MIN_WAGE:
        return MIN_WAGE[year], True
    known = [y for y in MIN_WAGE if y <= year]
    return MIN_WAGE[max(known) if known else min(MIN_WAGE)], False


def fetch_min_wage(year, timeout=6):
    """최저임금위원회 누리집에서 그해 시급을 찾아본다. 못 찾으면 None."""
    import urllib.request
    req = urllib.request.Request(MIN_WAGE_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        html = res.read().decode("utf-8", "replace")
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    for m in re.finditer(rf"{year}\s*년", text):
        near = text[m.end(): m.end() + 200]
        w = re.search(r"(?:시간급|시급)[^0-9]{0,20}([0-9]{1,2},?[0-9]{3})\s*원", near) or \
            re.search(r"([0-9]{1,2},[0-9]{3})\s*원", near)
        if w:
            val = int(w.group(1).replace(",", ""))
            if 5000 <= val <= 50000:
                return val
    return None


def _month():
    m = request.values.get("month", "")
    return m if re.match(r"^\d{4}-\d{2}$", m) else dt.date.today().strftime("%Y-%m")


def _num(text, kind=float):
    s = (text or "").replace(",", "").strip()
    if not s:
        return None
    try:
        return kind(float(s))
    except ValueError:
        return None


def floor10(n):
    return int(n // 10 * 10)


def income_tax_parts(day_wages):
    """일용직 (소득세, 지방소득세). 하루치마다 (일당 - 15만원) x 2.7%, 1,000원 미만은 안 뗌(소액부징수)."""
    income = local = 0
    for w in day_wages:
        tax = floor10(max(0, w - DAILY_TAX_FREE) * DAILY_TAX_RATE)
        if tax >= 1000:
            income += tax
            local += floor10(tax * 0.1)
    return income, local


def auto_income_tax(day_wages):
    """소득세 + 지방소득세"""
    return sum(income_tax_parts(day_wages))


def split_tax(total, auto_parts):
    """'소득세등' 합계를 소득세·지방소득세로 나눈다 (자동 계산이면 그대로, 직접 넣었으면 10:1)"""
    if total == sum(auto_parts):
        return auto_parts
    local = floor10(total / 11)
    return total - local, local


def month_rows(db, month, include_all=False):
    y, m = map(int, month.split("-"))
    ndays = calendar.monthrange(y, m)[1]
    start, end = f"{month}-01", f"{month}-{ndays:02d}"
    hours = {}
    for r in db.execute("SELECT worker_id, work_date, hours FROM daily_work WHERE work_date BETWEEN ? AND ?", (start, end)):
        hours.setdefault(r["worker_id"], {})[int(r["work_date"][8:])] = r["hours"]
    months = {r["worker_id"]: r for r in db.execute("SELECT * FROM daily_month WHERE month = ?", (month,))}
    workers = db.execute("SELECT * FROM daily_workers ORDER BY active DESC, name").fetchall()
    mw, _ = min_wage(db, y)
    rows = []
    for w in workers:
        h = hours.get(w["id"], {})
        mm = months.get(w["id"])
        if not include_all and not w["active"] and not h and not mm:
            continue
        normal = sum(h.values())
        ot = (mm["ot_hours"] if mm else 0) or 0
        wage = (mw if w["use_min_wage"] else w["hourly_wage"]) or 0
        gross = round(normal * wage + ot * wage * (w["ot_rate"] or 1.5))
        day_wages = [hh * wage for hh in h.values() if hh]
        parts = income_tax_parts(day_wages)
        auto = {"income_tax": sum(parts),
                "employment": floor10(gross * EMPLOYMENT_RATE) if w["employment_ins"] else 0}
        ded = {}
        for k, _ in DEDUCTIONS:
            v = mm[k] if mm else None
            ded[k] = v if v is not None else auto.get(k, 0)
        total_ded = sum(ded.values())
        rows.append({"w": w, "wage": wage, "hours": h, "normal": normal, "ot": ot, "days": normal / 8, "work_days": len([x for x in h.values() if x]),
                     "gross": gross, "ded": ded, "manual": {k: (mm[k] if mm else None) for k, _ in DEDUCTIONS},
                     "auto": auto, "total_ded": total_ded, "net": gross - total_ded,
                     "paid": bool(mm and mm["paid"]), "paid_date": (mm["paid_date"] if mm else "") or "",
                     "memo": (mm["memo"] if mm else "") or "", "tax_parts": parts,
                     "last_day": max((d for d, hh in h.items() if hh), default=None)})
    return rows, ndays


def _totals(rows):
    t = {"gross": sum(r["gross"] for r in rows), "net": sum(r["net"] for r in rows),
         "paid_n": len([r for r in rows if r["paid"]]), "unpaid_net": sum(r["net"] for r in rows if not r["paid"] and r["net"] > 0),
         "normal": sum(r["normal"] for r in rows), "people": len([r for r in rows if r["normal"] or r["ot"]])}
    for k, _ in DEDUCTIONS:
        t[k] = sum(r["ded"][k] for r in rows)
    return t


@bp.route("")
def index():
    db = get_db()
    month = _month()
    rows, ndays = month_rows(db, month)
    y, m = map(int, month.split("-"))
    weekend = {d: dt.date(y, m, d).weekday() for d in range(1, ndays + 1)}
    first = dt.date(y, m, 1)
    prev = (first - dt.timedelta(days=1)).strftime("%Y-%m")
    nxt = (first + dt.timedelta(days=32)).strftime("%Y-%m")
    mw, sure = min_wage(db, y)
    return render_template("erp_daily.html", month=month, rows=rows, ndays=ndays, weekend=weekend, totals=_totals(rows),
                           deductions=DEDUCTIONS, prev=prev, nxt=nxt, year=y, min_wage=mw, min_wage_sure=sure,
                           min_wage_url=MIN_WAGE_URL)


@bp.route("/min-wage", methods=["POST"])
def min_wage_save():
    from .db import save_settings
    db = get_db()
    month = _month()
    year = request.form.get("year", type=int) or int(month[:4])
    if request.form.get("action") == "fetch":
        try:
            val = fetch_min_wage(year)
        except Exception:  # noqa: BLE001 - 인터넷이 안 되거나 누리집이 바뀐 경우
            val = None
        if not val:
            flash(f"인터넷에서 {year}년 최저시급을 찾지 못했습니다. 고용노동부·최저임금위원회 발표를 보고 직접 입력해 주세요.", "error")
            return redirect(url_for("daily.index", month=month))
    else:
        val = _num(request.form.get("min_wage"), int)
        if not val or not 1000 <= val <= 100000:
            flash("최저시급을 숫자로 입력해 주세요 (예: 10,700).", "error")
            return redirect(url_for("daily.index", month=month))
    save_settings(db, {f"min_wage_{year}": str(val)})
    flash(f"{year}년 최저시급을 {val:,}원으로 저장했습니다. '최저시급 적용' 일용직은 이 값으로 계산합니다.")
    return redirect(url_for("daily.index", month=month))


@bp.route("/save", methods=["POST"])
def save():
    db = get_db()
    month = _month()
    y, m = map(int, month.split("-"))
    ndays = calendar.monthrange(y, m)[1]
    ids = [int(i) for i in request.form.getlist("wid") if i.isdigit()]
    for wid in ids:
        for d in range(1, ndays + 1):
            day = f"{month}-{d:02d}"
            h = _num(request.form.get(f"h_{wid}_{d}"))
            if h:
                db.execute("INSERT INTO daily_work (worker_id, work_date, hours) VALUES (?, ?, ?) "
                           "ON CONFLICT(worker_id, work_date) DO UPDATE SET hours = excluded.hours", (wid, day, h))
            else:
                db.execute("DELETE FROM daily_work WHERE worker_id = ? AND work_date = ?", (wid, day))
        vals = {k: _num(request.form.get(f"{k}_{wid}"), int) for k, _ in DEDUCTIONS}
        ot = _num(request.form.get(f"ot_{wid}")) or 0
        paid = 1 if request.form.get(f"paid_{wid}") else 0
        paid_date = (request.form.get(f"paid_date_{wid}") or "").strip() if paid else ""
        if paid and not re.match(r"^\d{4}-\d{2}-\d{2}$", paid_date):
            paid_date = dt.date.today().isoformat()
        memo = (request.form.get(f"memo_{wid}") or "").strip()
        cols = ["ot_hours", "paid", "paid_date", "memo"] + [k for k, _ in DEDUCTIONS]
        params = [ot, paid, paid_date, memo] + [vals[k] for k, _ in DEDUCTIONS]
        db.execute(f"INSERT INTO daily_month (worker_id, month, {', '.join(cols)}) VALUES (?, ?, {', '.join('?' * len(cols))}) "
                   f"ON CONFLICT(worker_id, month) DO UPDATE SET {', '.join(c + ' = excluded.' + c for c in cols)}",
                   [wid, month] + params)
    db.commit()
    flash(f"{y}년 {m}월 일용직 근무를 저장했습니다.")
    return redirect(url_for("daily.index", month=month))


@bp.route("/workers")
def workers():
    """일용직 명단 (거의 고정 인원). 여기 '나옴'인 사람은 달마다 근무표에 자동으로 나온다."""
    db = get_db()
    month = _month()
    y = int(month[:4])
    mw, _ = min_wage(db, y)
    rows = db.execute(
        "SELECT w.*, (SELECT MAX(work_date) FROM daily_work d WHERE d.worker_id = w.id) AS last_work, "
        "(SELECT COUNT(DISTINCT substr(work_date, 1, 7)) FROM daily_work d WHERE d.worker_id = w.id) AS months "
        "FROM daily_workers w ORDER BY w.active DESC, w.name").fetchall()
    return render_template("erp_daily_workers.html", rows=rows, month=month, min_wage=mw, year=y)


@bp.route("/workers/delete", methods=["POST"])
def workers_delete():
    """체크한 일용직 한꺼번에 지우기 (근무 기록도 함께)"""
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if ids:
        q = ",".join("?" * len(ids))
        names = [r[0] for r in db.execute(f"SELECT name FROM daily_workers WHERE id IN ({q})", ids)]
        db.execute(f"DELETE FROM daily_workers WHERE id IN ({q})", ids)
        db.commit()
        flash(f"{len(names)}명을 지웠습니다: " + ", ".join(names))
    return redirect(url_for("daily.workers", month=_month()))


@bp.route("/workers/<int:wid>/active", methods=["POST"])
def worker_active(wid):
    db = get_db()
    db.execute("UPDATE daily_workers SET active = 1 - active WHERE id = ?", (wid,))
    db.commit()
    return redirect(url_for("daily.workers", month=_month()))


@bp.route("/workers/new", methods=["GET", "POST"])
@bp.route("/workers/<int:wid>", methods=["GET", "POST"])
def worker_form(wid=None):
    db = get_db()
    w = None
    if wid:
        w = db.execute("SELECT * FROM daily_workers WHERE id = ?", (wid,)).fetchone()
        if w is None:
            abort(404)
    popup = bool(request.values.get("popup"))
    month = _month()
    if request.method == "POST":
        f = {k: (request.form.get(k) or "").strip() for k in WORKER_FIELDS}
        f["rrn_front"] = re.sub(r"\D", "", f["rrn_front"])[:6]
        old_wage = (w["hourly_wage"] if w else None) or min_wage(db, int(month[:4]))[0]
        f["hourly_wage"] = _num(request.form.get("hourly_wage"), int) or old_wage  # 최저시급 체크로 칸이 꺼져 있으면 예전 값 유지
        f["ot_rate"] = _num(request.form.get("ot_rate")) or 1.5
        f["employment_ins"] = 1 if request.form.get("employment_ins") else 0
        f["use_min_wage"] = 1 if request.form.get("use_min_wage") else 0
        f["active"] = 0 if request.form.get("inactive") else 1
        if not f["name"]:
            flash("이름을 입력해 주세요.", "error")
            return render_template("erp_daily_worker.html", w=f, wid=wid, popup=popup, month=month, banks=BANKS,
                                   min_wage=min_wage(db, int(month[:4]))[0], year=int(month[:4]))
        cols = WORKER_FIELDS + ["hourly_wage", "ot_rate", "employment_ins", "use_min_wage", "active"]
        if wid:
            db.execute(f"UPDATE daily_workers SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?",
                       [f[c] for c in cols] + [wid])
        else:
            db.execute(f"INSERT INTO daily_workers ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       [f[c] for c in cols])
        db.commit()
        if popup:
            return render_template("popup_done.html", print_url="")
        return redirect(url_for("daily.index", month=month))
    return render_template("erp_daily_worker.html", banks=BANKS, min_wage=min_wage(db, int(month[:4]))[0], year=int(month[:4]), w=dict(w) if w else {"job": "일용직", "hourly_wage": min_wage(db, int(month[:4]))[0], "ot_rate": 1.5, "active": 1, "use_min_wage": 1},
                           wid=wid, popup=popup, month=month)


@bp.route("/workers/<int:wid>/delete", methods=["POST"])
def worker_delete(wid):
    db = get_db()
    db.execute("DELETE FROM daily_workers WHERE id = ?", (wid,))
    db.commit()
    if request.form.get("popup"):
        return render_template("popup_done.html", print_url="")
    return redirect(url_for("daily.index", month=_month()))


@bp.route("/excel")
def excel():
    """회사에서 쓰던 일용직 급여 지급명세서와 같은 모양의 엑셀"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as L

    db = get_db()
    month = _month()
    y, m = map(int, month.split("-"))
    rows, ndays = month_rows(db, month)
    rows = [r for r in rows if r["normal"] or r["ot"] or r["w"]["active"]]
    co = get_settings(db)
    wb = Workbook()
    ws = wb.active
    ws.title = f"{m}월"
    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head = PatternFill("solid", fgColor="E6EEF8")
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws["B2"] = f"{m}월 일용직 급여 지급명세서"
    ws["B2"].font = Font(size=16, bold=True)
    ws["B3"] = f"회사명 : {co.get('company_name', '')}"
    # 열: B 코드/성명, C 계좌, D 직종, E 주민번호/주소, F 전화, G 입사일, H~W 날짜(1~15 / 16~31), X 근무일수, Y 정상, Z 연장,
    #     AA 급여총액/건강, AB 국민연금/요양, AC 소득세등/기타, AD 고용보험/차인지급액, AE 결제
    top = ["코드", "입금계좌", "직종", "주민등록번호", "전화번호", "입사일"] + list(range(1, 16)) + [""]
    bottom = ["성명", "계좌번호", "", "주소", "", ""] + list(range(16, 32))
    for i, v in enumerate(top):
        ws.cell(4, 2 + i, v)
    for i, v in enumerate(bottom):
        ws.cell(5, 2 + i, v if not isinstance(v, int) or v <= ndays else "")
    tail = 2 + 22  # X 열
    for col, (a, b) in enumerate([("근무\n일수", ""), ("근무시간", "정상"), ("", "연장"), ("급여총액", "건강보험료"),
                                  ("국민연금", "요양보험료"), ("소득세등", "기타공제액"), ("고용보험료", "차인지급액"),
                                  ("결제\n여부", "")]):
        ws.cell(4, tail + col, a)
        ws.cell(5, tail + col, b)
    r0 = 6
    for n, r in enumerate(rows):
        w = r["w"]
        a, b = r0 + n * 2, r0 + n * 2 + 1
        ws.cell(a, 2, n + 1)
        ws.cell(b, 2, w["name"])
        ws.cell(a, 3, w["bank"])
        ws.cell(b, 3, w["account"])
        ws.cell(a, 4, w["job"])
        ws.cell(a, 5, (w["rrn_front"] or "") + ("-*******" if w["rrn_front"] else ""))
        ws.cell(b, 5, w["address"])
        ws.cell(a, 6, w["phone"])
        ws.cell(a, 7, w["hire_date"])
        for d, h in r["hours"].items():
            ws.cell(a if d <= 15 else b, 8 + (d - 1 if d <= 15 else d - 16), h)
        ws.cell(a, tail, round(r["days"], 2))
        ws.cell(a, tail + 1, r["normal"])
        ws.cell(a, tail + 2, r["ot"] or None)
        ws.cell(a, tail + 3, r["gross"])
        ws.cell(b, tail + 3, r["ded"]["health"])
        ws.cell(a, tail + 4, r["ded"]["pension"])
        ws.cell(b, tail + 4, r["ded"]["care"])
        ws.cell(a, tail + 5, r["ded"]["income_tax"])
        ws.cell(b, tail + 5, r["ded"]["other"])
        ws.cell(a, tail + 6, r["ded"]["employment"])
        ws.cell(b, tail + 6, r["net"])
        ws.cell(a, tail + 7, "송금" if r["paid"] else "")
        ws.cell(b, tail + 7, r["paid_date"][5:] if r["paid"] else "")
    t = _totals(rows)
    last = r0 + len(rows) * 2
    ws.cell(last, 2, f"인원 : {t['people']}")
    ws.cell(last, 4, "합계")
    ws.cell(last, tail + 1, t["normal"])
    ws.cell(last, tail + 3, t["gross"])
    ws.cell(last + 1, tail + 3, t["health"])
    ws.cell(last, tail + 4, t["pension"])
    ws.cell(last + 1, tail + 4, t["care"])
    ws.cell(last, tail + 5, t["income_tax"])
    ws.cell(last + 1, tail + 5, t["other"])
    ws.cell(last, tail + 6, t["employment"])
    ws.cell(last + 1, tail + 6, t["net"])
    for row in ws.iter_rows(min_row=4, max_row=last + 1, min_col=2, max_col=tail + 7):
        for c in row:
            c.border = border
            if c.row in (4, 5) or c.row >= last:
                c.fill = head
                c.alignment = center
            if isinstance(c.value, (int, float)) and c.column >= tail + 3:
                c.number_format = "#,##0"
    widths = {2: 9, 3: 16, 4: 8, 5: 14, 6: 13, 7: 11}
    for col in range(2, tail + 8):
        ws.column_dimensions[L(col)].width = widths.get(col, 4.5 if 8 <= col < tail else 11)
    buf = io.BytesIO()
    wb.save(buf)
    name = f"{y % 100}년 {m}월 일용직.xlsx"
    from urllib.parse import quote
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@bp.route("/tax-excel")
def tax_excel():
    """세무서(세무사)에 보내는 일용근로소득 지급명세서 자료. 주민번호 뒷자리는 저장하지 않으므로 빈 칸으로 둔다."""
    from urllib.parse import quote

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    db = get_db()
    month = _month()
    y, m = map(int, month.split("-"))
    rows = [r for r in month_rows(db, month)[0] if r["gross"] > 0]
    co = get_settings(db)
    wb = Workbook()
    ws = wb.active
    ws.title = "일용근로소득"
    ws["A1"] = f"{y}년 {m}월 일용근로소득 지급명세서 자료"
    ws["A1"].font = Font(size=14, bold=True)
    ws["A2"] = f"회사명: {co.get('company_name', '')}   사업자번호: {co.get('company_biz_no', '')}"
    ws["A3"] = "※ 주민등록번호 뒷자리는 프로그램에 저장하지 않아 비어 있습니다. 제출 전에 채워 주세요."
    ws["A3"].font = Font(color="C0392B")
    head = ["번호", "성명", "주민등록번호", "전화번호", "귀속연월", "근무월", "근무일수", "최종근무일", "과세소득(급여총액)",
            "비과세소득", "소득세", "지방소득세", "고용보험", "기타공제", "차인지급액", "송금일"]
    ws.append([])
    ws.append(head)
    hr = ws.max_row
    tot = [0] * 7
    for i, r in enumerate(rows, 1):
        w = r["w"]
        income, local = split_tax(r["ded"]["income_tax"], r["tax_parts"])
        vals = [r["gross"], 0, income, local, r["ded"]["employment"], r["ded"]["pension"] + r["ded"]["health"] + r["ded"]["care"] + r["ded"]["other"], r["net"]]
        tot = [a + b for a, b in zip(tot, vals)]
        ws.append([i, w["name"], f"{w['rrn_front']}-" if w["rrn_front"] else "", w["phone"], f"{y}{m:02d}", m,
                   r["work_days"], f"{month}-{r['last_day']:02d}" if r["last_day"] else "", *vals,
                   r["paid_date"] if r["paid"] else ""])
    ws.append(["합계", f"{len(rows)}명", "", "", "", "", sum(r["work_days"] for r in rows), "", *tot, ""])
    thin = Side(style="thin", color="999999")
    for row in ws.iter_rows(min_row=hr, max_row=ws.max_row, max_col=len(head)):
        for c in row:
            c.border = Border(left=thin, right=thin, top=thin, bottom=thin)
            if c.row in (hr, ws.max_row):
                c.fill = PatternFill("solid", fgColor="E6EEF8")
                c.font = Font(bold=True)
            if c.row == hr:
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            if c.column >= 9 and isinstance(c.value, (int, float)):
                c.number_format = "#,##0"
    for col, wdt in zip("ABCDEFGHIJKLMNOP", [6, 10, 16, 15, 10, 7, 9, 12, 14, 10, 10, 10, 10, 10, 12, 12]):
        ws.column_dimensions[col].width = wdt
    buf = io.BytesIO()
    wb.save(buf)
    name = f"{y}년 {m}월 일용근로소득 지급명세서.xlsx"
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
