"""작업일지 화면.

- work (/work): 직원용. 다른 PC에서 사내 네트워크로 접속하면 이 화면만 열린다 (장부·급여 등은 막힘).
- wl (/works/setup): 관리자용. 기준 목록(장비·호기·프로파일·원자재·원단 …) 관리, 원단 이름 정리, 직원 접속 설정.
"""
import datetime as dt
import json
import ipaddress
import os
import re
import socket
from urllib.parse import quote, urlsplit

import openpyxl
from flask import (Blueprint, Response, abort, current_app, flash, has_request_context, jsonify, redirect,
                   render_template, request, session, url_for)

from . import sheetform
from . import worklog as wlg
from .db import get_db, get_settings, save_settings

bp = Blueprint("work", __name__, url_prefix="/work")
admin = Blueprint("wl", __name__, url_prefix="/works/setup")

LOCAL_ADDRS = {"127.0.0.1", "::1", "localhost"}


def is_local():
    """이 PC(서버)에서 연 화면인가. 다른 PC에서 들어오면 작업일지 화면만 허용한다."""
    addr = request.remote_addr or ""
    if addr in LOCAL_ADDRS:
        return True
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def guard():
    """앱 전체 before_request: 다른 PC에서 온 요청은 작업일지(work.*)와 화면 꾸밈(static)만 통과."""
    if is_local():
        return None
    ep = request.endpoint or ""
    if ep.startswith("work.") or ep == "static":
        return None
    if ep == "main.home":
        return redirect(url_for("work.index"))
    abort(403)


def guard_worklog():
    """작업일지 전용 프로그램(서버 PC): 누구나 작업일지(work.*), 이 PC에서만 작업일지 설정(wl.*). 장부·ERP 는 없음."""
    ep = request.endpoint or ""
    if ep.startswith("work.") or ep == "static":
        return None
    if is_local():
        if ep.startswith("upd.") or (ep.startswith("wl.") and ep != "wl.folder" and not ep.startswith("wl.folder_")):
            return None
        return redirect(url_for("wl.lists"))
    return redirect(url_for("work.sheet"))


def _today():
    return dt.date.today().isoformat()


def _month():
    m = request.args.get("month", "")
    if len(m) == 7 and m[4] == "-":
        return m
    return _today()[:7] if m != "all" else "all"


def _employees(db):
    return [r["name"] for r in db.execute(
        "SELECT name FROM employees WHERE COALESCE(leave_date, '') = '' ORDER BY name")]


def _who():
    return session.get("work_who", "")


# ---------- 직원용 ----------

# 직원 이름 고르기 단계는 없앴다 (사용자 요청 2026-12-21): 작성자는 표 안에서 직접 적는다.
# /work/who 는 남겨 두지만 링크하지 않는다. 고르지 않으면 _who() 는 빈 값.


@bp.route("/who", methods=["GET", "POST"])
def who():
    db = get_db()
    names = _employees(db)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if name not in names:
            flash("목록에서 이름을 골라 주세요.", "error")
        else:
            session["work_who"] = name
            session.permanent = True
            nxt = request.form.get("next", "")
            return redirect(nxt if nxt.startswith("/work") else url_for("work.sheet"))
    return render_template("work_who.html", names=names, current=_who(), next=request.args.get("next", ""))


@bp.route("/")
def index():
    db = get_db()
    month = _month()
    q = request.args.get("q", "").strip()
    stage = request.args.get("stage", "")
    mine = request.args.get("mine", "")
    sf = sheetform.get_form(db)
    extra = sheetform.customs(sf)
    where, args = ["1 = 1"], []
    if month != "all" and not q:
        where.append("substr(w.work_date, 1, 7) = ?")
        args.append(month)
    if q:  # 리오더·예전 작업 찾기: 모든 달에서 찾는다
        where.append("(w.client_name LIKE ? OR w.job_name LIKE ? OR w.fabric LIKE ? OR w.order_qty LIKE ?"
                     + "".join(f" OR w.{c['f']} LIKE ?" for c in extra) + ")")
        args += [f"%{q}%"] * (4 + len(extra))
    if mine:
        where.append("(w.writer = ? OR w.print_writer = ? OR w.created_by = ? OR w.updated_by = ?)")
        args += [_who()] * 4
    rows = db.execute(
        f"""SELECT w.*, EXISTS (SELECT 1 FROM statement_lines l WHERE l.work_log_id = w.id) AS locked
            FROM work_logs w WHERE {' AND '.join(where)}
            ORDER BY w.work_date DESC, w.source_file != '{wlg.PROGRAM_SOURCE}', w.source_no DESC LIMIT 1000""",
        args).fetchall()
    works = [{**dict(r), "stage": wlg.stage(r)} for r in rows]
    counts = {s: sum(1 for w in works if w["stage"] == s) for s in ("접수", "인쇄 완료", "완료")}
    if stage:
        works = [w for w in works if w["stage"] == stage]
    months = [r[0] for r in db.execute(
        "SELECT DISTINCT substr(work_date, 1, 7) FROM work_logs WHERE work_date IS NOT NULL ORDER BY 1 DESC")]
    if _today()[:7] not in months:
        months.insert(0, _today()[:7])
    return render_template("work_list.html", works=works, month=month, months=months, q=q, stage=stage,
                           mine=mine, counts=counts, who=_who(), program=wlg.PROGRAM_SOURCE, form=sf)


def _form_values(form=None, row=None):
    """화면에 없는 칸(양식에서 뺀 열)은 이미 적힌 값을 그대로 둔다."""
    f = request.form
    v = {k: str(f.get(k, (row[k] if row is not None else "") or "")).strip() for k in wlg.WORK_FIELDS}
    if row is not None and "work_qty" not in f:
        v["work_qty"] = "" if row["work_qty"] is None else str(row["work_qty"])
    for k in ("work_date", "print_done", "press_done"):
        v[k] = v[k] or None
    try:
        v["work_qty"] = wlg.parse_qty(v["work_qty"])
    except ValueError:
        v["work_qty"] = None
    v["client_name"] = wlg.clean(v["client_name"])
    v["fabric"] = wlg.clean(v["fabric"])
    v["sample"] = bool(f.get("sample")) if sheetform.has(form, "sample") else bool(row is not None and row["sample"])
    return v


def _check(v, form=None):
    name = sheetform.labels(form)
    errors = sheetform.clean_values(form, v)
    if not v["work_date"]:
        errors.append(f"{name['work_date']}을(를) 넣어 주세요." if form else "일자를 넣어 주세요.")
    if not v["client_name"]:
        errors.append(f"{name['client_name']}을(를) 넣어 주세요." if form else "업체(원청)를 골라 주세요.")
    if not v["job_name"]:
        errors.append(f"{name['job_name']}을(를) 넣어 주세요." if form else "작업명을 넣어 주세요.")
    if request.form.get("work_qty", "").strip() and v["work_qty"] is None:
        errors.append(f"{name.get('work_qty', '작업량')}은(는) 숫자로 넣어 주세요 (예: 41.6)." if form else "작업량은 숫자로 넣어 주세요 (예: 41.6).")
    return errors


def _render_form(db, work, wid=None, readonly="", conflict=None):
    opts = wlg.add_used_values(db, wlg.options(db))
    fabric_owner = {r["value"]: r["client_name"] or "" for r in wlg.fabric_rows(db)}
    pending = {r["value"] for r in wlg.fabric_rows(db) if r["status"]}
    sf = sheetform.get_form(db)
    return render_template("work_form_simple.html" if sf else "work_form.html", form=sf, w=work, wid=wid, opts=opts, clients=_list_clients(db),
                           fabric_owner=fabric_owner, pending=pending, readonly=readonly, conflict=conflict,
                           who=_who(), employees=_list_people(db), today=_today())


def _list_people(db):
    """작성자 목록: 직원 + 작업 기록에 적힌 작성자 이름."""
    return wlg.used_names(db, _employees(db), ("writer", "print_writer"))


def _list_clients(db):
    """업체 목록: 거래처 + 작업 기록에 적힌 업체 이름."""
    base = [r["name"] for r in db.execute("SELECT name FROM clients ORDER BY name")]
    return wlg.used_names(db, base, ("client_name",))


