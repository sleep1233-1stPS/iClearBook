"""창(브라우저)을 X 로 닫으면 프로그램도 끌지 묻기 (사용자 요청 2026-12-21).

브라우저는 창을 닫을 때 '예/아니오'를 우리 마음대로 물을 수 없다. 그래서 이 PC에서 연 화면이 열릴 때·닫힐 때
알려 주고(/work/win), 이 PC의 화면이 하나도 남지 않으면 몇 초 기다렸다가(다른 화면으로 넘어가는 중일 수 있어서)
프로그램(검은 창 없이 켜진 파이썬)이 윈도우 알림 창으로 묻는다: 예 = 끄기(관리자는 백업 후), 아니오 = 계속 켜 둠.
다른 PC(직원 PC)의 화면은 세지 않는다.
"""
import os
import threading
import time

GRACE = 6.0  # 초: 화면을 옮기는 중('nav')이면 그 사이 새 화면이 열린다
CLOSE_GRACE = 0.8  # 초: 창을 닫음('close') = 거의 바로 묻는다 (스크립트로 화면을 옮기는 드문 경우만 대비)

_lock = threading.Lock()
_open = {}            # 화면 id → 마지막으로 열린 때
_asking = False
_timer = None


def page_event(page_id, event, ask, grace=None):
    """화면 열림('open')·닫힘('close' 창 닫기, 'nav' 다른 화면으로). 이 PC의 화면이 다 닫히면 잠깐 뒤 ask() 를 부른다."""
    if grace is None:
        grace = CLOSE_GRACE if event == "close" else GRACE
    global _timer
    if not page_id:
        return
    with _lock:
        if event == "open":
            _open[page_id] = time.time()
            return
        _open.pop(page_id, None)
        if _open or _asking:
            return
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(grace, _check, (ask,))
        _timer.daemon = True
        _timer.start()


def _check(ask):
    global _asking
    with _lock:
        if _open or _asking:
            return
        _asking = True
    try:
        ask()
    finally:
        with _lock:
            _asking = False


def reset():
    global _timer, _asking
    with _lock:
        _open.clear()
        _asking = False
        if _timer is not None:
            _timer.cancel()
        _timer = None


def message_box_yes(text, title):
    """윈도우 예/아니오 창 (맨 위에). 예면 True."""
    import ctypes
    flags = 0x04 | 0x20 | 0x1000 | 0x10000 | 0x40000  # YESNO | ICONQUESTION | SYSTEMMODAL | SETFOREGROUND | TOPMOST
    return ctypes.windll.user32.MessageBoxW(None, text, title, flags) == 6


def make_ask(worklog, db_path):
    """프로그램 종류에 맞는 질문. 예를 누르면 (관리자는 백업하고) 끈다."""
    def ask():
        if os.name != "nt":
            return
        if worklog:
            yes = message_box_yes("작업일지 창을 닫았습니다.\n\n작업일지 서버도 끌까요?\n"
                                  "예 = 서버 끄기 (끄면 직원 PC에서 작업일지를 쓸 수 없습니다)\n"
                                  "아니오 = 서버는 계속 켜 두기 (창은 바탕화면 아이콘으로 다시 열기)",
                                  "iClearBook 작업일지 서버")
        else:
            yes = message_box_yes("iClearBook 창을 닫았습니다.\n\n프로그램도 끌까요?\n"
                                  "예 = 끄기 (백업 설정이 켜져 있으면 백업 후)\n"
                                  "아니오 = 계속 켜 두기 (바탕화면 아이콘으로 다시 열기)", "iClearBook")
        if not yes:
            return
        if not worklog:
            try:
                from . import backup
                if backup.read_options(db_path)["on_exit"]:
                    backup.make_backup(db_path)
            except Exception:
                pass  # 백업 실패로 못 끄면 안 된다
        from . import tray
        tray.exit_now(0)
    return ask
