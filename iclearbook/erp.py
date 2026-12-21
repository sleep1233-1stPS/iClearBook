"""ERP: 직원 인적사항·생일, 급여명세서 이미지 직원별 메일 발송."""
import datetime as dt
import io
import os
import re

from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request,
                   url_for)

from . import mailer, payroll
from .db import get_db, get_settings, save_settings

try:  # 음력 생일 → 양력 변환 (패키지가 아직 안 깔렸으면 음력 날짜를 그대로 보여 줌)
    from korean_lunar_calendar import KoreanLunarCalendar
except ImportError:  # pragma: no cover
    KoreanLunarCalendar = None

bp = Blueprint("erp", __name__, url_prefix="/erp")

EMP_FIELDS = ["name", "dept", "position", "emp_type", "job", "rrn_front", "birth_date", "hire_date", "leave_date", "mobile", "email",
              "address", "emergency", "bank", "bank_account", "memo"]
BANKS = ["기업은행", "국민은행", "신한은행", "우리은행", "하나은행", "농협은행", "지역농축협", "SC제일은행", "한국씨티은행",
         "수협은행", "부산은행", "경남은행", "대구은행(iM뱅크)", "광주은행", "전북은행", "제주은행", "새마을금고", "신협",
         "우체국", "카카오뱅크", "케이뱅크", "토스뱅크", "산업은행", "저축은행"]
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".bmp": "image/bmp", ".webp": "image/webp", ".pdf": "application/pdf"}
PAYSLIP_DEFAULTS = {
    "payslip_subject": "[{회사명}] {년}년 {월}월 급여명세서",
    "payslip_body": "{이름}님 안녕하세요.\n{년}년 {월}월 급여명세서를 첨부하여 보내드립니다.\n\n수고 많으셨습니다.\n{회사명} 드림",
}
WEEKDAYS = "월화수목금토일"


# ---------- 생일 계산 ----------

def birth_from_rrn(rrn_front, today=None):
    """주민번호 앞 6자리(YYMMDD) → date. 올해 두 자리보다 크면 1900년대로 본다."""
    digits = re.sub(r"\D", "", rrn_front or "")
    if len(digits) != 6:
        return None
    yy, mm, dd = int(digits[:2]), int(digits[2:4]), int(digits[4:])
    today = today or dt.date.today()
    year = 2000 + yy if 2000 + yy <= today.year else 1900 + yy
    try:
        return dt.date(year, mm, dd)
    except ValueError:
        return None


def birth_of(emp, today=None):
    """직원의 생일 (년·월·일). 생일 칸이 있으면 그것, 없으면 주민번호 앞자리. 음력이면 음력 날짜 그대로."""
    text = (emp["birth_date"] or "").strip()
    if text:
        m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", text)
        if m:
            y, mo, d = map(int, m.groups())
            return (y, mo, d)
    b = birth_from_rrn(emp["rrn_front"], today)
    return (b.year, b.month, b.day) if b else None


def _lunar_to_solar(year, month, day):
    if KoreanLunarCalendar is None:
        return None
    cal = KoreanLunarCalendar()
    for d in (day, day - 1):  # 그해 음력 그 달이 29일까지면 29일로
        if d >= 1 and cal.setLunarDate(year, month, d, False):
            try:
                return dt.date.fromisoformat(cal.SolarIsoFormat())
            except ValueError:
                return None
    return None


def next_birthday(emp, today=None):
    """오늘 이후(오늘 포함) 가장 가까운 생일 (양력 date). 모르면 None."""
    today = today or dt.date.today()
    b = birth_of(emp, today)
    if not b:
        return None
    _, mo, d = b
    candidates = []
    for y in (today.year - 1, today.year, today.year + 1):
        if emp["lunar"]:
            day = _lunar_to_solar(y, mo, d)
        else:
            try:
                day = dt.date(y, mo, d)
            except ValueError:  # 2월 29일생 → 평년엔 2월 28일
                day = dt.date(y, mo, 28)
        if day and day >= today:
            candidates.append(day)
    return min(candidates) if candidates else None


def age_of(emp, today=None):
    """만 나이"""
    today = today or dt.date.today()
    b = birth_of(emp, today)
    if not b:
        return None
    y, mo, d = b
    return today.year - y - ((today.month, today.day) < (mo, d))