@bp.route("/new", methods=["GET", "POST"])
@bp.route("/<int:wid>", methods=["GET", "POST"])
def form(wid=None):
    db = get_db()
    row = None
    if wid:
        row = db.execute("SELECT * FROM work_logs WHERE id = ?", (wid,)).fetchone()
        if row is None:
            abort(404)
    readonly = ""
    if row is not None and wlg.in_statement(db, wid):
        readonly = "거래명세서에 들어간 작업이라 여기서는 고칠 수 없습니다. 고칠 내용은 관리자에게 알려 주세요."
    elif row is not None and row["source_file"] != wlg.PROGRAM_SOURCE:
        readonly = f"예전 엑셀 작업일지({row['source_file']})에서 불러온 작업이라 보기만 됩니다."

    if request.method == "POST":
        if readonly:
            flash(readonly, "error")
            return redirect(url_for("work.form", wid=wid))
        sf = sheetform.get_form(db)
        v = _form_values(sf, row)
        errors = _check(v, sf)
        if row is not None and (request.form.get("updated_at") or "") != (row["updated_at"] or "") \
                and not request.form.get("force"):
            conflict = f"{row['updated_by'] or '다른 직원'}님이 {(row['updated_at'] or '')[11:16]}에 이 작업을 먼저 고쳤습니다. " \
                       "아래는 내가 넣은 내용입니다. 확인 후 다시 저장하면 내 내용으로 저장됩니다."
            return _render_form(db, {**dict(row), **v, "sample": 1 if v["sample"] else 0},
                                wid, conflict=conflict)
        if errors:
            for e in errors:
                flash(e, "error")
            base = dict(row) if row is not None else {}
            return _render_form(db, {**base, **v, "sample": 1 if v["sample"] else 0}, wid)
        if (v["work_qty"] is not None or v["print_done"] or v["equipment"]) and not v["print_writer"]:
            v["print_writer"] = _who()
        wid = wlg.save_work(db, v, wid, who=_who())
        flash("저장했습니다.")
        if request.form.get("again"):
            return redirect(url_for("work.form"))
        return redirect(url_for("work.index", month=(v["work_date"] or "")[:7]))

    if row is None:
        work = {f: "" for f in wlg.WORK_FIELDS}
        work.update(work_date=_today(), writer=_who(), temperature=wlg.DEFAULT_TEMPERATURE, unit="야드",
                    ledger_status="", sample=0, updated_at="", source_no="")
        sf = sheetform.get_form(db)
        if sf:  # 새 양식: 우리 회사 기본값(온도·야드) 대신
            work.update(temperature="", unit=sf.get("unit") or "")
        copy = request.args.get("copy", type=int)  # 리오더: 예전 작업을 복사해서 새로 쓴다
        if copy:
            src = db.execute("SELECT * FROM work_logs WHERE id = ?", (copy,)).fetchone()
            if src:
                for f in wlg.WORK_FIELDS:
                    if f not in ("work_date", "writer", "print_done", "press_done", "print_writer", "work_qty"):
                        work[f] = src[f] or ""
                work["note"] = (f"리오더 ({src['ledger_name']}) " + (src["note"] or "")).strip()
        return _render_form(db, work)
    return _render_form(db, dict(row), wid, readonly=readonly)


@bp.route("/<int:wid>/done/<part>", methods=["POST"])
def done(wid, part):
    """목록에서 [인쇄 완료]/[프레스 완료] 를 누르면 오늘 날짜로 표시한다."""
    db = get_db()
    row = db.execute("SELECT * FROM work_logs WHERE id = ?", (wid,)).fetchone()
    if row is None or part not in ("print", "press"):
        abort(404)
    if row["source_file"] != wlg.PROGRAM_SOURCE or wlg.in_statement(db, wid):
        flash("이 작업은 여기서 고칠 수 없습니다.", "error")
    else:
        col = f"{part}_done"
        extra = ", print_writer = COALESCE(NULLIF(print_writer, ''), :who)" if part == "print" else ""
        db.execute(f"UPDATE work_logs SET {col} = :d, updated_by = :who, updated_at = :t{extra} WHERE id = :id",
                   {"d": _today(), "who": _who(), "t": dt.datetime.now().isoformat(timespec="seconds"), "id": wid})
        db.commit()
    return redirect(request.referrer or url_for("work.index"))


@bp.route("/<int:wid>/delete", methods=["POST"])
def delete(wid):
    db = get_db()
    row = db.execute("SELECT * FROM work_logs WHERE id = ?", (wid,)).fetchone()
    if row is None:
        abort(404)
    if row["source_file"] != wlg.PROGRAM_SOURCE or wlg.in_statement(db, wid):
        flash("이 작업은 지울 수 없습니다 (거래명세서에 들어갔거나 예전 엑셀 작업).", "error")
        return redirect(url_for("work.form", wid=wid))
    db.execute("DELETE FROM work_logs WHERE id = ?", (wid,))
    db.commit()
    flash(f"작업 '{row['ledger_name']}' 을(를) 지웠습니다.")
    return redirect(url_for("work.index", month=(row["work_date"] or "")[:7]))


# ---------- 표(엑셀식) 입력 ----------

SHEET_FIELDS = wlg.WORK_FIELDS + ["sample"]


def _sheet_row(r, locked):
    d = {f: ("" if r[f] is None else r[f]) for f in wlg.WORK_FIELDS}
    if r["work_qty"] is not None:
        d["work_qty"] = "-" if r["work_qty"] == 0 else f"{r['work_qty']:g}"
    d.update(id=r["id"], source_no=r["source_no"], ledger_name=r["ledger_name"] or "", updated_at=r["updated_at"] or "",
             sample="샘플" if r["sample"] else "", locked=bool(locked), meta=_load_meta(r["sheet_meta"]))
    return d


_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_FX = re.compile(r"[=+]?[\d.,+\-*/() ×÷xX]{1,200}")
_ALIGN = re.compile(r"left|center|right")


def _load_meta(text):
    try:
        m = json.loads(text or "{}")
    except ValueError:
        return {}
    return m if isinstance(m, dict) else {}


def _clean_meta(m):
    """표 입력의 꾸밈 정보: fx(칸별 수식), bg/fg(칸별 또는 줄 전체 '_row' 의 바탕·글자 색), al(정렬)."""
    out = {}
    if not isinstance(m, dict):
        return ""
    keys = set(wlg.WORK_FIELDS) | {"sample"}
    for kind, ok in (("fx", _FX), ("bg", _COLOR), ("fg", _COLOR), ("al", _ALIGN)):
        part = m.get(kind)
        if not isinstance(part, dict):
            continue
        good = {k: v for k, v in part.items()
                if (k in keys or (kind != "fx" and k == "_row")) and isinstance(v, str) and ok.fullmatch(v)}
        if good:
            out[kind] = good
    return json.dumps(out, ensure_ascii=False) if out else ""


def _month_rows(db, month):
    rows = db.execute(
        """SELECT w.*, EXISTS (SELECT 1 FROM statement_lines l WHERE l.work_log_id = w.id) AS locked
           FROM work_logs w WHERE w.source_file = ? AND substr(w.work_date, 1, 7) = ?
           ORDER BY w.work_date, w.source_no""", (wlg.PROGRAM_SOURCE, month)).fetchall()
    return [_sheet_row(r, r["locked"]) for r in rows]


@bp.route("/sheet/rows")
def sheet_rows():
    """다른 사람이 저장·고친·지운 작업을 화면에 반영하려고 그 달 작업을 다시 읽는다."""
    month = _month()
    if month == "all":
        month = _today()[:7]
    return jsonify(rows=_month_rows(get_db(), month))


def _conflict(res, row):
    """같은 작업을 다른 사람이 먼저 저장했을 때: 그 사람이 저장한 내용을 같이 돌려줘서 화면에서 고르게 한다."""
    if row is None:
        res.update(ok=False, conflict=True, deleted=True, error="다른 사람이 지운 작업입니다.")
    else:
        by, at = row["updated_by"] or "다른 직원", (row["updated_at"] or "")[11:16]
        res.update(ok=False, conflict=True, theirs=_sheet_row(row, False), by=by, at=at,
                   error=f"{by}님이 {at}에 먼저 고쳤습니다.")


