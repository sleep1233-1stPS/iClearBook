"""작업일지 서버 폴더 ↔ 관리자 장부 맞추기.

구성: 직원 PC 여러 대 → 서버 PC의 '작업일지 전용 프로그램'(run.py --worklog) → 서버 PC 폴더의 작업일지 파일.
관리자 PC는 그 파일을 공유 폴더 경로(\\서버PC\공유)로 읽거나, 서버 주소(http://IP:5100)로 사본을 받아 읽는다.
관리자 PC의 iClearBook 은 장부·ERP 를 갖고, 작업일지는
- 가져오기: 폴더의 작업일지 파일을 읽기 전용으로 열어, 이미 받은 것과 비교해 새로 생기거나 바뀌거나 지워진 것만 반영
- 관리자 PC는 폴더에 아무것도 보내지 않는다 (사용자 결정). 직원·거래처 목록은 작업일지 프로그램 설정에서 관리.
  처음 연결할 때만 관리자 PC의 작업일지·직원·거래처 이름을 폴더로 한 번 옮길 수 있다 (seed_folder)
"""
import datetime as dt
import os
import sqlite3

from . import sheetform
from . import worklog as wlg

DB_FILE = "iClearBook_작업일지.db"
COMPARE = list(wlg.WORK_FIELDS) + ["sample", "source_no"]
LABELS = {"work_date": "일자", "writer": "작성자", "client_name": "업체", "job_name": "작업명", "order_qty": "발주량",
          "print_writer": "프린트 작성자", "work_qty": "작업량", "unit": "단위", "equipment": "장비", "machine": "호기",
          "profile": "프로파일", "material": "원자재", "print_done": "인쇄 완료", "print_note": "프린트 특이사항",
          "fabric": "원단", "press_machine": "프레스 호기", "temperature": "온도", "speed": "속도",
          "press_done": "프레스 완료", "press_note": "프레스 특이사항", "note": "특이사항", "sample": "샘플",
          "source_no": "No."}


def ensure_table(db):
    db.execute("CREATE TABLE IF NOT EXISTS wl_imports (uid TEXT PRIMARY KEY, imported_at TEXT)")
    db.execute("UPDATE work_logs SET uid = lower(hex(randomblob(16))) WHERE uid IS NULL AND source_file = ?",
               (wlg.PROGRAM_SOURCE,))
    db.commit()


def folder_of(db):
    return (db.execute("SELECT value FROM settings WHERE key = 'worklog_folder'").fetchone() or [""])[0].strip()


# ---------- 서버 PC 주소로 가져오기 (사용자 요청 2026-12-21) ----------
# 서버 PC가 작업일지를 공유 폴더가 아니라 자기 PC 폴더에 둘 때: '폴더' 칸에 서버 PC의 연결 코드(ICB-IP-포트-비밀)를 넣으면
# 직원 PC처럼 사내 네트워크로 서버 작업일지 프로그램에서 파일 사본을 받아 와서(읽기만) 비교한다.

def is_url(folder):
    return str(folder or "").strip().lower().startswith(("http://", "https://"))


def parse_code(text):
    """서버 PC의 '관리자 PC 연결 코드' ICB-192.168.0.10-5100-K7Q2M9AB → 'http://192.168.0.10:5100#K7Q2M9AB'.
    설정에는 이 모양으로 저장한다 (# 뒤 = 연결 코드 비밀 부분, 요청 머리글로만 보냄). 코드가 아니면 ''."""
    import re
    m = re.fullmatch(r"\s*ICB-([A-Za-z0-9._\-]+?)-(\d{2,5})-([A-Za-z0-9]{6,32})\s*", str(text or ""))
    return f"http://{m.group(1)}:{m.group(2)}#{m.group(3).upper()}" if m else ""


def server_base(url):
    """http://192.168.0.10:5100/work/#KEY 처럼 넣어도 서버 주소만 남긴다."""
    from urllib.parse import urlsplit
    u = urlsplit(url.strip())
    return f"{u.scheme}://{u.netloc}"


