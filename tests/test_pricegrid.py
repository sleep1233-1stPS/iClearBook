"""거래처 단가표: 원단·특별 단가 고르기, 인쇄 구간, 저장, 초안. (이름·단가는 모두 지어낸 것)"""
import json

import pytest

from iclearbook import pricegrid as pg
from iclearbook import statements as stm
from iclearbook.db import get_db


@pytest.fixture
def db(app):
    with app.app_context():
        d = get_db()
        d.execute("INSERT INTO clients (id, name) VALUES (1, '가나FC'), (2, '다라FC')")
        d.commit()
        yield d


def item(i, name, p=None, cat="유니폼", unit="장", **kw):
    return dict({"id": i, "category": cat, "name": name, "unit": unit, "p": p or {}}, **kw)


def sheet(**kw):
    """-1 = 원단 벌집, -2 = 싱글 / -3 = 팀 나무, -4 = 지점샘플"""
    out = {
        "fabrics": [{"id": -1, "name": "벌집", "keys": "벌집, 벌골"}, {"id": -2, "name": "싱글", "keys": "싱글"}],
        "specials": [{"id": -3, "name": "나무레", "keys": "나무레, 나"}, {"id": -4, "name": "지점샘플", "keys": "지점샘플, 지점셈플"}],
        "items": [
            item(-1, "인쇄", {"0|0": 3000}, "인쇄", "야드"), item(-2, "인쇄(언더지)", {"0|0": 3300}, "인쇄", "야드"),
            item(-3, "반팔상의", {"0|-1": 900, "0|-2": 1000, "-3|-1": 800, "-4|0": 500}),
            item(-4, "하의", {"0|-1": 400, "0|-2": 450}),
            item(-5, "반팔세트", {"0|-1": 1200, "-3|-1": 1100}, unit="벌"),
            item(-6, "바람막이상의", {"0|0": 2000}),
        ], "tiers": []}
    out.update(kw)
    return out


def put(db, cid=1, **kw):
    data = sheet(**kw)
    data.setdefault("sig", pg.state(db, cid)["sig"])
    pg.save(db, cid, data)
    db.commit()


def work(**kw):
    return dict({"ledger_name": "", "job_name": "", "fabric": "", "work_qty": None, "unit": "야드", "order_qty": "",
                 "press_note": "", "print_note": "", "sample": 0}, **kw)


def lines(db, cid=1, **kw):
    w = work(**kw)
    presets = db.execute("SELECT * FROM presets WHERE client_id = ? ORDER BY sort_order, id", (cid,)).fetchall()
    return [(l["spec"], l["unit_price"], l["flag"]) for l in stm.guess_lines(w, presets, book=pg.load_book(db, cid))]


def test_find_axes_single_letter_only_as_word():
    axes = [{"name": "나무레", "keys": "나무레, 나"}, {"name": "지점샘플", "keys": "지점샘플"}]
    names = lambda t: [a["name"] for a in pg.find_axes(axes, t)]  # noqa: E731
    assert names("12/9-나무레_벌집") == ["나무레"] and names("12/9-나 원정") == ["나무레"]
    assert names("나비FC") == [] and names("하나") == []
    assert names("나무레 지점 샘플") == ["지점샘플", "나무레"]  # 더 긴 글자 먼저, 띄어쓰기 무시


def test_price_by_fabric_and_team(db):
    put(db)
    assert lines(db, fabric="거래 벌집 골", order_qty="반팔상의 2장") == [("반팔상의 2장", 900, "")]
    assert lines(db, fabric="거래 벌골", job_name="나무레_홈", order_qty="반팔세트 3벌") == [("반팔세트 3벌", 1100, "")]
    assert lines(db, fabric="싱글스판", job_name="나무레", order_qty="반팔상의 1장")[0][1] == 1000  # 특별 칸이 비면 일반
    assert lines(db, fabric="싱글", order_qty="반팔세트 1벌")[0][1] == 1450  # 싱글 세트는 비어 있어 상의+하의
    # 지점샘플 단가가 먼저, 그 칸이 비면 나무레 → 일반
    got = dict((s, p) for s, p, _ in lines(db, fabric="벌집", job_name="나무레 지점샘플", order_qty="반팔상의 1장, 하의 1장"))
    assert got == {"반팔상의 1장": 500, "하의 1장": 400}


