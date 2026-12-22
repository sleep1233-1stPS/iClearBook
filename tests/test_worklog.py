"""작업일지 프로그램(직원용 화면·기준 목록·직원 PC 접속 제한) 테스트. 이름·업체는 모두 가짜."""
import io
import sqlite3

import openpyxl

from iclearbook import statements, worklog
from iclearbook.importer import read_worklog

STAFF = {"REMOTE_ADDR": "192.168.0.23"}


def _db(app):
    conn = sqlite3.connect(app.config["DATABASE"])
    conn.row_factory = sqlite3.Row
    return conn


def _setup(app, employees=("직원가", "직원나")):
    conn = _db(app)
    for n in employees:
        conn.execute("INSERT INTO employees (name) VALUES (?)", (n,))
    conn.execute("INSERT INTO clients (name) VALUES ('가나상사')")
    conn.commit()
    conn.close()


def _login(client, name="직원가", env=None):
    return client.post("/work/who", data={"name": name}, environ_base=env or {})


def _work(**kw):
    data = {"work_date": "2026-12-03", "writer": "직원가", "client_name": "가나상사", "job_name": "에코백",
            "order_qty": "200개", "work_qty": "41.6", "unit": "야드", "equipment": "엡손_승화", "machine": "1호",
            "profile": "3P RGB_230%", "material": "한솔_70g", "fabric": "", "temperature": "206", "speed": "13"}
    data.update(kw)
    return data


def test_defaults_seeded_from_company_sheet(app):
    with app.app_context():
        conn = _db(app)
        opts = worklog.options(conn)
    assert opts["equipment"][:2] == ["엡손_승화", "신장비_승화"]
    assert opts["machine"]["옵셋"] == ["UVDTF", "DTF"]
    assert "3P RGB_230%" in opts["profile"]["엡손_승화|1호"]
    assert "한솔_70g" in opts["material"]["엡손_승화"]
    assert opts["unit"] == ["야드", "미터", "장", "벌", "개"]


def test_staff_pc_sees_only_worklog(app, client):
    _setup(app)
    assert client.get("/clients", environ_base=STAFF).status_code == 403
    assert client.get("/erp/employees", environ_base=STAFF).status_code == 403
    assert client.get("/settings", environ_base=STAFF).status_code == 403
    assert client.post("/shutdown", environ_base=STAFF).status_code == 403
    assert client.get("/works/setup/", environ_base=STAFF).status_code == 403
    r = client.get("/", environ_base=STAFF)
    assert r.status_code == 302 and "/work/" in r.headers["Location"]
    r = client.get("/work/", environ_base=STAFF)  # 이름 고르기 없이 바로 열린다
    assert r.status_code == 200 and "작업 목록" in r.get_data(as_text=True)
    assert "급여" not in r.get_data(as_text=True)
    assert client.get("/static/style.css", environ_base=STAFF).status_code == 200
    # 서버 PC 자신은 다 열린다
    assert client.get("/clients").status_code == 200


def test_no_name_step(app, client):
    _setup(app)
    r = client.get("/work/")
    assert r.status_code == 200 and "/work/who" not in r.get_data(as_text=True)


def test_staff_entry_flows_to_statement_when_done(app, client):
    _setup(app)
    _login(client)
    r = client.post("/work/new", data=_work())
    assert r.status_code == 302
    conn = _db(app)
    w = conn.execute("SELECT * FROM work_logs").fetchone()
    assert w["source_file"] == "프로그램" and w["source_no"] == 1
    assert w["ledger_name"] == "12/3-에코백"
    assert w["client_id"] is not None and w["created_by"] == "직원가" and w["print_writer"] == "직원가"
    # 아직 인쇄·프레스 완료 전 → 명세서에 안 들어감
    assert statements.generate_for_month(conn, "2026-12")["works"] == 0
    client.post(f"/work/{w['id']}/done/print")
    conn = _db(app)
    assert conn.execute("SELECT print_done FROM work_logs").fetchone()[0]
    assert statements.generate_for_month(conn, "2026-12")["works"] == 1
    # 명세서에 들어간 작업은 직원이 고치거나 지울 수 없다
    r = client.post(f"/work/{w['id']}", data=_work(job_name="바뀜"), follow_redirects=True)
    assert "고칠 수 없습니다" in r.get_data(as_text=True)
    client.post(f"/work/{w['id']}/delete")
    assert _db(app).execute("SELECT job_name FROM work_logs").fetchone()[0] == "에코백"


