"""은행 거래내역 파일 불러오기와 입금-거래처 맞추기.

은행마다 파일 모양이 달라서, 위쪽 30줄 안에서 '거래일' 과 '입금(맡기신)' 이 들어간 머리글 줄을 찾아 읽는다.
지원 형식: .xlsx, .xls(진짜 엑셀 또는 HTML 표로 된 xls), .csv
"""
import csv
import datetime as dt
import hashlib
import io
import os
import re
import unicodedata
from html.parser import HTMLParser

import openpyxl


class BankImportError(Exception):
    pass


DATE_KEYS = ["거래일시", "거래일자", "거래일", "일자", "날짜", "거래 일시"]
DEPOSIT_KEYS = ["입금액", "입금", "맡기신금액", "맡기신", "입금(원)"]
WITHDRAW_KEYS = ["출금액", "출금", "찾으신금액", "찾으신", "지급", "출금(원)"]
BALANCE_KEYS = ["거래후잔액", "잔액"]
TIME_KEYS = ["거래시간", "시간"]
DESC_KEYS = ["적요", "내용", "기재내용", "거래내용", "입금자", "예금주", "보낸분", "받는분", "통장표시", "의뢰인", "메모", "비고"]


def _norm(v):
    # 전각 괄호 '（주）' 같은 문자를 일반 문자로 바꾸고 공백을 없앤다
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v or "")))


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self._row, self._cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _decode(raw):
    for enc in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_rows(path):
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw[:2] == b"PK":  # xlsx
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
        return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":  # 예전 xls
        import xlrd
        book = xlrd.open_workbook(file_contents=raw)
        sh = book.sheet_by_index(0)
        rows = []
        for r in range(sh.nrows):
            row = []
            for cidx in range(sh.ncols):
                cell = sh.cell(r, cidx)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                else:
                    row.append(cell.value)
            rows.append(row)
        return rows
    text = _decode(raw)
    if "<table" in text.lower():  # 은행 사이트가 주는 'HTML 표로 된 xls'
        p = _TableParser()
        p.feed(text)
        return p.rows
    if ext == ".csv" or "," in text.splitlines()[0] if text else False:
        return list(csv.reader(io.StringIO(text)))
    raise BankImportError("읽을 수 없는 파일입니다. 은행에서 엑셀(xlsx/xls) 또는 CSV로 내려받아 주세요.")


def _find(labels, keys, exclude=()):
    for key in keys:
        for i, lab in enumerate(labels):
            if key in lab and i not in exclude:
                return i
    return None


def _date(v):
    if isinstance(v, dt.datetime):
        return v.date().isoformat(), v.strftime("%H:%M:%S") if (v.hour or v.minute or v.second) else ""
    if isinstance(v, dt.date):
        return v.isoformat(), ""
    s = str(v or "").strip()
    m = re.match(r"(\d{4})[.\-/년 ]*(\d{1,2})[.\-/월 ]*(\d{1,2})\D*(\d{1,2}:\d{2}(?::\d{2})?)?", s)
    if not m:
        return None, ""
    y, mo, d, t = m.groups()
    try:
        return dt.date(int(y), int(mo), int(d)).isoformat(), t or ""
    except ValueError:
        return None, ""


def _amount(v):
    if v in (None, ""):
        return 0
    if isinstance(v, (int, float)):
        return int(round(v))
    s = re.sub(r"[^\d.\-]", "", str(v))
    try:
        return int(round(float(s))) if s not in ("", "-", ".") else 0
    except ValueError:
        return 0