def test_unknown_or_missing_fabric_is_flagged(db):
    put(db)
    spec, price, flag = lines(db, fabric="메쉬", order_qty="반팔상의 1장")[0]
    assert price == 0 and "'메쉬'이(가) 단가표에 없습니다" in flag
    assert "원단이 비어" in lines(db, order_qty="반팔상의 1장")[0][2]
    assert lines(db, fabric="바람막이 천", order_qty="바람막이상의 2장") == [("바람막이상의 2장", 2000, "")]  # 원단 상관없는 품목


def test_longer_item_name_is_not_silently_priced(db):
    put(db)
    assert "이름이 달라 확인" in lines(db, fabric="벌집", order_qty="양면 반팔상의 1장")[0][2]
    assert "이름이 달라" not in " ".join(x[2] for x in lines(db, fabric="벌집", order_qty="반팔세트 4벌 하의 1장"))


def test_under_paper_print(db):
    put(db)
    assert lines(db, work_qty=2, press_note="언더지 포함")[0][:2] == ("인쇄(언더지)", 3300)
    assert lines(db, work_qty=2)[0][:2] == ("인쇄", 3000)
    put(db, items=[item(-1, "인쇄", {"0|0": 3000}, "인쇄", "야드")])
    spec, price, flag = lines(db, work_qty=2, press_note="언더지 포함")[0]
    assert price == 3000 and "언더지 인쇄 단가가 없어" in flag


def test_print_tiers_only_when_set(db):
    put(db)
    assert lines(db, work_qty=7)[0][1] == 3000
    put(db, tiers=[{"kind": "range", "lo": 5, "hi": 10, "price": 4000, "under": None, "per": ""},
                   {"kind": "range", "lo": 10, "hi": 20, "price": 3500, "under": 3600, "per": ""},
                   {"kind": "sample", "price": 20000, "under": None, "per": "job"}])
    assert [lines(db, work_qty=q)[0][1] for q in (4.9, 5, 9.9, 10, 19.9, 20)] == [3000, 4000, 4000, 3500, 3500, 3000]
    assert lines(db, work_qty=7, press_note="언더지")[0][1] == 4300  # 비워 두면 기본 언더지 차액만큼 더함
    assert lines(db, work_qty=12, press_note="언더지")[0][1] == 3600
    presets = db.execute("SELECT * FROM presets WHERE client_id = 1").fetchall()
    l = stm.guess_lines(work(work_qty=7, job_name="새 샘플"), presets, book=pg.load_book(db, 1))[0]
    assert (l["spec"], l["unit"], l["qty"], l["unit_price"]) == ("인쇄 샘플 7야드", "건", 1, 20000) and "샘플비" in l["flag"]
    l = stm.guess_lines(work(work_qty=0), presets, book=pg.load_book(db, 1))[0]
    assert l["unit_price"] == 3000 and l["qty"] == 0  # 작업량 '-' 줄은 구간을 고르지 않음


@pytest.mark.parametrize("tiers, message", [
    ([{"kind": "range", "lo": 5, "hi": 10, "price": 1}, {"kind": "range", "lo": 9, "hi": 20, "price": 1}], "겹칩니다"),
    ([{"kind": "range", "lo": 5, "hi": None, "price": 1}, {"kind": "range", "lo": 9, "hi": 20, "price": 1}], "겹칩니다"),
    ([{"kind": "range", "lo": 5, "hi": 5, "price": 1}], "확인해"),
    ([{"kind": "range", "lo": 5, "hi": 9, "price": None}], "금액이 빈"),
])
def test_bad_tiers_are_refused(db, tiers, message):
    with pytest.raises(pg.GridError, match=message):
        put(db, tiers=tiers)


