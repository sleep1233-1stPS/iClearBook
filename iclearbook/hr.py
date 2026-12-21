"""ERP 인사 확장: 조직도·연락처, 직원 카드, 근태·휴가(연차 계산), 증명서 발급, 원천징수영수증,
직원 정보가 바뀔 때 인사기록·4대보험 '신고 필요' 자동 기록."""
import calendar as cal
import datetime as dt
import io
import json
import os
import re
from urllib.parse import quote

from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for)

from . import groupware as gwm
from . import mailer
from .db import get_db, get_settings, save_settings
from .groupware import LATE_KINDS, LEAVE_DAYS, OT_KINDS, OTHER_LEAVE, TRIP_KINDS, on, record_dict, save_record

bp = Blueprint("hr", __name__, url_prefix="/erp")


def _d(text):
    try:
        return dt.date.fromisoformat(text or "")
    except ValueError:
        return None


def add_years(d, n):
    try:
        return d.replace(year=d.year + n)
    except ValueError:  # 2월 29일
        return d.replace(year=d.year + n, day=28)


# ---------- 직원 정보가 바뀔 때 자동 기록 ----------

def insurance_due(kind, d):
    """4대보험 신고 기한: 취득 = 입사한 달의 다음 달 15일, 상실 = 퇴사 다음 날이 속한 달의 다음 달 15일"""
    base = d + dt.timedelta(days=1) if kind == "상실" else d
    y, m = (base.year + 1, 1) if base.month == 12 else (base.year, base.month + 1)
    return dt.date(y, m, 15)


def add_insurance(db, eid, kind, day, note=""):
    if not on("insurance") or not day:
        return
    d = _d(day)
    memo = f"신고 기한 {insurance_due(kind, d):%Y-%m-%d}" if d and kind in ("취득", "상실") else ""
    memo = " · ".join(x for x in (note, memo) if x)
    save_record(db, "insurance", {"employee_id": eid, "d": day, "title": kind, "status": "신고 필요", "d2": "",
                                  "amount": None},
                {"kinds": ["국민연금", "건강보험", "고용보험", "산재보험"], "reason": "", "memo": memo})


def add_hr(db, eid, day, title, from_to="", dept="", position=""):
    if not on("hr_events"):
        return
    save_record(db, "hr", {"employee_id": eid, "d": day or dt.date.today().isoformat(), "title": title},
                {"from_to": from_to, "dept": dept, "position": position, "memo": "직원 정보에서 자동 기록"})


def employee_saved(db, old, new, eid):
    """직원 정보 저장 뒤: 입사·퇴사·부서·직급이 바뀌었으면 인사기록과 4대보험 '신고 필요'를 남긴다."""
    old = old or {}
    today = dt.date.today().isoformat()
    if new.get("hire_date") and not old.get("hire_date"):
        add_hr(db, eid, new["hire_date"], "입사", f"{new.get('dept') or ''} {new.get('position') or ''}".strip(),
               new.get("dept") or "", new.get("position") or "")
        add_insurance(db, eid, "취득", new["hire_date"])
    if old:
        if (old.get("dept") or "") != (new.get("dept") or ""):
            add_hr(db, eid, today, "부서 이동", f"{old.get('dept') or '(없음)'} → {new.get('dept') or '(없음)'}",
                   dept=new.get("dept") or "")
        if (old.get("position") or "") != (new.get("position") or ""):
            add_hr(db, eid, today, "직급 변경", f"{old.get('position') or '(없음)'} → {new.get('position') or '(없음)'}",
                   position=new.get("position") or "")
    if new.get("leave_date") and not old.get("leave_date"):
        add_hr(db, eid, new["leave_date"], "퇴사")
        add_insurance(db, eid, "상실", new["leave_date"])
    elif old.get("leave_date") and not new.get("leave_date"):
        add_hr(db, eid, today, "기타", f"퇴사 취소 (퇴사일이던 {old['leave_date']})")


def _hr_hook(db, rid, cols, data, old):
    """인사기록을 직접 적으면 직원 정보도 맞춘다 (새로 적을 때만)"""
    eid = cols.get("employee_id")
    if old or not eid:
        return
    emp = db.execute("SELECT * FROM employees WHERE id = ?", (eid,)).fetchone()
    if emp is None:
        return
    t, day = cols.get("title"), cols.get("d") or dt.date.today().isoformat()
    if t == "부서 이동" and data.get("dept"):
        db.execute("UPDATE employees SET dept = ? WHERE id = ?", (data["dept"], eid))
        if not data.get("from_to"):
            data["from_to"] = f"{emp['dept'] or '(없음)'} → {data['dept']}"
    elif t == "직급 변경" and data.get("position"):
        db.execute("UPDATE employees SET position = ? WHERE id = ?", (data["position"], eid))
        if not data.get("from_to"):
            data["from_to"] = f"{emp['position'] or '(없음)'} → {data['position']}"
    elif t == "입사":
        if not emp["hire_date"]:
            db.execute("UPDATE employees SET hire_date = ? WHERE id = ?", (day, eid))
        add_insurance(db, eid, "취득", day)
    elif t == "퇴사":
        db.execute("UPDATE employees SET leave_date = ? WHERE id = ?", (day, eid))
        add_insurance(db, eid, "상실", day)
    db.execute("UPDATE gw_records SET data = ? WHERE id = ?", (json.dumps(data, ensure_ascii=False), rid))