def test_sample_is_marked_but_still_billed(app, client):
    _setup(app)
    _login(client)
    client.post("/work/new", data=_work(sample="1", print_done="2026-12-03"))
    conn = _db(app)
    w = conn.execute("SELECT ledger_status, sample FROM work_logs").fetchone()
    assert w["sample"] == 1 and w["ledger_status"] == ""
    assert statements.generate_for_month(conn, "2026-12")["works"] == 1  # 돈 받을 때도 있어 빼지 않는다
    flag = conn.execute("SELECT flag FROM statement_lines").fetchone()[0]
    assert flag.startswith("샘플·테스트 작업: 청구할지 확인")


def test_old_service_rows_migrated(app, tmp_path):
    from iclearbook import db as dbm
    conn = _db(app)
    conn.execute("INSERT INTO work_logs (source_file, source_no, ledger_status) VALUES ('프로그램', 1, '서비스')")
    conn.execute("INSERT INTO work_logs (source_file, source_no, ledger_status) VALUES ('11월.xlsx', 1, '서비스')")
    conn.commit()
    dbm.init_db(app.config["DATABASE"])
    got = conn.execute("SELECT source_file, ledger_status, sample FROM work_logs ORDER BY id").fetchall()
    assert [tuple(r) for r in got] == [("프로그램", "", 1), ("11월.xlsx", "서비스", 0)]


def test_new_fabric_goes_pending_and_merges(app, client):
    _setup(app)
    _login(client)
    conn = _db(app)
    worklog.add_option(conn, "fabric", "가나섬유 벌집 골")
    conn.commit()
    client.post("/work/new", data=_work(fabric="가나섬유  벌골"))
    conn = _db(app)
    p = conn.execute("SELECT * FROM work_options WHERE kind='fabric' AND value='가나섬유 벌골'").fetchone()
    assert p["status"] == "확인 필요"
    # 관리자: 이름을 기준 이름으로 고치면 기록도 바뀌고 하나로 합쳐진다
    fabs = conn.execute("SELECT id, value FROM work_options WHERE kind='fabric'").fetchall()
    form = {"oid": [str(f["id"]) for f in fabs]}
    for f in fabs:
        form[f"name_{f['id']}"] = "가나섬유 벌집 골" if f["value"] == "가나섬유 벌골" else f["value"]
    client.post("/works/setup/fabric/save", data=form)
    conn = _db(app)
    assert conn.execute("SELECT fabric FROM work_logs").fetchone()[0] == "가나섬유 벌집 골"
    assert [r[0] for r in conn.execute("SELECT value FROM work_options WHERE kind='fabric'")] == ["가나섬유 벌집 골"]


def test_old_excel_fabric_names_suggest_and_merge(app, client):
    conn = _db(app)
    worklog.add_option(conn, "fabric", "가나섬유 벌집 골")
    for i, name in enumerate(["가나섬유 벌골", "가나섬유 벌집 골", "다라 도비우븐"]):
        conn.execute("INSERT INTO work_logs (source_file, source_no, fabric) VALUES ('11월.xlsx', ?, ?)", (i, name))
    conn.commit()
    un = {u["name"]: u for u in worklog.unlisted_fabrics(conn)}
    assert set(un) == {"가나섬유 벌골", "다라 도비우븐"}
    assert un["가나섬유 벌골"]["suggest"] == "가나섬유 벌집 골"
    assert un["다라 도비우븐"]["suggest"] == ""
    client.post("/works/setup/fabric/save", data={"old": ["가나섬유 벌골", "다라 도비우븐"],
                                                  "to": ["가나섬유 벌집 골", "다라 도비우븐"], "old_client": ["", ""]})
    conn = _db(app)
    assert {r[0] for r in conn.execute("SELECT fabric FROM work_logs")} == {"가나섬유 벌집 골", "다라 도비우븐"}
    assert {r[0] for r in conn.execute("SELECT value FROM work_options WHERE kind='fabric'")} == \
        {"가나섬유 벌집 골", "다라 도비우븐"}


