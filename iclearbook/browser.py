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


def ask_first_time(root=None):
    """처음 켤 때 검은 창에서 한 번 묻는다. 크롬·엣지·파이어폭스가 하나도 없으면 묻지 않는다."""
    if load(root):
        return
    found = installed()
    if len(found) == 1:
        save("default", root)
        return
    print("\n  프로그램 화면을 열 브라우저를 고르세요 (나중에 설정에서 바꿀 수 있음)")
    for i, (_, name) in enumerate(found, 1):
        print(f"    {i}) {name}")
    pick = input(f"  번호를 넣고 Enter (그냥 Enter = 1번 {found[0][1]}): ").strip()
    idx = int(pick) - 1 if pick.isdigit() and 1 <= int(pick) <= len(found) else 0
    save(found[idx][0], root)


def open_url(url, root=None):
    exe = find(load(root)) if load(root) not in ("", "default") else ""
    if exe:
        try:
            subprocess.Popen([exe, url])
            return
        except OSError:
            pass
    webbrowser.open(url)