@bp.route("/sheet")
def sheet():
    """엑셀처럼 칸을 옮겨 다니며 바로 고치고, 여러 줄을 복사·붙여넣기하는 입력 화면."""
    db = get_db()
    month = _month()
    if month == "all":
        month = _today()[:7]
    rows = _month_rows(db, month)
    months = [r[0] for r in db.execute(
        "SELECT DISTINCT substr(work_date, 1, 7) FROM work_logs WHERE source_file = ? AND work_date IS NOT NULL "
        "ORDER BY 1 DESC", (wlg.PROGRAM_SOURCE,))]
    for m in (_today()[:7], month):
        if m not in months:
            months.insert(0, m)
    fabrics = wlg.fabric_rows(db)
    data = {
        "rows": rows,
        "opts": wlg.add_used_values(db, wlg.options(db)),
        "employees": _list_people(db),
        "clients": _list_clients(db),
        "owner": {f["value"]: f["client_name"] or "" for f in fabrics},
        "client_fabrics": wlg.client_fabrics(db),
        "pending": [f["value"] for f in fabrics if f["status"]],
        "who": _who(), "today": _today(), "month": month,
        "layout": get_layout(db, "sheet"), "align": get_align(db, "sheet"),
        "layoutUrl": url_for("work.layout_save", kind="sheet"),
        "form": sheetform.get_form(db),
    }
    return render_template("work_sheet.html", data=data, month=month, months=sorted(set(months), reverse=True),
                           who=_who())


# ---------- 표 모양(열 순서·너비·줄 높이)과 기본 글자 정렬: 모든 PC가 같이 쓴다 (사용자 요청 2026-12-22) ----------
TABLE_KINDS = ("sheet", "ship", "contacts")
ALIGN_CHOICES = (("", "기본 (글자 왼쪽·숫자 오른쪽)"), ("left", "왼쪽"), ("center", "가운데"), ("right", "오른쪽"))


def _json_setting(db, key):
    r = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    try:
        v = json.loads(r[0]) if r and r[0] else {}
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def _layout_key(db, kind):
    return sheetform.LAYOUT if kind == "sheet" and sheetform.get_form(db) else "layout_" + kind


def get_layout(db, kind):
    return _json_setting(db, _layout_key(db, kind))


def get_align(db, kind):
    return {k: v for k, v in _json_setting(db, "align_" + kind).items() if v in ("left", "center", "right")}


def _clean_layout(d):
    out = {}
    if isinstance(d.get("order"), list):
        out["order"] = [str(f)[:40] for f in d["order"][:60] if isinstance(f, str)]
    if isinstance(d.get("w"), dict):
        out["w"] = {str(k)[:40]: int(v) for k, v in list(d["w"].items())[:60]
                    if isinstance(v, (int, float)) and 30 <= v <= 800}
    if isinstance(d.get("rh"), (int, float)) and 18 <= d["rh"] <= 80:
        out["rh"] = int(d["rh"])
    return out


@bp.route("/layout/<kind>", methods=["POST"])
def layout_save(kind):
    """열을 옮기거나 너비·줄 높이를 바꾸면 서버에 적어 두고, 다른 PC도 다음에 열 때 같은 모양으로 연다. 빈 값 = 원래대로."""
    if kind not in TABLE_KINDS:
        abort(404)
    db = get_db()
    lay = _clean_layout(request.get_json(silent=True) or {})
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (_layout_key(db, kind), json.dumps(lay, ensure_ascii=False) if lay else ""))
    db.commit()
    return jsonify(ok=True)


@bp.route("/sheet/save", methods=["POST"])
def sheet_save():
    """바뀐 줄만 한꺼번에 저장. 줄마다 결과(새 id·No.·오류)를 돌려준다."""
    db = get_db()
    payload = request.get_json(silent=True) or {}
    month = payload.get("month") or _today()[:7]
    try:
        base = dt.date.fromisoformat(month + "-01")
    except ValueError:
        base = dt.date.today()
    sf = sheetform.get_form(db)
    results = []
    for item in payload.get("rows", []):
        key, wid = item.get("key"), item.get("id")
        raw = item.get("values") or {}
        res = {"key": key}
        try:
            row = None
            if wid:
                row = db.execute("SELECT * FROM work_logs WHERE id = ?", (wid,)).fetchone()
                if row is None or (item.get("updated_at") or "") != (row["updated_at"] or ""):
                    _conflict(res, row)
                    results.append(res)
                    continue
                if row["source_file"] != wlg.PROGRAM_SOURCE or wlg.in_statement(db, wid):
                    raise ValueError("거래명세서에 들어간 작업이라 고칠 수 없습니다.")
            # 표에 없는 칸(양식에서 뺀 열)은 보내지 않으므로, 이미 적힌 값을 그대로 둔다
            v = {f: wlg.clean(raw[f] if f in raw else row[f] if row is not None else "") for f in wlg.WORK_FIELDS}
            if "work_qty" not in raw and row is not None and row["work_qty"] is not None:
                v["work_qty"] = str(row["work_qty"])
            errs = sheetform.clean_values(sf, v, base)
            for f, label in (("work_date", "일자"), ("print_done", "인쇄 완료날짜"), ("press_done", "프레스 완료날짜")):
                if v[f]:
                    d = wlg.parse_date(v[f], base)
                    if d is None:
                        errs.append(f"{label} '{v[f]}' 을(를) 날짜로 읽지 못했습니다")
                    v[f] = d
                else:
                    v[f] = None
            try:
                v["work_qty"] = wlg.parse_qty(v["work_qty"])
            except ValueError:
                errs.append(f"작업량 '{raw.get('work_qty')}' 은(는) 숫자가 아닙니다")
            if not v["work_date"] and "work_date" not in " ".join(errs):
                errs.append("일자가 없습니다")
            if not v["client_name"]:
                errs.append("업체(원청)가 없습니다")
            if not v["job_name"]:
                errs.append("작업명이 없습니다")
            if errs:
                raise ValueError(", ".join(errs))
            v["writer"] = v["writer"] or _who()
            if (v["work_qty"] is not None or v["print_done"] or v["equipment"]) and not v["print_writer"]:
                v["print_writer"] = _who()
            v["sample"] = wlg.is_sample(raw["sample"]) if "sample" in raw else bool(row is not None and row["sample"])
            try:
                wid = wlg.save_work(db, v, wid, who=_who(), expect=(item.get("updated_at") or "") if wid else None)
            except wlg.Conflict:  # 확인한 뒤 저장하는 사이에 다른 사람이 저장함
                _conflict(res, db.execute("SELECT * FROM work_logs WHERE id = ?", (wid,)).fetchone())
                results.append(res)
                continue
            db.execute("UPDATE work_logs SET sheet_meta = ? WHERE id = ?", (_clean_meta(item.get("meta")), wid))
            db.commit()
            saved = db.execute("SELECT w.*, 0 AS locked FROM work_logs w WHERE id = ?", (wid,)).fetchone()
            res.update(ok=True, row=_sheet_row(saved, False))
        except ValueError as exc:
            res.update(ok=False, error=str(exc))
        results.append(res)
    return jsonify(results=results, pending=[f["value"] for f in wlg.fabric_rows(db) if f["status"]],
                   client_fabrics=wlg.client_fabrics(db))


@bp.route("/delete-many", methods=["POST"])
def delete_many():
    db = get_db()
    ids = [int(i) for i in (request.get_json(silent=True) or {}).get("ids", []) if str(i).isdigit()]
    done, skipped = [], 0
    for wid in ids:
        r = db.execute("SELECT source_file FROM work_logs WHERE id = ?", (wid,)).fetchone()
        if r is None or r["source_file"] != wlg.PROGRAM_SOURCE or wlg.in_statement(db, wid):
            skipped += 1
            continue
        db.execute("DELETE FROM work_logs WHERE id = ?", (wid,))
        done.append(wid)
    db.commit()
    return jsonify(deleted=done, skipped=skipped)


