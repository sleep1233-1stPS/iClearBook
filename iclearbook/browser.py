"""이 PC에서 프로그램 화면을 열 브라우저 고르기 (윈도우 7 기본 브라우저가 IE 라서).

고른 것은 프로그램 폴더의 data/browser.json 에 기억한다. 처음 켤 때 검은 창에서 묻고, 설정 화면에서 바꿀 수 있다.
"""
import json
import os
import subprocess
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHOICES = [("chrome", "크롬"), ("edge", "엣지"), ("firefox", "파이어폭스"), ("default", "윈도우 기본 브라우저")]
_PATHS = {
    "chrome": [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
               r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
               r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"],
    "edge": [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
             r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"],
    "firefox": [r"%ProgramFiles%\Mozilla Firefox\firefox.exe", r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
                r"%LOCALAPPDATA%\Mozilla Firefox\firefox.exe"],
}


def conf_path(root=None):
    return os.path.join(root or ROOT, "data", "browser.json")


def find(key):
    for p in _PATHS.get(key, []):
        p = os.path.expandvars(p)
        if "%" not in p and os.path.isfile(p):
            return p
    return ""


def installed():
    """이 PC에 있는 브라우저: [(key, 이름)] (기본 브라우저는 늘 끝에)."""
    return [(k, label) for k, label in CHOICES if k == "default" or find(k)]


def load(root=None):
    try:
        with open(conf_path(root), encoding="utf-8") as f:
            return json.load(f).get("browser", "")
    except (OSError, ValueError):
        return ""


def save(key, root=None):
    path = conf_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"browser": key}, f)


def label(key):
    return dict(CHOICES).get(key, "아직 안 고름")


def ask_first_time(root=None, ask=True):
    """처음 켤 때 검은 창에서 한 번 묻는다. 크롬·엣지·파이어폭스가 하나도 없으면 묻지 않는다.
    검은 창 없이(아이콘으로) 켰으면 묻지 않고 찾은 것 중 첫째(크롬→엣지→파이어폭스)를 쓴다."""
    if load(root):
        return
    found = installed()
    if len(found) == 1 or not ask:
        save("default", root)
        return
    print("\n  프로그램 화면을 열 브라우저를 고르세요 (나중에 설정에서 바꿀 수 있음)")
    for i, (_, name) in enumerate(found, 1):
        print(f"    {i}) {name}")
    pick = input(f"  번호를 넣고 Enter (그냥 Enter = 1번 {found[0][1]}): ").strip()
    idx = int(pick) - 1 if pick.isdigit() and 1 <= int(pick) <= len(found) else 0
    save(found[idx][0], root)


def app_args(key, exe, url):
    """크롬·엣지는 주소줄·탭 없는 단독 창(--app)으로 연다 (사용자 요청 2026-12-29, 직원 작업일지와 같게).
    파이어폭스는 단독 창이 없어 일반 창."""
    if key in ("chrome", "edge"):
        return [exe, "--app=" + url, "--start-maximized"]
    return [exe, url]


def open_url(url, root=None):
    key = load(root)
    exe = find(key) if key not in ("", "default") else ""
    if exe:
        try:
            subprocess.Popen(app_args(key, exe, url))
            return
        except OSError:
            pass
    webbrowser.open(url)


OPENER_VBS = "\r\n".join([
    "On Error Resume Next",
    "Set a = WScript.Arguments",
    "If a.Count = 0 Then WScript.Quit",
    'u = Mid(a(0), InStr(a(0), ":") + 1)',
    'p = ""',
    "For k = 1 To Len(u) - 3 Step 4",
    'p = p + ChrW(CLng("&H" + Mid(u, k, 4)))',
    "Next",
    'Set f = CreateObject("Scripting.FileSystemObject")',
    'If f.FolderExists(p) Then CreateObject("Shell.Application").Explore p',
    "",
])


def register_folder_opener():
    """작업일지 표의 📂(폴더 열기)가 이 PC에서도 되게 'iclearbook-open:' 을 등록한다 (윈도우, 이 사용자만).
    직원 PC는 작업일지.bat 이 같은 일을 한다."""
    if os.name != "nt":
        return
    try:
        import winreg
        folder = os.path.join(os.environ.get("APPDATA", ROOT), "iClearBook")
        os.makedirs(folder, exist_ok=True)
        vbs = os.path.join(folder, "openfolder.vbs")
        with open(vbs, "w", encoding="ascii", newline="") as f:
            f.write(OPENER_VBS)
        base = r"Software\Classes\iclearbook-open"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:iClearBook folder")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'wscript.exe "{vbs}" "%1"')
    except Exception as exc:  # 등록 못 해도 프로그램은 그대로
        print(f"  [폴더 열기 등록 실패] {exc}")