def test_unknown_client_linked_by_admin(app, client):
    _setup(app)
    _login(client)
    client.post("/work/new", data=_work(client_name="가나 상사", print_done="2026-12-03"))
    conn = _db(app)
    assert conn.execute("SELECT client_id FROM work_logs").fetchone()[0] is None
    cid = conn.execute("SELECT id FROM clients WHERE name='가나상사'").fetchone()[0]
    client.post("/works/setup/client/link", data={"name": "가나 상사", "target": str(cid)})
    w = _db(app).execute("SELECT client_id, client_name FROM work_logs").fetchone()
    assert w["client_id"] == cid and w["client_name"] == "가나상사"


def test_unknown_clients_linked_in_one_go(app, client):
    _setup(app)
    _login(client)
    for n in ("가나 상사", "다라무역", "마바상회"):
        client.post("/work/new", data=_work(client_name=n, print_done="2026-12-03"))
    cid = _db(app).execute("SELECT id FROM clients WHERE name='가나상사'").fetchone()[0]
    r = client.post("/works/setup/client/link", follow_redirects=True,
                    data={"name": ["가나 상사", "다라무역"], "target": [str(cid), "__new__"]})
    assert "2개 업체" in r.get_data(as_text=True)
    rows = dict(_db(app).execute("SELECT client_name, client_id FROM work_logs").fetchall())
    assert rows["가나상사"] == cid and rows["다라무역"] and rows["마바상회"] is None


def test_edit_conflict_warns(app, client):
    _setup(app)
    _login(client)
    client.post("/work/new", data=_work())
    wid = _db(app).execute("SELECT id FROM work_logs").fetchone()[0]
    r = client.post(f"/work/{wid}", data=_work(job_name="내 수정", updated_at="옛날값"))
    assert r.status_code == 200 and "먼저 고쳤습니다" in r.get_data(as_text=True)
    assert _db(app).execute("SELECT job_name FROM work_logs").fetchone()[0] == "에코백"


def test_excel_export_same_layout_reimportable(app, client, tmp_path):
    _setup(app)
    _login(client)
    client.post("/work/new", data=_work(fabric="광목", print_done="2026-12-04"))
    client.post("/work/new", data=_work(job_name="샘플", sample="1"))
    r = client.get("/work/excel?month=2026-12")
    assert r.status_code == 200
    path = tmp_path / "out.xlsx"
    path.write_bytes(r.data)
    wb = openpyxl.load_workbook(io.BytesIO(r.data))
    assert wb.sheetnames == ["생산 작업 이력"]
    rows = read_worklog(str(path))
    assert [x["job_name"] for x in rows] == ["에코백", "샘플"]
    assert rows[0]["fabric"] == "광목" and rows[0]["work_qty"] == 41.6 and rows[1]["ledger_status"] == "샘플"


def test_options_from_company_workbook(tmp_path):
    from openpyxl.workbook.defined_name import DefinedName
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "기준정보"
    for i, v in enumerate(["새장비"], 1):
        ws.cell(i, 1, v)
    ws["B1"], ws["B2"], ws["B3"] = "1호", "-", None
    ws["C1"], ws["C2"] = "P1", "추가할것"
    ws["D1"], ws["D2"] = "종이A", "종이B"
    for name, ref in [("새장비", "$B$1:$B$3"), ("새장비_1호", "$C$1:$C$2"), ("새장비_원자재", "$D$1:$D$2")]:
        wb.defined_names[name] = DefinedName(name, attr_text=f"기준정보!{ref}")
    opts = worklog.options_from_workbook(wb)
    assert opts == {"equipment": ["새장비"], "machine": {"새장비": ["1호"]},
                    "profile": {"새장비|1호": ["P1"]}, "material": {"새장비": ["종이A", "종이B"]}}


def test_admin_pages_and_launcher(app, client):
    _setup(app)
    assert client.get("/works/setup/?tab=fabric").status_code == 200
    assert client.get("/works/setup/?tab=machine").status_code == 200
    assert client.get("/works/setup/?tab=etc").status_code == 200
    assert client.get("/works/setup/?tab=client").status_code == 200
    client.post("/works/setup/access", data={"staff_access": "1"})
    r = client.get("/works/setup/access")
    assert "작업일지_설치.bat" in r.get_data(as_text=True)
    r = client.get("/works/setup/access/launcher?ip=192.168.0.5")
    bat = r.data.decode("ascii")  # 바로가기는 켤 때마다 서버에서 최신 실행 스크립트를 받는다
    assert 'set "S=http://192.168.0.5:80"' in bat and "/work/launcher-run.bat" in bat and "\r\n" in bat
    run = client.get("/work/launcher-run.bat").data.decode("ascii")
    assert "msedge.exe" in run and "chrome.exe" in run and "--app=%URL%" in run and "/work/?lv=" in run
    assert client.get("/works").status_code == 200


