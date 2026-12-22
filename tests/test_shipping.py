import datetime as dt

from iclearbook import shipping


def test_norm_date_and_courier():
    t = dt.date(2026, 12, 21)
    assert shipping.norm_date("2026-1-2", t) == "2026-01-02"
    assert shipping.norm_date("1/2", t) == "2026-01-02"
    assert shipping.norm_date("260102", t) == "2026-01-02"
    assert shipping.norm_date("0102", t) == "2026-01-02"
    assert shipping.norm_date("엉뚱", t) == "엉뚱"
    assert shipping.norm_courier("경기택배") == "경기" and shipping.norm_courier("로젠") == "로젠"
    assert shipping.ledger_text({"ship_date": "2026-01-02", "pay": "선불", "receiver": "가나상사"}) == "1/2 - 택배선불 - 가나상사"


def test_contacts_and_shipments_save(client):
    assert client.get("/work/contacts").status_code == 200
    r = client.post("/work/contacts/save", json={"rows": [
        {"name": "가나상사", "phone": "010-0000-0000", "address": "어딘가", "note": "", "courier": "경기택배", "pay": "착불"},
        {"name": "", "phone": ""}]}).get_json()
    assert r["saved"] == 1 and r["contacts"]["가나상사"] == {"courier": "경기", "pay": "착불"}
    cid = r["rows"][0]["id"]
    r = client.post("/work/ship/save", json={"month": "2026-01", "rows": [
        {"ship_date": "2026-1-2", "client_name": "가나상사", "qty": "1", "courier": "경기", "pay": "선불",
         "receiver": "", "charge": "서비스", "memo_date": "", "packing": "소봉투1", "fee": "4,000"}]}).get_json()
    row = r["rows"][0]
    assert row["ship_date"] == "2026-01-02" and row["receiver"] == "가나상사" and row["fee"] == "4000"
    assert row["ledger"] == "1/2 - 택배선불 - 가나상사" and row["charge"] == "서비스"
    page = client.get("/work/ship?month=2026-01").get_data(as_text=True)
    import json
    assert "소봉투1" in json.loads(json.dumps(page)) or "\\uc18c\\ubd09\\ud22c1" in page
    # 지우기
    r = client.post("/work/ship/save", json={"month": "2026-01", "deleted": [row["id"]]}).get_json()
    assert r["rows"] == [] and r["deleted"] == 1
    r = client.post("/work/contacts/save", json={"deleted": [cid]}).get_json()
    assert r["rows"] == []


def test_staff_pc_can_open(client):
    remote = {"REMOTE_ADDR": "192.168.0.50"}
    assert client.get("/work/ship", environ_base=remote).status_code == 200
    assert client.get("/work/contacts", environ_base=remote).status_code == 200


