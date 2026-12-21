"""GitHub 저장소에서 새 버전 코드를 받아 이 폴더에 덮어쓴다 (서버 PC·관리자 PC 공통).

- 저장소가 비공개면 '이 저장소 읽기만' 되는 토큰이 필요하고, 공개면 토큰 없이 된다.
- 토큰·지금 버전은 프로그램 폴더의 data/update.json 에 둔다 (장부 DB·백업·공유 폴더에는 넣지 않음).
- data/, rawdata/, .venv/ 는 절대 건드리지 않는다. 덮어쓰기 전에 장부를 백업한다.
- 코드가 바뀌면 run.py 의 자동 재시작이 새 코드로 다시 켠다. requirements.txt 가 바뀌면 부품을 설치한다.
"""
import io
import json
import os
import ssl
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import zipfile

REPO = "sleep1233-1stPS/iClearBook"
DEFAULT_BRANCH = "claude/project-thread-yixs3u"
API = "https://api.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = ("data/", "rawdata/", ".venv/", ".git/", ".github/")
_lock = threading.Lock()


class UpdateError(Exception):
    pass


def conf_path(root=None):
    return os.path.join(root or ROOT, "data", "update.json")


def load_conf(root=None):
    try:
        with open(conf_path(root), encoding="utf-8") as f:
            conf = json.load(f)
    except (OSError, ValueError):
        conf = {}
    conf.setdefault("token", "")
    conf.setdefault("branch", DEFAULT_BRANCH)
    conf.setdefault("sha", "")
    conf.setdefault("at", "")
    conf.setdefault("message", "")
    if not conf["sha"]:  # 묶음(zip)으로 처음 설치한 경우: 묶음을 만든 버전
        try:
            with open(os.path.join(root or ROOT, "iclearbook", "BUILD"), encoding="utf-8") as f:
                conf["sha"], conf["at"], conf["message"] = (f.read().split("\n") + ["", "", ""])[:3]
        except OSError:
            pass
    return conf


def save_conf(conf, root=None):
    path = conf_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(conf, f, ensure_ascii=False, indent=1)


CA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cacert.pem")  # certifi 의 인증서 묶음 (윈도우 7은 새 인증서가 없음)


def _context():
    ctx = ssl.create_default_context()
    try:
        ctx.load_verify_locations(cafile=CA_FILE)
    except (OSError, ssl.SSLError):
        pass
    return ctx


def _get(url, token, raw=False, timeout=30):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "iClearBook-updater",
        "X-GitHub-Api-Version": "2022-11-28"})
    if token:
        req.add_header("Authorization", "Bearer " + token.strip())
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_context()) as res:
            data = res.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404):
            hint = ("토큰이 틀렸거나 만료되었거나 이 저장소를 읽을 권한이 없습니다." if token else
                    "저장소가 비공개라 토큰이 필요합니다.")
            if exc.code == 403 and not token:
                hint = "GitHub 요청 한도에 걸렸거나 저장소가 비공개입니다. 잠시 뒤 다시 하거나 토큰을 넣어 주세요."
            raise UpdateError(f"GitHub 에서 받지 못했습니다 ({exc.code}). {hint}") from exc
        raise UpdateError(f"GitHub 에서 받지 못했습니다 ({exc.code}).") from exc
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if "CERTIFICATE" in str(reason).upper():
            raise UpdateError(f"보안 인증서를 확인하지 못했습니다. PC 날짜·시간이 맞는지 확인해 주세요. ({reason})") from exc
        raise UpdateError(f"GitHub 에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요. ({reason})") from exc
    return data if raw else json.loads(data.decode("utf-8"))


def check(conf, fetch=None):
    """원격 최신 버전과 그 사이 바뀐 내용(커밋 제목)을 알려 준다."""
    fetch = fetch or _get
    branch = conf.get("branch") or DEFAULT_BRANCH
    head = fetch(f"{API}/repos/{REPO}/commits/{urllib.request.quote(branch, safe='')}", conf.get("token"))
    sha = head["sha"]
    out = {"sha": sha, "date": head["commit"]["committer"]["date"][:16].replace("T", " "),
           "message": head["commit"]["message"].splitlines()[0], "new": sha != conf.get("sha"), "changes": []}
    if out["new"] and conf.get("sha"):
        try:
            cmp_ = fetch(f"{API}/repos/{REPO}/compare/{conf['sha']}...{sha}", conf.get("token"))
            out["changes"] = [c["commit"]["message"].splitlines()[0] for c in cmp_.get("commits", [])][::-1][:30]
        except UpdateError:
            pass
    elif out["new"]:
        out["changes"] = [out["message"]]
    return out


def _safe_rel(name):
    """zip 안 경로 → 프로그램 폴더 안 상대 경로 (맨 앞 '저장소-커밋/' 폴더는 뗌). 건너뛸 파일은 None."""
    parts = name.split("/", 1)
    if len(parts) < 2 or not parts[1] or name.endswith("/"):
        return None
    rel = parts[1]
    if rel.startswith(SKIP_DIRS) or ".." in rel.split("/") or rel.startswith("/") or ":" in rel:
        return None
    return rel


