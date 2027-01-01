"""iClearBook 실행: 이 PC에서만 열리는 주소(http://127.0.0.1:5000)로 프로그램을 띄우고 브라우저를 연다.

설정 > 작업일지 직원 접속을 켜 두면 사내 네트워크의 다른 PC도 접속할 수 있다. 다른 PC에서는 작업일지 화면만 열린다.
"""
import time as _time

_T0 = _time.time()  # 켜는 데 걸린 시간 기록용 (data/run.log)

import os  # noqa: E402
import socket
import sqlite3
import threading

from iclearbook import backup, browser, create_app  # noqa: E402

_T_IMPORT = _time.time()

HOST = "127.0.0.1"


ROOT = os.path.dirname(os.path.abspath(__file__))


def quiet_console():
    """바탕화면 아이콘(pythonw)으로 켜면 검은 창이 없다. 그때 출력은 data/run.log 에 남긴다."""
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


def already_running(kind, start, tries=20, timeout=0.5):
    """이미 켜져 있는 iClearBook(같은 종류)의 포트. 아이콘을 두 번 눌러도 프로그램이 둘로 켜지지 않게 한다."""
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port in range(start, start + tries):
        if not port_busy(port):
            continue  # 아무도 안 쓰는 번호는 물어볼 필요 없음
        try:
            with opener.open(f"http://{HOST}:{port}/work/alive", timeout=timeout if port == start else 0.5) as r:
                if r.read().decode() == f"iclearbook {kind}":
                    return port
        except Exception:
            continue
    return None


SHORTCUT_VERSION = "5"  # 아이콘 모양·바로가기 내용을 바꾸면 올린다 (한 번 더 만들어 덮어씀)


def _ps_quote(v):
    return "'" + str(v).replace("'", "''") + "'"


def shortcut_script(name, target, args, workdir, icon):
    """바탕화면 바로가기를 만드는 PowerShell 명령 (윈도우7 기본 PowerShell 2.0 에서도 됨)."""
    return "; ".join([
        "$ErrorActionPreference = 'Stop'",
        "$sh = New-Object -ComObject WScript.Shell",
        f"$l = $sh.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\\' + {_ps_quote(name)} + '.lnk')",
        f"$l.TargetPath = {_ps_quote(target)}",
        f"$l.Arguments = {_ps_quote(args)}",
        f"$l.WorkingDirectory = {_ps_quote(workdir)}",
        f"$l.IconLocation = {_ps_quote(icon + ',0')}",
        f"$l.Description = {_ps_quote(name)}",
        "$l.Save()",
    ])


def make_desktop_shortcut(kind):
    """바탕화면에 아이콘 바로가기를 만든다(윈도우, 판마다 한 번). 누르면 검은 창 없이 켜진다.
    윈도우 스크립트 호스트(wscript·cscript)는 쓰지 않는다: 윈도우7에서 업데이트 뒤 다시 켤 때
    'Windows Script Host 실행 실패 - 저장소 부족' 오류 창이 떴다. PowerShell 로 만들고, 실패해도 다시 시도하지 않는다
    (켤 때마다 오류가 나지 않게. 아이콘은 설정 화면 안내대로 손으로 만들 수 있음)."""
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
    import base64
    import subprocess
    import sys
    # 아이콘은 pythonw(검은 창 없는 파이썬)를 바로 켠다
    pyw = os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    # 윈도우는 아이콘 그림을 파일 경로로 기억해서, 같은 경로면 그림을 바꿔도 예전 그림이 남는다
    # → 판마다 다른 이름으로 복사해 그 파일을 가리킨다 (data/icons/server-5.ico 등)
    src = os.path.join(ROOT, "iclearbook", "static", "icons", icon)
    ico = os.path.join(ROOT, "data", "icons", f"{icon[:-4]}-{SHORTCUT_VERSION}.ico")
    try:
        import shutil
        os.makedirs(os.path.dirname(ico), exist_ok=True)
        shutil.copyfile(src, ico)
    except OSError:
        ico = src
    script = shortcut_script(name, pyw, f'"{os.path.join(ROOT, "run.py")}" {arg}'.strip(), ROOT, ico)
    try:
        os.makedirs(os.path.dirname(mark), exist_ok=True)
        with open(mark, "w", encoding="utf-8") as f:  # 먼저 적어 둔다: 실패해도 켤 때마다 다시 하지 않게
            f.write(SHORTCUT_VERSION)
        enc = base64.b64encode(script.encode("utf-16-le")).decode()  # 한글 이름·경로가 깨지지 않게
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-EncodedCommand", enc], check=True, timeout=60,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        print(f"  바탕화면에 '{name}' 아이콘을 만들었습니다. 다음부터는 그 아이콘으로 켜세요 (검은 창 없이 켜짐).")
    except Exception as exc:
        print(f"  [바탕화면 아이콘 만들기 실패] {exc}")


