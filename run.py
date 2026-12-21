"""iClearBook 실행: 이 PC에서만 열리는 주소(http://127.0.0.1:5000)로 프로그램을 띄우고 브라우저를 연다.

설정 > 작업일지 직원 접속을 켜 두면 사내 네트워크의 다른 PC도 접속할 수 있다. 다른 PC에서는 작업일지 화면만 열린다.
"""
import os
import socket
import sqlite3
import threading

from iclearbook import backup, browser, create_app

HOST = "127.0.0.1"


ROOT = os.path.dirname(os.path.abspath(__file__))


def quiet_console():
    """바탕화면 아이콘(start_hidden.vbs → pythonw)으로 켜면 검은 창이 없다. 그때 출력은 data/run.log 에 남긴다."""
    import sys
    if sys.stdout is not None:
        return
    log = os.path.join(ROOT, "data", "run.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    try:
        if os.path.getsize(log) > 1_000_000:
            os.remove(log)
    except OSError:
        pass
    f = open(log, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f


def interactive():
    import sys
    return bool(sys.stdin) and sys.stdin.isatty()


def notify(msg, title="iClearBook"):
    """검은 창이 없으면 윈도우 알림 창으로, 있으면 글자로 알린다."""
    print(f"  {msg}")
    if os.name == "nt" and not interactive():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, title, 0x40)


def already_running(kind, start, tries=20):
    """이미 켜져 있는 iClearBook(같은 종류)의 포트. 아이콘을 두 번 눌러도 프로그램이 둘로 켜지지 않게 한다."""
    import urllib.request
    for port in range(start, start + tries):
        try:
            with urllib.request.urlopen(f"http://{HOST}:{port}/work/alive", timeout=0.5) as r:
                if r.read().decode() == f"iclearbook {kind}":
                    return port
        except Exception:
            continue
    return None


SHORTCUT_VERSION = "1"  # 아이콘 모양·바로가기 내용을 바꾸면 올린다 (한 번 더 만들어 덮어씀)


def make_desktop_shortcut(kind):
    """바탕화면에 아이콘 바로가기를 만든다(윈도우, 처음 한 번). 누르면 검은 창 없이 켜진다."""
    if os.name != "nt":
        return
    mark = os.path.join(ROOT, "data", f"shortcut_{kind}.txt")
    try:
        with open(mark, encoding="utf-8") as f:
            if f.read().strip() == SHORTCUT_VERSION:
                return
    except OSError:
        pass
    name, icon, arg = (("iClearBook 작업일지 서버", "server.ico", "--worklog") if kind == "worklog"
                       else ("iClearBook", "admin.ico", ""))
    import subprocess
    import tempfile
    vbs = "\r\n".join([
        'Set sh = CreateObject("WScript.Shell")',
        f'Set l = sh.CreateShortcut(sh.SpecialFolders("Desktop") & "\\{name}.lnk")',
        'l.TargetPath = sh.ExpandEnvironmentStrings("%WINDIR%") & "\\System32\\wscript.exe"',
        f'l.Arguments = """{os.path.join(ROOT, "start_hidden.vbs")}"" {arg}"',
        f'l.WorkingDirectory = "{ROOT}"',
        f'l.IconLocation = "{os.path.join(ROOT, "iclearbook", "static", "icons", icon)},0"',
        f'l.Description = "{name}"',
        "l.Save", ""])
    path = os.path.join(tempfile.gettempdir(), "iclearbook_shortcut.vbs")
    try:
        with open(path, "w", encoding="utf-16") as f:  # 한글 이름·경로가 깨지지 않게 유니코드 VBS
            f.write(vbs)
        subprocess.run(["cscript", "//nologo", path], check=True, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        os.makedirs(os.path.dirname(mark), exist_ok=True)
        with open(mark, "w", encoding="utf-8") as f:
            f.write(SHORTCUT_VERSION)
        print(f"  바탕화면에 '{name}' 아이콘을 만들었습니다. 다음부터는 그 아이콘으로 켜세요 (검은 창 없이 켜짐).")
    except Exception as exc:
        print(f"  [바탕화면 아이콘 만들기 실패] {exc}")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def free_port(start=5000, tries=20):
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex((HOST, port)) != 0:
                return port
    raise SystemExit("쓸 수 있는 포트를 찾지 못했습니다 (5000~5019 모두 사용 중).")


def staff_access_on(db_path):
    try:
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT value FROM settings WHERE key = 'staff_access'").fetchone()
        conn.close()
        return bool(row and row[0] == "1")
    except sqlite3.Error:
        return False


def backup_quietly(db_path, label=""):
    try:
        if backup.read_options(db_path)["on_exit"]:
            print(f"  백업: {backup.make_backup(db_path, label=label)}")
    except Exception as exc:  # 백업 실패로 프로그램이 멈추면 안 된다
        print(f"  [백업 실패] {exc}")


def backup_on_console_close(db_path):
    """윈도우에서 검은 실행 창을 닫거나 Ctrl+C 를 누를 때 백업한다 (판매박사처럼 끌 때 백업)."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    def handler(event):
        if event in (0, 1, 2, 5, 6):  # Ctrl+C, Ctrl+Break, 창 닫기, 로그오프, 시스템 종료
            backup_quietly(db_path)
        return False  # 원래대로 종료 계속

    backup_on_console_close.ref = handler_type(handler)  # 콜백이 지워지지 않게 붙잡아 둔다
    ctypes.windll.kernel32.SetConsoleCtrlHandler(backup_on_console_close.ref, True)


WORKLOG_CONF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "worklog_server.json")


def worklog_folder():
    """작업일지 전용 프로그램이 쓸 폴더 (처음 한 번 물어보고 data/worklog_server.json 에 기억)."""
    import json
    folder = ""
    try:
        with open(WORKLOG_CONF, encoding="utf-8") as f:
            folder = json.load(f).get("folder", "")
    except (OSError, ValueError):
        pass
    while not folder or not os.path.isdir(folder):
        if not interactive():  # 아이콘(검은 창 없음)으로 켰는데 폴더가 없음: 알리고 끝
            notify(f"작업일지 저장 폴더를 찾을 수 없습니다: {folder or '(아직 안 정함)'}\n\n"
                   "공유 폴더가 열리는지 확인하거나, 프로그램 폴더의 run_worklog.bat 으로 켜서 폴더를 다시 정해 주세요.")
            raise SystemExit(1)
        if folder:
            print(f"  폴더를 찾을 수 없습니다: {folder}")
        folder = input("  작업일지를 저장할 폴더 경로를 넣고 Enter (예: D:\\공유\\작업일지): ").strip().strip('"')
        if folder and not os.path.isdir(folder) and input("  없는 폴더입니다. 만들까요? (y/n): ").strip().lower() == "y":
            os.makedirs(folder, exist_ok=True)
    os.makedirs(os.path.dirname(WORKLOG_CONF), exist_ok=True)
    with open(WORKLOG_CONF, "w", encoding="utf-8") as f:
        json.dump({"folder": folder}, f, ensure_ascii=False)
    return folder


def worklog_daily_copy(db_path, folder, keep=30):
    """작업일지 파일을 하루 한 번 폴더 안 '백업' 폴더에 복사해 둔다 (최근 keep 개만)."""
    import datetime
    bdir = os.path.join(folder, "백업")
    os.makedirs(bdir, exist_ok=True)
    target = os.path.join(bdir, f"작업일지_{datetime.date.today():%Y%m%d}.db")
    if os.path.exists(target) or not os.path.exists(db_path):
        return
    src, dst = sqlite3.connect(db_path), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    old = sorted(f for f in os.listdir(bdir) if f.startswith("작업일지_") and f.endswith(".db"))
    for f in old[:-keep]:
        os.remove(os.path.join(bdir, f))


def run_worklog():
    """서버 PC용: 작업일지만 사내 네트워크에 연다. 장부·ERP 는 없음 (관리자 PC의 iClearBook 이 폴더에서 가져감)."""
    from iclearbook.wlsync import db_path
    folder = worklog_folder()
    app = create_app({"DATABASE": db_path(folder), "WORKLOG_ONLY": True, "WORKLOG_FOLDER": folder})
    app.config["LAN_HOST"] = True
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        port = int(os.environ["ICLEARBOOK_PORT"])
        from iclearbook import selfupdate
        selfupdate.check_in_background()  # 새 버전이 있으면 설정 화면 '업데이트' 탭에 표시
    else:
        try:
            worklog_daily_copy(app.config["DATABASE"], folder)
        except Exception as exc:
            print(f"  [작업일지 백업 실패] {exc}")
        running = already_running("worklog", 5100)
        if running:  # 이미 켜져 있음: 창만 연다
            browser.open_url(f"http://{HOST}:{running}/works/setup/")
            return
        port = free_port(5100)
        os.environ["ICLEARBOOK_PORT"] = str(port)
        from iclearbook.work_views import lan_ip
        url = f"http://{HOST}:{port}/works/setup/"
        print(f"\n  iClearBook 작업일지 서버가 실행 중입니다. 저장 폴더: {folder}")
        print(f"  직원 PC 주소: http://{lan_ip() or socket.gethostname()}:{port}/work/")
        print("  (윈도우 방화벽 허용 창이 뜨면 '개인 네트워크'에 체크하고 허용)")
        print("  끝내려면 이 창을 닫으세요. 이 창이 꺼져 있으면 직원들이 작업일지를 쓸 수 없습니다.\n")
        browser.ask_first_time(ask=interactive())
        browser.register_folder_opener()
        make_desktop_shortcut("worklog")
        threading.Timer(1.5, lambda: browser.open_url(url)).start()
    app.run(host="0.0.0.0", port=port, threaded=True, debug=False, use_reloader=True,
            exclude_patterns=["*.db", "*.db-journal", "*.db-wal", "*.db-shm"])


if __name__ == "__main__":
    import sys
    quiet_console()
    if "--worklog" in sys.argv:
        run_worklog()
        raise SystemExit
    app = create_app()
    lan = staff_access_on(app.config["DATABASE"])
    app.config["LAN_HOST"] = lan
    bind = "0.0.0.0" if lan else HOST  # 직원 접속을 켰을 때만 사내 네트워크에 연다
    # 코드 파일이 바뀌면 자동으로 다시 시작한다(reloader). 다시 시작된 쪽은 같은 포트를 쓰고 브라우저를 또 열지 않는다.
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        # 실제 프로그램이 돌아가는 쪽에서만 백업을 맡는다
        port = int(os.environ["ICLEARBOOK_PORT"])
        db_path = app.config["DATABASE"]
        backup_on_console_close(db_path)
        # 서버 폴더의 작업일지를 켤 때 한 번, 그 뒤로는 바뀔 때마다 자동으로 가져온다
        from iclearbook import wlsync
        threading.Thread(target=wlsync.auto_loop, args=(db_path,), daemon=True).start()
        from iclearbook import selfupdate
        selfupdate.check_in_background()  # 새 버전이 있으면 위 메뉴 '업데이트'에 표시
    else:
        running = already_running("admin", 5000)
        if running:  # 이미 켜져 있음: 창만 연다
            browser.open_url(f"http://{HOST}:{running}/")
            raise SystemExit
        # 켤 때 하루 한 번 백업 (PC를 그냥 꺼서 종료 백업을 못 한 경우 대비)
        db_path = app.config["DATABASE"]
        opts = backup.read_options(db_path)
        if opts["on_exit"] and not backup.has_backup_today(opts["dir"]):
            backup_quietly(db_path, label="시작")
        port = free_port()
        os.environ["ICLEARBOOK_PORT"] = str(port)
        url = f"http://{HOST}:{port}/"
        print(f"\n  iClearBook 이 실행 중입니다: {url}")
        print("  브라우저가 자동으로 열리지 않으면 위 주소를 브라우저 주소창에 넣으세요.")
        if lan:
            from iclearbook.work_views import lan_ip
            print(f"  직원 PC 작업일지 주소: http://{lan_ip() or socket.gethostname()}:{port}/work/")
            print("  (윈도우 방화벽 허용 창이 뜨면 '허용'을 눌러 주세요)")
        print("  끝내려면 이 창을 닫거나 화면 오른쪽 위 [종료]를 누르세요.\n")
        browser.ask_first_time(ask=interactive())
        browser.register_folder_opener()
        make_desktop_shortcut("admin")
        threading.Timer(1.5, lambda: browser.open_url(url)).start()
    app.run(host=bind, port=port, threaded=True, debug=False, use_reloader=True, exclude_patterns=["*.db", "*.db-journal"])
