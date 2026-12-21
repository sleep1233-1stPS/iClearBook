"""iClearBook 실행: 이 PC에서만 열리는 주소(http://127.0.0.1:5000)로 프로그램을 띄우고 브라우저를 연다.

설정 > 작업일지 직원 접속을 켜 두면 사내 네트워크의 다른 PC도 접속할 수 있다. 다른 PC에서는 작업일지 화면만 열린다.
"""
import os
import socket
import sqlite3
import threading

from iclearbook import backup, browser, create_app

HOST = "127.0.0.1"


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
        port = free_port(5100)
        os.environ["ICLEARBOOK_PORT"] = str(port)
        from iclearbook.work_views import lan_ip
        url = f"http://{HOST}:{port}/works/setup/"
        print(f"\n  iClearBook 작업일지 서버가 실행 중입니다. 저장 폴더: {folder}")
        print(f"  직원 PC 주소: http://{lan_ip() or socket.gethostname()}:{port}/work/")
        print("  (윈도우 방화벽 허용 창이 뜨면 '개인 네트워크'에 체크하고 허용)")
        print("  끝내려면 이 창을 닫으세요. 이 창이 꺼져 있으면 직원들이 작업일지를 쓸 수 없습니다.\n")
        browser.ask_first_time()
        browser.register_folder_opener()
        threading.Timer(1.5, lambda: browser.open_url(url)).start()
    app.run(host="0.0.0.0", port=port, threaded=True, debug=False, use_reloader=True,
            exclude_patterns=["*.db", "*.db-journal", "*.db-wal", "*.db-shm"])


if __name__ == "__main__":
    import sys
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
        print("  끝내려면 이 창을 닫으세요.\n")
        browser.ask_first_time()
        browser.register_folder_opener()
        threading.Timer(1.5, lambda: browser.open_url(url)).start()
    app.run(host=bind, port=port, threaded=True, debug=False, use_reloader=True, exclude_patterns=["*.db", "*.db-journal"])