SERVER_SKIP = ("run.bat",)  # 서버 PC 묶음엔 관리자 프로그램 실행 파일을 두지 않는다
ADMIN_SKIP = ("run_worklog.bat",)


def apply_zip(data, root=None, skip=()):
    """받은 zip 을 덮어쓴다. 내용이 바뀐 파일 목록을 돌려준다. skip 에 든 파일은 받지 않는다."""
    root = root or ROOT
    changed = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            rel = _safe_rel(info.filename)
            if rel is None or rel in skip:
                continue
            new = zf.read(info)
            dest = os.path.join(root, *rel.split("/"))
            try:
                with open(dest, "rb") as f:
                    if f.read() == new:
                        continue
            except OSError:
                pass
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest + ".new", "wb") as f:
                f.write(new)
            changed.append(rel)
    # 다 받아 둔 뒤 한꺼번에 바꾼다. 파이썬 파일은 맨 나중에 (바뀌면 자동 재시작되므로)
    changed.sort(key=lambda p: p.endswith(".py"))
    for rel in changed:
        dest = os.path.join(root, *rel.split("/"))
        os.replace(dest + ".new", dest)
    return changed


def install_requirements(root=None):
    root = root or ROOT
    req = os.path.join(root, "requirements.txt")
    res = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", req],
                         capture_output=True, text=True, timeout=900)
    if res.returncode:
        raise UpdateError("새 부품 설치에 실패했습니다. 프로그램을 닫고 run.bat 을 다시 실행해 주세요.\n"
                          + (res.stderr or res.stdout)[-800:])


def update(db_path, conf=None, fetch=None, root=None, backup=None, pip=install_requirements, skip=()):
    """최신 코드를 받아 덮어쓴다. {'sha', 'changed', 'backup', 'pip'} 를 돌려준다."""
    if not _lock.acquire(blocking=False):
        raise UpdateError("이미 업데이트 중입니다.")
    try:
        fetch = fetch or _get
        conf = conf or load_conf(root)
        info = check(conf, fetch)
        data = fetch(f"{API}/repos/{REPO}/zipball/{info['sha']}", conf.get("token"), raw=True, timeout=120)
        try:
            zipfile.ZipFile(io.BytesIO(data)).testzip()
        except zipfile.BadZipFile as exc:
            raise UpdateError("받은 파일이 망가졌습니다. 다시 해 주세요.") from exc
        made = ""
        if backup is None:
            from . import backup as bk
            folder = os.path.join(root or ROOT, "data", "backup_update")
            made = bk.make_backup(db_path, folder=folder, keep=10, label="업데이트전")
        elif backup:
            made = backup(db_path)
        changed = apply_zip(data, root, skip)
        did_pip = False
        if "requirements.txt" in changed and pip:
            pip(root)
            did_pip = True
        conf.update(sha=info["sha"], message=info["message"], at=info["date"])
        save_conf(conf, root)
        return {"sha": info["sha"], "changed": changed, "backup": made, "pip": did_pip}
    finally:
        _lock.release()


LATEST = {}  # 켤 때 한 번 확인한 결과 (메뉴의 '새 버전' 표시용)


def check_in_background(root=None):
    def run():
        try:
            LATEST.update(check(load_conf(root)))
        except Exception as exc:  # 인터넷이 없거나 토큰이 없으면 조용히 넘어감
            LATEST.update(error=str(exc))
    threading.Thread(target=run, daemon=True).start()


def restart_later(worklog, root=None, delay=1.5):
    """업데이트가 끝나면 프로그램을 통째로 다시 켠다 (검은 창 없이 켠 경우에도 직접 끄고 켤 필요 없게).
    새 프로그램(pythonw, 검은 창 없음)을 바로 띄우되 4초 기다렸다 켜게 하고(ICLEARBOOK_WAIT), 지금 것은 응답을 보낸 뒤 꺼진다.
    다시 켤 땐 브라우저 창을 새로 열지 않는다(ICLEARBOOK_NO_BROWSER): 보던 화면이 스스로 새로 고친다.
    (처음엔 cmd → wscript 로 켰는데, 윈도우7에서 'Windows Script Host 실행 실패 - 저장소 부족' 오류가 나서 바꿈)"""
    import subprocess
    import sys
    import threading
    root = root or ROOT
    if os.name != "nt":
        return False
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    venv_pyw = os.path.join(root, ".venv", "Scripts", "pythonw.exe")
    exe = venv_pyw if os.path.exists(venv_pyw) else (pyw if os.path.exists(pyw) else exe)
    args = [exe, os.path.join(root, "run.py")] + (["--worklog"] if worklog else [])
    env = dict(os.environ, ICLEARBOOK_NO_BROWSER="1", ICLEARBOOK_WAIT="4")
    subprocess.Popen(args, cwd=root, env=env, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    from . import tray
    threading.Timer(delay, tray.exit_now).start()
    return True