def test_save_roundtrip_delete_and_conflict(db):
    put(db)
    st = pg.state(db, 1)
    assert [i["name"] for i in st["items"]] == ["인쇄", "인쇄(언더지)", "반팔상의", "하의", "반팔세트", "바람막이상의"]
    pg.save(db, 1, st)
    assert pg.state(db, 1) == st  # 그대로 저장하면 아무것도 안 바뀐다
    data = json.loads(json.dumps(st))
    data["fabrics"].pop(1)
    data["items"] = [i for i in data["items"] if i["name"] != "하의"]
    pg.save(db, 1, data)
    now = pg.state(db, 1)
    assert [f["name"] for f in now["fabrics"]] == ["벌집"] and len(now["items"]) == 5
    assert db.execute("SELECT COUNT(*) FROM price_cells WHERE fabric_id = ?", (st["fabrics"][1]["id"],)).fetchone()[0] == 0
    with pytest.raises(pg.GridError, match="다른 창"):
        pg.save(db, 1, st)
    assert pg.state(db, 2)["items"] == []  # 다른 거래처와 섞이지 않음


def test_other_client_ids_are_not_touched(db):
    put(db)
    mine = pg.state(db, 1)
    data = pg.state(db, 2)
    data.update(fabrics=[dict(mine["fabrics"][0], name="탈취")], items=[dict(mine["items"][0], name="탈취")])
    pg.save(db, 2, data)
    assert pg.state(db, 1) == mine


def test_existing_set_composition_kept_until_price_typed(db):
    db.execute("INSERT INTO presets (id, client_id, category, name, unit, unit_price) VALUES (1,1,'재단','반팔상의','장',1300),"
               "(2,1,'재단','하의','장',500),(3,1,'유니폼','상하','벌',1800)")
    db.execute("INSERT INTO preset_parts (set_id, part_id) VALUES (3,1),(3,2)")
    st = pg.state(db, 1)
    assert "0|0" not in st["items"][2]["p"]
    st["items"][1]["p"]["0|0"] = 600
    pg.save(db, 1, st)
    assert db.execute("SELECT unit_price FROM presets WHERE id = 3").fetchone()[0] == 1900
    st = pg.state(db, 1)
    st["items"][2]["p"]["0|0"] = 1500
    pg.save(db, 1, st)
    assert db.execute("SELECT unit_price FROM presets WHERE id = 3").fetchone()[0] == 1500


def test_copy_includes_grid(db):
    from iclearbook.presets import copy_presets
    put(db)
    copy_presets(db, 1, 2)
    assert lines(db, 2, fabric="벌집", job_name="나무레", order_qty="반팔상의 1장")[0][1] == 800
    copy_presets(db, 1, 2)
    assert len(pg.state(db, 2)["fabrics"]) == 2


def _slip(db, rows, date="2026-11-30"):
    sid = db.execute("INSERT INTO pb_slips (client_id, slip_date, kind) VALUES (1, ?, '판매')", (date,)).lastrowid
    for name, spec, unit, price in rows:
        db.execute("INSERT INTO pb_lines (slip_id, item_name, spec, qty, unit, unit_price) VALUES (?, ?, ?, 1, ?, ?)",
                   (sid, name, spec, unit, price))


