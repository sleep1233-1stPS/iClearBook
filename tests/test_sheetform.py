"""작업일지 양식 새로 만들기 (sheetform)."""
import io

import openpyxl
import pytest

from iclearbook import create_app, sheetform as sf, wlsync, worklog as wl
from iclearbook.db import get_db
from iclearbook.statements import generate_for_month
from tests.test_excel_map import picks, send

ITEMS = [("일자", "work_date", ""), ("거래처", "client_name", ""), ("작업명", "job_name", ""), ("소", "item", ""),
         ("대 형", "item", ""), ("색상", "text", ""), ("납품일", "press_done", "")]


def post_form(client, rows, unit="장", **kw):
    return client.post("/works/setup/form", data={"label": [r[0] for r in rows], "role": [r[1] for r in rows],
                                                  "slot": [r[2] for r in rows], "unit": unit}, **kw)


def save(client, **values):
    wid, at = values.pop("id", None), values.pop("updated_at", "")
    res = client.post("/work/sheet/save", json={"month": "2026-12", "rows": [
        {"key": 1, "id": wid, "updated_at": at, "values": values}]}).get_json()["results"][0]
    assert res["ok"], res
    return res["row"]


@pytest.fixture
def made(app, client):
    post_form(client, ITEMS)
    with app.app_context():
        assert [c["f"] for c in sf.get_form(get_db())["cols"]] == \
            ["work_date", "client_name", "job_name", "x1", "x2", "x3", "press_done"]
    return client


def test_new_form_reaches_the_statement(app, made):
    with app.app_context():
        db = get_db()
        cid = db.execute("INSERT INTO clients (name) VALUES ('가나상사')").lastrowid
        db.execute("INSERT INTO presets (client_id, category, name, unit, unit_price) VALUES (?, '유니폼', '소', '장', 500)", (cid,))
        db.commit()
    row = save(made, work_date="12/3", client_name="가나상사", job_name="티셔츠", x1="9", x2="1", x3="빨강", press_done="12/5")
    assert row["order_qty"] == "소 9장, 대형 1장" and row["x3"] == "빨강"
    with app.app_context():
        generate_for_month(get_db(), "2026-12")
        lines = [tuple(r) for r in get_db().execute("SELECT item_name, spec, qty, unit_price FROM statement_lines")]
        assert lines == [("12/3-티셔츠", "소 9장", 9, 500), ("12/3-티셔츠", "대형 1장", 1, 0)]


def test_bad_forms_are_refused(app, client):
    for rows, text in ((ITEMS[1:], "일자"), (ITEMS[:3] + ITEMS[6:], "수량"), (ITEMS[:6], "완료 날짜"),
                       (ITEMS + [("소", "text", "")], "두 번"), (ITEMS + [("", "text", "")], "비"),
                       (ITEMS + [("또 납품", "press_done", "")], "하나만")):
        assert text in post_form(client, rows).get_data(as_text=True)
    with app.app_context():
        assert sf.get_form(get_db()) is None


def test_hidden_columns_keep_their_values(app, client):
    """원래 작업일지로 적은 작업을 새 양식에서 고쳐도, 새 양식에 없는 칸은 지워지지 않는다."""
    old = save(client, work_date="12/3", client_name="가나상사", job_name="깃발", order_qty="10개", work_qty="51.6", unit="야드",
               equipment="엡손_승화", fabric="광목", note="메모", sample="샘플")
    post_form(client, ITEMS)
    new = save(client, id=old["id"], updated_at=old["updated_at"], work_date="2026-12-03", client_name="가나상사",
               job_name="깃발2", x1="", x2="", x3="", press_done="")
    for f in ("order_qty", "work_qty", "unit", "equipment", "fabric", "note", "sample"):
        assert new[f] == old[f], f
    client.post(f"/work/{old['id']}", data={"updated_at": new["updated_at"], "work_date": "2026-12-03", "client_name": "가나상사",
                                            "job_name": "깃발3", "x1": "2", "x2": "", "x3": "", "press_done": ""})
    with app.app_context():
        r = get_db().execute("SELECT * FROM work_logs").fetchone()
        assert (r["job_name"], r["order_qty"], r["work_qty"], r["equipment"], r["sample"]) == ("깃발3", "소 2장", 51.6, "엡손_승화", 1)