gwm.HOOKS["hr"] = _hr_hook


def _absence_hook(db, rid, cols, data, old):
    """휴직을 적거나 복직으로 바꾸면 인사기록·4대보험 '신고 필요'를 남긴다"""
    eid = cols.get("employee_id")
    if not eid:
        return
    kind, period = cols.get("title") or "휴직", f"{cols.get('d') or ''} ~ {cols.get('d2') or ''}".strip(" ~")
    if old is None:
        add_hr(db, eid, cols.get("d"), "휴직", f"{kind} {period}")
        if kind not in ("배우자 출산휴가", "난임치료휴가", "육아기 근로시간 단축"):  # 며칠짜리 휴가·단축 근무는 휴직 신고 없음
            add_insurance(db, eid, "휴직", cols.get("d"), f"{kind}: 건강보험·국민연금 납부예외, 고용보험 휴직 신고 확인")
    elif old.get("d2") != cols.get("d2") and old.get("d2") and cols.get("status") != "복직":
        add_hr(db, eid, dt.date.today().isoformat(), "휴직 연장", f"{kind} 끝나는 날 {old.get('d2')} → {cols.get('d2')}")
    if cols.get("status") == "복직" and (old or {}).get("status") != "복직":
        back = data.get("returned") or dt.date.today().isoformat()
        add_hr(db, eid, back, "복직", f"{kind} 끝")
        if kind not in ("배우자 출산휴가", "난임치료휴가", "육아기 근로시간 단축"):
            add_insurance(db, eid, "복직", back, "건강보험·국민연금 납부재개, 고용보험 복직 신고 확인")


gwm.HOOKS["absence"] = _absence_hook


def absences_on(db, day=None):
    """그날 휴직 중인 직원 {eid: 기록}"""
    day = (day or dt.date.today()).isoformat()
    out = {}
    for r in db.execute("SELECT * FROM gw_records WHERE kind = 'absence' AND status != '복직' AND d != '' AND d <= ? "
                        "AND (COALESCE(d2, '') = '' OR d2 >= ?)", (day, day)):
        out[r["employee_id"]] = gwm.record_dict(r)
    return out


# ---------- 조직도·연락처 ----------

def position_rank(p):
    p = p or ""
    for i, name in enumerate(gwm.POSITIONS):
        if name in p:
            return i
    return len(gwm.POSITIONS)


@bp.route("/org")
def org():
    db = get_db()
    emps = db.execute("SELECT * FROM employees WHERE COALESCE(leave_date, '') = ''").fetchall()
    depts = {}
    for e in emps:
        depts.setdefault(e["dept"] or "부서 없음", []).append(e)
    for v in depts.values():
        v.sort(key=lambda e: (position_rank(e["position"]), e["name"]))
    order = sorted(depts, key=lambda d: (d == "부서 없음", min(position_rank(e["position"]) for e in depts[d]), d))
    return render_template("erp_org.html", depts=[(d, depts[d]) for d in order],
                           emps=sorted(emps, key=lambda e: (e["dept"] or "힣", position_rank(e["position"]), e["name"])),
                           co=get_settings(db), today=dt.date.today(), away=absences_on(db))


# ---------- 직원 카드 ----------