def test_option_add_delete_cascade(app, client):
    client.post("/works/setup/option/add", data={"kind": "equipment", "value": "테스트장비"})
    client.post("/works/setup/option/add", data={"kind": "machine", "parent": "테스트장비", "value": "1호, 2호"})
    client.post("/works/setup/option/add", data={"kind": "profile", "parent": "테스트장비|1호", "value": "P"})
    conn = _db(app)
    assert worklog.options(conn)["machine"]["테스트장비"] == ["1호", "2호"]
    oid = conn.execute("SELECT id FROM work_options WHERE kind='equipment' AND value='테스트장비'").fetchone()[0]
    client.post(f"/works/setup/option/{oid}/delete")
    conn = _db(app)
    assert conn.execute("SELECT COUNT(*) FROM work_options WHERE value='테스트장비' OR parent LIKE '테스트장비%'"
                        ).fetchone()[0] == 0


def test_sheet_save_batch(app, client):
    _setup(app)
    _login(client)
    assert client.get("/work/sheet?month=2026-12").status_code == 200
    rows = [
        {"key": 1, "id": None, "values": {"work_date": "12/5", "client_name": "가나상사", "job_name": "쿠션",
                                          "work_qty": "5+2.5", "unit": "야드", "equipment": "엡손_승화", "machine": "9호",
                                          "fabric": "새원단", "sample": "서비스"}},
        {"key": 2, "id": None, "values": {"work_date": "", "client_name": "가나상사", "job_name": "날짜없음"}},
        {"key": 3, "id": None, "values": {"work_date": "12/6", "client_name": "가나상사", "job_name": "x", "work_qty": "abc"}},
    ]
    res = client.post("/work/sheet/save", json={"month": "2026-12", "rows": rows}).get_json()["results"]
    assert res[0]["ok"] and res[0]["row"]["work_date"] == "2026-12-05" and res[0]["row"]["work_qty"] == "7.5"
    assert res[0]["row"]["sample"] == "샘플" and res[0]["row"]["machine"] == "9호"
    assert res[0]["row"]["writer"] == "직원가" and res[0]["row"]["ledger_name"] == "12/5-쿠션"
    assert not res[1]["ok"] and "일자" in res[1]["error"]
    assert not res[2]["ok"] and "작업량" in res[2]["error"]
    wid, upd = res[0]["row"]["id"], res[0]["row"]["updated_at"]
    # 고치기: 오래된 updated_at 이면 거절, 맞으면 저장
    bad = client.post("/work/sheet/save", json={"rows": [{"key": 1, "id": wid, "updated_at": "x",
                                                           "values": {**rows[0]["values"], "job_name": "바뀜"}}]})
    b = bad.get_json()["results"][0]
    assert not b["ok"] and b["conflict"] and b["theirs"]["job_name"] == "쿠션" and b["by"] == "직원가"
    good = client.post("/work/sheet/save", json={"month": "2026-12", "rows": [
        {"key": 1, "id": wid, "updated_at": upd, "values": {**rows[0]["values"], "job_name": "바뀜"}}]})
    assert good.get_json()["results"][0]["row"]["job_name"] == "바뀜"
    assert "새원단" in good.get_json()["pending"]
    # 여러 줄 지우기
    r = client.post("/work/delete-many", json={"ids": [wid, 99999]}).get_json()
    assert r["deleted"] == [wid] and r["skipped"] == 1
    # 지워진 작업을 고치려 하면 '지움' 충돌, 그 달 작업 다시 읽기
    gone = client.post("/work/sheet/save", json={"rows": [{"key": 9, "id": wid, "updated_at": upd,
                                                            "values": rows[0]["values"]}]}).get_json()["results"][0]
    assert gone["conflict"] and gone["deleted"]
    assert all(x["id"] != wid for x in client.get("/work/sheet/rows?month=2026-12").get_json()["rows"])