def tenure(hire_date, today=None):
    """근속 기간 '3년 2개월'"""
    try:
        h = dt.date.fromisoformat(hire_date)
    except (TypeError, ValueError):
        return ""
    today = today or dt.date.today()
    months = (today.year - h.year) * 12 + today.month - h.month - (today.day < h.day)
    if months < 0:
        return ""
    y, m = divmod(months, 12)
    return " ".join(p for p in (f"{y}년" if y else "", f"{m}개월" if m or not y else "") if p)


def employee_rows(db, show="active", today=None):
    today = today or dt.date.today()
    where = {"active": "WHERE COALESCE(leave_date, '') = ''", "left": "WHERE COALESCE(leave_date, '') != ''"}.get(show, "")
    rows = []
    try:
        from .hr import absences_on
        away = absences_on(db, today)
    except Exception:  # noqa: BLE001 - 휴직 표가 없는 옛 DB
        away = {}
    for e in db.execute(f"SELECT * FROM employees {where} ORDER BY name").fetchall():
        b = birth_of(e, today)
        nb = next_birthday(e, today)
        rows.append({**dict(e), "birth": b, "age": age_of(e, today), "tenure": tenure(e["hire_date"], today),
                     "next_birthday": nb, "days_left": (nb - today).days if nb else None,
                     "birth_text": (f"{'음력 ' if e['lunar'] else ''}{b[1]}월 {b[2]}일" if b else ""),
                     "away": away.get(e["id"])})
    return rows


def upcoming_birthdays(db, days=31, today=None):
    today = today or dt.date.today()
    rows = [r for r in employee_rows(db, "active", today) if r["days_left"] is not None and r["days_left"] <= days]
    return sorted(rows, key=lambda r: r["days_left"])


@bp.app_context_processor
def erp_context():
    """위 메뉴 '직원'에 일주일 안 생일 수 표시"""
    if not request.endpoint or request.endpoint == "static":
        return {}
    out = {"erp_birthday_soon": 0}
    try:
        db = get_db()
        out["erp_birthday_soon"] = len(upcoming_birthdays(db, days=7))
        if request.endpoint.startswith(("erp.", "daily.", "hr.", "gw.")):  # 직원·그룹웨어 화면 왼쪽은 거래처 대신 직원 목록
            out["side_employees"] = employee_rows(db, "active")
            out["current_employee"] = (request.view_args or {}).get("eid")
    except Exception:  # noqa: BLE001 - 메뉴 표시 때문에 화면이 안 뜨면 안 됨
        pass
    return out


@bp.app_template_filter("md_wd")
def md_wd(d):
    return f"{d.month}/{d.day}({WEEKDAYS[d.weekday()]})" if d else ""


# ---------- 직원 ----------

def _clean(form):
    f = {k: (form.get(k) or "").strip() for k in EMP_FIELDS}
    f["rrn_front"] = re.sub(r"\D", "", f["rrn_front"])[:6]  # 뒷자리는 받지도 저장하지도 않는다
    f["lunar"] = 1 if form.get("lunar") else 0
    if form.get("has_left"):  # 직원 정보 화면의 '퇴사함' 체크: 안 하면 퇴사일 지움, 체크만 하면 오늘
        if not form.get("left"):
            f["leave_date"] = ""
        elif not f["leave_date"]:
            f["leave_date"] = dt.date.today().isoformat()
    return f


def _check(f):
    if not f["name"]:
        return "이름을 입력해 주세요."
    if f["rrn_front"] and (len(f["rrn_front"]) != 6 or not birth_from_rrn(f["rrn_front"])):
        return "주민번호 앞자리는 생년월일 6자리(예: 900315)로 입력해 주세요."
    for k, label in (("birth_date", "생일"), ("hire_date", "입사일"), ("leave_date", "퇴사일")):
        if f[k]:
            try:
                dt.date.fromisoformat(f[k])
            except ValueError:
                return f"{label} 날짜가 올바르지 않습니다."
    if f["email"] and "@" not in f["email"]:
        return "메일 주소가 올바르지 않습니다."
    return None