def parse(path):
    rows = read_rows(path)
    header_idx = None
    for i, r in enumerate(rows[:30]):
        labels = [_norm(x) for x in r]
        if _find(labels, DATE_KEYS) is not None and _find(labels, DEPOSIT_KEYS) is not None:
            header_idx = i
            break
    if header_idx is None:
        raise BankImportError("'거래일'과 '입금(맡기신 금액)' 머리글을 찾지 못했습니다. 은행 거래내역 파일이 맞는지 확인해 주세요.")
    labels = [_norm(x) for x in rows[header_idx]]
    c_date = _find(labels, DATE_KEYS)
    c_dep = _find(labels, DEPOSIT_KEYS)
    c_wd = _find(labels, WITHDRAW_KEYS, exclude={c_dep})
    c_bal = _find(labels, BALANCE_KEYS)
    c_time = _find(labels, TIME_KEYS, exclude={c_date})
    used = {c_date, c_dep, c_wd, c_bal, c_time}
    c_desc = [i for i, lab in enumerate(labels) if i not in used and any(k in lab for k in DESC_KEYS)]

    out = []
    for r in rows[header_idx + 1:]:
        get = lambda i: r[i] if i is not None and i < len(r) else None  # noqa: E731
        date, time = _date(get(c_date))
        if not date:
            continue
        if c_time is not None and get(c_time):
            time = str(get(c_time)).strip()
        dep, wd = _amount(get(c_dep)), _amount(get(c_wd))
        if not dep and not wd:
            continue
        parts = []
        for i in c_desc:
            v = unicodedata.normalize("NFKC", str(get(i) or "")).strip()
            if v and v not in parts:
                parts.append(v)
        # 첫 칸(거래내용·적요)이 통장에 찍히는 입금자명, 나머지는 ' | ' 뒤에 붙인다
        desc = " | ".join(parts)
        bal = _amount(get(c_bal)) if get(c_bal) not in (None, "") else None
        out.append({"tx_date": date, "tx_time": time, "description": desc, "deposit": dep, "withdrawal": wd, "balance": bal})
    return out


def import_file(db, path, account, source_name=""):
    rows = parse(path)
    added = skipped = 0
    seen = {}
    for r in rows:
        key = "|".join(str(r[k]) for k in ("tx_date", "tx_time", "description", "deposit", "withdrawal", "balance"))
        # 같은 시각·금액의 거래가 한 파일에 여러 번 있을 수 있어 순번을 붙인다
        seen[key] = seen.get(key, 0) + 1
        uniq = hashlib.sha1(f"{account}|{key}|{seen[key]}".encode()).hexdigest()
        if db.execute("SELECT 1 FROM bank_transactions WHERE uniq = ?", (uniq,)).fetchone():
            skipped += 1
            continue
        db.execute(
            "INSERT INTO bank_transactions (account, tx_date, tx_time, description, deposit, withdrawal, balance, source_file, uniq) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (account, r["tx_date"], r["tx_time"], r["description"], r["deposit"], r["withdrawal"], r["balance"], source_name, uniq),
        )
        added += 1
    matched = auto_match(db)
    db.commit()
    return {"rows": len(rows), "added": added, "skipped": skipped, "matched": matched}


def client_keys(client):
    names = [client["name"]] + [x for x in re.split(r"[,\n]", client["payer_names"] or "")]
    return [_norm(n) for n in names if len(_norm(n)) >= 2]


def auto_match(db):
    """아직 거래처가 정해지지 않은 입금을 거래처 이름/입금자명으로 맞춘다. 가장 긴 이름이 겹치는 거래처를 고른다."""
    clients = db.execute("SELECT id, name, payer_names FROM clients").fetchall()
    keys = [(k, c["id"]) for c in clients for k in client_keys(c)]
    keys.sort(key=lambda x: -len(x[0]))
    n = 0
    for tx in db.execute("SELECT id, description FROM bank_transactions WHERE deposit > 0 AND match_type = ''").fetchall():
        desc = _norm(tx["description"])
        hit = next((cid for k, cid in keys if k in desc), None)
        if hit:
            db.execute("UPDATE bank_transactions SET client_id = ?, match_type = 'auto' WHERE id = ?", (hit, tx["id"]))
            n += 1
    return n
