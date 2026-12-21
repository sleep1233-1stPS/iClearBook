"""윈도우 방화벽 고치기 (서버 PC, 사용자 요청 2026-12-21).

서버를 검은 창 없이(pythonw) 켜면 윈도우7의 '방화벽 허용' 창이 화면에 안 보인 채 넘어가 pythonw 가
'차단' 규칙으로 등록되는 일이 있다. 차단 규칙은 허용 규칙(포트 열기)보다 먼저 적용되어 다른 PC에서 접속이 안 된다.
설정 화면의 [방화벽 고치기] → 관리자 권한(UAC) 창에서 '예' → 이 파일이 관리자 권한으로 실행되어
이 프로그램이 쓰는 파이썬들의 규칙(차단 포함)을 지우고, 허용 규칙과 포트(5000-5019, 5100-5119) 허용 규칙을 새로 만든다.
"""
import os
import subprocess
import sys

RULE = "iClearBook"
PORTS = "5000-5019,5100-5119"


def programs():
    """이 프로그램이 실제로 쓰는 python.exe·pythonw.exe (가상환경과 원래 파이썬 모두)."""
    dirs = {os.path.dirname(sys.executable)}
    base = getattr(sys, "_base_executable", "") or ""
    if base:
        dirs.add(os.path.dirname(base))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dirs.add(os.path.join(root, ".venv", "Scripts"))
    out = []
    for d in sorted(dirs):
        for name in ("python.exe", "pythonw.exe"):
            p = os.path.join(d, name)
            if os.path.exists(p) and p not in out:
                out.append(p)
    return out


def commands(progs):
    cmds = []
    for p in progs:  # 이 파이썬에 걸린 규칙(자동으로 생긴 차단 규칙 포함)을 지우고 허용으로 다시
        cmds.append(["netsh", "advfirewall", "firewall", "delete", "rule", "name=all", "dir=in", f"program={p}"])
        cmds.append(["netsh", "advfirewall", "firewall", "add", "rule", f"name={RULE}", "dir=in", "action=allow",
                     f"program={p}", "enable=yes", "profile=any"])
    cmds.append(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={RULE} ports"])
    cmds.append(["netsh", "advfirewall", "firewall", "add", "rule", f"name={RULE} ports", "dir=in", "action=allow",
                 "protocol=TCP", f"localport={PORTS}", "enable=yes", "profile=any"])
    return cmds


def fix(log_path):
    lines = []
    for c in commands(programs()):
        r = subprocess.run(c, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines.append(f"{r.returncode} {' '.join(c)}")
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return lines


def log_path():
    import tempfile
    return os.path.join(tempfile.gettempdir(), "iclearbook_firewall.txt")


def run_elevated():
    """관리자 권한으로 fix 를 실행한다 (UAC 창이 뜸). 창을 띄웠으면 True."""
    if os.name != "nt":
        return False
    import ctypes
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(exe):
        exe = sys.executable
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        os.remove(log_path())
    except OSError:
        pass
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, "-m iclearbook.firewall", root, 0)
    return rc > 32


def blocked():
    """이 프로그램의 파이썬을 막는 인바운드 차단 규칙이 있으면 True (관리자 권한 없이 읽기만). 모르면 None."""
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", "name=all", "dir=in", "verbose"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return None
    text = out.decode("mbcs", errors="replace") if hasattr(out, "decode") else str(out)
    progs = [p.lower() for p in programs()]
    for block in text.replace("\r", "").split("\n\n"):
        low = block.lower()
        if any(p in low for p in progs) and ("block" in low or "차단" in block):
            return True
    return False


def last_result():
    try:
        with open(log_path(), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    adds = [ln for ln in lines if " add " in ln]
    return bool(adds) and all(ln.startswith("0 ") for ln in adds)


if __name__ == "__main__":
    fix(log_path())