def to_code(url):
    """저장된 'http://IP:포트#비밀' → 화면에 보일 연결 코드 ICB-IP-포트-비밀."""
    from urllib.parse import urlsplit
    u = urlsplit(url)
    return f"ICB-{u.hostname}-{u.port}-{_code_key(url)}"


def _code_key(url):
    return url.split("#", 1)[1] if "#" in url else ""


def _cache_dir():
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "iclearbook_worklog_cache")
    os.makedirs(d, exist_ok=True)
    return d


def _get(url, key="", timeout=15):
    import urllib.error
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 사내 주소는 프록시를 거치지 않게
    req = urllib.request.Request(url, headers={"X-ICB-Key": key})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise PermissionError("연결 코드가 맞지 않습니다. 서버 PC의 '관리자 PC 연결 코드'를 다시 넣어 주세요") from None
        if exc.code == 404:
            raise FileNotFoundError("서버 PC 작업일지 프로그램이 옛 버전입니다. 서버 PC를 먼저 업데이트해 주세요") from None
        raise


def remote_stamp(url):
    """서버 작업일지 파일이 바뀌었는지 보는 값 (바뀐 시각·크기)."""
    return _get(server_base(url) + "/work/sync/stamp", key=_code_key(url), timeout=8).decode().strip()


_FETCHED = {}


def fetch(url):
    """서버 작업일지 파일 사본을 받아 임시 폴더에 둔다 (바뀌었을 때만 새로 받음). 사본이 있는 폴더를 돌려준다."""
    base = server_base(url)
    stamp = remote_stamp(url)
    path = os.path.join(_cache_dir(), DB_FILE)
    if _FETCHED.get(base) != stamp or not os.path.exists(path):
        data = _get(base + "/work/sync/db", key=_code_key(url), timeout=120)
        if not data.startswith(b"SQLite format 3"):
            raise ValueError("서버에서 받은 파일이 작업일지 파일이 아닙니다")
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        _FETCHED[base] = stamp
    return _cache_dir()


def db_path(folder):
    if is_url(folder):
        return os.path.join(_cache_dir(), DB_FILE)
    return os.path.join(folder, DB_FILE)


def open_folder_ro(folder):
    """폴더의 작업일지 파일을 읽기 전용으로 연다 (없으면 None). 서버 주소면 사본을 받아서 연다."""
    if is_url(folder):
        fetch(folder)
    path = db_path(folder)
    if not folder or not os.path.exists(path):
        return None
    uri = "file:" + path.replace("\\", "/").replace("?", "%3f").replace("#", "%23") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def mirror_shipping(db, folder):
    """서버 작업일지의 택배 이력·거래처 연락처를 관리자 DB로 통째로 옮긴다 (관리자 PC는 보기만)."""
    from . import shipping
    src = open_folder_ro(folder)
    if src is None:
        return None
    try:
        sheetform.mirror(db, src)
        return shipping.mirror_from(db, src)
    finally:
        src.close()


def _norm(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:g}"
    return str(v).strip()


def _show(f, v):
    if f == "sample":
        return "샘플" if v else ""
    return _norm(v)


def _locked_ids(db):
    return {r[0] for r in db.execute("SELECT DISTINCT work_log_id FROM statement_lines WHERE work_log_id IS NOT NULL")}