def test_save_work_expect_conflict(app):
    with app.app_context():
        from iclearbook.db import get_db
        db = get_db()
        v = {f: "" for f in worklog.WORK_FIELDS}
        v.update(work_date="2026-12-05", client_name="가나상사", job_name="a", work_qty=None, print_done=None, press_done=None)
        wid = worklog.save_work(db, v, who="갑")
        upd = db.execute("SELECT updated_at FROM work_logs WHERE id = ?", (wid,)).fetchone()[0]
        worklog.save_work(db, {**v, "job_name": "b"}, wid, who="을", expect=upd)
        import pytest
        with pytest.raises(worklog.Conflict):
            worklog.save_work(db, {**v, "job_name": "c"}, wid, who="갑", expect=upd)
        assert db.execute("SELECT job_name FROM work_logs WHERE id = ?", (wid,)).fetchone()[0] == "b"


def test_client_fabric_presets(app, client):
    _setup(app)
    _login(client)
    client.post("/work/new", data=_work(fabric="가나 전용원단", print_done="2026-12-03"))
    client.post("/work/new", data=_work(fabric="가나 전용원단"))
    conn = _db(app)
    assert worklog.client_fabrics(conn)["가나상사"] == ["가나 전용원단"]
    o = conn.execute("SELECT o.status, c.name FROM work_options o JOIN clients c ON c.id = o.client_id "
                     "WHERE value = '가나 전용원단'").fetchone()
    assert o["name"] == "가나상사"


def test_parse_helpers():
    import datetime as dt
    base = dt.date(2026, 12, 1)
    assert worklog.parse_date("12/3", base) == "2026-12-03"
    assert worklog.parse_date("3", base) == "2026-12-03"
    assert worklog.parse_date("2026.11.3", base) == "2026-11-03"
    assert worklog.parse_date("13/40", base) is None
    assert worklog.parse_date("261220", base) == "2026-12-20"
    assert worklog.parse_date("1220", base) == "2026-12-20"
    assert worklog.parse_date("20261220", base) == "2026-12-20"
    assert worklog.parse_date("20", base) == "2026-12-20"
    assert worklog.parse_qty("=41.6+10") == 51.6 and worklog.parse_qty("1,200") == 1200 and worklog.parse_qty("") is None
    for bad in ("abc", "__import__('os')", "2**99999"):
        try:
            worklog.parse_qty(bad)
            assert False, bad
        except ValueError:
            pass


def test_sheet_keeps_formula_and_colors(client):
    """표 입력의 수식(=55+12)과 칸·줄 색은 저장되고 다시 열면 그대로 온다. 이상한 값은 버린다."""
    import json, re
    meta = {"fx": {"work_qty": "=55+12", "job_name": "<script>"}, "bg": {"_row": "#fff2a8", "unit": "red"},
            "fg": {"job_name": "#d00000", "nope": "#000000"}}
    row = {"work_date": "2026-12-20", "client_name": "가나상사", "job_name": "수식", "work_qty": "+55+12"}
    r = client.post("/work/sheet/save", json={"month": "2026-12", "rows": [{"key": 1, "values": row, "meta": meta}]})
    res = r.get_json()["results"][0]
    assert res["ok"] and res["row"]["work_qty"] == "67"
    assert res["row"]["meta"] == {"fx": {"work_qty": "=55+12"}, "bg": {"_row": "#fff2a8"}, "fg": {"job_name": "#d00000"}}
    page = client.get("/work/sheet?month=2026-12").get_data(as_text=True)
    data = json.loads(re.search(r'id="sheet-data"[^>]*>(.*?)</script>', page, re.S).group(1))
    assert data["rows"][0]["meta"]["fx"] == {"work_qty": "=55+12"}


def test_launcher_registers_folder_opener(client):
    """작업일지.bat 이 폴더 열기(iclearbook-open:)를 이 PC 사용자 영역에 등록한다. 폴더일 때만 탐색기로 연다."""
    bat = client.get("/work/launcher-run.bat").data.decode("ascii")
    assert "HKCU\\Software\\Classes\\iclearbook-open" in bat and '"URL Protocol"' in bat
    assert "FolderExists(p) Then CreateObject(\"Shell.Application\").Explore p" in bat
    assert '"&H"' in bat and "\r\n" in bat


def test_old_shortcut_gets_update_banner(client):
    """옛 바로가기(주소에 lv 없음)로 연 직원 화면엔 '새 바로가기 받기'가 있고, 직원 PC에서도 받을 수 있다."""
    remote = {"REMOTE_ADDR": "192.168.0.30"}
    client.post("/works/setup/access", data={"staff_access": "1"})
    page = client.get("/work/sheet", environ_base=remote).get_data(as_text=True)
    assert 'id="lv-banner"' in page and "/work/launcher" in page
    r = client.get("/work/launcher", environ_base=remote)
    assert r.status_code == 200 and "launcher-run.bat" in r.data.decode("ascii")
    assert client.get("/work/launcher-run.bat", environ_base=remote).status_code == 200