def _book(rows):
    import io
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "아무 이름"
    ws.append(["회사 택배 관리"])  # 제목 줄이 있어도 머리글을 찾는다
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_excel_upload_and_download(client):
    import datetime as dt
    c = _book([["No.", "상호", "전화번호", "주소", "기타", "택배사(경기,일신,로젠)", "기본배송(착불,선불)"],
               [1, "가나상사", "010-0000-0000", "어딘가", "", "경기택배", "착불"]])
    r = client.post("/work/contacts/upload", data={"file": (c, "c.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302
    rows = client.post("/work/contacts/save", json={}).get_json()["rows"]
    assert rows[0]["name"] == "가나상사" and rows[0]["courier"] == "경기" and rows[0]["pay"] == "착불"
    head = ["No.", "출고일", "거래처명", "수량(EA)", "택배 업체", "배송 지불", "받는 업체", "입력", "장부입력", "날짜", "패킹", "택배비"]
    line = [1, dt.datetime(2026, 1, 2), "가나상사", 1, "경기", "선불", "가나상사", "서비스", "1/2 - 택배선불 - 가나상사", None, "소봉투1", None]
    for _ in range(2):  # 두 번 올려도 한 번만
        client.post("/work/ship/upload", data={"file": (_book([head, line]), "s.xlsx")}, content_type="multipart/form-data")
    rows = client.post("/work/ship/save", json={"month": "2026-01"}).get_json()["rows"]
    assert len(rows) == 1 and rows[0]["ship_date"] == "2026-01-02" and rows[0]["charge"] == "서비스"
    assert rows[0]["packing"] == "소봉투1" and rows[0]["qty"] == "1"
    x = client.get("/work/ship/excel?month=2026-01")
    import io
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(x.data)).active
    assert [c.value for c in ws[1]][:3] == ["No.", "출고일", "거래처명"] and ws["C2"].value == "가나상사"
    assert client.get("/work/contacts/excel").status_code == 200


def test_meta_colors_and_formula_saved(client):
    meta = {"fx": {"fee": "=4000+500", "qty": "bad"}, "bg": {"_row": "#fff2a8", "nope": "#000000"},
            "fg": {"pay": "#d00000", "fee": "red;x"}}
    r = client.post("/work/ship/save", json={"month": "2026-01", "rows": [
        {"ship_date": "2026-01-03", "client_name": "가나상사", "fee": "4500", "pay": "선불", "meta": meta}]}).get_json()
    m = r["rows"][0]["meta"]
    assert m["fx"].get("fee") == "=4000+500" and "qty" not in m["fx"]
    assert m["bg"] == {"_row": "#fff2a8"} and m["fg"] == {"pay": "#d00000"}
    rid = r["rows"][0]["id"]
    r = client.post("/work/ship/save", json={"month": "2026-01", "rows": [
        {"id": rid, "ship_date": "2026-01-03", "client_name": "가나상사", "fee": "4500", "pay": "선불", "meta": {}}]}).get_json()
    assert not r["rows"][0]["meta"].get("bg")
    r = client.post("/work/contacts/save", json={"rows": [
        {"name": "다라상회", "meta": {"bg": {"phone": "#cfe3ff"}}}]}).get_json()
    assert r["rows"][0]["meta"]["bg"] == {"phone": "#cfe3ff"}


def test_shortcut_script_no_wsh_host():
    import run
    s = run.shortcut_script("iClearBook 작업일지 서버", r"C:\p\pythonw.exe", '"C:\\p\\run.py" --worklog', r"C:\p", r"C:\it's\server.ico")
    assert "wscript.exe" not in s.lower() and "cscript" not in s.lower()
    assert "'C:\\it''s\\server.ico,0'" in s and "$l.Save()" in s


def test_meta_align_saved(client):
    r = client.post("/work/ship/save", json={"month": "2026-01", "rows": [
        {"ship_date": "2026-01-04", "client_name": "가나상사", "meta": {"al": {"client_name": "center", "_row": "right", "qty": "middle"}}}]}).get_json()
    assert r["rows"][0]["meta"]["al"] == {"client_name": "center", "_row": "right"}
    from iclearbook.work_views import _clean_meta
    assert '"al": {"client_name": "center"}' in _clean_meta({"al": {"client_name": "center", "nope": "left"}})


def test_launch_falls_back_to_console_off_windows():
    import run
    assert run.launch(False) == 2  # 윈도우가 아니면 bat 이 검은 창에서 그대로 켠다
    bat = open("run.bat", "rb").read()
    assert b"run.py --launch" in bat and b"\r\n" in bat and bat.isascii()
    assert b"run.py --launch --worklog" in open("run_worklog.bat", "rb").read()


def test_firewall_commands_cover_block_rules():
    from iclearbook import firewall
    cmds = firewall.commands([r"C:\Py38\pythonw.exe"])
    joined = [" ".join(c) for c in cmds]
    assert any("delete rule name=all dir=in program=C:\\Py38\\pythonw.exe" in j for j in joined)
    assert any("action=allow program=C:\\Py38\\pythonw.exe" in j for j in joined)
    assert any("localport=5000-5019,5100-5119" in j for j in joined)


def test_closewatch_asks_only_when_all_local_windows_closed():
    import time
    from iclearbook import closewatch
    closewatch.reset()
    asked = []
    ask = lambda: asked.append(1)
    closewatch.page_event("a", "open", ask, grace=0.2)
    closewatch.page_event("a", "close", ask, grace=0.2)
    closewatch.page_event("b", "open", ask, grace=0.2)  # 다른 화면으로 넘어감
    time.sleep(0.4)
    assert asked == []
    closewatch.page_event("b", "close", ask, grace=0.2)
    time.sleep(0.4)
    assert asked == [1]
    closewatch.reset()


def test_win_event_route(client):
    assert client.post("/work/win", data="open x").status_code == 204
    assert "sendBeacon" in client.get("/work/sheet").get_data(as_text=True)


def test_option_add_and_move_stay_on_tab(client):
    """기준 목록 더하기·▲▼ 뒤에 보던 탭으로 돌아오고, 화면에 스크롤 유지 스크립트가 있다."""
    r = client.post("/works/setup/option/add", data={"kind": "unit", "value": "가나단위"})
    assert r.headers["Location"].endswith("/works/setup/?tab=etc")
    ref = "http://localhost/works/setup/?tab=etc"
    r = client.post("/works/setup/option/add", data={"kind": "unit", "value": "다라단위"}, headers={"Referer": ref})
    assert r.headers["Location"] == ref
    from iclearbook.db import get_db
    with client.application.app_context():
        oid = get_db().execute("SELECT id FROM work_options WHERE value = '다라단위'").fetchone()["id"]
    r = client.post(f"/works/setup/option/{oid}/move/up", headers={"Referer": ref})
    assert r.headers["Location"] == ref
    html = client.get("/works/setup/?tab=etc").get_data(as_text=True)
    assert "icb-keep-scroll" in html
    assert "<script>" not in client.get("/work/").get_data(as_text=True).split("</title>")[0]