def compare(db, folder):
    """폴더 작업일지와 관리자 장부의 작업일지를 비교한다."""
    ensure_table(db)
    src = open_folder_ro(folder)
    if src is None:
        raise FileNotFoundError(db_path(folder))
    try:
        theirs = {r["uid"]: dict(r) for r in src.execute(
            "SELECT * FROM work_logs WHERE source_file = ? AND uid IS NOT NULL", (wlg.PROGRAM_SOURCE,))}
    finally:
        src.close()
    for t in theirs.values():  # 서버 PC가 아직 옛 버전이라 없는 칸은 빈 값으로
        for f in COMPARE:
            t.setdefault(f, "")
        wlg.apply_aliases(db, t)  # 관리자가 연결한 거래처·정리한 원단 이름은 가져와도 되돌아가지 않게
    mine = {r["uid"]: dict(r) for r in db.execute(
        "SELECT * FROM work_logs WHERE source_file = ? AND uid IS NOT NULL", (wlg.PROGRAM_SOURCE,))}
    received = {r[0] for r in db.execute("SELECT uid FROM wl_imports")}
    locked = _locked_ids(db)
    out = {"new": [], "changed": [], "deleted": [], "blocked": [], "same": 0}
    for uid, t in sorted(theirs.items(), key=lambda kv: (kv[1]["work_date"] or "", kv[1]["source_no"])):
        m = mine.get(uid)
        if m is None:
            same = _same_work(db, t)
            if same is not None:  # 관리자 PC가 같은 엑셀을 예전에 불러온 작업: 새로 넣지 않고 하나로 합친다
                if same["id"] in locked:
                    out["blocked"].append({"uid": uid, "row": t, "diffs": [], "adopt": same["id"],
                                           "why": "엑셀로 이미 받아 명세서에 들어간 작업 (내용은 그대로, 연결만 함)"})
                else:
                    out["changed"].append({"uid": uid, "row": t, "diffs": [], "adopt": same["id"]})
                continue
            out["new"].append({"uid": uid, "row": t})
            continue
        diffs = [(f, _show(f, m[f]), _show(f, t[f])) for f in COMPARE if _norm(m[f]) != _norm(t[f])]
        if not diffs:
            out["same"] += 1
        elif m["id"] in locked:
            out["blocked"].append({"uid": uid, "row": t, "diffs": diffs, "why": "명세서에 들어간 작업이라 바꾸지 않음"})
        else:
            out["changed"].append({"uid": uid, "row": t, "diffs": diffs})
    for uid, m in mine.items():
        if uid in theirs or uid not in received:
            continue  # 폴더에서 받은 적 없는 작업(관리자 PC에서 직접 쓴 것)은 건드리지 않는다
        if m["id"] in locked:
            out["blocked"].append({"uid": uid, "row": m, "diffs": [], "why": "폴더에서 지워졌지만 명세서에 들어가 남겨 둠"})
        else:
            out["deleted"].append({"uid": uid, "row": m})
    return out


def apply(db, diff, who="관리자"):
    """compare() 결과대로 관리자 장부에 반영한다. 반영한 건수를 돌려준다."""
    ensure_table(db)
    now = dt.datetime.now().isoformat(timespec="seconds")
    n = {"new": 0, "changed": 0, "deleted": 0}
    for item in diff["new"] + diff["changed"]:
        t = item["row"]
        v = {f: t[f] for f in wlg.WORK_FIELDS}
        v["client_id"] = wlg.client_id_for(db, v["client_name"])
        v["ledger_name"] = wlg.ledger_name(v["work_date"], v["job_name"])
        v.update(sample=t["sample"] or 0, created_by=t["created_by"] or "", updated_by=t["updated_by"] or "",
                 updated_at=t["updated_at"])
        if item.get("adopt"):
            db.execute("UPDATE work_logs SET uid = ?, source_file = ?, source_no = ? WHERE id = ?",
                       (item["uid"], wlg.PROGRAM_SOURCE, wlg.next_no(db), item["adopt"]))
        row = db.execute("SELECT id FROM work_logs WHERE uid = ?", (item["uid"],)).fetchone()
        if row:
            no = t["source_no"]
            if db.execute("SELECT 1 FROM work_logs WHERE source_file = ? AND source_no = ? AND id != ?",
                          (wlg.PROGRAM_SOURCE, no, row["id"])).fetchone():
                no = None  # 번호가 겹치면 관리자 쪽 번호는 그대로
            if no is not None:
                v["source_no"] = no
            db.execute(f"UPDATE work_logs SET {', '.join(c + ' = :' + c for c in v)} WHERE id = :id",
                       {**v, "id": row["id"]})
            n["changed"] += 1
        else:
            no = t["source_no"]
            if db.execute("SELECT 1 FROM work_logs WHERE source_file = ? AND source_no = ?",
                          (wlg.PROGRAM_SOURCE, no)).fetchone():
                no = wlg.next_no(db)
            v.update(source_file=wlg.PROGRAM_SOURCE, source_no=no, uid=item["uid"])
            db.execute(f"INSERT INTO work_logs ({', '.join(v)}) VALUES ({', '.join(':' + c for c in v)})", v)
            n["new"] += 1
        db.execute("INSERT OR REPLACE INTO wl_imports (uid, imported_at) VALUES (?, ?)", (item["uid"], now))
    for item in diff["blocked"]:  # 명세서에 들어간 엑셀 작업: 내용은 그대로 두고 서버 작업과 연결만
        if item.get("adopt"):
            db.execute("UPDATE work_logs SET uid = ?, source_file = ?, source_no = ? WHERE id = ?",
                       (item["uid"], wlg.PROGRAM_SOURCE, wlg.next_no(db), item["adopt"]))
            db.execute("INSERT OR REPLACE INTO wl_imports (uid, imported_at) VALUES (?, ?)", (item["uid"], now))
    for item in diff["deleted"]:
        db.execute("DELETE FROM work_logs WHERE uid = ? AND source_file = ?", (item["uid"], wlg.PROGRAM_SOURCE))
        db.execute("DELETE FROM wl_imports WHERE uid = ?", (item["uid"],))
        n["deleted"] += 1
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('worklog_last_import', ?)", (now,))
    db.commit()
    return n