def test_folder_opener_file(client):
    bat = client.get("/work/folder-opener.bat", environ_base={"REMOTE_ADDR": "192.168.0.30"}).data.decode("ascii")
    assert "iclearbook-open\\shell\\open\\command" in bat and 'start "" "iclearbook-open:0043003a005c"' in bat


def test_help_page_staff_and_local(tmp_path):
    from iclearbook import create_app
    app = create_app({"DATABASE": str(tmp_path / "h.db"), "TESTING": True, "WORKLOG_ONLY": True})
    c = app.test_client()
    staff = c.get("/work/help", environ_base={"REMOTE_ADDR": "192.168.0.50"}).get_data(as_text=True)
    assert "폴더열기_등록.bat" in staff and "서버 PC (작업일지 서버)" not in staff
    local = c.get("/work/help").get_data(as_text=True)
    assert "서버 PC (작업일지 서버)" in local and "관리자 PC" not in local
    tab = c.get("/works/setup/help").get_data(as_text=True)
    assert "문제 해결" in tab and "방화벽" in tab
    assert c.get("/works/setup/help", environ_base={"REMOTE_ADDR": "192.168.0.50"}).status_code in (302, 403)


def test_help_tab_admin_shows_admin_items(client):
    html = client.get("/works/setup/help").get_data(as_text=True)
    assert "관리자 PC" in html and "서버 폴더에서 가져오기" in html


def test_launcher_makes_desktop_icon(client):
    """직원 PC: 받은 설치 파일을 어디서 실행하든 바탕화면에 '작업일지' 아이콘(검은 창 없이 켜짐)을 만든다."""
    r = client.get("/work/launcher")
    assert "%EC%9E%91%EC%97%85%EC%9D%BC%EC%A7%80_%EC%84%A4%EC%B9%98.bat" in r.headers["Content-Disposition"]
    run = client.get("/work/launcher-run.bat").data.decode("ascii")
    assert "/static/icons/staff.ico" in run and "start.vbs" in run and "CreateShortcut" in run
    assert r'if "%ICB_LNK%"=="1" if exist "%D%\icon-2.txt" goto icon_done' in run  # 아이콘으로 켰을 땐 다시 만들지 않음
    # 배치 파일 안에서 VBS 의 & 는 모두 ^& 로 (그냥 & 면 명령이 끊김)
    for line in run.split("\r\n"):
        if line.startswith((">", ">>")) and " echo " in line:
            body = line.split(" echo ", 1)[1]
            outside = body.split('"')[::2]  # 따옴표 밖 부분
            assert all("&" not in part.replace("^&", "") for part in outside), line
    assert client.get("/static/icons/staff.ico").status_code == 200


def test_alive_and_server_quit(tmp_path, client):
    assert client.get("/work/alive").data == b"iclearbook admin"
    from iclearbook import create_app
    app = create_app({"DATABASE": str(tmp_path / "q.db"), "TESTING": True, "WORKLOG_ONLY": True})
    c = app.test_client()
    assert c.get("/work/alive").data == b"iclearbook worklog"
    assert "서버 끄기" in c.get("/works/setup/help").get_data(as_text=True)
    assert "껐습니다" in c.post("/works/setup/quit").get_data(as_text=True)
    assert client.post("/works/setup/quit").status_code == 404


def test_dash_work_qty_is_zero_and_kept_blank_on_statement():
    """작업량 '-' = 수량을 다른 줄에 합쳐 적은 줄 → 0 으로 저장. 명세서엔 칸 맞춰 넣되 수량은 비우고 확인 표시 (발주량 추정 안 함)."""
    from iclearbook import statements, worklog
    assert worklog.parse_qty("-") == 0.0 and worklog.parse_qty(" — ") == 0.0
    w = {"work_qty": 0.0, "unit": "장", "ledger_name": "12/3-티", "order_qty": "긴바지 3장"}
    presets = [{"id": 1, "name": "긴바지", "unit": "장", "unit_price": 500, "category": "인쇄"}]
    got = statements.guess_lines(w, presets)
    assert len(got) == 1 and got[0]["qty"] == 0 and got[0]["unit_price"] == 500 and "'-'" in got[0]["flag"]
    assert statements.guess_lines(dict(w, work_qty=None), presets)[0]["qty"] == 3  # 빈 칸이면 발주량으로 추정함 (비교)


