"""작업 표시줄: 고정한 바로가기와 열린 창을 한 아이콘으로 묶기."""
import run


def test_staff_launcher_links_taskbar(client):
    bat = client.get("/work/launcher-run.bat").data.decode("ascii")
    assert bat.index("--app=%URL%") < bat.index("taskbar.ps1")  # 창을 먼저 열고 나서
    assert r"-Match 'iClearBook\start.vbs'" in bat
    assert 'if "%TO%"=="%TK%" goto taskbar_done' in bat and "\r\n:taskbar_done\r\n" in bat  # 한 번 되면 다시 안 함


def test_script_served_to_staff_pc_is_ascii(client):
    client.post("/works/setup/access", data={"staff_access": "1"})
    r = client.get("/static/taskbar.ps1", environ_base={"REMOTE_ADDR": "192.168.0.30"})
    assert r.status_code == 200
    assert "AppUserModelID" in r.data.decode("ascii")


def test_server_and_admin_shortcuts_are_told_apart():
    server = run.taskbar_args("worklog", "http://127.0.0.1:5100/works/setup/", "m", "k")
    admin = run.taskbar_args("admin", "http://127.0.0.1:5000/", "m", "k")
    assert server[server.index("-Need") + 1] == "--worklog" and "-NotMatch" not in server
    assert admin[admin.index("-NotMatch") + 1] == "--worklog" and "-Need" not in admin
