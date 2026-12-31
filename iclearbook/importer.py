"""생산 작업일지 엑셀(시트 '생산 작업 이력')을 읽어 작업 목록으로 저장한다.

머리글 행은 'No.' 와 '업체(원청)' 이 있는 줄을 찾아 쓰므로, 위쪽 안내문 줄 수가
바뀌어도 읽을 수 있다. 같은 파일을 다시 불러오면 No. 기준으로 덮어쓴다.
"""
import datetime as dt
import os
import re

import openpyxl

from .sheetform import CUSTOM

SHEET_NAME = "생산 작업 이력"

# 머리글(공백·줄바꿈 제거) -> 저장 필드. 같은 머리글이 두 번 나오면 순서대로 배정.
HEADER_MAP = {
    "No.": ["source_no"],
    "일자": ["work_date"],
    "작성자": ["writer", "print_writer"],
    "업체(원청)": ["client_name"],
    "작업명": ["job_name"],
    "장부복사본": ["ledger_name"],
    "발주량": ["order_qty"],
    "작업량": ["work_qty"],
    "단위": ["unit"],
    "장비": ["equipment"],
    "호기": ["machine", "press_machine"],
    "프로파일": ["profile"],
    "원자재": ["material"],
    "인쇄완료날짜": ["print_done"],
    "프린트특이사항": ["print_note"],
    "원단": ["fabric"],
    "온도": ["temperature"],
    "속도": ["speed"],
    "프레스완료날짜": ["press_done"],
    "프레스특이사항": ["press_note"],
    "특이사항": ["note"],
}

FIELDS = [f for keys in HEADER_MAP.values() for f in keys] + ["ledger_status"] + CUSTOM
DATE_FIELDS = {"work_date", "print_done", "press_done"}


class ImportError_(Exception):
    """사용자에게 그대로 보여줄 불러오기 오류."""


def _norm(text):
    return re.sub(r"\s+", "", str(text or ""))


def _find_header(ws):
    for row in ws.iter_rows(min_row=1, max_row=30):
        labels = [_norm(c.value) for c in row]
        if "No." in labels and "업체(원청)" in labels:
            return row[0].row, labels
    raise ImportError_("'No.' 와 '업체(원청)' 머리글이 있는 줄을 찾지 못했습니다.")


def _column_map(labels):
    remaining = {k: list(v) for k, v in HEADER_MAP.items()}
    cols = {}
    for idx, label in enumerate(labels):
        if label.startswith("장부") and label != "장부복사본":
            cols["ledger_status"] = idx  # '장부 홍길동입력' 처럼 입력 담당자 이름이 붙는 열
        elif remaining.get(label):
            cols[remaining[label].pop(0)] = idx
    for required in ("source_no", "client_name", "job_name"):
        if required not in cols:
            raise ImportError_(f"필수 열이 없습니다: {required}")
    return cols


def _to_date(value):
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    return None


def _to_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _to_number(value):
    if value in (None, ""):
        return None
    if isinstance(value, str) and value.strip() in ("-", "–", "—"):  # 수량을 다른 줄에 합쳐 적은 줄 → 0 (명세서 중복 방지)
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_worklog(path):
    """엑셀에서 작업 행 목록(dict)을 읽는다. 업체와 작업명이 모두 빈 줄은 건너뛴다."""
    try:
        wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    except Exception as exc:  # 손상되었거나 엑셀이 아닌 파일
        raise ImportError_(f"엑셀 파일을 열 수 없습니다: {exc}") from exc
    if SHEET_NAME not in wb.sheetnames:
        raise ImportError_(f"'{SHEET_NAME}' 시트가 없습니다. 시트 목록: {', '.join(wb.sheetnames)}")
    ws = wb[SHEET_NAME]
    header_row, labels = _find_header(ws)
    cols = _column_map(labels)

    rows = []
    blank_streak = 0
    for cells in ws.iter_rows(min_row=header_row + 1, values_only=True):
        def get(field):
            idx = cols.get(field)
            return cells[idx] if idx is not None and idx < len(cells) else None

        client, job = _to_text(get("client_name")), _to_text(get("job_name"))
        if not client and not job:
            blank_streak += 1
            if blank_streak > 200:  # 서식만 남은 빈 줄이 끝없이 이어지는 경우
                break
            continue
        blank_streak = 0

        rec = {}
        for field in FIELDS:
            raw = get(field)
            if field in DATE_FIELDS:
                rec[field] = _to_date(raw)
            elif field == "work_qty":
                rec[field] = _to_number(raw)
            elif field == "source_no":
                num = _to_number(raw)
                rec[field] = int(num) if num is not None else None
            else:
                rec[field] = _to_text(raw)
        if rec["source_no"] is None:
            continue
        if not rec["ledger_name"] or rec["ledger_name"].startswith("1/0-"):
            rec["ledger_name"] = make_ledger_name(rec["work_date"], job)
        rows.append(rec)
    return rows


def make_ledger_name(work_date, job_name):
    """작업일지 '장부 복사본' 열과 같은 형식: 11/2-대보 캐디"""
    if work_date:
        d = dt.date.fromisoformat(work_date)
        return f"{d.month}/{d.day}-{job_name}"
    return job_name


def import_worklog(db, path, source_name=None):
    """작업일지를 DB에 저장하고 (새로 추가, 갱신, 새 거래처) 개수를 돌려준다."""
    return save_rows(db, read_worklog(path), source_name or os.path.basename(path), keep=CUSTOM)


def save_rows(db, rows, source, keep=()):
    """읽은 작업(FIELDS)을 (파일 이름, No.) 기준으로 넣거나 갱신한다. keep = 이미 있는 작업은 그대로 둘 칸."""
    added = updated = new_clients = 0
    for rec in rows:
        client_id = None
        if rec["client_name"]:
            found = db.execute("SELECT id FROM clients WHERE name = ?", (rec["client_name"],)).fetchone()
            if found:
                client_id = found["id"]
            else:
                client_id = db.execute(
                    "INSERT INTO clients (name) VALUES (?)", (rec["client_name"],)
                ).lastrowid
                new_clients += 1
        exists = db.execute(
            "SELECT id FROM work_logs WHERE source_file = ? AND source_no = ?",
            (source, rec["source_no"]),
        ).fetchone()
        values = {**{f: rec[f] for f in FIELDS}, "client_id": client_id, "source_file": source}
        cols = list(values)
        if exists:
            sets = ", ".join(f"{c} = :{c}" for c in cols if c not in keep)
            db.execute(f"UPDATE work_logs SET {sets} WHERE id = :id", {**values, "id": exists["id"]})
            updated += 1
        else:
            db.execute(
                f"INSERT INTO work_logs ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                values,
            )
            added += 1
    db.commit()
    return {"rows": len(rows), "added": added, "updated": updated, "new_clients": new_clients}