def seed_folder(db, folder):
    """처음 연결할 때 한 번: 직원·거래처 이름과 관리자 PC에서 이미 쓴 작업일지를 폴더 파일로 옮긴다. 옮긴 작업 건수."""
    from .db import get_settings, init_db
    ensure_table(db)
    path = db_path(folder)
    init_db(path)
    dst = sqlite3.connect(path, timeout=10)
    try:
        have_emp = {r[0] for r in dst.execute("SELECT name FROM employees")}
        for (n,) in db.execute("SELECT name FROM employees WHERE COALESCE(leave_date, '') = ''"):
            if n not in have_emp:
                dst.execute("INSERT INTO employees (name) VALUES (?)", (n,))  # 이름만 (급여·연락처 등은 옮기지 않음)
        form = get_settings(db).get(sheetform.KEY)
        if form:  # 새로 만든 양식도 함께 (폴더에 이미 있으면 그대로)
            dst.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (sheetform.KEY, form))
        have_cli = {r[0] for r in dst.execute("SELECT name FROM clients")}
        for (n,) in db.execute("SELECT name FROM clients"):
            if n not in have_cli:
                dst.execute("INSERT INTO clients (name) VALUES (?)", (n,))
        dst.commit()
        if dst.execute("SELECT COUNT(*) FROM work_logs WHERE source_file = ?", (wlg.PROGRAM_SOURCE,)).fetchone()[0]:
            return 0  # 폴더에 이미 작업일지가 있으면 옮기지 않는다
        rows = db.execute("SELECT * FROM work_logs WHERE source_file = ? AND uid IS NOT NULL",
                          (wlg.PROGRAM_SOURCE,)).fetchall()
        cols = [c for c in rows[0].keys() if c not in ("id", "client_id", "imported_at", "locked")] if rows else []
        for r in rows:
            dst.execute(f"INSERT INTO work_logs ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                        [r[c] for c in cols])
        dst.execute("UPDATE work_logs SET client_id = (SELECT id FROM clients c WHERE c.name = work_logs.client_name) "
                    "WHERE client_id IS NULL")
        dst.commit()
    finally:
        dst.close()
    now = dt.datetime.now().isoformat(timespec="seconds")
    db.executemany("INSERT OR REPLACE INTO wl_imports (uid, imported_at) VALUES (?, ?)",
                   [(r["uid"], now) for r in rows])
    db.commit()
    return len(rows)


# ---------- 자동 가져오기 (사용자 요청 2026-12-21) ----------
# 관리자 프로그램이 켜질 때 한 번, 켜져 있는 동안은 서버 파일이 바뀔 때마다 비교해서 바뀐 것만 가져온다.
# 명세서에 들어간 작업이 서버에서 바뀌거나 지워진 것은 지금처럼 바꾸지 않고 알림만 남긴다(worklog_auto_blocked).

AUTO_INTERVAL = 60  # 초: 서버 파일이 바뀌었는지 보는 간격


def auto_on(db):
    row = db.execute("SELECT value FROM settings WHERE key = 'worklog_auto'").fetchone()
    return not row or row[0] != "0"  # 기본 켜짐


def _file_stamp(folder):
    if is_url(folder):
        try:
            return remote_stamp(folder)
        except Exception:
            return None
    try:
        st = os.stat(db_path(folder))
        return (st.st_mtime, st.st_size)
    except OSError:
        return None


def auto_sync_once(db):
    """한 번 비교해서 바뀐 것만 반영한다. (반영 건수, 명세서 때문에 그대로 둔 건수) 또는 None(폴더 없음·꺼짐)."""
    folder = folder_of(db)
    if not folder or not auto_on(db):
        return None
    if is_url(folder):
        fetch(folder)  # 서버가 꺼져 있으면 오류 → auto_loop 가 기록하고 다음에 다시
    elif not os.path.exists(db_path(folder)):
        return None
    diff = compare(db, folder)
    n = {"new": 0, "changed": 0, "deleted": 0}
    if diff["new"] or diff["changed"] or diff["deleted"] or any(b.get("adopt") for b in diff["blocked"]):
        n = apply(db, diff, who="자동")
    real_blocked = [b for b in diff["blocked"] if not b.get("adopt")]
    now = dt.datetime.now().isoformat(timespec="seconds")
    msg = f"새 작업 {n['new']}건, 바뀐 작업 {n['changed']}건, 지워진 작업 {n['deleted']}건"
    sh = mirror_shipping(db, folder)
    if sh:
        msg += f", 택배 {sh['ship']}줄·연락처 {sh['contacts']}줄"
    for k, v in (("worklog_auto_at", now), ("worklog_auto_msg", msg),
                 ("worklog_auto_blocked", str(len(real_blocked))), ("worklog_auto_error", "")):
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
    db.commit()
    return n, len(real_blocked)


def auto_loop(database, interval=AUTO_INTERVAL, stop=None, first_delay=0):
    """백그라운드에서 계속 돈다 (run.py 가 관리자 프로그램일 때만 띄움).
    first_delay: 켜자마자 가져오면 첫 화면이 늦게 떠서 잠깐 기다렸다 시작한다."""
    import threading
    import time
    stop = stop or threading.Event()
    if first_delay and stop.wait(first_delay):
        return
    last = None
    while not stop.is_set():
        conn = None
        try:
            conn = sqlite3.connect(database, timeout=30)
            conn.row_factory = sqlite3.Row
            folder = folder_of(conn)
            stamp = _file_stamp(folder) if folder else None
            if stamp and stamp != last:
                if auto_sync_once(conn) is not None:
                    last = stamp
        except Exception as exc:  # 네트워크 폴더가 잠깐 안 열리는 등: 다음 번에 다시
            try:
                conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('worklog_auto_error', ?)",
                             (f"{dt.datetime.now():%m-%d %H:%M} {exc}",))
                conn.commit()
            except Exception:
                pass
        finally:
            if conn is not None:
                conn.close()
        stop.wait(interval)


