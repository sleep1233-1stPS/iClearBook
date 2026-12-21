import io

from iclearbook.db import get_db
from tests.conftest import make_worklog, row


def add(client, cid, cat, name, unit, price):
    client.post("/presets/add", data={"client_id": str(cid), "category": cat, "name": name, "unit": unit, "unit_price": str(price)})


def price_of(app, name, cid=1):
    with app.app_context():
        return get_db().execute("SELECT unit_price FROM presets WHERE name = ? AND client_id = ?", (name, cid)).fetchone()[0]


def setup(client, tmp_path):
    f = make_worklog(tmp_path / "w.xlsx", [row(1, (2026, 11, 10), "가나FC", "MCP", 15.3),
                                           row(2, (2026, 11, 11), "다라FC", "레드문", 3)])
    with open(f, "rb") as fh:
        client.post("/works/import", data={"file": (io.BytesIO(fh.read()), "w.xlsx")}, content_type="multipart/form-data")
    add(client, 1, "재단", "반팔상의", "장", 1300)   # id 1
    add(client, 1, "재단", "하의", "장", 500)        # id 2
    add(client, 1, "유니폼", "반팔세트", "벌", 0)    # id 3
    add(client, 1, "부속", "주머니", "장", 200)      # id 4
    add(client, 1, "부속", "지퍼", "장", 1000)       # id 5
    client.post("/presets/3/parts/add", data={"part_id": "1", "qty": "1"})
    client.post("/presets/3/parts/add", data={"part_id": "2", "qty": "1"})


def test_set_price_is_sum_of_parts_and_follows_changes(client, app, tmp_path):
    setup(client, tmp_path)
    assert price_of(app, "반팔세트") == 1800
    client.post("/presets/2/update", data={"name": "하의", "unit": "장", "unit_price": "600"})
    assert price_of(app, "반팔세트") == 1900
    page = client.get("/clients/1/prices").get_data(as_text=True)
    assert "구성:" in page and "+ 재단 부위 넣기" in page
    with app.app_context():
        pp = get_db().execute("SELECT id FROM preset_parts WHERE part_id = 2").fetchone()[0]
    client.post(f"/presets/parts/{pp}/delete")
    assert price_of(app, "반팔세트") == 1300


def test_copy_keeps_set_composition(client, app, tmp_path):
    setup(client, tmp_path)
    client.post("/clients/2/presets/copy", data={"source": "1"})
    assert price_of(app, "반팔세트", cid=2) == 1800
    client.post("/clients/2/presets/copy", data={"source": "1"})  # 다시 복사해도 구성이 두 배가 되지 않음
    assert price_of(app, "반팔세트", cid=2) == 1800
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM presets WHERE client_id = 2").fetchone()[0] == 5


def test_calculator_adds_set_plus_extras_line(client, app, tmp_path):
    setup(client, tmp_path)
    client.post("/statements/generate", data={"month": "2026-11"})
    page = client.get("/statements/1").get_data(as_text=True)
    assert "재단 계산기" in page and "주머니 +200" in page
    res = client.post("/statements/1/lines/calc", data={"item_name": "11/10-MCP", "base_id": "3", "extra_id": ["4", "5"], "qty": "8"},
                      follow_redirects=True)
    assert "단가 3,000원" in res.get_data(as_text=True)
    with app.app_context():
        line = get_db().execute("SELECT * FROM statement_lines WHERE spec LIKE '반팔세트%'").fetchone()
    assert line["spec"] == "반팔세트 + 주머니 + 지퍼 8벌" and line["unit_price"] == 3000 and line["qty"] == 8
    assert line["item_name"] == "11/10-MCP" and line["work_log_id"] is not None
    # 다른 업체 프리셋은 쓸 수 없다
    client.post("/clients/2/presets/copy", data={"source": "1"})
    res = client.post("/statements/1/lines/calc", data={"item_name": "x", "base_id": "8", "qty": "1"}, follow_redirects=True)
    assert "골라 주세요" in res.get_data(as_text=True)