@bp.route("/excel")
def excel():
    db = get_db()
    month = _month()
    if month == "all":
        month = _today()[:7]
    rows = db.execute(
        "SELECT * FROM work_logs WHERE substr(work_date, 1, 7) = ? "
        f"ORDER BY work_date, source_file != '{wlg.PROGRAM_SOURCE}', source_no", (month,)).fetchall()
    sf = sheetform.get_form(db)
    data = wlg.export_form(rows, sf) if sf else wlg.export_excel(rows, f"({month[:4]}년 {int(month[5:])}월)")
    name = f"{month[:4]}년 {int(month[5:])}월 작업일지.xlsx"
    return Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


# ---------- 관리자: 기준 목록 ----------

def _badge_counts(db):
    """작업일지 설정 탭의 숫자: 확인 필요 원단, 거래처에 없는 업체 이름."""
    return {
        "pending_n": db.execute("SELECT COUNT(*) FROM work_options WHERE kind = 'fabric' AND status != ''").fetchone()[0],
        "client_n": db.execute("SELECT COUNT(DISTINCT client_name) FROM work_logs "
                               "WHERE client_id IS NULL AND client_name != ''").fetchone()[0],
    }


@admin.route("/", methods=["GET"])
def lists():
    db = get_db()
    rows = db.execute("SELECT * FROM work_options WHERE kind != 'fabric' ORDER BY kind, parent, sort_order, id")
    grouped = {}
    for r in rows:
        grouped.setdefault(r["kind"], {}).setdefault(r["parent"], []).append(r)
    unknown_clients = db.execute(
        """SELECT client_name, COUNT(*) AS n FROM work_logs
           WHERE client_id IS NULL AND client_name != '' GROUP BY client_name ORDER BY n DESC""").fetchall()
    fabrics = wlg.fabric_rows(db)
    return render_template(
        "wl_lists.html", grouped=grouped, kinds=wlg.KINDS, fabrics=fabrics,
        fabric_names=[f["value"] for f in fabrics if not f["status"]],
        unlisted=wlg.unlisted_fabrics(db), unknown_clients=unknown_clients,
        clients=db.execute("SELECT id, name FROM clients ORDER BY name").fetchall(),
        tab=request.args.get("tab", "fabric"), **_badge_counts(db))


def _back_to_lists(tab=None):
    """기준 목록에서 더하기·빼기·▲▼ 뒤에는 보던 탭으로 돌아간다 (앞 탭으로 튀지 않게)."""
    ref = request.referrer or ""
    path = urlsplit(ref).path if ref else ""
    if path == url_for("wl.lists") and (tab is None or "tab=" + tab in ref or (tab == "fabric" and "tab=" not in ref)):
        return ref
    return url_for("wl.lists", tab=tab or "fabric")


@admin.route("/option/add", methods=["POST"])
def option_add():
    db = get_db()
    kind = request.form.get("kind", "")
    parent = request.form.get("parent", "").strip()
    values = [v for v in request.form.get("value", "").replace(",", "\n").splitlines() if v.strip()]
    if kind == "fabric":
        cid = request.form.get("client_id", type=int)
        n = sum(wlg.add_option(db, kind, v, client_id=cid) for v in values)
    else:
        n = sum(wlg.add_option(db, kind, v, parent) for v in values)
    db.commit()
    flash(f"{wlg.KINDS.get(kind, kind)} {n}개를 더했습니다." if n else "이미 있는 이름이거나 빈 칸입니다.",
          None if n else "error")
    tab = "fabric" if kind == "fabric" else ("etc" if kind in ("unit", "press_machine") else "machine")
    return redirect(_back_to_lists(tab))


@admin.route("/option/<int:oid>/delete", methods=["POST"])
def option_delete(oid):
    db = get_db()
    r = db.execute("SELECT * FROM work_options WHERE id = ?", (oid,)).fetchone()
    if r:
        db.execute("DELETE FROM work_options WHERE id = ?", (oid,))
        if r["kind"] == "equipment":  # 장비를 빼면 그 장비의 호기·원자재·프로파일도 함께 뺀다
            db.execute("DELETE FROM work_options WHERE kind IN ('machine', 'material') AND parent = ?", (r["value"],))
            db.execute("DELETE FROM work_options WHERE kind = 'profile' AND parent LIKE ?", (r["value"] + wlg.SEP + "%",))
        elif r["kind"] == "machine":
            db.execute("DELETE FROM work_options WHERE kind = 'profile' AND parent = ?",
                       (r["parent"] + wlg.SEP + r["value"],))
        db.commit()
        flash(f"'{r['value']}' 을(를) 목록에서 뺐습니다. 이미 쓴 작업일지 기록은 그대로입니다.")
    return redirect(_back_to_lists())


@admin.route("/option/<int:oid>/move/<direction>", methods=["POST"])
def option_move(oid, direction):
    db = get_db()
    r = db.execute("SELECT * FROM work_options WHERE id = ?", (oid,)).fetchone()
    if r:
        sibs = [s["id"] for s in db.execute(
            "SELECT id FROM work_options WHERE kind = ? AND parent = ? ORDER BY sort_order, id", (r["kind"], r["parent"]))]
        i = sibs.index(oid)
        j = i - 1 if direction == "up" else i + 1
        if 0 <= j < len(sibs):
            sibs[i], sibs[j] = sibs[j], sibs[i]
            db.executemany("UPDATE work_options SET sort_order = ? WHERE id = ?", [(n, s) for n, s in enumerate(sibs, 1)])
            db.commit()
    return redirect(_back_to_lists())


@admin.route("/fabric/save", methods=["POST"])
def fabric_save():
    """원단 정리 한꺼번에: 이름 바꾸기·합치기, 주인 거래처, 확인 필요 → 확정, 예전 이름 연결."""
    db = get_db()
    f = request.form
    merged = confirmed = 0
    for oid in f.getlist("oid"):
        r = db.execute("SELECT * FROM work_options WHERE id = ?", (oid,)).fetchone()
        if r is None:
            continue
        cid = f.get(f"client_{oid}", type=int)
        db.execute("UPDATE work_options SET client_id = ? WHERE id = ?", (cid, oid))
        new = wlg.clean(f.get(f"name_{oid}", r["value"]))
        if new and new != r["value"]:
            wlg.merge_fabric(db, r["value"], new)
            db.execute("UPDATE work_options SET client_id = COALESCE(client_id, ?) WHERE kind = 'fabric' AND value = ?",
                       (cid, new))
            merged += 1
        elif r["status"] and f.get(f"ok_{oid}"):
            db.execute("UPDATE work_options SET status = '' WHERE id = ?", (oid,))
            confirmed += 1
    for i, old in enumerate(f.getlist("old")):
        new = wlg.clean(f.getlist("to")[i] if i < len(f.getlist("to")) else "")
        if new:
            merged += 1 if wlg.merge_fabric(db, old, new) else 0
            cid = wlg.client_id_for(db, f.getlist("old_client")[i]) if i < len(f.getlist("old_client")) else None
            if cid:
                db.execute("UPDATE work_options SET client_id = COALESCE(client_id, ?) WHERE kind = 'fabric' "
                           "AND value = ?", (cid, new))
    db.commit()
    flash(f"원단 정리를 저장했습니다. 합치기·이름 바꾸기 {merged}건, 확정 {confirmed}건.")
    return redirect(url_for("wl.lists", tab="fabric"))


@admin.route("/recover", methods=["GET", "POST"])
def recover():
    """백업에서 거래처 연결·원단 이름 정리 되살리기 (예전 버전에서 가져오기 때 되돌아간 것)."""
    from . import wlsync
    db = get_db()
    if request.method == "POST":
        picks = [tuple(v.split("\t", 2)) for v in request.form.getlist("pick") if v.count("\t") == 2]
        n = wlsync.recover_apply(db, picks)
        flash(f"{len(picks)}개 이름 정리를 되살렸습니다 (작업 {n}건). 앞으로는 가져와도 되돌아가지 않습니다.")
        return redirect(url_for("wl.lists", tab=request.form.get("back") or "client"))
    items = wlsync.recover_candidates(db, current_app.config["DATABASE"])
    return render_template("wl_recover.html", items=items, wl_tab=request.args.get("back", "client"),
                           back=request.args.get("back", "client"), **_badge_counts(db))