# ---------- 서버 PC: 엑셀 작업일지 불러오기 (사용자 요청 2026-12-21) ----------
# 엑셀 작업일지(예: 26년 12월)를 서버 작업일지에 '프로그램' 작업으로 넣어 직원들이 이어서 쓰게 한다.
# uid 는 내용(일자·업체·작업명·발주량)으로 정해 같은 파일을 다시 불러와도 두 번 들어가지 않는다.
# 관리자 PC가 같은 엑셀을 예전에 따로 불러왔다면, 자동 가져오기 때 같은 작업을 찾아 하나로 합친다(apply 의 _adopt).

def _key(work_date, client_name, job_name, order_qty):
    return "|".join(_norm(v) for v in (work_date, client_name, job_name, order_qty))


def excel_uid(rec):
    import hashlib
    return "xl" + hashlib.sha1(_key(rec["work_date"], rec["client_name"], rec["job_name"],
                                    rec["order_qty"]).encode("utf-8")).hexdigest()[:30]


def import_excel(db, path):
    """엑셀 작업일지 → 서버 작업일지. (새로 넣은 건수, 이미 있어 건너뛴 건수)"""
    from .importer import read_worklog
    added = skipped = 0
    now = dt.datetime.now().isoformat(timespec="milliseconds")
    for rec in read_worklog(path):
        uid = excel_uid(rec)
        if db.execute("SELECT 1 FROM work_logs WHERE uid = ?", (uid,)).fetchone() or _same_work(db, rec, program=True):
            skipped += 1  # 이미 있음: 직원이 고친 내용을 덮어쓰지 않는다
            continue
        _insert_excel(db, rec, uid, now)
        added += 1
    db.commit()
    return added, skipped