@bp.route("/employees")
def employees():
    db = get_db()
    show = request.args.get("show", "active")
    today = dt.date.today()
    rows = employee_rows(db, show, today)
    counts = {
        "active": db.execute("SELECT COUNT(*) FROM employees WHERE COALESCE(leave_date, '') = ''").fetchone()[0],
        "left": db.execute("SELECT COUNT(*) FROM employees WHERE COALESCE(leave_date, '') != ''").fetchone()[0],
    }
    month_rows = sorted((r for r in employee_rows(db, "active", today)
                         if r["next_birthday"] and r["next_birthday"].month == today.month
                         and r["next_birthday"].year == today.year),
                        key=lambda r: r["next_birthday"])
    return render_template("erp_employees.html", rows=rows, show=show, counts=counts, today=today,
                           upcoming=upcoming_birthdays(db, 31, today), month_rows=month_rows,
                           lunar_ok=KoreanLunarCalendar is not None)


@bp.route("/employees/new", methods=["GET", "POST"])
@bp.route("/employees/<int:eid>", methods=["GET", "POST"])
def employee_form(eid=None):
    db = get_db()
    emp = None
    if eid:
        emp = db.execute("SELECT * FROM employees WHERE id = ?", (eid,)).fetchone()
        if emp is None:
            abort(404)
    popup = bool(request.values.get("popup"))
    if request.method == "POST":
        f = _clean(request.form)
        err = _check(f)
        if err:
            flash(err, "error")
            return render_template("erp_employee_form.html", emp=f, eid=eid, popup=popup, banks=BANKS)
        cols = EMP_FIELDS + ["lunar"]
        if eid:
            db.execute(f"UPDATE employees SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?",
                       [f[c] for c in cols] + [eid])
        else:
            eid_new = db.execute(f"INSERT INTO employees ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                 [f[c] for c in cols]).lastrowid
        from .hr import employee_saved  # 입사·퇴사·부서·직급이 바뀌면 인사기록·4대보험 '신고 필요'
        employee_saved(db, dict(emp) if emp else None, f, eid or eid_new)
        db.commit()
        if popup:
            return render_template("popup_done.html", print_url="")
        flash(f"{f['name']} 님 정보를 저장했습니다.")
        return redirect(url_for("erp.employees"))
    return render_template("erp_employee_form.html", emp=dict(emp) if emp else {}, eid=eid, popup=popup, banks=BANKS)


@bp.route("/employees/<int:eid>/email", methods=["POST"])
def employee_email(eid):
    """급여명세서 화면에서 바로 메일 주소 저장 (직원 정보에 저장되어 다음 달에도 그대로 쓰임)"""
    email = (request.form.get("email") or "").strip()
    db = get_db()
    if email and "@" not in email:
        flash("메일 주소가 올바르지 않습니다.", "error")
    else:
        db.execute("UPDATE employees SET email = ? WHERE id = ?", (email, eid))
        db.commit()
        flash("메일 주소를 직원 정보에 저장했습니다. 다음 달부터도 자동으로 나옵니다.")
    return redirect(url_for("erp.payslips", month=_month_arg()))


@bp.route("/employees/delete", methods=["POST"])
def employees_delete():
    """체크한 직원 한꺼번에 지우기"""
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    names = [r["name"] for r in db.execute(
        f"SELECT name FROM employees WHERE id IN ({','.join('?' * len(ids))})", ids)] if ids else []
    if names:
        db.execute(f"DELETE FROM employees WHERE id IN ({','.join('?' * len(ids))})", ids)
        db.commit()
        flash(f"{len(names)}명을 지웠습니다: " + ", ".join(names))
    nxt = request.form.get("next") or ""
    if nxt.startswith("/erp/") and "//" not in nxt:  # 왼쪽 목록에서 지웠으면 보던 화면으로
        return redirect(nxt)
    return redirect(url_for("erp.employees", show=request.form.get("show") or "active"))


@bp.route("/employees/<int:eid>/delete", methods=["POST"])
def employee_delete(eid):
    db = get_db()
    emp = db.execute("SELECT name FROM employees WHERE id = ?", (eid,)).fetchone()
    if emp:
        db.execute("DELETE FROM employees WHERE id = ?", (eid,))
        db.commit()
        flash(f"{emp['name']} 님을 지웠습니다.")
    if request.form.get("popup"):
        return render_template("popup_done.html", print_url="")
    return redirect(url_for("erp.employees"))


# ---------- 급여명세서 ----------

def _month_arg():
    m = request.values.get("month", "")
    if re.match(r"^\d{4}-\d{2}$", m):
        return m
    today = dt.date.today()  # 급여명세서는 보통 지난달 것
    first = today.replace(day=1) - dt.timedelta(days=1)
    return first.strftime("%Y-%m")


def match_employee(filename, emps):
    """파일 이름에 들어 있는 직원 이름으로 찾기. 긴 이름 먼저, 같은 이름이 둘이면 못 찾음으로."""
    stem = os.path.splitext(os.path.basename(filename))[0]
    hits = [e for e in emps if e["name"] and e["name"] in stem]
    if not hits:
        return None
    longest = max(len(e["name"]) for e in hits)
    hits = [e for e in hits if len(e["name"]) == longest]
    return hits[0]["id"] if len(hits) == 1 else None


def _payslip_values(co, emp, month):
    y, m = month.split("-")
    return {"회사명": co.get("company_name", ""), "이름": emp["name"] if emp else "", "년": y, "월": int(m),
            "부서": (emp["dept"] if emp else "") or "", "직급": (emp["position"] if emp else "") or ""}


@bp.route("/payslips")
def payslips():
    db = get_db()
    month = _month_arg()
    rows = db.execute(
        "SELECT p.id, p.month, p.filename, p.mime, p.sent_at, p.sent_to, p.error, p.uploaded_at, p.employee_id, p.source, p.net, "
        "e.name AS emp_name, e.email AS emp_email, length(p.data) AS size FROM payslips p "
        "LEFT JOIN employees e ON e.id = p.employee_id WHERE p.month = ? ORDER BY e.name IS NULL, e.name, p.filename",
        (month,)).fetchall()
    emps = db.execute("SELECT id, name, email, dept, leave_date FROM employees "
                      "ORDER BY COALESCE(leave_date, '') != '', name").fetchall()
    have = {r["employee_id"] for r in rows if r["employee_id"]}
    missing = [e for e in emps if not (e["leave_date"] or "") and e["id"] not in have]
    dup = {eid for eid in have if sum(1 for r in rows if r["employee_id"] == eid) > 1}
    months = [r[0] for r in db.execute("SELECT DISTINCT month FROM payslips ORDER BY month DESC LIMIT 24")]
    co = {**PAYSLIP_DEFAULTS, **get_settings(db)}
    ready = bool(co.get("mail_address") and co.get("mail_password"))
    return render_template("erp_payslips.html", month=month, rows=rows, emps=emps, missing=missing, dup=dup,
                           months=months, co=co, ready=ready)


@bp.route("/payslips/upload", methods=["POST"])
def payslip_upload():
    db = get_db()
    month = _month_arg()
    emps = db.execute("SELECT id, name FROM employees WHERE COALESCE(leave_date, '') = ''").fetchall()
    added, unmatched, skipped = 0, 0, []
    for fs in request.files.getlist("files"):
        if not fs or not fs.filename:
            continue
        ext = os.path.splitext(fs.filename)[1].lower()
        if ext not in IMAGE_TYPES:
            skipped.append(fs.filename)
            continue
        data = fs.read()
        if not data:
            skipped.append(fs.filename)
            continue
        eid = match_employee(fs.filename, emps)
        unmatched += eid is None
        db.execute("INSERT INTO payslips (month, employee_id, filename, mime, data) VALUES (?, ?, ?, ?, ?)",
                   (month, eid, os.path.basename(fs.filename), IMAGE_TYPES[ext], data))
        added += 1
    db.commit()
    if added:
        msg = f"{added}개 올렸습니다."
        if unmatched:
            msg += f" 이 중 {unmatched}개는 파일 이름으로 직원을 못 찾았습니다. 표에서 직원을 골라 주세요."
        flash(msg, "error" if unmatched else "message")
    if skipped:
        flash("이미지(png·jpg 등)나 PDF가 아니라서 뺀 파일: " + ", ".join(skipped), "error")
    if not added and not skipped:
        flash("올릴 파일을 골라 주세요.", "error")
    return redirect(url_for("erp.payslips", month=month))


@bp.route("/payslips/from-excel", methods=["POST"])
def payslip_from_excel():
    """세무사 사무실 '개인별 급여명세서' 엑셀 → 직원마다 급여명세서 그림을 만들어 이 달 목록에 넣는다.
    올린 엑셀 파일 자체는 저장하지 않는다."""
    db = get_db()
    fs = request.files.get("file")
    month = _month_arg()
    if not fs or not fs.filename:
        flash("세무사 사무실에서 받은 급여명세서 엑셀을 골라 주세요.", "error")
        return redirect(url_for("erp.payslips", month=month))
    try:
        parsed = payroll.parse_xlsx(fs.read())
    except payroll.PayrollError as exc:
        flash(str(exc), "error")
        return redirect(url_for("erp.payslips", month=month))
    month = parsed["month"] or month
    co = get_settings(db)
    company = parsed["company"] or co.get("company_name", "")
    add_missing = bool(request.form.get("add_missing"))
    made, added, unmatched, replaced = [], [], [], 0
    for p in parsed["people"]:
        same = db.execute("SELECT id FROM employees WHERE name = ? ORDER BY COALESCE(leave_date, '') != ''",
                          (p["name"],)).fetchall()
        eid = same[0]["id"] if len(same) == 1 else None
        if not same and add_missing:
            cur = db.execute("INSERT INTO employees (name, dept, position, hire_date) VALUES (?, ?, ?, ?)",
                             (p["name"], p.get("dept") or "", p.get("position") or "",
                              p.get("hire_date") if re.match(r"^\d{4}-\d{2}-\d{2}$", p.get("hire_date") or "") else ""))
            eid = cur.lastrowid
            added.append(p["name"])
        if eid is None:
            unmatched.append(p["name"] + (" (동명이인)" if len(same) > 1 else ""))
        if eid:  # 같은 달 같은 직원의, 아직 안 보낸 엑셀 명세서는 새로 만든 것으로 바꾼다
            replaced += db.execute("DELETE FROM payslips WHERE month = ? AND employee_id = ? AND source = '세무사엑셀' "
                                   "AND sent_at IS NULL", (month, eid)).rowcount
        data, mime, ext = payroll.render_image(p, month, company)
        db.execute("INSERT INTO payslips (month, employee_id, filename, mime, data, source, gross, deduction, net) "
                   "VALUES (?, ?, ?, ?, ?, '세무사엑셀', ?, ?, ?)",
                   (month, eid, f"{int(month[5:])}월_급여명세서_{p['name']}{ext}", mime, data,
                    round(p["gross"]), round(p["deduction"]), round(p["net"])))
        made.append(p["name"])
        for w in p["warnings"]:
            flash(f"{p['name']}: {w}. 세무사 파일과 비교해 확인해 주세요.", "error")
    db.commit()
    msg = f"{month[:4]}년 {int(month[5:])}월 급여명세서 {len(made)}장을 만들었습니다."
    if replaced:
        msg += f" (전에 만든 안 보낸 명세서 {replaced}장은 새것으로 바꿈)"
    if added:
        msg += " 직원 목록에 새로 등록: " + ", ".join(added) + " (메일 주소를 넣어 주세요)"
    flash(msg)
    if unmatched:
        flash("직원 목록에서 못 찾은 사람: " + ", ".join(unmatched) + ". 표에서 직원을 골라 주세요.", "error")
    return redirect(url_for("erp.payslips", month=month))


def _get_payslip(pid):
    p = get_db().execute("SELECT * FROM payslips WHERE id = ?", (pid,)).fetchone()
    if p is None:
        abort(404)
    return p


@bp.route("/payslips/<int:pid>/file")
def payslip_file(pid):
    p = _get_payslip(pid)
    return Response(p["data"], mimetype=p["mime"])


@bp.route("/payslips/<int:pid>/assign", methods=["POST"])
def payslip_assign(pid):
    p = _get_payslip(pid)
    eid = request.form.get("employee_id", type=int)
    db = get_db()
    db.execute("UPDATE payslips SET employee_id = ? WHERE id = ?", (eid, pid))
    db.commit()
    return redirect(url_for("erp.payslips", month=p["month"]))


@bp.route("/payslips/<int:pid>/delete", methods=["POST"])
def payslip_delete(pid):
    p = _get_payslip(pid)
    db = get_db()
    db.execute("DELETE FROM payslips WHERE id = ?", (pid,))
    db.commit()
    return redirect(url_for("erp.payslips", month=p["month"]))


@bp.route("/payslips/delete", methods=["POST"])
def payslips_delete():
    """체크한 급여명세서 한꺼번에 지우기"""
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if ids:
        n = db.execute(f"DELETE FROM payslips WHERE id IN ({','.join('?' * len(ids))})", ids).rowcount
        db.commit()
        flash(f"급여명세서 {n}장을 지웠습니다.")
    return redirect(url_for("erp.payslips", month=_month_arg()))


@bp.route("/payslips/template", methods=["POST"])
def payslip_template():
    db = get_db()
    save_settings(db, {k: request.form.get(k, "") for k in PAYSLIP_DEFAULTS})
    flash("급여명세서 메일 양식을 저장했습니다.")
    return redirect(url_for("erp.payslips", month=_month_arg()))


def send_payslip(db, co, p):
    """급여명세서 한 장을 그 직원에게 보낸다. (성공 여부, 안내 문구)"""
    emp = db.execute("SELECT * FROM employees WHERE id = ?", (p["employee_id"],)).fetchone() if p["employee_id"] else None
    if emp is None:
        return False, f"{p['filename']}: 직원이 연결되지 않았습니다."
    to_addr = (emp["email"] or "").strip()
    if not to_addr:
        return False, f"{emp['name']}: 직원 정보에 메일 주소가 없습니다."
    values = _payslip_values(co, emp, p["month"])
    subject = mailer.fill(co.get("payslip_subject"), values)
    body = mailer.fill(co.get("payslip_body"), values)
    y, m = p["month"].split("-")
    ext = os.path.splitext(p["filename"])[1].lower() or ".png"
    attach_name = f"{y}년{int(m)}월_급여명세서_{emp['name']}{ext}"
    try:
        mailer.send(co, to_addr, subject, body, [(attach_name, p["data"], p["mime"])],
                    smtp_factory=current_app.config.get("SMTP_FACTORY"))
    except mailer.MailError as exc:
        db.execute("UPDATE payslips SET error = ? WHERE id = ?", (str(exc), p["id"]))
        db.commit()
        return False, f"{emp['name']}: {exc}"
    db.execute("UPDATE payslips SET sent_at = datetime('now', 'localtime'), sent_to = ?, error = '' WHERE id = ?",
               (to_addr, p["id"]))
    db.commit()
    return True, emp["name"]


@bp.route("/payslips/send", methods=["POST"])
def payslip_send():
    db = get_db()
    month = _month_arg()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if not ids:
        flash("보낼 급여명세서를 체크해 주세요.", "error")
        return redirect(url_for("erp.payslips", month=month))
    co = {**PAYSLIP_DEFAULTS, **get_settings(db)}
    ok, errors, skipped = [], [], 0
    resend = bool(request.form.get("resend"))  # 미리보기 창의 '다시 보내기'만 이미 보낸 것도 보냄
    for pid in ids:
        p = db.execute("SELECT * FROM payslips WHERE id = ?", (pid,)).fetchone()
        if p is None:
            continue
        if p["sent_at"] and not resend:
            skipped += 1
            continue
        good, msg = send_payslip(db, co, p)
        (ok if good else errors).append(msg)
    if ok:
        flash(f"{len(ok)}명에게 보냈습니다: " + ", ".join(ok))
    if skipped:
        flash(f"이미 보낸 {skipped}장은 건너뛰었습니다. 다시 보내려면 그 줄의 '다시 보내기'를 눌러 주세요.", "error")
    for e in errors:
        flash(e, "error")
    if request.form.get("popup"):
        return render_template("popup_done.html", print_url="")
    return redirect(url_for("erp.payslips", month=month))


@bp.route("/payslips/<int:pid>/preview")
def payslip_preview(pid):
    """보내기 전에 받는 사람·제목·본문 미리 보기"""
    db = get_db()
    p = _get_payslip(pid)
    emp = db.execute("SELECT * FROM employees WHERE id = ?", (p["employee_id"],)).fetchone() if p["employee_id"] else None
    co = {**PAYSLIP_DEFAULTS, **get_settings(db)}
    values = _payslip_values(co, emp, p["month"])
    return render_template("erp_payslip_preview.html", p=p, emp=emp, popup=bool(request.args.get("popup")),
                           subject=mailer.fill(co["payslip_subject"], values),
                           body=mailer.fill(co["payslip_body"], values))


# ---------- 급여명세서 JPG 내려받기·인쇄 ----------

def payslip_jpg(p):
    """급여명세서를 JPG로 (이미 JPG면 그대로, PDF면 첫 쪽)."""
    from . import pdf as pdfmod
    if p["mime"] == "image/jpeg":
        return p["data"]
    if p["mime"] == "application/pdf":
        imgs = pdfmod.to_images(p["data"], "jpg", dpi=170)
        return imgs[0] if imgs else None
    try:
        import pymupdf
    except ImportError:
        try:
            import fitz as pymupdf
        except ImportError:
            return None
    try:
        pix = pymupdf.Pixmap(p["data"])
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        return pix.tobytes("jpeg", jpg_quality=92)
    except Exception:  # noqa: BLE001 - 읽을 수 없는 그림
        return None


def _jpg_name(db, p):
    emp = db.execute("SELECT name FROM employees WHERE id = ?", (p["employee_id"],)).fetchone() if p["employee_id"] else None
    y, m = p["month"].split("-")
    who = emp["name"] if emp else os.path.splitext(p["filename"])[0]
    return f"{y}년{int(m)}월_급여명세서_{who}.jpg"


def _download(data, name, mime):
    from urllib.parse import quote
    return Response(data, mimetype=mime, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@bp.route("/payslips/<int:pid>/jpg")
def payslip_download_jpg(pid):
    p = _get_payslip(pid)
    data = payslip_jpg(p)
    if data is None:
        flash("JPG로 바꾸지 못했습니다. 프로그램을 끄고 run.bat 을 다시 실행해 주세요.", "error")
        return redirect(url_for("erp.payslips", month=p["month"]))
    return _download(data, _jpg_name(get_db(), p), "image/jpeg")


@bp.route("/payslips/export", methods=["POST"])
def payslip_export():
    """체크한 급여명세서를 JPG로 한꺼번에 (여러 장이면 zip)"""
    import zipfile
    db = get_db()
    month = _month_arg()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if not ids:
        flash("내려받을 급여명세서를 체크해 주세요.", "error")
        return redirect(url_for("erp.payslips", month=month))
    files = []
    for pid in ids:
        p = db.execute("SELECT * FROM payslips WHERE id = ?", (pid,)).fetchone()
        data = payslip_jpg(p) if p else None
        if data:
            files.append((_jpg_name(db, p), data))
    if not files:
        flash("JPG로 바꾸지 못했습니다.", "error")
        return redirect(url_for("erp.payslips", month=month))
    if len(files) == 1:
        return _download(files[0][1], files[0][0], "image/jpeg")
    buf = io.BytesIO()
    used = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files:
            base, n = name, 2
            while name in used:
                name = base.replace(".jpg", f"_{n}.jpg")
                n += 1
            used.add(name)
            zf.writestr(name, data)
    y, m = month.split("-")
    return _download(buf.getvalue(), f"{y}년{int(m)}월_급여명세서_{len(files)}장.zip", "application/zip")


@bp.route("/payslips/print")
def payslip_print():
    """급여명세서 인쇄 (한 장에 한 사람)"""
    db = get_db()
    ids = [int(i) for i in request.args.getlist("ids") if i.isdigit()]
    rows = [db.execute("SELECT p.id, p.mime, p.month, p.filename, e.name AS emp_name FROM payslips p "
                       "LEFT JOIN employees e ON e.id = p.employee_id WHERE p.id = ?", (i,)).fetchone() for i in ids]
    rows = [r for r in rows if r]
    return render_template("erp_payslip_print.html", rows=rows)