@admin.route("/client/link", methods=["POST"])
def client_link():
    """거래처에 없는 업체 이름(직원이 새로 쓴 것)을 기존 거래처로 연결하거나 새 거래처로 등록."""
    db = get_db()
    # 한 줄씩(name·target 하나) 또는 '고른 것 한 번에 연결'(여러 쌍, 사용자 요청 2026-12-22)
    pairs = [(n, t) for n, t in zip(request.form.getlist("name"), request.form.getlist("target")) if n and t]
    if not pairs:
        flash("거래처를 골라 주세요.", "error")
        return redirect(url_for("wl.lists", tab="client"))
    done = []
    for name, target in pairs:
        if target == "__new__":
            old = db.execute("SELECT id, name FROM clients WHERE name = ?", (name,)).fetchone()
            cid, new_name = (old["id"], old["name"]) if old else (
                db.execute("INSERT INTO clients (name) VALUES (?)", (name,)).lastrowid, name)
        else:
            r = db.execute("SELECT id, name FROM clients WHERE id = ?", (target,)).fetchone()
            if r is None:
                continue
            cid, new_name = r["id"], r["name"]
        wlg.set_alias(db, "client", name, new_name)  # 서버에서 다시 가져와도, 직원이 같은 이름으로 또 써도 이 거래처로
        n = db.execute("UPDATE work_logs SET client_id = ?, client_name = ? WHERE client_id IS NULL AND client_name = ?",
                       (cid, new_name, name)).rowcount
        done.append((name, new_name, n))
    db.commit()
    if len(done) == 1:
        name, new_name, n = done[0]
        flash(f"'{name}' 작업 {n}건을 거래처 '{new_name}' 에 연결했습니다.")
    elif done:
        flash(f"{len(done)}개 업체, 작업 {sum(d[2] for d in done)}건을 연결했습니다: "
              + ", ".join(f"{a} → {b}" for a, b, _ in done))
    else:
        flash("거래처를 골라 주세요.", "error")
    return redirect(url_for("wl.lists", tab="client"))


@admin.route("/import", methods=["POST"])
def import_options():
    """회사 작업일지 엑셀의 기준정보(이름 정의)에서 장비·호기·프로파일·원자재를 읽어 더한다."""
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith((".xlsx", ".xlsm")):
        flash("작업일지 엑셀(.xlsx)을 골라 주세요.", "error")
        return redirect(url_for("wl.lists", tab="machine"))
    try:
        wb = openpyxl.load_workbook(file, data_only=True)
        opts = wlg.options_from_workbook(wb)
    except Exception as exc:
        flash(f"엑셀을 읽지 못했습니다: {exc}", "error")
        return redirect(url_for("wl.lists", tab="machine"))
    db = get_db()
    n = wlg.save_options(db, opts)
    flash(f"엑셀 기준정보에서 새 항목 {n}개를 더했습니다 (이미 있는 것은 그대로).")
    return redirect(url_for("wl.lists", tab="machine"))


# ---------- 관리자: 직원 접속 ----------

def lan_ip():
    """사내 네트워크에서 이 PC 주소 (예: 192.168.0.12). 못 찾으면 ''."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # 실제로 보내지는 않고 경로만 정한다
            ip = s.getsockname()[0]
        return "" if ip.startswith("127.") else ip
    except OSError:
        return ""


def _port():
    return request.host.rsplit(":", 1)[1] if ":" in request.host else "80"


@admin.route("/access", methods=["GET", "POST"])
def access():
    db = get_db()
    if request.method == "POST":
        on = "1" if request.form.get("staff_access") else ""
        save_settings(db, {"staff_access": on})
        flash("저장했습니다. 프로그램을 껐다가 다시 켜야 적용됩니다." if on else
              "직원 접속을 껐습니다. 프로그램을 껐다가 다시 켜면 다른 PC에서 접속할 수 없습니다.")
        return redirect(url_for("wl.access"))
    ip = lan_ip()
    running_lan = current_app.config.get("LAN_HOST", False)
    code = connect_code(db, ip or socket.gethostname(), _port()) if current_app.config.get("WORKLOG_ONLY") else ""
    from . import firewall
    fw = firewall.last_result() if os.name == "nt" else None
    fw_blocked = firewall.blocked() if (request.args.get("fwcheck") or current_app.config.get("WORKLOG_ONLY")) else None
    return render_template("wl_access.html", on=get_settings(db).get("staff_access") == "1", ip=ip, code=code, fw=fw, fw_blocked=fw_blocked,
                           host=socket.gethostname(), port=_port(), running_lan=running_lan,
                           employees=_employees(db), **_badge_counts(db))


@admin.route("/firewall", methods=["POST"])
def firewall_fix():
    """다른 PC에서 접속이 안 될 때: 방화벽의 파이썬 차단 규칙을 지우고 허용 규칙을 만든다 (UAC 창에서 '예')."""
    from . import firewall
    if firewall.run_elevated():
        flash("관리자 권한 창이 뜨면 '예'를 눌러 주세요. 몇 초 뒤 이 화면을 새로 고치면 결과가 보입니다.")
    else:
        flash("방화벽 고치기를 시작하지 못했습니다. 문제 해결 탭의 안내대로 손으로 해 주세요.", "error")
    return redirect(url_for("wl.access"))


# 직원 PC 바로가기(작업일지.bat)는 켤 때마다 서버에서 최신 실행 스크립트를 받아 실행하는 짧은 파일이다.
# 그래서 실행 스크립트(브라우저 찾기·폴더 열기 등록 등)를 고쳐도 직원 PC 파일은 다시 받을 필요가 없다.
# 바로가기 모양 자체를 바꿔야 할 때만 LAUNCHER_VERSION 을 올리면, 옛 바로가기로 연 화면에 '새로 받기' 안내가 뜬다.
LAUNCHER_VERSION = 2


@bp.app_context_processor
def _launcher_ctx():
    # 창 아이콘: 서버 PC에서 연 화면 = 초록(서버), 관리자 PC = 남색, 다른 PC(직원) = 주황
    icon = "staff"
    if has_request_context() and is_local():
        icon = "server" if current_app.config.get("WORKLOG_ONLY") else "admin"
    return {"launcher_version": LAUNCHER_VERSION, "page_icon": icon}


def _bat_response(text, name):
    return Response(text.encode("ascii"), mimetype="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


def _launcher_stub(base):
    return "\r\n".join([
        "@echo off",
        "rem iClearBook worklog (staff). Gets the latest start script from the server PC and runs it.",
        f'set "S={base}"',
        'set "T=%TEMP%\\iclearbook_worklog_run.bat"',
        'del "%T%" 2>nul',
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "(New-Object Net.WebClient).DownloadFile(\'%S%/work/launcher-run.bat\',\'%T%\')" 2>nul',
        f'if exist "%T%" (call "%T%") else (start "" "%S%/work/?lv={LAUNCHER_VERSION}")',
        "",
    ])


_OPENER_LINES = [
    # 작업일지 표의 폴더 경로(\\서버\공유\...)를 눌러 탐색기로 열 수 있게 'iclearbook-open:' 을 이 PC에 등록한다.
    # 경로는 16진수로 넘어오고, 폴더일 때만 탐색기로 연다(파일 실행 안 함). 관리자 권한 필요 없음(HKCU).
    'set "D=%APPDATA%\\iClearBook"',
    'if not exist "%D%" mkdir "%D%"',
    'set "V=%D%\\openfolder.vbs"',
    '> "%V%" echo On Error Resume Next',
    '>> "%V%" echo Set a = WScript.Arguments',
    '>> "%V%" echo If a.Count = 0 Then WScript.Quit',
    '>> "%V%" echo u = Mid(a(0), InStr(a(0), ":") + 1)',
    '>> "%V%" echo p = ""',
    '>> "%V%" echo For k = 1 To Len(u) - 3 Step 4',
    '>> "%V%" echo p = p + ChrW(CLng("&H" + Mid(u, k, 4)))',
    '>> "%V%" echo Next',
    '>> "%V%" echo Set f = CreateObject("Scripting.FileSystemObject")',
    '>> "%V%" echo If f.FolderExists(p) Then CreateObject("Shell.Application").Explore p',
    'reg add "HKCU\\Software\\Classes\\iclearbook-open" /ve /d "URL:iClearBook folder" /f >nul',
    'reg add "HKCU\\Software\\Classes\\iclearbook-open" /v "URL Protocol" /d "" /f >nul',
    'reg add "HKCU\\Software\\Classes\\iclearbook-open\\shell\\open\\command" /ve /d "wscript.exe \\"%V%\\" \\"%%1\\"" /f >nul',
]


# 작업일지 = ChrW 로 적는다 (bat 파일은 영문만 써야 한국어 윈도우에서 안 깨짐)
_WORKLOG_NAME_VBS = 'ChrW(51089) ^& ChrW(50629) ^& ChrW(51068) ^& ChrW(51648)'

_ICON_LINES = [
    # 바탕화면에 '작업일지' 아이콘을 만든다. 아이콘은 검은 창 없이(start.vbs) 서버의 최신 실행 스크립트를 받아 연다.
    # 받은 파일(다운로드 폴더 등)을 한 번 실행하면 바탕화면 아이콘이 생기고, 예전 바탕화면 작업일지.bat 은 지운다.
    'powershell -NoProfile -ExecutionPolicy Bypass -Command "$w=New-Object Net.WebClient;'
    ' $w.DownloadFile(\'%S%/work/launcher\',\'%D%\\start.bat\');'
    ' $w.DownloadFile(\'%S%/static/icons/staff.ico\',\'%D%\\worklog-2.ico\')" 2>nul',
    'set "SV=%D%\\start.vbs"',
    '> "%SV%" echo Set sh = CreateObject("WScript.Shell")',
    '>> "%SV%" echo sh.Run "cmd /c set ICB_LNK=1&& call """ ^& sh.ExpandEnvironmentStrings("%%APPDATA%%") ^& "\\iClearBook\\start.bat""", 0, False',
    # 아이콘으로 켰어도 아이콘 그림이 바뀐 판(icon-2.txt 없음)이면 한 번 다시 만든다.
    # 윈도우는 같은 경로의 아이콘 그림을 기억하므로 그림을 바꿀 땐 파일 이름(worklog-2.ico)과 표시 파일 번호를 함께 올린다
    'if "%ICB_LNK%"=="1" if exist "%D%\\icon-2.txt" goto icon_done',
    'set "MK=%D%\\make_icon.vbs"',
    '> "%MK%" echo Set sh = CreateObject("WScript.Shell")',
    '>> "%MK%" echo Set fs = CreateObject("Scripting.FileSystemObject")',
    '>> "%MK%" echo a = sh.ExpandEnvironmentStrings("%%APPDATA%%") ^& "\\iClearBook\\"',
    '>> "%MK%" echo n = sh.SpecialFolders("Desktop") ^& "\\" ^& ' + _WORKLOG_NAME_VBS,
    '>> "%MK%" echo Set l = sh.CreateShortcut(n ^& ".lnk")',
    '>> "%MK%" echo l.TargetPath = sh.ExpandEnvironmentStrings("%%WINDIR%%") ^& "\\System32\\wscript.exe"',
    '>> "%MK%" echo l.Arguments = """" ^& a ^& "start.vbs"""',
    '>> "%MK%" echo l.IconLocation = a ^& "worklog-2.ico,0"',
    '>> "%MK%" echo l.Description = "iClearBook"',
    '>> "%MK%" echo l.Save',
    # 실행 중인 bat 을 바로 지우면 '배치 파일을 찾을 수 없음'이 뜨므로 몇 초 기다렸다 지운다
    '>> "%MK%" echo WScript.Sleep 4000',
    '>> "%MK%" echo If fs.FileExists(n ^& ".bat") Then fs.DeleteFile n ^& ".bat"',
    'start "" wscript.exe //nologo "%MK%"',
    '> "%D%\\icon-2.txt" echo ok',
    ':icon_done',
]


