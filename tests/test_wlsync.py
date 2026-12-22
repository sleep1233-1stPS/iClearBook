"""작업일지 서버 폴더 분리: 서버 PC 작업일지 전용 프로그램 + 관리자 PC 비교 가져오기. 이름은 모두 가짜."""
import sqlite3

from iclearbook import create_app, wlsync

STAFF = {"REMOTE_ADDR": "192.168.0.23"}


def _conn(path):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c


def _server(folder):
    app = create_app({"TESTING": True, "DATABASE": wlsync.db_path(str(folder)), "WORKLOG_ONLY": True,
                      "WORKLOG_FOLDER": str(folder)})
    return app, app.test_client()


def _row(no, job, **kw):
    v = {"key": no, "id": None, "values": {"work_date": "2026-12-05", "client_name": "가나상사", "job_name": job, **kw}}
    return v


def test_server_mode_only_worklog(tmp_path):
    app, c = _server(tmp_path)
    # 장부·ERP 화면은 없음: 이 PC에서는 작업일지 설정으로, 직원 PC에서는 작업일지로
    assert "/works/setup/" in c.get("/clients").headers["Location"]
    assert "/work/sheet" in c.get("/clients", environ_base=STAFF).headers["Location"]
    assert "/work/sheet" in c.get("/works/setup/", environ_base=STAFF).headers["Location"]
    assert "/works/setup/" in c.get("/works/setup/folder").headers["Location"]  # 가져오기는 관리자 PC 전용
    # 직원·거래처 이름은 서버 프로그램 설정에서 관리
    assert c.post("/works/setup/names", data={"act": "add", "kind": "emp", "name": "직원가"}).status_code == 302
    c.post("/works/setup/names", data={"act": "add", "kind": "client", "name": "가나상사"})
    page = c.get("/works/setup/names").get_data(as_text=True)
    assert "직원가" in page and "가나상사" in page and "작업일지 설정" in page
    r = c.post("/work/who", data={"name": "직원가"}, environ_base=STAFF)
    assert r.status_code == 302
    assert c.get("/work/sheet", environ_base=STAFF).status_code == 200
    c.post("/works/setup/names", data={"act": "leave", "kind": "emp", "name": "직원가"})
    assert 'value="직원가"' not in c.get("/work/who").get_data(as_text=True)


