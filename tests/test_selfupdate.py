import io
import json
import zipfile

import pytest

from iclearbook import create_app
from iclearbook import selfupdate as su


def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr("sleep1233-1stPS-iClearBook-abc1234/" + name, text)
    return buf.getvalue()


def _fake(sha, files, seen):
    def fetch(url, token, raw=False, timeout=30):
        seen.append((url, token))
        if "/zipball/" in url:
            return _zip(files)
        if "/compare/" in url:
            return {"commits": [{"commit": {"message": "첫 수정\n본문"}}, {"commit": {"message": "둘째 수정"}}]}
        return {"sha": sha, "commit": {"message": "둘째 수정\n\n자세히", "committer": {"date": "2026-12-21T04:00:00Z"}}}
    return fetch


def test_update_overwrites_code_but_never_data(tmp_path):
    root = tmp_path / "app"
    (root / "data").mkdir(parents=True)
    (root / "data" / "keep.txt").write_text("장부")
    (root / "iclearbook").mkdir()
    (root / "iclearbook" / "same.py").write_text("x = 1\n")
    files = {"iclearbook/same.py": "x = 1\n", "iclearbook/new.py": "y = 2\n", "data/keep.txt": "덮으면 안 됨",
             "rawdata/a.xlsx": "no", ".venv/x": "no", "../evil.txt": "no", "run.bat": "admin", "run_worklog.bat": "srv"}
    seen = []
    su.save_conf({"token": "tok", "branch": "b", "sha": "old"}, str(root))
    res = su.update(str(root / "data" / "x.db"), fetch=_fake("new1", files, seen), root=str(root), backup=False,
                    pip=None, skip=su.SERVER_SKIP)
    assert res["changed"] == ["run_worklog.bat", "iclearbook/new.py"]
    assert (root / "data" / "keep.txt").read_text() == "장부"
    assert not (root / "rawdata").exists() and not (root / ".venv").exists() and not (root / "run.bat").exists()
    assert not (tmp_path / "evil.txt").exists()
    assert not list(root.rglob("*.new"))
    conf = su.load_conf(str(root))
    assert conf["sha"] == "new1" and conf["token"] == "tok" and conf["message"] == "둘째 수정"
    assert all(t == "tok" for _, t in seen)


def test_check_lists_changes_and_up_to_date(tmp_path):
    seen = []
    info = su.check({"token": "", "branch": "b", "sha": "old"}, _fake("new1", {}, seen))
    assert info["new"] and info["changes"] == ["둘째 수정", "첫 수정"]
    info = su.check({"token": "", "branch": "b", "sha": "new1"}, _fake("new1", {}, seen))
    assert not info["new"] and info["changes"] == []


def test_requirements_change_runs_pip(tmp_path):
    called = []
    su.update("x.db", conf={"token": "", "branch": "b", "sha": ""}, fetch=_fake("s", {"requirements.txt": "flask\n"}, []),
              root=str(tmp_path), backup=False, pip=lambda root: called.append(root))
    assert called == [str(tmp_path)]


@pytest.mark.parametrize("wl_only", [False, True])
def test_update_page_saves_token_locally(tmp_path, monkeypatch, wl_only):
    root = tmp_path / "app"
    cfg = {"TESTING": True, "DATABASE": str(tmp_path / "t.db"), "UPDATE_ROOT": str(root)}
    if wl_only:
        cfg.update(WORKLOG_ONLY=True, WORKLOG_FOLDER=str(tmp_path))
    app = create_app(cfg)
    c = app.test_client()
    monkeypatch.setattr(su, "_get", _fake("abc", {"iclearbook/z.py": "z = 1\n", "run.bat": "a", "run_worklog.bat": "b"}, []))
    r = c.post("/update/", data={"token": "github_pat_x", "branch": ""}, follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "새 버전이 있습니다" in body and "github_pat_x" not in body
    assert json.loads((root / "data" / "update.json").read_text(encoding="utf-8"))["token"] == "github_pat_x"
    with app.app_context():
        from iclearbook.db import get_db
        assert "github_pat_x" not in str(get_db().execute("SELECT * FROM settings").fetchall())
    r = c.post("/update/run", follow_redirects=True)
    assert "업데이트했습니다" in r.get_data(as_text=True)
    assert (root / "iclearbook" / "z.py").exists()
    assert (root / "run.bat").exists() != wl_only and (root / "run_worklog.bat").exists() == wl_only
    # 다른 PC 에서는 업데이트 화면이 열리지 않는다
    r = c.get("/update/", environ_base={"REMOTE_ADDR": "192.168.0.20"})
    assert r.status_code in (302, 403)


def test_build_file_gives_version_of_fresh_install(tmp_path):
    (tmp_path / "iclearbook").mkdir()
    (tmp_path / "iclearbook" / "BUILD").write_text("abc999\n2026-12-21 13:00\n묶음", encoding="utf-8")
    conf = su.load_conf(str(tmp_path))
    assert conf["sha"] == "abc999" and conf["message"] == "묶음"
    su.save_conf({"sha": "def000"}, str(tmp_path))
    assert su.load_conf(str(tmp_path))["sha"] == "def000"


def test_browser_choice_saved_locally(tmp_path, monkeypatch):
    from iclearbook import browser as br
    monkeypatch.setattr(br, "find", lambda k: r"C:\\x\\chrome.exe" if k == "chrome" else "")
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.db"), "UPDATE_ROOT": str(tmp_path)})
    c = app.test_client()
    body = c.get("/update/").get_data(as_text=True)
    assert "크롬" in body and "파이어폭스" not in body
    c.post("/update/browser", data={"browser": "chrome"})
    assert br.load(str(tmp_path)) == "chrome"
    opened = []
    monkeypatch.setattr(br.subprocess, "Popen", lambda args: opened.append(args))
    br.open_url("http://x/", str(tmp_path))
    assert opened == [[r"C:\\x\\chrome.exe", "--app=http://x/", "--start-maximized"]]  # 단독 창


def test_restart_later_only_on_windows(monkeypatch):
    from iclearbook import selfupdate as su
    monkeypatch.setattr(su.os, "name", "posix")
    assert su.restart_later(True) is False