_TASKBAR_LINES = [
    # 작업 표시줄에 고정한 아이콘과 열린 창을 한 아이콘으로 묶는다: 창이 뜬 뒤 그 창의 앱 ID 를 바로가기에 적는다.
    # 한 번 되면 taskbar.txt 에 브라우저·주소를 적어 두고, 그게 바뀔 때만 다시 한다. 뒤에서 조용히 돈다(/b)
    'if not defined B goto taskbar_done',
    'set "TK=1#%B%#%URL%"',
    'set "TO="',
    'if exist "%D%\\taskbar.txt" set /p TO=<"%D%\\taskbar.txt"',
    'if "%TO%"=="%TK%" goto taskbar_done',
    'start "" /b powershell -NoProfile -STA -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command "'
    '(New-Object Net.WebClient).DownloadFile(\'%S%/static/taskbar.ps1\',\'%D%\\taskbar.ps1\');'
    ' & \'%D%\\taskbar.ps1\' -Url \'%URL%\' -Match \'iClearBook\\start.vbs\''
    ' -Mark \'%D%\\taskbar.txt\' -Key \'%TK%\'" >nul 2>nul',
    ':taskbar_done',
]


def _launcher_run(url):
    return "\r\n".join([
        "@echo off",
        "rem iClearBook worklog (staff). Run script sent by the server PC each time the shortcut starts.",
        f'set "URL={url}"',
        # 윈도우7 직원 PC도 되게: 크롬이나 엣지(둘 다 109까지 윈도우7 지원)를 찾아 앱 모드로, 없으면 기본 브라우저로.
        # 크롬 먼저: 엣지 앱 창은 작업 표시줄에 작업일지 아이콘 대신 엣지 아이콘이 나온다
        'set "B="',
        'for %%P in ("%ProgramFiles(x86)%\\Google\\Chrome\\Application\\chrome.exe" '
        '"%ProgramFiles%\\Google\\Chrome\\Application\\chrome.exe" '
        '"%LocalAppData%\\Google\\Chrome\\Application\\chrome.exe" '
        '"%ProgramFiles(x86)%\\Microsoft\\Edge\\Application\\msedge.exe" '
        '"%ProgramFiles%\\Microsoft\\Edge\\Application\\msedge.exe") do if not defined B if exist %%P set "B=%%~P"',
        *_OPENER_LINES,
        *_ICON_LINES,
        'if defined B (start "" "%B%" --app=%URL% --window-size=1400,900) else (start "" "%URL%")',
        *_TASKBAR_LINES,
        "",
    ])


@admin.route("/access/launcher")
def launcher():
    """직원 PC 바탕화면에 둘 바로가기 (작업일지.bat)."""
    ip = request.args.get("ip") or lan_ip()
    return _bat_response(_launcher_stub(f"http://{ip}:{_port()}"), "작업일지_설치.bat")


@bp.route("/launcher")
def launcher_stub():
    """직원 PC에서 바로 받는 설치 파일 (한 번 실행하면 바탕화면에 작업일지 아이콘이 생김)."""
    return _bat_response(_launcher_stub(f"http://{request.host}"), "작업일지_설치.bat")


@bp.route("/folder-opener.bat")
def folder_opener():
    """폴더 열기(📂)만 이 PC에 등록하는 파일. 등록한 뒤 C 드라이브를 열어 되는지 바로 보여 준다."""
    lines = ["@echo off", "rem iClearBook: register folder opener (iclearbook-open:) for this Windows user.",
             *_OPENER_LINES,
             'start "" "iclearbook-open:0043003a005c"',
             "echo.", "echo  Done. If the C: drive window opened, folder links in the worklog will work.",
             "echo  Restart Chrome once (close all Chrome windows) before using the folder icon.",
             "pause", ""]
    return _bat_response("\r\n".join(lines), "폴더열기_등록.bat")


@bp.route("/help")
def help_page():
    """문제 해결 (직원도 봄). 이 PC에서 열면 서버·관리자 PC 항목도 보인다."""
    return render_template("work_help.html", local=is_local())


def _align_cols():
    from .shipping import CONTACT_COLS, SHIP_COLS
    from .wlsync import LABELS
    sf = sheetform.get_form(get_db())
    if sf:
        sheet = [(c["f"], c["label"]) for c in sf["cols"]]
    else:
        sheet = [("folder", "작업 폴더")] + [(f, LABELS.get(f, f)) for f in list(wlg.WORK_FIELDS) + ["sample"]
                                           if f != "folder" and f not in sheetform.CUSTOM]
    return [("sheet", "표로 입력", sheet),
            ("ship", "택배 이력", [(c[0], c[1]) for c in SHIP_COLS]),
            ("contacts", "거래처 연락처", [(c[0], c[1]) for c in CONTACT_COLS])]