def test_removed_column_data_never_shows_under_a_new_name(app, made):
    save(made, work_date="12/3", client_name="가나상사", job_name="깃발", x1="1", x3="빨강")
    rows = [("일자", "work_date", ""), ("거래처", "client_name", ""), ("작업명", "job_name", ""), ("소", "item", "x1"),
            ("담당", "text", ""), ("납품일", "press_done", "")]
    post_form(made, rows)
    with app.app_context():
        form = sf.get_form(get_db())
        slot = {c["label"]: c["f"] for c in form["cols"]}
        assert slot["소"] == "x1" and slot["담당"] != "x3"
        assert [c["label"] for c in form["gone"]] == ["색상"]  # '대 형'은 적은 자료가 없어 칸을 돌려받는다
    assert "색상 다시 넣기" in made.get("/works/setup/form").get_data(as_text=True)
    post_form(made, rows + [("색상", "text", "x3")])
    with app.app_context():
        assert {c["label"]: c["f"] for c in sf.get_form(get_db())["cols"]}["색상"] == "x3"


def test_pages_and_excel_follow_the_form(app, made):
    save(made, work_date="12/3", client_name="가나상사", job_name="깃발", x1="9", x3="빨강", press_done="12/5")
    for url in ("/work/sheet?month=2026-12", "/work/?month=2026-12", "/work/new", "/work/1", "/works?month=2026-12",
                "/works/setup/align", "/works/setup/form", "/works/setup/form?start=ours"):
        r = made.get(url)
        assert r.status_code == 200, url
        if "start" not in url:
            html = r.get_data(as_text=True)
            assert "색상" in html or '"f": "x3"' in html, url  # 표는 JSON 으로 받아 그린다
    data = made.get("/work/excel?month=2026-12").data
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    assert [c.value for c in ws[1]] == ["No.", "일자", "거래처", "작업명", "소", "대 형", "색상", "납품일"]
    # 내려받은 엑셀을 다시 넣으면 열이 저절로 맞는다
    url = send(made, "/works/import", data).headers["Location"]
    form = picks(made.get(url).get_data(as_text=True))
    assert [form[f"c{i}"] for i in range(8)] == ["", "work_date", "client_name", "job_name", "x1", "x2", "x3", "press_done"]
    made.post(url, data={**form, "action": "import"})
    with app.app_context():
        r = get_db().execute("SELECT * FROM work_logs WHERE source_file != '프로그램'").fetchone()
        assert (r["x1"], r["x3"], r["order_qty"], r["press_done"]) == ("9", "빨강", "소 9장", "2026-12-05")


def test_turning_it_off_brings_back_the_original(app, made):
    made.post("/work/layout/sheet", json={"order": ["job_name", "work_date"]})
    made.post("/works/setup/form", data={"act": "off"})
    html = made.get("/work/sheet").get_data(as_text=True)
    assert '"form": null' in html and '"layout": {}' in html
    made.post("/works/setup/form", data={"act": "on"})
    assert '"f": "x3"' in made.get("/work/sheet").get_data(as_text=True)


def test_admin_follows_the_server_form(app, client, tmp_path):
    folder = tmp_path / "srv"
    folder.mkdir()
    server = create_app({"TESTING": True, "DATABASE": wlsync.db_path(str(folder)), "WORKLOG_ONLY": True,
                         "WORKLOG_FOLDER": str(folder)})
    sc = server.test_client()
    post_form(sc, ITEMS)
    save(sc, work_date="12/3", client_name="가나상사", job_name="깃발", x1="9", x3="빨강")
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO settings (key, value) VALUES ('worklog_folder', ?)", (str(folder),))
        db.commit()
        wlsync.auto_sync_once(db)
        r = db.execute("SELECT * FROM work_logs").fetchone()
        assert (r["x1"], r["x3"], r["order_qty"]) == ("9", "빨강", "소 9장")
        assert sf.labels(sf.get_form(db))["x3"] == "색상"
    assert "서버 PC의 작업일지 설정" in client.get("/works/setup/form").get_data(as_text=True)


def test_num_and_date_cells_are_checked():
    form = {"cols": [{"f": "x1", "label": "길이", "type": "num"}, {"f": "x2", "label": "시안일", "type": "date"}]}
    v = {"x1": "1,234,567", "x2": "2026-12-03"}
    assert sf.clean_values(form, v) == [] and v["x1"] == "1234567"
    assert len(sf.clean_values(form, {"x1": "많이", "x2": "언젠가"})) == 2
    assert set(sf.CUSTOM) <= set(wl.WORK_FIELDS)