def test_admin_compare_and_import(app, client, tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    # 관리자 PC: 이름·기존 작업 1건을 처음 한 번 옮기기
    a = _conn(app.config["DATABASE"])
    a.execute("INSERT INTO employees (name) VALUES ('직원가')")
    a.execute("INSERT INTO employees (name, rrn_front, mobile) VALUES ('직원나', '900101', '010-0000-0000')")
    a.execute("INSERT INTO clients (name, biz_no) VALUES ('가나상사', '123-45-67890')")
    a.commit()
    client.post("/work/who", data={"name": "직원가"})
    client.post("/work/sheet/save", json={"month": "2026-12", "rows": [_row(1, "예전작업")]})
    client.post("/works/setup/folder", data={"folder": str(folder)})
    r = client.post("/works/setup/folder/seed")
    assert r.status_code == 302
    f = _conn(wlsync.db_path(str(folder)))
    assert [x["name"] for x in f.execute("SELECT name FROM employees ORDER BY name")] == ["직원가", "직원나"]
    assert f.execute("SELECT rrn_front, mobile FROM employees WHERE name = '직원나'").fetchone()[:] == ("", "")
    assert f.execute("SELECT biz_no FROM clients").fetchone()[0] == ""  # 이름만
    assert f.execute("SELECT job_name FROM work_logs").fetchone()[0] == "예전작업"
    f.close()
    # 서버 PC: 직원이 새로 쓰고, 예전 작업을 고침
    sapp, s = _server(folder)
    s.post("/work/who", data={"name": "직원가"}, environ_base=STAFF)
    rows = s.get("/work/sheet/rows?month=2026-12", environ_base=STAFF).get_json()["rows"]
    old = rows[0]
    s.post("/work/sheet/save", environ_base=STAFF, json={"month": "2026-12", "rows": [
        _row(1, "새작업", work_qty="3"),
        {"key": 2, "id": old["id"], "updated_at": old["updated_at"], "values": {**old, "job_name": "예전작업 고침"}}]})
    # 관리자 PC: 가져오기 전에는 그대로
    assert a.execute("SELECT job_name FROM work_logs").fetchall()[0][0] == "예전작업"
    diff = wlsync.compare(a, str(folder))
    assert [d["row"]["job_name"] for d in diff["new"]] == ["새작업"]
    assert [(f_, x, y) for f_, x, y in diff["changed"][0]["diffs"]] == [("job_name", "예전작업", "예전작업 고침")]
    page = client.get("/works/setup/folder?compare=1").get_data(as_text=True)
    assert "새 작업 <b>1</b>건" in page and "예전작업 고침" in page
    client.post("/works/setup/folder/import")
    a = _conn(app.config["DATABASE"])
    jobs = sorted(r[0] for r in a.execute("SELECT job_name FROM work_logs"))
    assert jobs == ["새작업", "예전작업 고침"]
    assert a.execute("SELECT client_id FROM work_logs WHERE job_name = '새작업'").fetchone()[0] is not None
    assert not any(wlsync.compare(a, str(folder))[k] for k in ("new", "changed", "deleted"))
    # 명세서에 들어간 작업을 서버에서 고치면 자동으로 안 바꾸고 알려 줌, 지운 작업은 지움
    wid = a.execute("SELECT id FROM work_logs WHERE job_name = '예전작업 고침'").fetchone()[0]
    a.execute("INSERT INTO statements (client_id, period_start, period_end, issue_date) "
              "VALUES (1, '2026-12-01', '2026-12-31', '2026-12-31')")
    a.execute("INSERT INTO statement_lines (statement_id, work_log_id) VALUES (1, ?)", (wid,))
    a.commit()
    rows = {r["job_name"]: r for r in s.get("/work/sheet/rows?month=2026-12", environ_base=STAFF).get_json()["rows"]}
    o = rows["예전작업 고침"]
    s.post("/work/sheet/save", environ_base=STAFF, json={"month": "2026-12", "rows": [
        {"key": 1, "id": o["id"], "updated_at": o["updated_at"], "values": {**o, "order_qty": "99개"}}]})
    s.post("/work/delete-many", environ_base=STAFF, json={"ids": [rows["새작업"]["id"]]})
    diff = wlsync.compare(a, str(folder))
    assert len(diff["blocked"]) == 1 and diff["blocked"][0]["diffs"][0][0] == "order_qty"
    assert [d["row"]["job_name"] for d in diff["deleted"]] == ["새작업"]
    wlsync.apply(a, diff)
    assert sorted(r[0] for r in a.execute("SELECT job_name FROM work_logs")) == ["예전작업 고침"]
    assert a.execute("SELECT order_qty FROM work_logs").fetchone()[0] != "99개"


def test_admin_rows_not_from_folder_are_kept(app, client, tmp_path):
    folder = tmp_path / "s2"
    folder.mkdir()
    wlsync.seed_folder(_conn(app.config["DATABASE"]), str(folder))  # 빈 폴더 파일
    a = _conn(app.config["DATABASE"])
    a.execute("INSERT INTO clients (name) VALUES ('가나상사')")
    a.execute("INSERT INTO employees (name) VALUES ('직원가')")
    a.commit()
    client.post("/work/who", data={"name": "직원가"})
    client.post("/work/sheet/save", json={"month": "2026-12", "rows": [_row(1, "관리자PC에서 씀")]})
    diff = wlsync.compare(a, str(folder))
    assert not diff["deleted"] and not diff["new"]


def test_auto_sync_once_and_loop(app, client, tmp_path):
    """켤 때·서버 파일이 바뀔 때 자동으로 가져온다 (명세서에 들어간 작업은 알림만)."""
    import threading, sqlite3
    from iclearbook import wlsync, create_app
    from iclearbook import worklog as wlg
    folder = tmp_path / "share"
    folder.mkdir()
    server = create_app({"TESTING": True, "DATABASE": wlsync.db_path(str(folder)), "WORKLOG_ONLY": True,
                         "WORKLOG_FOLDER": str(folder)})
    with server.app_context():
        from iclearbook.db import get_db
        sdb = get_db()
        wlg.save_work(sdb, {**{f: "" for f in wlg.WORK_FIELDS}, "work_date": "2026-12-01", "client_name": "가나상사",
                            "job_name": "자동가져오기", "order_qty": "10장"}, None, who="직원")
    client.post("/works/setup/folder", data={"folder": str(folder), "auto": "1"})
    stop = threading.Event()
    t = threading.Thread(target=wlsync.auto_loop, args=(app.config["DATABASE"], 0.2, stop), daemon=True)
    t.start()
    import time
    for _ in range(50):
        time.sleep(0.1)
        conn = sqlite3.connect(app.config["DATABASE"])
        n = conn.execute("SELECT COUNT(*) FROM work_logs WHERE job_name = '자동가져오기'").fetchone()[0]
        conn.close()
        if n:
            break
    stop.set()
    t.join(2)
    assert n == 1
    assert "자동 확인" in client.get("/works/setup/folder").get_data(as_text=True)


def test_server_excel_import_no_duplicates_on_admin(app, client, worklog, tmp_path):
    """서버 PC에서 엑셀 작업일지를 불러와도, 관리자 PC가 같은 엑셀을 예전에 불러왔으면 하나로 합쳐진다."""
    import io, sqlite3
    from iclearbook import wlsync, create_app
    folder = tmp_path / "share2"
    folder.mkdir()
    server = create_app({"TESTING": True, "DATABASE": wlsync.db_path(str(folder)), "WORKLOG_ONLY": True,
                         "WORKLOG_FOLDER": str(folder)})
    sc = server.test_client()
    data = open(worklog, "rb").read()
    r = sc.post("/works/setup/excel", data={"file": (io.BytesIO(data), "11월.xlsx")},
                content_type="multipart/form-data", follow_redirects=True)
    assert "새 작업 3건" in r.get_data(as_text=True)
    r = sc.post("/works/setup/excel", data={"file": (io.BytesIO(data), "11월.xlsx")},
                content_type="multipart/form-data", follow_redirects=True)
    assert "새 작업 0건" in r.get_data(as_text=True) and "건너뜀 3건" in r.get_data(as_text=True)
    # 엑셀에 적힌 작성자·업체·장비 값이 표 입력 목록에 들어간다 (서버 PC엔 직원·거래처 기준 목록이 없어도)
    import json, re
    page = sc.get("/work/sheet?month=2026-11").get_data(as_text=True)
    sheet = json.loads(re.search(r'id="sheet-data"[^>]*>(.*?)</script>', page, re.S).group(1))
    with sqlite3.connect(wlsync.db_path(str(folder))) as con:
        w = con.execute("SELECT writer, client_name, equipment FROM work_logs WHERE writer != '' LIMIT 1").fetchone()
    assert w[0] in sheet["employees"] and w[1] in sheet["clients"] and w[2] in sheet["opts"]["equipment"]

    # 관리자 PC: 같은 엑셀을 예전에 불러왔고, 그중 1건은 명세서에 들어가 있음
    client.post("/works/import", data={"file": (io.BytesIO(data), "11월 작업일지.xlsx")}, content_type="multipart/form-data")
    with app.app_context():
        from iclearbook.db import get_db
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM work_logs").fetchone()[0] == 3
        wid = db.execute("SELECT id FROM work_logs WHERE job_name = '에코백'").fetchone()[0]
        db.execute("INSERT INTO statements (client_id, period_start, period_end, issue_date, status) "
                   "VALUES (1, '2026-11-01', '2026-11-30', '2026-11-30', '확정')")
        db.execute("INSERT INTO statement_lines (statement_id, work_log_id, item_name, qty, unit_price) "
                   "VALUES (1, ?, '에코백', 1, 1)", (wid,))
        db.commit()
        save = {"worklog_folder": str(folder)}
        from iclearbook.db import save_settings
        save_settings(db, save)
        res = wlsync.auto_sync_once(db)
        assert db.execute("SELECT COUNT(*) FROM work_logs").fetchone()[0] == 3  # 중복 없음
        assert db.execute("SELECT COUNT(*) FROM work_logs WHERE source_file = '프로그램' AND uid IS NOT NULL").fetchone()[0] == 3
        assert res[1] == 0  # 연결만 한 것은 알림이 아니다
        assert wlsync.auto_sync_once(db)[0] == {"new": 0, "changed": 0, "deleted": 0}
    # 직원이 서버에서 고치면 관리자 쪽에 반영
    with server.app_context():
        from iclearbook.db import get_db as g2
        s = g2()
        s.execute("UPDATE work_logs SET note = '직원 메모' WHERE job_name = '바람막이'")
        s.commit()
    with app.app_context():
        db = get_db()
        wlsync.auto_sync_once(db)
        assert db.execute("SELECT note FROM work_logs WHERE job_name = '바람막이'").fetchone()[0] == "직원 메모"


def test_admin_gets_shipping_from_server_read_only(app, client, tmp_path):
    """서버 PC에서 적은 택배·연락처를 관리자 PC가 가져와 보기만 한다."""
    folder = tmp_path / "share"
    folder.mkdir()
    server, sc = _server(folder)
    sc.post("/work/contacts/save", json={"rows": [{"name": "가나상사", "courier": "경기", "pay": "착불"}]})
    sc.post("/work/ship/save", json={"month": "2026-12", "rows": [
        {"ship_date": "2026-12-02", "client_name": "가나상사", "fee": "4000", "meta": {"al": {"fee": "center"}}}]})
    # 서버 폴더 안 쓰면 관리자도 고칠 수 있음
    assert client.post("/work/ship/save", json={"rows": [{"ship_date": "2026-12-01", "client_name": "로컬"}]}).status_code == 200
    client.post("/works/setup/folder", data={"folder": str(folder), "auto": "1"})
    r = client.post("/works/setup/folder/import", follow_redirects=True).get_data(as_text=True)
    assert "택배 1줄" in r
    a = _conn(app.config["DATABASE"])
    rows = a.execute("SELECT client_name, fee, meta FROM wl_shipments").fetchall()
    assert [tuple(x)[:2] for x in rows] == [("가나상사", "4000")] and "center" in rows[0]["meta"]
    assert a.execute("SELECT courier FROM wl_contacts").fetchone()[0] == "경기"
    page = client.get("/work/ship?month=2026-12").get_data(as_text=True)
    assert "readonly: true" in page and "id=\"ms-save\"" not in page
    assert client.post("/work/ship/save", json={"rows": [{"client_name": "x"}]}).status_code == 403
    # 서버 프로그램은 계속 고칠 수 있음
    assert sc.post("/work/ship/save", json={"rows": [{"ship_date": "2026-12-03", "client_name": "나다"}]}).status_code == 200
    assert wlsync.auto_sync_once(a) is not None
    assert a.execute("SELECT COUNT(*) FROM wl_shipments").fetchone()[0] == 2


def test_admin_fetches_by_server_address(app, client, tmp_path, monkeypatch):
    """공유 폴더 없이 서버 PC 주소(http://IP:5100)로 사본을 받아 가져온다."""
    folder = tmp_path / "local_on_server"
    folder.mkdir()
    server, sc = _server(folder)
    from iclearbook import worklog as wlg
    with server.app_context():
        from iclearbook.db import get_db
        wlg.save_work(get_db(), {**{f: "" for f in wlg.WORK_FIELDS}, "work_date": "2026-12-01", "client_name": "가나상사",
                                 "job_name": "주소로가져오기", "order_qty": "5장"}, None, who="직원")
    sc.post("/work/ship/save", json={"rows": [{"ship_date": "2026-12-02", "client_name": "가나상사"}]})
    calls = []

    def fake_get(url, key="", timeout=15):
        calls.append(url)
        path = url.split("192.168.0.10:5100", 1)[1]
        r = sc.get(path, environ_base=STAFF, headers={"X-ICB-Key": key})
        assert r.status_code == 200
        return r.data
    # 서버 화면의 연결 코드
    acc = sc.get("/works/setup/access").get_data(as_text=True)
    import re
    code = re.search(r"ICB-[^<\s]+", acc).group(0)
    key = code.rsplit("-", 1)[1]
    code = f"ICB-192.168.0.10-5100-{key}"
    assert sc.get("/work/sync/db", environ_base=STAFF).status_code == 403  # 코드 모르면 못 받음
    monkeypatch.setattr(wlsync, "_get", fake_get)
    monkeypatch.setattr(wlsync, "_cache_dir", lambda: str(tmp_path / "cache"))
    (tmp_path / "cache").mkdir()
    bad = client.post("/works/setup/folder", data={"folder": "http://192.168.0.10:5100/work/", "auto": "1"},
                      follow_redirects=True).get_data(as_text=True)
    assert "연결 코드" in bad
    page = client.post("/works/setup/folder", data={"folder": code, "auto": "1"},
                       follow_redirects=True).get_data(as_text=True)
    assert "연결됐어요" in page and "서버 PC에 연결됨" in page
    a = _conn(app.config["DATABASE"])
    assert a.execute("SELECT value FROM settings WHERE key = 'worklog_folder'").fetchone()[0] == f"http://192.168.0.10:5100#{key}"
    assert code in page
    assert wlsync.auto_sync_once(a) is not None
    assert a.execute("SELECT COUNT(*) FROM work_logs WHERE job_name = '주소로가져오기'").fetchone()[0] == 1
    assert a.execute("SELECT COUNT(*) FROM wl_shipments").fetchone()[0] == 1
    n = len([c for c in calls if c.endswith("/work/sync/db")])
    wlsync.auto_sync_once(a)  # 바뀐 게 없으면 다시 받지 않는다
    assert len([c for c in calls if c.endswith("/work/sync/db")]) == n
    # 관리자 프로그램에는 사본 주소가 없다
    assert client.get("/work/sync/db").status_code == 404


def test_admin_works_live_embeds_server_pages(client, app):
    """관리자 작업일지 = 프로그램 안에 입력 화면. 서버 연결 코드가 있으면 서버 PC 화면을 띄워 거기 저장."""
    page = client.get("/works/live").get_data(as_text=True)
    assert 'id="live-frame"' in page and 'src="/work/sheet"' in page
    with app.app_context():
        from iclearbook.db import get_db
        db = get_db()
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('worklog_folder', 'http://10.0.0.5:5100#ABCDEFGH')")
        db.commit()
    page = client.get("/works/live?page=contacts").get_data(as_text=True)
    assert 'src="http://10.0.0.5:5100/work/contacts"' in page and "ABCDEFGH" not in page
    assert "작업 목록 (장부)" in page


def test_admin_link_and_fabric_kept_after_reimport(app, client, tmp_path):
    """관리자에서 연결한 거래처·정리한 원단 이름이 서버에서 다시 가져와도 되돌아가지 않는다 (2026-12-22 버그)."""
    folder = tmp_path / "share"
    folder.mkdir()
    a = _conn(app.config["DATABASE"])
    a.execute("INSERT INTO employees (name) VALUES ('직원가')")
    a.execute("INSERT INTO clients (name) VALUES ('가나상사')")
    a.commit()
    client.post("/works/setup/folder", data={"folder": str(folder)})
    client.post("/works/setup/folder/seed")
    sapp, s = _server(folder)
    s.post("/work/who", data={"name": "직원가"}, environ_base=STAFF)
    s.post("/work/sheet/save", environ_base=STAFF, json={"month": "2026-12", "rows": [
        _row(1, "작업1", client_name="가나 상사", fabric="가나 벌골")]})
    client.post("/works/setup/folder/import")
    client.post("/works/setup/client/link", data={"name": "가나 상사", "target": "__x"})  # 잘못 고름: 무시
    cid = a.execute("SELECT id FROM clients WHERE name = '가나상사'").fetchone()[0]
    client.post("/works/setup/client/link", data={"name": "가나 상사", "target": str(cid)})
    client.post("/works/setup/fabric/save", data={"old": "가나 벌골", "to": "가나섬유 벌집 골", "old_client": ""})
    # 서버에서 직원이 같은 작업을 고치고(예전 이름 그대로), 같은 이름으로 새 작업도 씀
    rows = s.get("/work/sheet/rows?month=2026-12", environ_base=STAFF).get_json()["rows"]
    old = rows[0]
    s.post("/work/sheet/save", environ_base=STAFF, json={"month": "2026-12", "rows": [
        {"key": 1, "id": old["id"], "updated_at": old["updated_at"], "values": {**old, "job_name": "작업1 고침"}},
        _row(2, "작업2", client_name="가나 상사", fabric="가나 벌골")]})
    client.post("/works/setup/folder/import")
    a = _conn(app.config["DATABASE"])
    got = sorted(tuple(r) for r in a.execute("SELECT job_name, client_id, client_name, fabric FROM work_logs"))
    assert got == [("작업1 고침", cid, "가나상사", "가나섬유 벌집 골"), ("작업2", cid, "가나상사", "가나섬유 벌집 골")]
    assert not any(wlsync.compare(a, str(folder))[k] for k in ("new", "changed", "deleted"))