@admin.route("/align", methods=["GET", "POST"])
def align():
    """표 기본 글자 정렬: 표 전체(_all)와 칸마다. 오른쪽 클릭으로 칸·줄마다 정한 정렬이 먼저다."""
    db = get_db()
    tables = _align_cols()
    if request.method == "POST":
        for kind, _, cols in tables:
            d = {}
            for f in ["_all"] + [c[0] for c in cols]:
                v = request.form.get(f"{kind}:{f}", "")
                if v in ("left", "center", "right"):
                    d[f] = v
            db.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                       ("align_" + kind, json.dumps(d) if d else ""))
        db.commit()
        flash("표 기본 정렬을 저장했습니다. 직원 PC는 화면을 새로 열면 바뀝니다.")
        return redirect(url_for("wl.align"))
    return render_template("wl_align.html", tables=tables, choices=ALIGN_CHOICES,
                           current={k: get_align(db, k) for k in TABLE_KINDS},
                           layouts={k: bool(get_layout(db, k)) for k in TABLE_KINDS}, **_badge_counts(db))


@admin.route("/align/layout-reset/<kind>", methods=["POST"])
def layout_reset(kind):
    if kind in TABLE_KINDS:
        db = get_db()
        db.execute("DELETE FROM settings WHERE key = ?", (_layout_key(db, kind),))
        db.commit()
        flash("열 순서·너비를 원래대로 되돌렸습니다.")
    return redirect(url_for("wl.align"))


@admin.route("/help")
def help_tab():
    return render_template("wl_help.html", local=True, **_badge_counts(get_db()))


@bp.route("/alive")
def alive():
    """run.py 가 '이미 켜져 있나' 확인할 때 쓴다 (아이콘을 두 번 눌러도 하나만 켜지게)."""
    return Response("iclearbook " + ("worklog" if current_app.config.get("WORKLOG_ONLY") else "admin"),
                    mimetype="text/plain")


@bp.route("/win", methods=["POST"])
def win_event():
    """이 PC에서 연 화면이 열리고 닫힐 때 (창을 X 로 닫으면 프로그램도 끌지 묻기)."""
    if is_local() and not current_app.testing:
        from . import closewatch
        ev, _, pid = request.get_data(as_text=True).partition(" ")
        closewatch.page_event(pid.strip()[:40], ev, closewatch.make_ask(bool(current_app.config.get("WORKLOG_ONLY")),
                                                                         current_app.config["DATABASE"]))
    return ("", 204)


@admin.route("/quit", methods=["POST"])
def quit_server():
    """서버 PC 작업일지 프로그램 끄기 (검은 창 없이 켰을 때 끄는 방법)."""
    if not current_app.config.get("WORKLOG_ONLY"):
        abort(404)
    if not current_app.testing:
        import threading
        from . import tray
        threading.Timer(1.0, tray.exit_now).start()
    return render_template("wl_quit.html")


@bp.route("/launcher-run.bat")
def launcher_run():
    """바로가기가 켤 때마다 받아 실행하는 스크립트: 폴더 열기 등록 + 엣지·크롬 앱 창으로 작업일지 열기."""
    return _bat_response(_launcher_run(f"http://{request.host}/work/?lv={LAUNCHER_VERSION}"), "run.bat")


# ---------- 작업일지 전용 프로그램(서버 PC): 직원·거래처 이름 ----------

@admin.route("/names", methods=["GET", "POST"])
def names():
    """서버 PC 작업일지의 직원 이름·거래처 이름 목록 (관리자 PC의 ERP·장부와 따로 관리)."""
    db = get_db()
    if request.method == "POST":
        act, kind = request.form.get("act", ""), request.form.get("kind", "")
        name = wlg.clean(request.form.get("name", ""))
        table = {"emp": "employees", "client": "clients"}.get(kind)
        if table and name:
            if act == "add":
                if db.execute(f"SELECT 1 FROM {table} WHERE name = ?", (name,)).fetchone():
                    if table == "employees":
                        db.execute("UPDATE employees SET leave_date = '' WHERE name = ?", (name,))
                    flash(f"'{name}' 은(는) 이미 있습니다.")
                else:
                    db.execute(f"INSERT INTO {table} (name) VALUES (?)", (name,))
                    flash(f"'{name}' 을(를) 넣었습니다.")
            elif act == "leave" and table == "employees":
                db.execute("UPDATE employees SET leave_date = ? WHERE name = ?", (_today(), name))
                flash(f"'{name}' 을(를) 목록에서 뺐습니다 (쓴 작업일지는 그대로).")
            elif act == "delete" and table == "clients":
                used = db.execute("SELECT COUNT(*) FROM work_logs WHERE client_name = ?", (name,)).fetchone()[0]
                if used:
                    flash(f"'{name}' 은(는) 작업 {used}건에 쓰여 지울 수 없습니다.", "error")
                else:
                    db.execute("UPDATE work_options SET client_id = NULL WHERE client_id IN "
                               "(SELECT id FROM clients WHERE name = ?)", (name,))
                    db.execute("DELETE FROM clients WHERE name = ?", (name,))
                    flash(f"'{name}' 을(를) 지웠습니다.")
            db.commit()
        return redirect(url_for("wl.names"))
    clients = db.execute(
        """SELECT c.name, (SELECT COUNT(*) FROM work_logs w WHERE w.client_name = c.name) AS n
           FROM clients c ORDER BY c.name""").fetchall()
    return render_template("wl_names.html", employees=_employees(db), clients=clients, **_badge_counts(db))


# ---------- 서버 PC → 관리자 PC: 작업일지 파일 사본 (공유 폴더 없이 주소로 가져오기) ----------

def sync_key(db):
    """관리자 PC 연결 코드의 비밀 부분 (서버 PC가 처음 한 번 만들어 기억). 모르는 PC는 작업일지 파일을 받을 수 없다."""
    key = get_settings(db).get("sync_key", "")
    if not key:
        import secrets
        key = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))  # 헷갈리는 글자(O0I1) 뺌
        save_settings(db, {"sync_key": key})
    return key


def connect_code(db, ip, port):
    return f"ICB-{ip}-{port}-{sync_key(db)}"


def _sync_db_path():
    if not current_app.config.get("WORKLOG_ONLY"):
        abort(404)  # 서버 PC(작업일지 전용 프로그램)에서만
    if request.headers.get("X-ICB-Key", "") != sync_key(get_db()):
        abort(403)  # 연결 코드를 모르는 PC
    return current_app.config["DATABASE"]


@bp.route("/sync/stamp")
def sync_stamp():
    st = os.stat(_sync_db_path())
    return Response(f"{st.st_mtime_ns} {st.st_size}", mimetype="text/plain")


@bp.route("/sync/db")
def sync_db():
    """지금 작업일지 파일의 사본 (쓰는 중이어도 깨지지 않게 SQLite 백업으로 떠서 보낸다)."""
    import sqlite3
    import tempfile
    src = sqlite3.connect(_sync_db_path(), timeout=30)
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    with open(tmp, "rb") as f:
        data = f.read()
    os.remove(tmp)
    return Response(data, mimetype="application/octet-stream")


# ---------- 관리자 PC: 서버 폴더의 작업일지 가져오기 ----------