def test_draft_from_issued_slips(db, client):
    _slip(db, [("9/1-가", "반팔상의 1장", "장", 700)] * 2, "2025-09-30")  # 1년 넘은 단가는 보지 않음
    _slip(db, [("11/1-가", "반팔상의 1장", "장", 900), ("11/2-나", "반팔 상의 3장", "벌", 900), ("11/3-다_싱글", "반팔상의 2장", "장", 1000),
               ("11/3-나무레", "반팔상의 2장", "장", 800), ("11/4-라", "인쇄", "야드", 3000), ("11/4-라", "인쇄(언더지)", "야드", 3300),
               ("11/5-라", "인쇄", "야드", 3000), ("11/5-라", "인쇄(언더지)", "야드", 3300), ("11/5-라", "인쇄", "야드", 9000),
               ("11/5 - 택배선불", "", "건", 5500), ("11/6-마", "소매 2장", "장", 100)])
    db.commit()
    data = {"fabrics": [{"id": -1, "name": "싱글", "keys": "싱글"}], "specials": [{"id": -2, "name": "나무레", "keys": "나무레"}]}
    r = client.post("/clients/1/prices/draft", data={"data": json.dumps(data)}).get_json()
    got = {i["name"]: {k: c["v"] for k, c in i["p"].items()} for i in r["items"]}
    assert got == {"인쇄": {"0|0": 3000}, "인쇄(언더지)": {"0|0": 3300}, "반팔상의": {"0|0": 900, "0|-1": 1000, "-2|0": 800}}
    assert r["once"] == 1 and next(i for i in r["items"] if i["name"] == "인쇄")["p"]["0|0"]["check"]
    assert pg.state(db, 1)["items"] == []  # 저장하지 않는다


def test_sheet_page_and_save_endpoint(db, client):
    db.execute("INSERT INTO work_logs (source_file, source_no, client_id, fabric) VALUES ('t', 1, 1, '거래 벌집 골')")
    db.commit()
    page = client.get("/clients/1/prices").get_data(as_text=True)
    assert "가나FC 단가표" in page and "거래 벌집 골 (1)" in page
    r = client.post("/clients/1/prices/sheet", data={"data": json.dumps(sheet(sig=pg.state(db, 1)["sig"]))})
    assert r.get_json() == {"ok": True}
    r = client.post("/clients/1/prices/sheet", data={"data": json.dumps(sheet(sig="옛것"))})
    assert r.status_code == 409 and "다른 창" in r.get_json()["error"]
    assert client.post("/clients/1/prices/sheet", data={"data": "x"}).status_code == 400
    assert client.post("/clients/9/prices/sheet", data={"data": "{}"}).status_code == 404


def test_generate_and_statement_page(db, client):
    put(db)
    rows = [("나무레", "반팔상의 2장", 0), ("바다 샘플", "반팔상의 1장", 1), ("강 샘플", "반팔상의 1장", 0)]
    for n, (job, order, sample) in enumerate(rows):
        db.execute("INSERT INTO work_logs (source_file, source_no, client_id, work_date, job_name, ledger_name, order_qty, fabric, sample) "
                   "VALUES ('t', ?, 1, '2027-01-05', ?, ?, ?, '벌집', ?)", (n, job, "1/5-" + job, order, sample))
    db.execute("UPDATE clients SET bill_basis = 'garment' WHERE id = 1")
    db.commit()
    stm.generate_for_month(db, "2027-01")
    got = [tuple(r) for r in db.execute("SELECT unit_price, flag FROM statement_lines ORDER BY id")]
    assert got == [(800, ""), (900, "샘플·테스트 작업: 청구할지 · 지점샘플 단가인지 확인"), (900, "샘플·테스트 작업: 지점샘플 단가인지 확인")]
    page = client.get("/statements/1").get_data(as_text=True)
    assert "벌집 · 나무레 800원" in page and "원단별" in page
    top = db.execute("SELECT id FROM presets WHERE name = '반팔상의'").fetchone()[0]
    client.post("/statements/1/lines/add", data={"item_name": "1/5-나무레", "preset_id": str(top)})
    assert db.execute("SELECT unit_price FROM statement_lines ORDER BY id DESC").fetchone()[0] == 800
    client.post("/statements/1/lines/calc", data={"item_name": "1/5-바다 샘플", "base_id": str(top), "qty": "2"})
    assert db.execute("SELECT unit_price FROM statement_lines ORDER BY id DESC").fetchone()[0] == 900