@bp.route("/employees/<int:eid>/card")
def card(eid):
    from .erp import employee_rows
    db = get_db()
    row = next((r for r in employee_rows(db, "all") if r["id"] == eid), None)
    if row is None:
        abort(404)
    lk = gwm.lookups(db)
    sections = []
    for kind, k in gwm.KINDS.items():
        fm = gwm.field_map(k)
        if "employee" not in fm or not on(k["feature"]) or k["menu"] != "erp":
            continue
        recs = [gwm.record_dict(r) for r in db.execute(
            f"SELECT * FROM gw_records WHERE kind = ? AND employee_id = ? ORDER BY {k['order']}", (kind, eid))]
        cols = [c for c in k["list"] if c not in ("employee", "_files")]
        sections.append({"kind": kind, "label": k["label"], "cols": [(c, fm[c][1].split(" (")[0]) for c in cols],
                         "rows": [(r["id"], [gwm.show_value(r, c, fm[c][2], lk) for c in cols]) for r in recs]})
    assets = [gwm.record_dict(r) for r in db.execute(
        "SELECT * FROM gw_records WHERE kind = 'asset' AND employee_id = ? ORDER BY title", (eid,))] if on("expense") else []
    year = dt.date.today().year
    att = attendance_summary(db, f"{year}-01-01", f"{year}-12-31").get(eid) if on("attendance") else None
    leave = annual_leave(db, row) if on("leave_calc") else None
    certs = [gwm.record_dict(r) for r in db.execute(
        "SELECT * FROM gw_records WHERE kind = 'cert' AND employee_id = ? ORDER BY id DESC", (eid,))] if on("certs") else []
    absences = [gwm.record_dict(r) for r in db.execute(
        "SELECT * FROM gw_records WHERE kind = 'absence' AND employee_id = ? ORDER BY d DESC", (eid,))]
    return render_template("erp_card.html", e=row, absences=absences, sections=sections, assets=assets, att=att, leave=leave,
                           certs=certs, year=year)


# ---------- 근태·휴가 ----------

def att_kinds():
    kinds = list(LEAVE_DAYS) + OTHER_LEAVE + LATE_KINDS + OT_KINDS
    if on("trip"):
        kinds += TRIP_KINDS
    return kinds


CODES = {"연차": "연", "반차": "반", "반반차": "¼", "경조휴가": "경", "병가": "병", "공가": "공", "여름휴가": "여",
         "기타휴가": "휴", "지각": "지", "조퇴": "조", "외출": "외", "결근": "결", "외근": "근", "출장": "출"}


def unit_of(kind):
    if kind in OT_KINDS:
        return "시간"
    if kind in ("지각", "조퇴", "외출"):
        return "분"
    return "일"


def default_amount(kind):
    return LEAVE_DAYS.get(kind, 1 if unit_of(kind) == "일" else 0)


def is_workday(d):
    return d.weekday() < 5 and (d.month, d.day) not in gwm.HOLIDAYS


def attendance_summary(db, start, end):
    """직원별 합계 {eid: {...}} (반려·신청 중은 빼고)"""
    out = {}
    for a in db.execute("SELECT * FROM attendance WHERE d BETWEEN ? AND ? AND COALESCE(status, '') = ''", (start, end)):
        s = out.setdefault(a["employee_id"], {"연차": 0.0, "휴가": 0.0, "지각": 0, "조퇴": 0, "외출": 0, "결근": 0.0,
                                              "연장근무": 0.0, "야간근무": 0.0, "휴일근무": 0.0, "외근": 0, "출장": 0,
                                              "지각분": 0})
        k, amt = a["kind"], a["amount"] or 0
        if k in LEAVE_DAYS:
            s["연차"] += amt
        elif k in OTHER_LEAVE:
            s["휴가"] += amt
        elif k in ("지각", "조퇴", "외출"):
            s[k] += 1
            s["지각분"] += amt if k == "지각" else 0
        elif k == "결근":
            s["결근"] += amt or 1
        elif k in OT_KINDS:
            s[k] += amt
        elif k in TRIP_KINDS:
            s[k] += 1
    return out