def test_window_icon_by_pc(client, app):
    """창 아이콘: 이 PC(관리자 모드) = 남색, 다른 PC(직원) = 주황. 직원 바로가기는 크롬을 엣지보다 먼저 찾는다."""
    assert "icons/admin.png" in client.get("/work/").get_data(as_text=True)
    assert "icons/staff.png" in client.get("/work/", environ_base={"REMOTE_ADDR": "192.168.0.50"}).get_data(as_text=True)
    run = client.get("/work/launcher-run.bat", environ_base={"REMOTE_ADDR": "192.168.0.50"}).get_data(as_text=True)
    assert run.index("chrome.exe") < run.index("msedge.exe")


def test_shared_layout_align_and_one_window(client, app):
    """열 순서·너비는 서버에 저장해 모든 PC가 같이 쓰고, 표 기본 정렬은 설정에서. 작업일지 화면엔 창 두 개 알림."""
    import json
    assert client.post("/work/layout/sheet", json={"order": ["job_name", "work_date"], "w": {"job_name": 300, "x": 5}, "rh": 30}).json["ok"]
    page = client.get("/work/sheet").get_data(as_text=True)
    data = json.loads(page.split('id="sheet-data" type="application/json">')[1].split("</script>")[0])
    assert data["layout"] == {"order": ["job_name", "work_date"], "w": {"job_name": 300}, "rh": 30}
    assert "icb-worklog-window" in page
    client.post("/works/setup/align", data={"sheet:_all": "center", "sheet:work_qty": "right", "ship:qty": "left", "contacts:name": "bogus"})
    data = json.loads(client.get("/work/sheet").get_data(as_text=True).split('id="sheet-data" type="application/json">')[1].split("</script>")[0])
    assert data["align"] == {"_all": "center", "work_qty": "right"}
    assert '"qty": "left"' in client.get("/work/ship").get_data(as_text=True)
    assert "표 정렬·모양" in client.get("/works/setup/align").get_data(as_text=True)
    client.post("/works/setup/align/layout-reset/sheet")
    assert client.post("/work/layout/nope", json={}).status_code == 404
    data = json.loads(client.get("/work/sheet").get_data(as_text=True).split('id="sheet-data" type="application/json">')[1].split("</script>")[0])
    assert data["layout"] == {}


def test_admin_renames_survive_reimport_and_new_work(app, client, tmp_path):
    """관리자가 연결한 거래처·정리한 원단 이름이 서버에서 다시 가져와도 되돌아가지 않는다 (2026-12-22)."""
    from iclearbook import wlsync
    from iclearbook import worklog as wlg
    _setup(app)
    _login(client)
    conn = _db(app)
    cid = conn.execute("SELECT id FROM clients WHERE name='가나상사'").fetchone()[0]
    wlg.add_option(conn, "fabric", "가나섬유 벌집 골")
    conn.execute("INSERT INTO work_logs (uid, source_file, source_no, client_name, fabric, work_date) "
                 "VALUES ('u1', ?, 1, '가나 상사', '가나 벌골', '2026-12-03')", (wlg.PROGRAM_SOURCE,))
    conn.commit()
    client.post("/works/setup/client/link", data={"name": "가나 상사", "target": str(cid)})
    client.post("/works/setup/fabric/save", data={"old": "가나 벌골", "to": "가나섬유 벌집 골", "old_client": ""})
    conn = _db(app)
    theirs = {"uid": "u1", "client_name": "가나 상사", "fabric": "가나 벌골"}
    wlg.apply_aliases(conn, theirs)
    assert theirs == {"uid": "u1", "client_name": "가나상사", "fabric": "가나섬유 벌집 골"}
    # 직원이 예전 이름으로 새로 쓴 작업도 정리한 이름으로
    wid = wlg.save_work(conn, {"client_name": "가나 상사", "fabric": "가나 벌골", "work_date": "2026-12-04"})
    r = conn.execute("SELECT client_id, client_name, fabric FROM work_logs WHERE id = ?", (wid,)).fetchone()
    assert (r["client_id"], r["client_name"], r["fabric"]) == (cid, "가나상사", "가나섬유 벌집 골")
