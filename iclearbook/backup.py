"""백업·복원 (판매박사처럼 끌 때 지정한 폴더에 백업 파일을 만든다).

백업 파일 하나(iClearBook_백업_YYYYMMDD_HHMMSS.zip)에 장부 DB(iclearbook.db)와 도장(인감) 이미지(stamp.png)·명판 이미지(nameplate.png)가 들어간다.
"""
import datetime as dt
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile

from . import db as dbmod

PREFIX = "iClearBook_백업_"
NAME_RE = re.compile(r"^iClearBook_백업_(\d{8})_(\d{6})(?:_(.+))?\.zip$")
DB_NAME = "iclearbook.db"
STAMP_NAME = "stamp.png"
IMAGE_NAMES = [STAMP_NAME, "nameplate.png"]  # 법인 인감, 명판
DEFAULT_KEEP = 30


class BackupError(Exception):
    pass


def default_dir(db_path):
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), "backup")


def read_options(db_path):
    """설정 표를 DB 파일에서 바로 읽는다 (요청 밖, 종료 순간에도 쓸 수 있게)."""
    opts = {}
    try:
        conn = sqlite3.connect(db_path)
        try:
            opts = {k: v for k, v in conn.execute(
                "SELECT key, value FROM settings WHERE key LIKE 'backup_%'")}
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    folder = (opts.get("backup_dir") or "").strip().strip('"') or default_dir(db_path)
    try:
        keep = max(1, int(opts.get("backup_keep") or DEFAULT_KEEP))
    except ValueError:
        keep = DEFAULT_KEEP
    return {"dir": folder, "keep": keep, "on_exit": opts.get("backup_on_exit", "1") != "0"}


def make_backup(db_path, folder=None, keep=None, label=""):
    """지금 장부를 백업 파일로 만든다. 만든 파일 경로를 돌려준다."""
    opts = read_options(db_path)
    folder = folder or opts["dir"]
    keep = keep or opts["keep"]
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"백업 폴더를 만들 수 없습니다: {folder} ({exc})") from exc
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"{PREFIX}{stamp}{'_' + label if label else ''}.zip"
    path = os.path.join(folder, name)
    n = 2
    while os.path.exists(path):
        path = os.path.join(folder, name.replace(".zip", f"_{n}.zip"))
        n += 1
    tmpdir = tempfile.mkdtemp(prefix="icb_backup_")
    try:
        snap = os.path.join(tmpdir, DB_NAME)
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)  # 쓰는 중이어도 안전하게 복사
        finally:
            dst.close()
            src.close()
        part = path + ".part"
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snap, DB_NAME)
            for name in IMAGE_NAMES:
                img = os.path.join(os.path.dirname(os.path.abspath(db_path)), name)
                if os.path.exists(img):
                    zf.write(img, name)
        os.replace(part, path)
    except OSError as exc:
        raise BackupError(f"백업 파일을 쓸 수 없습니다: {path} ({exc})") from exc
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    prune(folder, keep)
    return path


def list_backups(folder):
    """폴더 안의 백업 파일 (최신 순)."""
    out = []
    if not folder or not os.path.isdir(folder):
        return out
    for name in os.listdir(folder):
        m = NAME_RE.match(name)
        if not m:
            continue
        path = os.path.join(folder, name)
        when = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        out.append({"name": name, "path": path, "when": when, "label": m.group(3) or "",
                    "size": os.path.getsize(path)})
    out.sort(key=lambda b: b["name"], reverse=True)
    return out


def prune(folder, keep):
    """오래된 백업은 keep 개만 남기고 지운다. '복원전' 백업도 같이 센다."""
    for b in list_backups(folder)[keep:]:
        try:
            os.remove(b["path"])
        except OSError:
            pass


def has_backup_today(folder):
    today = dt.date.today()
    return any(b["when"].date() == today for b in list_backups(folder))


def _check_db(path):
    try:
        conn = sqlite3.connect(path)
        try:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise BackupError("iClearBook 백업 파일이 아니거나 손상되었습니다.") from exc
    if not ok or not {"clients", "settings", "statements"} <= tables:
        raise BackupError("iClearBook 백업 파일이 아니거나 손상되었습니다.")


def _fix_moved_paths(db_path):
    """다른 PC의 백업을 복원했을 때: 그 PC에만 있던 백업 폴더 경로는 비워서 이 PC 기본 폴더(data/backup)를 쓰게 한다."""
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'backup_dir'").fetchone()
        folder = (row[0] if row else "").strip().strip('"')
        if folder and not os.path.isdir(folder):
            conn.execute("UPDATE settings SET value = '' WHERE key = 'backup_dir'")
            conn.commit()
    finally:
        conn.close()


def restore(db_path, src_file):
    """백업 파일(.zip 또는 .db)로 장부를 되돌린다. 되돌리기 전 현재 장부를 '복원전' 백업으로 남긴다.

    돌려주는 값: 복원 전에 만든 안전 백업 경로.
    """
    tmpdir = tempfile.mkdtemp(prefix="icb_restore_")
    try:
        found = {}
        if zipfile.is_zipfile(src_file):
            with zipfile.ZipFile(src_file) as zf:
                names = zf.namelist()
                if DB_NAME not in names:
                    raise BackupError("백업 파일 안에 장부(iclearbook.db)가 없습니다.")
                zf.extract(DB_NAME, tmpdir)
                for name in IMAGE_NAMES:
                    if name in names:
                        zf.extract(name, tmpdir)
                        found[name] = os.path.join(tmpdir, name)
            new_db = os.path.join(tmpdir, DB_NAME)
        else:
            new_db = src_file
        _check_db(new_db)

        safety = make_backup(db_path, label="복원전")
        src = sqlite3.connect(new_db)
        dst = sqlite3.connect(db_path)
        try:
            src.backup(dst)  # 파일을 통째로 바꾸지 않고 내용만 덮어써서, 켜져 있는 프로그램에서도 안전
        finally:
            dst.close()
            src.close()
        dbmod.init_db(db_path)  # 예전 버전 백업이면 새로 생긴 칸을 채워 넣는다
        _fix_moved_paths(db_path)
        for name in IMAGE_NAMES:
            dst_img = os.path.join(os.path.dirname(os.path.abspath(db_path)), name)
            if name in found:
                shutil.copyfile(found[name], dst_img)
            elif zipfile.is_zipfile(src_file) and os.path.exists(dst_img):
                os.remove(dst_img)
        return safety
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