def annual_leave(db, emp, today=None):
    """입사일 기준 연차 (근로기준법 제60조). 1년 미만: 한 달 개근마다 1일(최대 11일),
    1년 이상: 15일 + 2년마다 1일(최대 25일). 사용은 연차·반차·반반차 합."""
    today = today or dt.date.today()
    hire = _d(emp["hire_date"])
    if not hire or hire > today:
        return None
    months = (today.year - hire.year) * 12 + today.month - hire.month - (today.day < hire.day)
    if months < 12:
        start, end, granted, basis = hire, add_years(hire, 1) - dt.timedelta(days=1), min(11, months), "1년 미만 (매달 1일)"
    else:
        n = months // 12
        start = add_years(hire, n)
        end = add_years(hire, n + 1) - dt.timedelta(days=1)
        granted, basis = min(25, 15 + (n - 1) // 2), f"{n}년차"
    used = db.execute("SELECT COALESCE(SUM(amount), 0) FROM attendance WHERE employee_id = ? AND d BETWEEN ? AND ? "
                      f"AND kind IN ({','.join('?' * len(LEAVE_DAYS))}) AND COALESCE(status, '') = ''",
                      [emp["id"], start.isoformat(), end.isoformat()] + list(LEAVE_DAYS)).fetchone()[0]
    left = granted - used
    days_to_end = (end - today).days
    return {"start": start, "end": end, "granted": granted, "used": used, "left": left, "basis": basis,
            "days_to_end": days_to_end, "promo": left > 0 and 0 <= days_to_end <= 183}


def _month():
    m = request.values.get("month", "")
    return m if re.match(r"^\d{4}-\d{2}$", m) else dt.date.today().strftime("%Y-%m")


@bp.route("/attendance")
def attendance():
    if not on("attendance"):
        flash("근태 기록 기능이 꺼져 있습니다.", "error")
        return redirect(url_for("gw.features"))
    db = get_db()
    month = _month()
    y, m = int(month[:4]), int(month[5:])
    ndays = cal.monthrange(y, m)[1]
    days = [dt.date(y, m, i) for i in range(1, ndays + 1)]
    start, end = days[0].isoformat(), days[-1].isoformat()
    rows = db.execute("SELECT a.*, e.name FROM attendance a JOIN employees e ON e.id = a.employee_id "
                      "WHERE a.d BETWEEN ? AND ? ORDER BY a.d, e.name", (start, end)).fetchall()
    emps = [e for e in db.execute("SELECT * FROM employees ORDER BY name")
            if not (e["leave_date"] or "") or (e["leave_date"] >= start) or any(r["employee_id"] == e["id"] for r in rows)]
    emps = [e for e in emps if not e["hire_date"] or e["hire_date"] <= end]
    cells = {}
    for r in rows:
        day = int(r["d"][8:])
        code = CODES.get(r["kind"]) or (f"+{r['amount']:g}" if r["kind"] in OT_KINDS else r["kind"][:1])
        tip = f"{r['kind']} {r['amount']:g}{unit_of(r['kind'])}" + (f" · {r['memo']}" if r["memo"] else "") + \
              (f" ({r['status']})" if r["status"] else "")
        cells.setdefault((r["employee_id"], day), []).append((code, tip, r["kind"], r["status"] or ""))
    summary = attendance_summary(db, start, end)
    away = {}  # (eid, 일) → 휴직 종류
    for r in db.execute("SELECT * FROM gw_records WHERE kind = 'absence' AND d != '' AND d <= ? "
                        "AND (COALESCE(d2, '') = '' OR d2 >= ?)", (end, start)):
        rec = gwm.record_dict(r)
        last = _d(rec.get("returned")) - dt.timedelta(days=1) if rec.get("returned") else (_d(r["d2"]) or days[-1])
        for day in days:
            if _d(r["d"]) <= day <= last:
                away[(r["employee_id"], day.day)] = r["title"]
    leave = {e["id"]: annual_leave(db, e) for e in emps if not (e["leave_date"] or "")} if on("leave_calc") else {}
    weekly = {}
    if on("workhours"):  # 한 주(월~일) 초과근무 합이 12시간 넘으면 표시
        for r in rows:
            if r["kind"] in OT_KINDS and not r["status"]:
                d = _d(r["d"])
                wk = d - dt.timedelta(days=d.weekday())
                weekly[(r["employee_id"], wk)] = weekly.get((r["employee_id"], wk), 0) + (r["amount"] or 0)
    over = [(e["name"], wk, h) for (eid, wk), h in sorted(weekly.items(), key=lambda x: x[0][1])
            for e in emps if e["id"] == eid and h > 12]
    prev_m = (days[0] - dt.timedelta(days=1)).strftime("%Y-%m")
    next_m = (days[-1] + dt.timedelta(days=1)).strftime("%Y-%m")
    return render_template("erp_attendance.html", month=month, days=days, emps=emps, cells=cells, rows=rows,
                           summary=summary, leave=leave, over=over, away=away, kinds=att_kinds(), prev_m=prev_m, next_m=next_m,
                           unit_of=unit_of, default_amount=default_amount, holidays=gwm.HOLIDAYS,
                           leave_kinds=list(LEAVE_DAYS) + OTHER_LEAVE, today=dt.date.today().isoformat())


@bp.route("/attendance/add", methods=["POST"])
def att_add():
    db = get_db()
    f = request.form
    eids = [int(i) for i in f.getlist("employee_id") if i.isdigit()]
    kind = f.get("kind", "")
    start, end = _d(f.get("d")), _d(f.get("d2")) or _d(f.get("d"))
    if not eids or kind not in att_kinds() or not start:
        flash("직원, 날짜, 종류를 골라 주세요.", "error")
        return redirect(url_for("hr.attendance", month=_month()))
    if end < start or (end - start).days > 92:
        flash("끝 날짜를 확인해 주세요 (최대 3개월).", "error")
        return redirect(url_for("hr.attendance", month=_month()))
    try:
        amount = float((f.get("amount") or "").replace(",", "")) if f.get("amount") else default_amount(kind)
    except ValueError:
        flash("시간·분·일수는 숫자로 적어 주세요.", "error")
        return redirect(url_for("hr.attendance", month=_month()))
    status = f.get("status", "") if on("leave_request") else ""
    n = 0
    day = start
    while day <= end:
        # 여러 날을 한 번에 적으면 주말·공휴일은 건너뛴다 (하루만 적을 때는 그날 그대로)
        if start == end or is_workday(day) or kind in OT_KINDS:
            for eid in eids:
                db.execute("INSERT INTO attendance (employee_id, d, kind, amount, status, memo) VALUES (?, ?, ?, ?, ?, ?)",
                           (eid, day.isoformat(), kind, amount, status, (f.get("memo") or "").strip()))
                n += 1
        day += dt.timedelta(days=1)
    db.commit()
    flash(f"{kind} {n}건을 적었습니다.")
    return redirect(url_for("hr.attendance", month=f.get("month") or start.strftime("%Y-%m")))


@bp.route("/attendance/delete", methods=["POST"])
def att_delete():
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if ids:
        n = db.execute(f"DELETE FROM attendance WHERE id IN ({','.join('?' * len(ids))})", ids).rowcount
        db.commit()
        flash(f"근태 {n}건을 지웠습니다.")
    return redirect(url_for("hr.attendance", month=_month()))


@bp.route("/attendance/<int:aid>/status", methods=["POST"])
def att_status(aid):
    st = request.form.get("status", "")
    if st not in ("", "신청", "반려"):
        abort(400)
    db = get_db()
    db.execute("UPDATE attendance SET status = ? WHERE id = ?", (st, aid))
    db.commit()
    return redirect(url_for("hr.attendance", month=_month()))


@bp.route("/attendance/xlsx")
def att_xlsx():
    """월별 근태 집계 엑셀 (급여 계산용)"""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    db = get_db()
    month = _month()
    y, m = int(month[:4]), int(month[5:])
    start, end = f"{month}-01", f"{month}-{cal.monthrange(y, m)[1]:02d}"
    summary = attendance_summary(db, start, end)
    wb = Workbook()
    ws = wb.active
    ws.title = f"{m}월 근태"
    head = ["이름", "부서", "연차 사용(일)", "기타 휴가(일)", "지각(회)", "지각(분)", "조퇴(회)", "외출(회)", "결근(일)",
            "연장(시간)", "야간(시간)", "휴일(시간)"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for e in db.execute("SELECT * FROM employees ORDER BY name"):
        s = summary.get(e["id"])
        if not s and (e["leave_date"] or "") and e["leave_date"] < start:
            continue
        s = s or {}
        ws.append([e["name"], e["dept"], s.get("연차", 0), s.get("휴가", 0), s.get("지각", 0), s.get("지각분", 0),
                   s.get("조퇴", 0), s.get("외출", 0), s.get("결근", 0), s.get("연장근무", 0), s.get("야간근무", 0),
                   s.get("휴일근무", 0)])
    buf = io.BytesIO()
    wb.save(buf)
    name = f"{y}년{m}월_근태집계.xlsx"
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


# ---------- 증명서 ----------
# 회사가 발급하는 증명서(번호·도장) + 직원이 내는 신청서 양식(직원 서명)
CERT_GROUPS = [
    ("증명서", ["재직증명서", "경력증명서", "퇴직증명서", "근무확인서 (맞벌이 증빙)", "휴직증명서", "육아휴직 확인서",
              "출산전후휴가 확인서", "급여(소득)증명서", "영문 재직증명서"]),
    ("신청서 양식 (직원 서명)", ["사직서", "휴직 신청서", "복직 신청서"]),
]
CERT_KINDS = [k for _, ks in CERT_GROUPS for k in ks]
FORM_KINDS = set(CERT_GROUPS[1][1])
ABSENCE_CERTS = {"휴직증명서": None, "육아휴직 확인서": "육아휴직", "출산전후휴가 확인서": "출산전후휴가"}
CERT_EXTRA = ["job", "leave_reason", "work_days", "work_hours", "abs_type", "abs_from", "abs_to", "child_name",
              "child_birth", "pay_from", "pay_to", "name_en", "position_en", "reason", "wish_date"]


@bp.route("/certs")
def certs():
    if not on("certs"):
        flash("증명서 기능이 꺼져 있습니다.", "error")
        return redirect(url_for("gw.features"))
    db = get_db()
    year = request.args.get("year", "")
    rows = [record_dict(r) for r in db.execute(
        "SELECT * FROM gw_records WHERE kind = 'cert' AND (? = '' OR substr(d, 1, 4) = ?) ORDER BY id DESC", (year, year))]
    years = sorted({r["d"][:4] for r in db.execute("SELECT d FROM gw_records WHERE kind = 'cert'") if r["d"]}, reverse=True)
    emps = gwm.employees_for_select(db)
    # 휴직 증명서 칸을 직원별 마지막 휴직 기록으로 미리 채우기 위한 값
    absences = {}
    for r in db.execute("SELECT * FROM gw_records WHERE kind = 'absence' ORDER BY d"):
        rec = record_dict(r)
        absences.setdefault(str(r["employee_id"]), []).append(
            {"type": r["title"], "from": r["d"], "to": rec.get("returned") and (_d(rec["returned"]) - dt.timedelta(days=1)).isoformat()
             or r["d2"]})
    jobs = {str(e["id"]): e["job"] or "" for e in db.execute("SELECT id, job FROM employees")}
    return render_template("erp_certs.html", rows=rows, emps=emps, groups=CERT_GROUPS, year=year, years=years,
                           today=dt.date.today().isoformat(), pick=request.args.get("employee", type=int),
                           absences=absences, jobs=jobs, form_kinds=FORM_KINDS)


def pay_rows(db, eid, start, end):
    """급여증명서: 급여명세서(세무사 엑셀로 만든 것)의 월별 지급액·공제·실지급액"""
    if not (re.match(r"^\d{4}-\d{2}$", start or "") and re.match(r"^\d{4}-\d{2}$", end or "")) or end < start:
        return []
    out, y, m = [], int(start[:4]), int(start[5:])
    while f"{y}-{m:02d}" <= end and len(out) < 36:
        mo = f"{y}-{m:02d}"
        p = db.execute("SELECT gross, deduction, net FROM payslips WHERE employee_id = ? AND month = ? AND gross IS NOT NULL "
                       "ORDER BY id DESC", (eid, mo)).fetchone()
        out.append({"month": mo, "gross": p["gross"] if p else None, "deduction": p["deduction"] if p else None,
                    "net": p["net"] if p else None})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


@bp.route("/certs/new", methods=["POST"])
def cert_new():
    db = get_db()
    f = request.form
    eid = f.get("employee_id", type=int)
    kind = f.get("kind")
    emp = db.execute("SELECT * FROM employees WHERE id = ?", (eid,)).fetchone() if eid else None
    back = redirect(url_for("hr.certs"))
    if emp is None or kind not in CERT_KINDS:
        flash("직원과 증명서 종류를 골라 주세요.", "error")
        return back
    if kind in ("재직증명서", "영문 재직증명서", "근무확인서 (맞벌이 증빙)") and emp["leave_date"]:
        flash(f"{emp['name']} 님은 퇴사({emp['leave_date']})해서 {kind} 대신 경력증명서나 퇴직증명서를 발급해 주세요.", "error")
        return back
    if kind == "퇴직증명서" and not emp["leave_date"]:
        flash(f"{emp['name']} 님은 퇴사일이 없습니다. 직원 정보에서 퇴사일을 먼저 넣어 주세요.", "error")
        return back
    extra = {k: (f.get(k) or "").strip() for k in CERT_EXTRA}
    if kind in ABSENCE_CERTS:
        if not extra["abs_from"]:
            flash("휴직(휴가) 시작일을 넣어 주세요. ERP › 인사기록 › 휴직에 적어 두면 자동으로 채워집니다.", "error")
            return back
        extra["abs_type"] = ABSENCE_CERTS[kind] or extra["abs_type"] or "휴직"
    if kind == "급여(소득)증명서" and not (extra["pay_from"] and extra["pay_to"]):
        flash("급여증명서는 기간(시작 월·끝 월)을 골라 주세요.", "error")
        return back
    issued = f.get("d") or dt.date.today().isoformat()
    if not _d(issued):
        issued = dt.date.today().isoformat()
    y = issued[:4]
    n = db.execute("SELECT COUNT(*) FROM gw_records WHERE kind = 'cert' AND substr(d, 1, 4) = ? "
                   "AND title NOT IN (" + ",".join("?" * len(FORM_KINDS)) + ")", [y] + sorted(FORM_KINDS)).fetchone()[0] + 1
    snap = {k: emp[k] or "" for k in ("name", "rrn_front", "address", "dept", "position", "hire_date", "leave_date",
                                       "emp_type", "mobile")}
    snap["job"] = extra.pop("job") or emp["job"] or ""
    data = {"no": "" if kind in FORM_KINDS else f"제 {y}-{n:03d} 호", "purpose": (f.get("purpose") or "").strip(),
            "submit_to": (f.get("submit_to") or "").strip(), "emp": snap, **extra}
    if kind == "급여(소득)증명서":
        data["pay"] = pay_rows(db, eid, extra["pay_from"], extra["pay_to"])
    rid = save_record(db, "cert", {"employee_id": eid, "d": issued, "title": kind, "status": "", "amount": None}, data)
    db.commit()
    flash(f"{emp['name']} 님 {kind}" + (f"({data['no']})를 발급 대장에 적었습니다." if data["no"] else "를 만들었습니다.") +
          " 인쇄 창에서 인쇄하거나 PDF로 저장하세요.")
    return redirect(url_for("hr.certs", printed=rid))


@bp.route("/certs/<int:rid>/print")
def cert_print(rid):
    db = get_db()
    r = db.execute("SELECT * FROM gw_records WHERE id = ? AND kind = 'cert'", (rid,)).fetchone()
    if r is None:
        abort(404)
    from .views import _plate_path, _stamp_path
    rec = record_dict(r)
    co = get_settings(db)
    pay = rec.get("pay") or []
    total = {k: sum(p[k] or 0 for p in pay) for k in ("gross", "deduction", "net")}
    return render_template("erp_cert_print.html", rec=rec, e=rec.get("emp", {}), co=co, pay=pay, total=total,
                           is_form=rec["title"] in FORM_KINDS, ymd=_ymd,
                           has_stamp=os.path.exists(_stamp_path()), has_plate=os.path.exists(_plate_path()), tenure=_tenure_text(rec.get("emp", {}), rec["d"]))


def _ymd(text, en=False):
    d = _d(text)
    if not d:
        return text or ""
    if en:
        return d.strftime("%B %d, %Y").replace(" 0", " ")
    return f"{d.year}년 {d.month}월 {d.day}일"


def _tenure_text(e, issued):
    s = _d(e.get("hire_date"))
    t = _d(e.get("leave_date")) or _d(issued)
    if not s or not t or t < s:
        return ""
    months = (t.year - s.year) * 12 + t.month - s.month - (t.day < s.day)
    yy, mm = divmod(months, 12)
    return " ".join(p for p in (f"{yy}년" if yy else "", f"{mm}개월" if mm or not yy else "") if p)


@bp.route("/certs/delete", methods=["POST"])
def certs_delete():
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if ids:
        n = db.execute(f"DELETE FROM gw_records WHERE kind = 'cert' AND id IN ({','.join('?' * len(ids))})", ids).rowcount
        db.commit()
        flash(f"발급 대장에서 {n}건을 지웠습니다.")
    return redirect(url_for("hr.certs"))


# ---------- 원천징수영수증 ----------
WH_DEFAULTS = {
    "wh_subject": "[{회사명}] {년}년 귀속 근로소득 원천징수영수증",
    "wh_body": "{이름}님 안녕하세요.\n{년}년 귀속 근로소득 원천징수영수증을 첨부하여 보내드립니다.\n\n{회사명} 드림",
}


def _year():
    y = request.values.get("year", "")
    return int(y) if re.match(r"^\d{4}$", y) else dt.date.today().year - 1


@bp.route("/withholding")
def withholding():
    if not on("withholding"):
        flash("원천징수영수증 기능이 꺼져 있습니다.", "error")
        return redirect(url_for("gw.features"))
    db = get_db()
    year = _year()
    rows = db.execute("SELECT w.id, w.filename, w.mime, w.sent_at, w.sent_to, w.error, w.employee_id, w.uploaded_at, "
                      "e.name emp_name, e.email emp_email FROM withholding w LEFT JOIN employees e ON e.id = w.employee_id "
                      "WHERE w.year = ? ORDER BY e.name IS NULL, e.name", (year,)).fetchall()
    emps = gwm.employees_for_select(db)
    have = {r["employee_id"] for r in rows}
    # 그해에 다녔던 직원 중 아직 안 올린 사람
    missing = [e for e in db.execute("SELECT * FROM employees ORDER BY name")
               if e["id"] not in have and (not e["hire_date"] or e["hire_date"][:4] <= str(year))
               and (not e["leave_date"] or e["leave_date"][:4] >= str(year))]
    years = sorted({r[0] for r in db.execute("SELECT DISTINCT year FROM withholding")} | {year}, reverse=True)
    co = {**WH_DEFAULTS, **get_settings(db)}
    return render_template("erp_withholding.html", year=year, rows=rows, emps=emps, missing=missing, years=years, co=co,
                           ready=bool(co.get("mail_address") and co.get("mail_password")))


@bp.route("/withholding/upload", methods=["POST"])
def wh_upload():
    from .erp import IMAGE_TYPES, match_employee
    db = get_db()
    year = _year()
    emps = db.execute("SELECT id, name FROM employees").fetchall()
    added, unmatched, skipped = 0, 0, []
    for fs in request.files.getlist("files"):
        if not fs or not fs.filename:
            continue
        ext = os.path.splitext(fs.filename)[1].lower()
        data = fs.read()
        if ext not in IMAGE_TYPES or not data:
            skipped.append(fs.filename)
            continue
        eid = match_employee(fs.filename, emps)
        unmatched += eid is None
        db.execute("INSERT INTO withholding (year, employee_id, filename, mime, data) VALUES (?, ?, ?, ?, ?)",
                   (year, eid, os.path.basename(fs.filename), IMAGE_TYPES[ext], data))
        added += 1
    db.commit()
    if added:
        flash(f"{added}개 올렸습니다." + (f" {unmatched}개는 파일 이름으로 직원을 못 찾았습니다. 표에서 골라 주세요." if unmatched else ""),
              "error" if unmatched else "message")
    if skipped:
        flash("PDF나 그림 파일이 아니라서 뺀 파일: " + ", ".join(skipped), "error")
    return redirect(url_for("hr.withholding", year=year))


@bp.route("/withholding/<int:wid>/file")
def wh_file(wid):
    w = get_db().execute("SELECT * FROM withholding WHERE id = ?", (wid,)).fetchone()
    if w is None:
        abort(404)
    return Response(w["data"], mimetype=w["mime"],
                    headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(w['filename'])}"})


@bp.route("/withholding/<int:wid>/assign", methods=["POST"])
def wh_assign(wid):
    db = get_db()
    w = db.execute("SELECT year FROM withholding WHERE id = ?", (wid,)).fetchone()
    if w is None:
        abort(404)
    db.execute("UPDATE withholding SET employee_id = ? WHERE id = ?", (request.form.get("employee_id", type=int), wid))
    db.commit()
    return redirect(url_for("hr.withholding", year=w["year"]))


@bp.route("/withholding/delete", methods=["POST"])
def wh_delete():
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if ids:
        n = db.execute(f"DELETE FROM withholding WHERE id IN ({','.join('?' * len(ids))})", ids).rowcount
        db.commit()
        flash(f"{n}개를 지웠습니다.")
    return redirect(url_for("hr.withholding", year=_year()))


@bp.route("/withholding/template", methods=["POST"])
def wh_template():
    save_settings(get_db(), {k: request.form.get(k, "") for k in WH_DEFAULTS})
    flash("원천징수영수증 메일 양식을 저장했습니다.")
    return redirect(url_for("hr.withholding", year=_year()))


@bp.route("/withholding/send", methods=["POST"])
def wh_send():
    db = get_db()
    year = _year()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if not ids:
        flash("보낼 것을 체크해 주세요.", "error")
        return redirect(url_for("hr.withholding", year=year))
    co = {**WH_DEFAULTS, **get_settings(db)}
    ok, errors, skipped = [], [], 0
    for wid in ids:
        w = db.execute("SELECT * FROM withholding WHERE id = ?", (wid,)).fetchone()
        if w is None:
            continue
        if w["sent_at"] and not request.form.get("resend"):
            skipped += 1
            continue
        emp = db.execute("SELECT * FROM employees WHERE id = ?", (w["employee_id"],)).fetchone() if w["employee_id"] else None
        if emp is None or not (emp["email"] or "").strip():
            errors.append(f"{w['filename']}: 직원이 연결되지 않았거나 메일 주소가 없습니다.")
            continue
        values = {"회사명": co.get("company_name", ""), "이름": emp["name"], "년": str(w["year"])}
        ext = os.path.splitext(w["filename"])[1].lower() or ".pdf"
        try:
            mailer.send(co, emp["email"].strip(), mailer.fill(co["wh_subject"], values), mailer.fill(co["wh_body"], values),
                        [(f"{w['year']}년_원천징수영수증_{emp['name']}{ext}", w["data"], w["mime"])],
                        smtp_factory=current_app.config.get("SMTP_FACTORY"))
        except mailer.MailError as exc:
            db.execute("UPDATE withholding SET error = ? WHERE id = ?", (str(exc), wid))
            errors.append(f"{emp['name']}: {exc}")
            continue
        db.execute("UPDATE withholding SET sent_at = datetime('now', 'localtime'), sent_to = ?, error = '' WHERE id = ?",
                   (emp["email"].strip(), wid))
        ok.append(emp["name"])
    db.commit()
    if ok:
        flash(f"{len(ok)}명에게 보냈습니다: " + ", ".join(ok))
    if skipped:
        flash(f"이미 보낸 {skipped}개는 건너뛰었습니다.", "error")
    for e in errors:
        flash(e, "error")
    return redirect(url_for("hr.withholding", year=year))