def link_taskbar(kind, url):
    """작업 표시줄에 고정한 아이콘과 거기서 열린 창이 한 아이콘으로 묶이게 한다 (윈도우, 크롬·엣지 단독 창일 때).
    창이 뜬 뒤 그 창의 앱 ID 를 읽어 바로가기에 적는다(static/taskbar.ps1). 한 번 되면 브라우저·주소가 바뀔 때만 다시 한다."""
    key = browser.load()
    if os.name != "nt" or key not in ("chrome", "edge"):
        return
    import subprocess
    mark = os.path.join(ROOT, "data", f"taskbar_{kind}.txt")
    want = f"{SHORTCUT_VERSION}#{key}#{url}"
    try:
        with open(mark, encoding="utf-8", errors="replace") as f:
            if f.read().strip() == want:
                return
    except OSError:
        pass
    try:
        subprocess.Popen(taskbar_args(kind, url, mark, want), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        print(f"  [작업 표시줄 아이콘 묶기 실패] {exc}")


def taskbar_args(kind, url, mark, key):
    """이 프로그램 폴더의 run.py 를 켜는 바로가기만 고친다 (서버용은 --worklog 가 붙은 것, 관리자용은 안 붙은 것)."""
    runpy = os.path.join(ROOT, "run.py")
    args = ["powershell", "-NoProfile", "-STA", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", os.path.join(ROOT, "iclearbook", "static", "taskbar.ps1"),
            "-Url", url, "-Mark", mark, "-Key", key]
    if kind == "worklog":
        return args + ["-Match", runpy, "-Need", "--worklog"]
    return args + ["-Match", runpy, "-NotMatch", "--worklog"]


def port_busy(port):
    """그 번호에서 누가 기다리고 있나. 먼저 잠깐 자리를 잡아 보고(빠름), 못 잡을 때만 실제로 붙어 본다.
    (윈도우는 빈 번호에 붙으면 거절당할 때까지 1초쯤 걸려서, 20개를 다 붙어 보면 켜는 데 한참 걸렸다)"""
    for addr in (HOST, "0.0.0.0"):  # 127.0.0.1 로만 연 관리자, 0.0.0.0 으로 연 서버 둘 다 찾도록
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((addr, port))
            except OSError:
                break
    else:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:  # 끝난 연결이 잠깐 남은 경우와 구분
        s.settimeout(2)
        return s.connect_ex((HOST, port)) == 0


def free_port(start=5000, tries=20):
    for port in range(start, start + tries):
        if not port_busy(port):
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


def to_unc(path):
    """네트워크 드라이브(Z: 등)는 \\\\PC\\공유 주소로 바꿔 기억한다.
    윈도우를 다시 켜면 연결 드라이브가 한동안 '연결 안 됨'이라 폴더를 못 찾는 일이 있어서."""
    if os.name != "nt" or len(path) < 2 or path[1] != ":":
        return path
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    size = ctypes.c_ulong(len(buf))
    try:
        if ctypes.windll.mpr.WNetGetConnectionW(path[:2], buf, ctypes.byref(size)) == 0 and buf.value:
            return buf.value.rstrip("\\") + path[2:]
    except Exception:
        pass
    return path


def pick_folder():
    """폴더 고르기 창 (검은 창에 경로를 붙여넣기 어려울 때)."""
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(title="작업일지를 저장할 폴더(공유 폴더)를 고르세요")
        root.destroy()
        return os.path.normpath(folder) if folder else ""
    except Exception as exc:
        print(f"  (폴더 고르기 창을 열 수 없습니다: {exc})")
        return ""


def worklog_folder(wait=120):
    """작업일지 전용 프로그램이 쓸 폴더 (처음 한 번 물어보고 data/worklog_server.json 에 기억).
    기억한 폴더가 안 보이면(윈도우를 막 켜서 공유 폴더가 아직 연결 안 됨) 먼저 기다리고, 그래도 없을 때만 묻는다."""
    import json
    import time
    folder = ""
    try:
        with open(WORKLOG_CONF, encoding="utf-8") as f:
            folder = json.load(f).get("folder", "")
    except (OSError, ValueError):
        pass
    if folder and not os.path.isdir(folder):
        print(f"  작업일지 폴더가 아직 안 보입니다. 연결될 때까지 기다립니다 (최대 {wait // 60}분): {folder}")
        end = time.time() + wait
        while time.time() < end and not os.path.isdir(folder):
            time.sleep(3)
    while not folder or not os.path.isdir(folder):
        if not interactive():  # 아이콘(검은 창 없음)으로 켰는데 폴더가 없음: 알리고 끝
            notify(f"작업일지 저장 폴더를 찾을 수 없습니다: {folder or '(아직 안 정함)'}\n\n"
                   "공유 폴더(서버 PC)가 켜져 있고 탐색기에서 열리는지 확인한 뒤 아이콘을 다시 누르세요.\n"
                   "폴더를 바꾸려면 프로그램 폴더의 run_worklog.bat 으로 켜세요.")
            raise SystemExit(1)
        if folder:
            print(f"\n  폴더를 찾을 수 없습니다: {folder}")
            print("  탐색기에서 그 폴더를 한 번 열어 연결한 뒤 Enter 를 누르면 다시 확인합니다.")
        print("  [Enter] 다시 확인   [1] 폴더 고르기 창 열기   또는 경로를 넣고 Enter")
        print("  (이 검은 창에서는 Ctrl+V 대신 마우스 오른쪽 클릭으로 붙여넣습니다)")
        ans = input("  > ").strip().strip('"')
        if ans == "1" or (not ans and not folder):
            ans = pick_folder()
        if not ans:
            continue
        if not os.path.isdir(ans) and input(f"  없는 폴더입니다. 만들까요? {ans} (y/n): ").strip().lower() == "y":
            try:
                os.makedirs(ans, exist_ok=True)
            except OSError as exc:
                print(f"  만들 수 없습니다: {exc}")
                continue
        folder = ans
    folder = to_unc(folder)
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
    try:
        worklog_daily_copy(app.config["DATABASE"], folder)
    except Exception as exc:
        print(f"  [작업일지 백업 실패] {exc}")
    running = already_running("worklog", 5100, timeout=3)
    if running:  # 이미 켜져 있음: 창만 연다
        browser.open_url(f"http://{HOST}:{running}/works/setup/")
        link_taskbar("worklog", f"http://{HOST}:{running}/works/setup/")
        return
    port = free_port(5100)
    if port != 5100:
        # 5100 을 무언가 잡고 있는데 대답이 없다 (멈춘 예전 서버 등). 다른 번호로 켜면 직원 PC 아이콘(5100)이 안 맞아 못 쓴다.
        notify("작업일지 서버를 켤 수 없습니다: 5100번을 멈춘 예전 서버가 잡고 있습니다.\n\n"
               "Ctrl+Shift+Esc(작업 관리자) › 프로세스 탭에서 pythonw.exe 와 python.exe 를 모두 골라 "
               "[프로세스 끝내기] 한 뒤, 바탕화면 아이콘으로 다시 켜 주세요.")
        raise SystemExit(1)
    from iclearbook.work_views import lan_ip
    url = f"http://{HOST}:{port}/works/setup/"
    print(f"\n  iClearBook 작업일지 서버가 실행 중입니다. 저장 폴더: {folder}")
    print(f"  직원 PC 주소: http://{lan_ip() or socket.gethostname()}:{port}/work/")
    print("  (윈도우 방화벽 허용 창이 뜨면 '개인 네트워크'에 체크하고 허용)")
    print("  끝내려면 작업일지 설정의 [서버 끄기]. 서버가 꺼져 있으면 직원들이 작업일지를 쓸 수 없습니다.\n")
    start_common("worklog", url)
    start_tray("worklog", url, staff_url=f"http://{lan_ip() or socket.gethostname()}:{port}/work/")
    from iclearbook import selfupdate
    selfupdate.check_in_background()  # 새 버전이 있으면 설정 화면 '업데이트' 탭에 표시
    serve(app, "0.0.0.0", port)


def start_common(kind, url):
    """켤 때 한 번: 브라우저 고르기, 폴더 열기 등록, 바탕화면 아이콘, 화면 열기.
    업데이트 뒤 저절로 다시 켤 때(ICLEARBOOK_NO_BROWSER)는 창을 새로 열지 않는다 (보던 화면이 스스로 새로 고침)."""
    again = os.environ.pop("ICLEARBOOK_NO_BROWSER", "") == "1"
    if not again:
        browser.ask_first_time(ask=interactive())
    browser.register_folder_opener()
    if not again:
        make_desktop_shortcut(kind)
    else:  # 업데이트 뒤: 아이콘 모양이 바뀌었으면(SHORTCUT_VERSION) 조금 뒤 PowerShell 로 다시 만든다 (WSH 안 씀)
        threading.Timer(10, make_desktop_shortcut, args=(kind,)).start()
    if not again:
        threading.Timer(1.5, lambda: browser.open_url(url)).start()
    threading.Timer(3 if not again else 25, link_taskbar, args=(kind, url)).start()  # 창이 뜬 뒤 (업데이트 뒤엔 보던 창)


def launch(worklog):
    """run.bat / run_worklog.bat 에서 부른다: 물어볼 것(브라우저·작업일지 폴더)은 이 검은 창에서 묻고,
    프로그램은 검은 창 없는 pythonw 로 따로 켠 뒤, 켜진 것을 확인하면 이 창은 닫힌다 (exit 0).
    켜지지 않으면 기록(data/run.log)의 끝부분을 보여 주고 exit 1 → bat 이 창을 멈춰 오류를 볼 수 있게 한다."""
    import subprocess
    import sys
    import time
    kind, start = ("worklog", 5100) if worklog else ("admin", 5000)
    pyw = os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.name != "nt" or not os.path.exists(pyw):
        return 2  # 숨겨 켤 수 없음: bat 이 이 창에서 그대로 켠다
    if worklog:
        worklog_folder()  # 처음이거나 폴더가 안 보이면 여기서 묻는다
    browser.ask_first_time(ask=True)
    make_desktop_shortcut(kind)
    log = os.path.join(ROOT, "data", "run.log")
    try:
        before = os.path.getsize(log)
    except OSError:
        before = 0
    proc = subprocess.Popen([pyw, os.path.join(ROOT, "run.py")] + (["--worklog"] if worklog else []), cwd=ROOT,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            close_fds=True, creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    print("  켜는 중입니다... (켜지면 이 창은 저절로 닫힙니다)")
    end = time.time() + 90
    while time.time() < end:
        if already_running(kind, start):
            print("  켜졌습니다. 다음부터는 바탕화면 아이콘으로 켜면 이 창 없이 바로 열립니다.")
            time.sleep(1.5)
            return 0
        if proc.poll() is not None and proc.returncode != 0:
            break
        time.sleep(1)
    print("\n  [오류] 프로그램이 켜지지 않았습니다. 아래 기록을 캡처해서 보내 주세요.\n")
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            f.seek(before)
            print(f.read()[-4000:])
    except OSError:
        print("  (기록 파일이 없습니다)")
    return 1


def start_tray(kind, url, db_path=None, staff_url=""):
    """시계 옆 아이콘: 켜져 있다는 표시 + 누르면 창 열기, 오른쪽 클릭 [창 열기] [끄기]."""
    from iclearbook import closewatch, tray
    icons = os.path.join(ROOT, "iclearbook", "static", "icons")
    if kind == "worklog":
        def stop():
            if closewatch.message_box_yes("작업일지 서버를 끌까요?\n끄면 직원 PC에서 작업일지를 쓸 수 없습니다.",
                                          "iClearBook 작업일지 서버"):
                tray.exit_now(0)
        items = [("작업일지 설정 열기", lambda: browser.open_url(url)),
                 ("작업일지 화면 열기", lambda: browser.open_url(url.replace("/works/setup/", "/work/")))]
        items += [None, ("서버 끄기", stop)]
        tip = "iClearBook 작업일지 서버 (켜짐)" + (f"\n직원 PC 주소 {staff_url}" if staff_url else "")
        tray.start("iClearBook 작업일지 서버", tip, os.path.join(icons, "server.ico"), items)
    else:
        def stop():
            if closewatch.message_box_yes("iClearBook 을 끌까요?\n(백업 설정이 켜져 있으면 백업 후 끕니다)", "iClearBook"):
                backup_quietly(db_path, label="")
                tray.exit_now(0)
        tray.start("iClearBook", "iClearBook (켜짐)", os.path.join(icons, "admin.ico"),
                   [("iClearBook 열기", lambda: browser.open_url(url)), None, ("종료 (백업 후)", stop)])


def serve(app, host, port):
    print(f"  [켜는 시간] 부품 불러오기 {_T_IMPORT - _T0:.1f}초, 준비 {_time.time() - _T_IMPORT:.1f}초")
    # 자동 재시작(reloader)은 쓰지 않는다: 업데이트 중 파일이 반쯤 바뀐 상태로 다시 켜지다 꺼지는 일이 있어서.
    # 업데이트가 끝나면 selfupdate.restart_later 가 프로그램을 통째로 다시 켠다.
    app.run(host=host, port=port, threaded=True, debug=False, use_reloader=False)


if __name__ == "__main__":
    import sys
    import time
    if "--launch" in sys.argv:
        raise SystemExit(launch("--worklog" in sys.argv))
    quiet_console()
    if os.environ.get("ICLEARBOOK_WAIT"):  # 업데이트 뒤 다시 켤 때: 앞의 프로그램이 꺼질 때까지 잠깐 기다림
        time.sleep(float(os.environ.pop("ICLEARBOOK_WAIT") or 0))
    if "--worklog" in sys.argv:
        run_worklog()
        raise SystemExit
    app = create_app()
    lan = staff_access_on(app.config["DATABASE"])
    app.config["LAN_HOST"] = lan
    bind = "0.0.0.0" if lan else HOST  # 직원 접속을 켰을 때만 사내 네트워크에 연다
    running = already_running("admin", 5000)
    if running:  # 이미 켜져 있음: 창만 연다
        browser.open_url(f"http://{HOST}:{running}/")
        link_taskbar("admin", f"http://{HOST}:{running}/")
        raise SystemExit
    db_path = app.config["DATABASE"]
    # 켤 때 하루 한 번 백업 (PC를 그냥 꺼서 종료 백업을 못 한 경우 대비)
    opts = backup.read_options(db_path)
    if opts["on_exit"] and not backup.has_backup_today(opts["dir"]):
        backup_quietly(db_path, label="시작")
    port = free_port()
    url = f"http://{HOST}:{port}/"
    print(f"\n  iClearBook 이 실행 중입니다: {url}")
    print("  브라우저가 자동으로 열리지 않으면 위 주소를 브라우저 주소창에 넣으세요.")
    if lan:
        from iclearbook.work_views import lan_ip
        print(f"  직원 PC 작업일지 주소: http://{lan_ip() or socket.gethostname()}:{port}/work/")
        print("  (윈도우 방화벽 허용 창이 뜨면 '허용'을 눌러 주세요)")
    print("  끝내려면 이 창을 닫거나 화면 오른쪽 위 [종료]를 누르세요.\n")
    start_common("admin", url)
    start_tray("admin", url, db_path)
    backup_on_console_close(db_path)
    # 서버 폴더의 작업일지를 켤 때 한 번, 그 뒤로는 바뀔 때마다 자동으로 가져온다
    from iclearbook import wlsync
    threading.Thread(target=wlsync.auto_loop, args=(db_path,), kwargs={"first_delay": 8}, daemon=True).start()
    from iclearbook import selfupdate
    selfupdate.check_in_background()  # 새 버전이 있으면 위 메뉴 '업데이트'에 표시
    serve(app, bind, port)