def _insert_excel(db, rec, uid, now):
    v = wlg.apply_aliases(db, {f: rec.get(f) for f in wlg.WORK_FIELDS})
    v.update(client_id=wlg.client_id_for(db, v["client_name"]), ledger_name=wlg.ledger_name(v["work_date"], v["job_name"]),
             sample=0, source_file=wlg.PROGRAM_SOURCE, source_no=wlg.next_no(db), uid=uid,
             created_by="엑셀", updated_by="엑셀", updated_at=now)
    return db.execute(f"INSERT INTO work_logs ({', '.join(v)}) VALUES ({', '.join(':' + c for c in v)})", v).lastrowid


def add_rows(db, works):
    """열을 맞춰 읽은 다른 양식 엑셀(excel_map) → 서버 작업일지. (새로 넣은 건수, 이미 있어 건너뛴 건수)
    일자·업체·작업명·발주량이 같은 줄이 파일에 여러 개면(발주량 열이 없는 양식 등) 개수대로 다 넣는다."""
    added = skipped = 0
    now = dt.datetime.now().isoformat(timespec="milliseconds")
    seen, used = {}, set()
    for rec in works:
        base = excel_uid(rec)
        n = seen[base] = seen.get(base, 0) + 1
        uid = base if n == 1 else f"{base}-{n}"
        have = db.execute("SELECT id FROM work_logs WHERE uid = ?", (uid,)).fetchone()
        if have is None:
            now_rec = wlg.apply_aliases(db, dict(rec))
            have = next((r for r in db.execute(
                "SELECT id, order_qty FROM work_logs WHERE source_file = ? AND work_date IS ? AND client_name IS ? "
                "AND job_name IS ? AND COALESCE(uid, '') NOT LIKE ? ORDER BY id",
                (wlg.PROGRAM_SOURCE, rec["work_date"], now_rec["client_name"], rec["job_name"], base + "%")).fetchall()
                if r["id"] not in used and _norm(r["order_qty"]) == _norm(rec["order_qty"])), None)
        if have is not None:
            used.add(have["id"])
            skipped += 1
            continue
        used.add(_insert_excel(db, rec, uid, now))
        added += 1
    db.commit()
    return added, skipped


def _same_work(db, row, program=False):
    """일자·업체·작업명·발주량이 같은 작업 (program=False 면 폴더에서 받은 적 없는 엑셀 작업 중에서)."""
    cond = "source_file = ?" if program else "(uid IS NULL OR source_file != ?)"
    for r in db.execute(f"SELECT * FROM work_logs WHERE {cond} AND work_date IS ? AND client_name IS ? "
                        "AND job_name IS ?", (wlg.PROGRAM_SOURCE, row["work_date"], row["client_name"],
                                              row["job_name"])):
        if _norm(r["order_qty"]) == _norm(row["order_qty"]):
            return r
    return None