@admin.route("/folder", methods=["GET", "POST"])
def folder():
    from . import wlsync
    db = get_db()
    if request.method == "POST":
        path = request.form.get("folder", "").strip().strip('"')
        if wlsync.parse_code(path):
            path = wlsync.parse_code(path)
        elif wlsync.is_url(path):
            flash("서버 PC 주소만으로는 연결할 수 없습니다. 서버 PC 작업일지 설정 › 직원 PC 연결 탭의 "
                  "'관리자 PC 연결 코드'(ICB-로 시작)를 넣어 주세요.", "error")
            return redirect(url_for("wl.folder"))
        save_settings(db, {"worklog_folder": path, "worklog_auto": "1" if request.form.get("auto") else "0"})
        if wlsync.is_url(path):
            try:
                wlsync.remote_stamp(path)
                flash("저장했습니다. 서버 PC 작업일지 프로그램에 연결됐어요.")
            except Exception as exc:
                flash(f"서버 PC에 연결하지 못했습니다: {path} ({exc}). 서버 PC 작업일지 프로그램이 켜져 있는지, "
                      "주소(직원 PC 주소와 같음)가 맞는지 확인해 주세요.", "error")
        elif path and not os.path.isdir(path):
            flash(f"폴더를 찾을 수 없습니다: {path} (서버 PC 공유 폴더가 이 PC에서 열리는지 확인해 주세요)", "error")
        else:
            flash("저장했습니다.")
        return redirect(url_for("wl.folder"))
    st = get_settings(db)
    path = wlsync.folder_of(db)
    diff, error = None, ""
    exists = False
    if wlsync.is_url(path):
        try:
            wlsync.fetch(path)
            exists = True
        except Exception as exc:
            error = (f"서버 PC에 연결하지 못했습니다: {wlsync.server_base(path)} ({exc}). 서버 PC 작업일지 프로그램이 켜져 있는지, "
                     f"이 PC 브라우저에서 {wlsync.server_base(path)}/work/ 가 열리는지 확인해 주세요. "
                     "안 열리면 주소(숫자)가 직원 PC가 쓰는 주소와 같은지 보고, 다르면 코드의 숫자 부분을 직원 PC 주소로 바꿔 넣어 주세요.")
    else:
        exists = bool(path) and os.path.exists(wlsync.db_path(path))
    if exists and request.args.get("compare"):
        try:
            diff = wlsync.compare(db, path)
        except Exception as exc:  # 네트워크 폴더가 잠깐 안 열리는 경우 등
            error = f"작업일지 파일을 읽지 못했습니다: {exc}"
    mine_n = db.execute("SELECT COUNT(*) FROM work_logs WHERE source_file = ?", (wlg.PROGRAM_SOURCE,)).fetchone()[0]
    folder_n = 0
    if exists:
        try:
            src = wlsync.open_folder_ro(path)
            folder_n = src.execute("SELECT COUNT(*) FROM work_logs WHERE source_file = ?",
                                   (wlg.PROGRAM_SOURCE,)).fetchone()[0]
            src.close()
        except Exception as exc:
            error = error or f"작업일지 파일을 읽지 못했습니다: {exc}"
    return render_template("wl_folder.html", path=wlsync.to_code(path) if wlsync.is_url(path) else path,
                           exists=exists, is_url=wlsync.is_url(path),
                           dir_ok=bool(path) and not wlsync.is_url(path) and os.path.isdir(path),
                           diff=diff, error=error, labels={**wlsync.LABELS, "folder": "작업 폴더", **sheetform.labels(sheetform.get_form(db))}, file_name=wlsync.DB_FILE,
                           last=st.get("worklog_last_import", ""), mine_n=mine_n, folder_n=folder_n,
                           auto=wlsync.auto_on(db), auto_at=st.get("worklog_auto_at", ""),
                           auto_msg=st.get("worklog_auto_msg", ""), auto_err=st.get("worklog_auto_error", ""),
                           auto_blocked=int(st.get("worklog_auto_blocked") or 0), **_badge_counts(db))


@admin.route("/excel", methods=["GET", "POST"])
def excel():
    """서버 PC: 엑셀 작업일지(예: 이번 달 것)를 불러와 직원들이 이어서 쓰게 한다."""
    from . import excel_map, wlsync
    db = get_db()

    def done(result):
        added, skipped = result
        flash(f"불러왔습니다: 새 작업 {added}건" + (f", 이미 있어 건너뜀 {skipped}건" if skipped else ""))
        return redirect(url_for("wl.excel"))

    if request.args.get("f"):  # 다른 양식: 열 맞추기
        return excel_map.page(request.args["f"], "wl.excel", lambda works, *_: done(wlsync.add_rows(db, works)),
                              server=True, **_badge_counts(db))
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename:
            flash("엑셀 파일을 골라 주세요.", "error")
            return redirect(url_for("wl.excel"))
        return excel_map.receive(f, "wl.excel", lambda tmp: done(wlsync.import_excel(db, tmp)))
    return render_template("wl_excel.html", **_badge_counts(db))


@admin.route("/form", methods=["GET", "POST"])
def sheet_form():
    """작업일지 양식 새로 만들기: 열 이름·순서·하는 일."""
    from . import wlsync
    db = get_db()
    follows = not current_app.config.get("WORKLOG_ONLY") and bool(wlsync.folder_of(db))  # 서버 PC의 양식을 따라간다
    saved = sheetform.saved_form(db)
    now = sheetform.get_form(db)
    start = request.args.get("start", "")
    rows, unit = None, ""
    if request.method == "POST":
        if follows:
            flash("작업일지를 서버 PC에서 쓰고 있어, 양식도 서버 PC의 작업일지 설정에서 바꿔 주세요.", "error")
            return redirect(url_for("wl.sheet_form"))
        if request.form.get("act") in ("on", "off"):
            sheetform.turn(db, request.form["act"] == "on")
            flash("만들어 둔 양식을 다시 켰습니다." if request.form["act"] == "on" else
                  "원래 작업일지로 되돌렸습니다. 적어 둔 자료와 만든 양식은 남아 있습니다.")
            return redirect(url_for("wl.sheet_form"))
        rows = list(zip(request.form.getlist("label"), request.form.getlist("role"), request.form.getlist("slot")))
        unit = request.form.get("unit", "")
        errors = sheetform.save_form(db, rows, unit)
        if not errors:
            flash("양식을 저장했습니다. 작업일지 화면을 새로 열면 바뀝니다.")
            return redirect(url_for("wl.sheet_form"))
        for e in errors:
            flash(e, "error")
        rows = [{"label": a, "role": b, "slot": c} for a, b, c in rows]
    elif start in sheetform.STARTS:
        _, unit, cols = sheetform.STARTS[start]
        rows = [{"label": label, "role": r, "slot": ""} for r, label in cols]
    elif saved.get("cols"):
        unit = saved.get("unit", "")
        rows = [{"label": c["label"], "role": sheetform.role(c), "slot": c["f"] if c["f"] in sheetform.CUSTOM else ""}
                for c in saved["cols"]]
    return render_template("wl_form.html", rows=rows, unit=unit, units=sheetform.UNITS, roles=sheetform.ROLES,
                           starts=sheetform.STARTS, start=start, now=now, saved=saved, follows=follows,
                           **_badge_counts(db))


@admin.route("/folder/import", methods=["POST"])
def folder_import():
    from . import wlsync
    db = get_db()
    path = wlsync.folder_of(db)
    try:
        diff = wlsync.compare(db, path)
        n = wlsync.apply(db, diff)
    except Exception as exc:
        flash(f"가져오지 못했습니다: {exc}", "error")
        return redirect(url_for("wl.folder"))
    try:
        sh = wlsync.mirror_shipping(db, path)
    except Exception as exc:
        sh = None
        flash(f"택배·연락처는 가져오지 못했습니다: {exc}", "error")
    flash(f"가져왔습니다: 새 작업 {n['new']}건, 바뀐 작업 {n['changed']}건, 지워진 작업 {n['deleted']}건"
          + (f" (명세서에 들어가 그대로 둔 작업 {len(diff['blocked'])}건)" if diff["blocked"] else "")
          + (f" · 택배 {sh['ship']}줄, 거래처 연락처 {sh['contacts']}줄" if sh else ""))
    return redirect(url_for("wl.folder"))


@admin.route("/folder/seed", methods=["POST"])
def folder_seed():
    """처음 한 번: 이 PC의 작업일지와 직원·거래처 이름을 서버 폴더의 작업일지 파일로 옮긴다."""
    from . import wlsync
    db = get_db()
    path = wlsync.folder_of(db)
    if not path or not os.path.isdir(path):
        flash("먼저 서버 폴더 경로를 저장해 주세요.", "error")
        return redirect(url_for("wl.folder"))
    try:
        n = wlsync.seed_folder(db, path)
    except Exception as exc:
        flash(f"옮기지 못했습니다: {exc}", "error")
        return redirect(url_for("wl.folder"))
    flash(f"서버 폴더에 작업일지 파일을 준비했습니다. 직원·거래처 이름과 작업 {n}건을 옮겼습니다.")
    return redirect(url_for("wl.folder"))
