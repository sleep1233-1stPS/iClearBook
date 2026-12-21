"""작업 표시줄 오른쪽 아래(시계 옆) 아이콘 (사용자 요청 2026-12-21).

검은 창 없이 켜진 프로그램(pythonw)이 켜져 있다는 표시. 아이콘을 누르면 창을 열고,
오른쪽 클릭하면 [창 열기] [끄기] 메뉴. 윈도우7에서도 되도록 추가 부품 없이 ctypes(윈도우 기본 기능)로 만든다.
윈도우가 아니면 아무것도 하지 않는다.
"""
import os
import threading

_state = {"hwnd": None, "nid": None}


def exit_now(code=0):
    """알림 영역 아이콘을 지우고 프로그램을 끝낸다 (그냥 os._exit 하면 아이콘이 마우스를 올릴 때까지 남는다)."""
    try:
        remove()
    except Exception:
        pass
    os._exit(code)


def remove():
    if os.name != "nt" or not _state["nid"]:
        return
    import ctypes
    ctypes.windll.shell32.Shell_NotifyIconW(2, ctypes.byref(_state["nid"]))  # NIM_DELETE
    _state["nid"] = None


def start(title, tip, icon_path, items):
    """items: [(메뉴 글자, 함수) 또는 None(구분선)]. 첫 항목은 아이콘을 누를 때도 실행된다."""
    if os.name != "nt":
        return None
    t = threading.Thread(target=_run, args=(title, tip, icon_path, items), daemon=True)
    t.start()
    return t


def _run(title, tip, icon_path, items):
    import ctypes
    from ctypes import wintypes as w

    user32, shell32, kernel32 = ctypes.windll.user32, ctypes.windll.shell32, ctypes.windll.kernel32
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                    ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                    ("lpszClassName", w.LPCWSTR)]

    class GUID(ctypes.Structure):
        _fields_ = [("a", w.DWORD), ("b", w.WORD), ("c", w.WORD), ("d", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                    ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", ctypes.c_wchar * 128),
                    ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", ctypes.c_wchar * 256),
                    ("uVersion", w.UINT), ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", w.DWORD),
                    ("guidItem", GUID), ("hBalloonIcon", w.HICON)]

    user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
    user32.CreateWindowExW.restype = w.HWND
    user32.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]
    user32.LoadImageW.restype = w.HANDLE
    user32.CreatePopupMenu.restype = w.HMENU
    user32.AppendMenuW.argtypes = [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR]
    user32.TrackPopupMenu.argtypes = [w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.SetForegroundWindow.argtypes = [w.HWND]
    user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.DestroyMenu.argtypes = [w.HMENU]
    shell32.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.c_void_p]
    kernel32.GetModuleHandleW.restype = w.HMODULE

    WM_DESTROY, WM_CALLBACK = 0x0002, 0x8000 + 1
    WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
    taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
    actions = [it for it in items if it]

    def add_icon(hwnd):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = 0x1 | 0x2 | 0x4  # NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_CALLBACK
        h = user32.LoadImageW(None, icon_path, 1, 16, 16, 0x10) if icon_path and os.path.exists(icon_path) else None
        nid.hIcon = h or user32.LoadIconW(None, ctypes.c_void_p(32512))  # 아이콘 파일이 없으면 기본 아이콘
        nid.szTip = tip[:127]
        shell32.Shell_NotifyIconW(0, ctypes.byref(nid))  # NIM_ADD
        _state["nid"] = nid

    def run_action(i):
        threading.Thread(target=actions[i][1], daemon=True).start()

    def show_menu(hwnd):
        menu = user32.CreatePopupMenu()
        n = 0
        for it in items:
            if it is None:
                user32.AppendMenuW(menu, 0x800, 0, None)  # MF_SEPARATOR
            else:
                n += 1
                user32.AppendMenuW(menu, 0, n, it[0])
        pt = w.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        cmd = user32.TrackPopupMenu(menu, 0x0100 | 0x0002, pt.x, pt.y, 0, hwnd, None)  # RETURNCMD | RIGHTBUTTON
        user32.PostMessageW(hwnd, 0, 0, 0)
        user32.DestroyMenu(menu)
        if cmd:
            run_action(cmd - 1)

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_CALLBACK:
            ev = lparam & 0xFFFF
            if ev == WM_LBUTTONUP and actions:
                run_action(0)
            elif ev == WM_RBUTTONUP:
                show_menu(hwnd)
            return 0
        if msg == taskbar_created:  # 탐색기가 다시 켜지면 아이콘도 다시
            add_icon(hwnd)
            return 0
        if msg == WM_DESTROY:
            remove()
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WNDPROC(wndproc)
    _state["proc"] = proc  # 지워지지 않게 붙들어 둔다
    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSW()
    wc.lpfnWndProc = proc
    wc.hInstance = hinst
    wc.lpszClassName = "iClearBookTray"
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, "iClearBookTray", title, 0, 0, 0, 0, 0, None, None, hinst, None)
    _state["hwnd"] = hwnd
    add_icon(hwnd)
    msg = w.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