def recover_candidates(db, db_path, limit=15):
    """예전 버전은 서버에서 다시 가져올 때 관리자가 정리한 거래처 연결·원단 이름이 되돌아갔다 (2026-12-22 고침).
    최근 백업 파일들(업데이트 전 자동 백업 포함)과 지금 장부를 같은 작업(uid)끼리 비교해 되살릴 이름 바꾸기를 찾는다.
    [{kind, old, new, n, when}] (최신 백업 것이 우선)."""
    import tempfile
    import zipfile
    from . import backup as bk
    folders = [bk.read_options(db_path)["dir"], os.path.join(os.path.dirname(os.path.abspath(db_path)), "backup_update")]
    files = sorted({b["path"]: b for f in folders for b in bk.list_backups(f)}.values(),
                   key=lambda b: b["when"], reverse=True)[:limit]
    now = {r["uid"]: r for r in db.execute(
        "SELECT uid, client_name, client_id, fabric FROM work_logs WHERE uid IS NOT NULL")}
    listed = {r[0] for r in db.execute("SELECT value FROM work_options WHERE kind = 'fabric'")}
    have = {(r[0], r[1]) for r in db.execute("SELECT kind, old FROM name_alias")}
    found = {}
    for b in files:
        tmp = tempfile.mkdtemp(prefix="icb_recover_")
        try:
            with zipfile.ZipFile(b["path"]) as zf:
                zf.extract(bk.DB_NAME, tmp)
            old = sqlite3.connect(os.path.join(tmp, bk.DB_NAME))
            try:
                rows = old.execute("SELECT uid, client_name, client_id, fabric FROM work_logs WHERE uid IS NOT NULL").fetchall()
            finally:
                old.close()
        except (OSError, zipfile.BadZipFile, KeyError, sqlite3.Error):
            continue
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        for uid, cname, cid, fabric in rows:
            m = now.get(uid)
            if m is None:
                continue
            # 거래처: 지금은 연결 안 됨, 백업 때는 장부 거래처에 연결돼 있었음
            if cid and m["client_id"] is None and cname and m["client_name"] and cname != m["client_name"] \
                    and wlg.client_id_for(db, cname):
                k = ("client", m["client_name"])
                if k not in have:
                    found.setdefault(k, {"kind": "client", "old": m["client_name"], "new": cname, "n": 0,
                                         "when": b["when"]})
                    if found[k]["new"] == cname:
                        found[k]["n"] += 1
            # 원단: 지금 이름은 목록에 없고(정리 전 이름), 백업 때 이름은 목록에 있는 기준 이름
            if fabric and m["fabric"] and fabric != m["fabric"] and fabric in listed and m["fabric"] not in listed:
                k = ("fabric", m["fabric"])
                if k not in have:
                    found.setdefault(k, {"kind": "fabric", "old": m["fabric"], "new": fabric, "n": 0, "when": b["when"]})
                    if found[k]["new"] == fabric:
                        found[k]["n"] += 1
    return sorted(found.values(), key=lambda x: (x["kind"], x["old"]))


def recover_apply(db, picks):
    """picks = [(kind, old, new)] 를 기억하고 지금 장부에도 바로 적용한다. 바꾼 작업 수."""
    n = 0
    for kind, old, new in picks:
        if kind == "fabric":
            n += wlg.merge_fabric(db, old, new)
        elif kind == "client":
            cid = wlg.client_id_for(db, new)
            if cid is None:
                continue
            wlg.set_alias(db, "client", old, new)
            n += db.execute("UPDATE work_logs SET client_id = ?, client_name = ? WHERE client_id IS NULL "
                            "AND client_name = ?", (cid, new, old)).rowcount
    db.commit()
    return n
