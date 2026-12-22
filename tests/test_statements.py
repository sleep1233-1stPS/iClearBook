import datetime as dt
import io

from iclearbook import statements as stm
from iclearbook.db import get_db
from tests.conftest import make_worklog, row


def test_amounts_match_paper_statement():
    # 올려주신 11월 명세서 예: 5.2야드 x 4,000 = 20,800 / 15.3 x 3,700 = 56,610 / 0.3 x 3,700 = 1,110
    assert stm.line_amount(5.2, 4000) == 20800
    assert stm.line_amount(15.3, 3700) == 56610
    assert stm.line_amount(0.3, 3700) == 1110
    t = stm.totals([{"qty": 5.2, "unit_price": 4000}, {"qty": 8, "unit_price": 1800}])
    assert t == {"supply": 35200, "vat": 3520, "total": 38720, "qty_sum": 13.2}


def test_vat_truncates_won():
    assert stm.totals([{"qty": 1, "unit_price": 1005}])["vat"] == 100


def test_month_range_and_issue_date():
    assert stm.month_range("2026-02") == ("2026-02-01", "2026-02-28")
    assert stm.default_issue_date("2026-11-30", today=dt.date(2026, 12, 18)) == "2026-11-30"
    assert stm.default_issue_date("2026-11-30", today=dt.date(2026, 11, 27)) == "2026-11-27"


P = lambda i, cat, name, unit, price: {"id": i, "category": cat, "name": name, "unit": unit, "unit_price": price}  # noqa: E731


def test_guess_print_line_and_uniform_from_order_qty():
    presets = [P(1, "인쇄", "인쇄", "야드", 3700), P(2, "유니폼", "반팔세트", "벌", 1800), P(3, "재단", "재단", "장", 200)]
    work = {"ledger_name": "11/10-MCP", "work_qty": 15.3, "unit": "야드", "order_qty": "반팔세트 8벌"}
    lines = stm.guess_lines(work, presets)
    assert [(l["spec"], l["qty"], l["unit_price"]) for l in lines] == [("인쇄", 15.3, 3700), ("반팔세트 8벌", 8, 1800)]
    assert lines[0]["flag"] == "" and lines[1]["flag"].startswith("수량 추정")


def test_guess_without_preset_is_flagged():
    lines = stm.guess_lines({"ledger_name": "x", "work_qty": 2, "unit": "미터", "order_qty": ""}, [P(1, "인쇄", "인쇄", "야드", 3700)])
    assert lines[0]["unit_price"] == 0 and lines[0]["flag"].startswith("단가 없음")


def _setup(client, tmp_path):
    f = make_worklog(tmp_path / "w.xlsx", [
        row(1, (2026, 11, 9), "다라스포츠", "바람막이", 5.2),
        row(2, (2026, 11, 10), "다라스포츠", "MCP", 15.3),
        row(3, (2026, 11, 12), "가나상사", "에코백", 10),
        row(4, (2026, 11, 13), "가나상사", "샘플", 1, status="서비스"),
        row(5, (2026, 12, 1), "가나상사", "12월건", 3),
    ])
    with open(f, "rb") as fh:
        client.post("/works/import", data={"file": (io.BytesIO(fh.read()), "w.xlsx")}, content_type="multipart/form-data")
    # 다라스포츠 = id 1
    client.post("/presets/add", data={"client_id": "1", "category": "인쇄", "name": "인쇄", "unit": "야드", "unit_price": "3700"})
    client.post("/presets/add", data={"client_id": "1", "category": "유니폼", "name": "반팔세트", "unit": "벌", "unit_price": "1800"})


def test_generate_month_skips_service_and_other_months(client, app, tmp_path):
    _setup(client, tmp_path)
    res = client.post("/statements/generate", data={"month": "2026-11"}, follow_redirects=True)
    text = res.get_data(as_text=True)
    assert "작업 3건" in text and "새 명세서 2장" in text
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM statements").fetchone()[0] == 2
        names = [r[0] for r in db.execute("SELECT item_name FROM statement_lines ORDER BY id")]
    assert "11/13-샘플" not in names and "12/1-12월건" not in names
    # 다시 만들어도 중복되지 않는다
    res = client.post("/statements/generate", data={"month": "2026-11"}, follow_redirects=True)
    assert "새로 넣을 작업이 없습니다" in res.get_data(as_text=True)
    # 서비스 포함하면 그 1건만 기존 대기 명세서에 추가
    client.post("/statements/generate", data={"month": "2026-11", "include_service": "1"})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM statements").fetchone()[0] == 2
        assert get_db().execute("SELECT COUNT(*) FROM statement_lines").fetchone()[0] == 4


def test_edit_add_confirm_lock_print(client, app, tmp_path):
    _setup(client, tmp_path)
    client.post("/statements/generate", data={"month": "2026-11"})
    page = client.get("/statements?month=2026-11").get_data(as_text=True)
    assert "다라스포츠" in page and "가나상사" in page
    # 다라스포츠 명세서(id 1): 인쇄 2줄, 단가 3,700
    detail = client.get("/statements/1").get_data(as_text=True)
    assert "11/10-MCP" in detail and "19,240" in detail  # 5.2*3700
    # 프리셋으로 반팔세트 줄 추가 후 수량 입력
    client.post("/statements/1/lines/add", data={"item_name": "11/10-MCP", "preset_id": "2"})
    with app.app_context():
        lines = get_db().execute("SELECT * FROM statement_lines WHERE statement_id = 1 ORDER BY sort_order").fetchall()
    assert [l["item_name"] for l in lines] == ["11/9-바람막이", "11/10-MCP", "11/10-MCP"]
    form = {"issue_date": "2026-11-27", "memo": "",
            "line_id": [str(l["id"]) for l in lines], "item_name": [l["item_name"] for l in lines],
            "spec": ["인쇄(언더지)", "인쇄", "반팔세트 8벌"], "unit": ["야드", "야드", "벌"],
            "qty": ["5.2", "15.3", "8"], "unit_price": ["4,000", "3,700", "1,800"]}
    client.post("/statements/1/save", data=form)
    detail = client.get("/statements/1").get_data(as_text=True)
    assert "91,810" in detail  # 20,800 + 56,610 + 14,400
    client.post("/statements/1/status", data={"action": "confirm"})
    # 확정 후 수정 불가
    res = client.post("/statements/1/save", data={**form, "qty": ["1", "1", "1"]}, follow_redirects=True)
    assert "확정 취소" in res.get_data(as_text=True)
    printed = client.get("/statements/1/print").get_data(as_text=True)
    assert "거 래 명 세 서" in printed and "26-11-27" in printed and "100,991" in printed  # 91,810 + 9,181
    # 확정 취소 후 삭제하면 작업이 다시 풀린다
    client.post("/statements/1/status", data={"action": "unconfirm"})
    client.post("/statements/1/status", data={"action": "delete"})
    res = client.post("/statements/generate", data={"month": "2026-11"}, follow_redirects=True)
    assert "작업 2건" in res.get_data(as_text=True)


def test_print_paginates_long_statement(client, app, tmp_path):
    rows = [row(i, (2026, 11, 1 + i % 28), "가나상사", f"작업{i}", 1) for i in range(1, 36)]
    f = make_worklog(tmp_path / "w.xlsx", rows)
    with open(f, "rb") as fh:
        client.post("/works/import", data={"file": (io.BytesIO(fh.read()), "w.xlsx")}, content_type="multipart/form-data")
    client.post("/statements/generate", data={"month": "2026-11"})
    printed = client.get("/statements/1/print").get_data(as_text=True)
    assert "Page: 1/2" in printed and "Page: 2/2" in printed


def test_garment_only_rows_become_lines():
    presets = [P(1, "인쇄", "인쇄", "야드", 3700), P(4, "유니폼", "반팔상의", "장", 1300)]
    lines = stm.guess_lines({"ledger_name": "11/19-길주fc", "work_qty": None, "unit": "야드", "order_qty": "반팔상의 2장"}, presets)
    assert [(l["spec"], l["unit"], l["qty"], l["unit_price"]) for l in lines] == [("반팔상의 2장", "장", 2, 1300)]
    lines = stm.guess_lines({"ledger_name": "x", "work_qty": None, "unit": "야드", "order_qty": "긴바지 11장,부족분(삼각)"}, presets)
    assert [(l["spec"], l["qty"], l["unit_price"]) for l in lines] == [("긴바지 11장", 11, 0)]
    assert "단가 없음" in lines[0]["flag"]
    # 작업량이 있는 일반 주문 수량('200개')은 줄로 만들지 않는다
    lines = stm.guess_lines({"ledger_name": "x", "work_qty": 5, "unit": "야드", "order_qty": "200개"}, presets)
    assert len(lines) == 1


def test_move_insert_delete_keep_unsaved_edits(client, app, tmp_path):
    _setup(client, tmp_path)
    client.post("/statements/generate", data={"month": "2026-11"})

    def lines():
        with app.app_context():
            return get_db().execute("SELECT * FROM statement_lines WHERE statement_id = 1 ORDER BY sort_order, id").fetchall()

    def form(ls, op, **override):
        f = {"issue_date": "2026-11-30", "memo": "", "op": op,
             "line_id": [str(l["id"]) for l in ls], "item_name": [l["item_name"] for l in ls],
             "spec": [l["spec"] for l in ls], "unit": [l["unit"] for l in ls],
             "qty": [f"{l['qty']:g}" for l in ls], "unit_price": [str(l["unit_price"]) for l in ls]}
        f.update(override)
        return f

    ls = lines()
    a, b = ls[0]["id"], ls[1]["id"]
    # 사용자가 첫 줄 규격을 고친 상태에서 아래로 이동 -> 수정도 저장되고 순서도 바뀜
    client.post("/statements/1/save", data=form(ls, f"down:{a}", spec=["긴바지 3장 오비1장", ls[1]["spec"]],
                                                 unit=["장", ls[1]["unit"]], qty=["3", "15.3"], unit_price=["1200", "3700"]))
    ls = lines()
    assert [l["id"] for l in ls] == [b, a]
    assert ls[1]["spec"] == "긴바지 3장 오비1장" and ls[1]["unit"] == "장" and ls[1]["unit_price"] == 1200
    client.post("/statements/1/save", data=form(ls, f"insert:{b}"))
    ls = lines()
    assert ls[0]["id"] == b and ls[1]["item_name"] == "" and ls[2]["id"] == a
    client.post("/statements/1/save", data=form(ls, f"up:{a}"))
    assert [l["id"] for l in lines()][:2] == [b, a]
    ls = lines()
    client.post("/statements/1/save", data=form(ls, f"delete:{ls[2]['id']}"))
    assert [l["id"] for l in lines()] == [b, a]


def test_move_keeps_flags_but_save_clears(client, app, tmp_path):
    _setup(client, tmp_path)
    client.post("/statements/generate", data={"month": "2026-11"})
    client.post("/statements/2/lines/add", data={"item_name": "", "preset_id": ""})
    with app.app_context():
        ls = get_db().execute("SELECT * FROM statement_lines WHERE statement_id = 2 ORDER BY sort_order").fetchall()
    assert any(l["flag"] for l in ls)  # 가나상사: 프리셋 없음 -> 단가 없음 표시
    base = {"issue_date": "2026-11-30", "line_id": [str(l["id"]) for l in ls], "item_name": [l["item_name"] for l in ls],
            "spec": [l["spec"] for l in ls], "unit": [l["unit"] for l in ls], "qty": ["1"] * len(ls), "unit_price": ["0"] * len(ls)}
    client.post("/statements/2/save", data={**base, "op": f"down:{ls[0]['id']}"})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM statement_lines WHERE statement_id = 2 AND flag != ''").fetchone()[0] >= 1
    client.post("/statements/2/save", data=base)
    with app.app_context():  # 임시저장: 고친 줄의 ⚠ 만 지워지고 안 고친 줄은 남는다
        left = get_db().execute("SELECT * FROM statement_lines WHERE statement_id = 2 AND flag != ''").fetchall()
    for l in left:
        assert (l["qty"], l["unit_price"]) == (1, 0)  # 이미 같은 값이라 '고친 줄'이 아님
        client.post(f"/statements/2/lines/{l['id']}/ok")
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM statement_lines WHERE statement_id = 2 AND flag != ''").fetchone()[0] == 0
    # 고치지 않고 저장하면 ⚠ 가 그대로
    client.post("/statements/generate", data={"month": "2026-11", "include_service": "1"})


def test_shipping_fee_lines_prepaid_only(client, app):
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO clients (name) VALUES ('가나상사')")
        rows = [("2026-11-02", "가나상사", "선불", "", "4000", "가나상사"),
                ("2026-11-03", "가나상사", "착불", "", "5000", "가나상사"),
                ("2026-11-04", "가나상사", "선불", "서비스", "4000", "가나상사"),
                ("2026-11-05", "가나상사", "선불", "", "", "라마상회"),
                ("2026-11-06", "모르는곳", "선불", "", "4000", "모르는곳")]
        db.executemany("INSERT INTO wl_shipments (ship_date, client_name, pay, charge, fee, receiver) VALUES (?,?,?,?,?,?)", rows)
        db.commit()
        r = stm.generate_for_month(db, "2026-11")
        assert r["ships"] == 2 and r["ship_unknown"] == ["모르는곳"]
        lines = db.execute("SELECT item_name, spec, unit, qty, unit_price, flag FROM statement_lines ORDER BY sort_order").fetchall()
        assert [tuple(l)[:5] for l in lines] == [("11/2-택배비", "", "건", 1, 4000), ("11/5-택배비", "라마상회", "건", 1, 0)]
        assert lines[1]["flag"].startswith("택배비 금액이 비어")
        assert stm.generate_for_month(db, "2026-11")["ships"] == 0  # 두 번 청구 안 함


def test_dash_qty_line_kept_blank_and_confirm_asks(client, app, tmp_path):
    """예전 엑셀 작업량 '-' 줄도 명세서에 들어가고 수량은 빈 칸, 확정 버튼은 한 번 더 묻는다."""
    f = make_worklog(tmp_path / "w.xlsx", [
        row(1, (2026, 11, 9), "다라스포츠", "바람막이", 5.2),
        row(2, (2026, 11, 9), "다라스포츠", "바람막이 2", "-"),
    ])
    with open(f, "rb") as fh:
        client.post("/works/import", data={"file": (io.BytesIO(fh.read()), "w.xlsx")}, content_type="multipart/form-data")
    client.post("/presets/add", data={"client_id": "1", "category": "인쇄", "name": "인쇄", "unit": "야드", "unit_price": "3700"})
    client.post("/statements/generate", data={"month": "2026-11"})
    with app.app_context():
        lines = get_db().execute("SELECT * FROM statement_lines WHERE statement_id = 1 ORDER BY sort_order").fetchall()
    assert [ln["qty"] for ln in lines] == [5.2, 0] and lines[1]["unit_price"] == 3700 and "'-'" in lines[1]["flag"]
    detail = client.get("/statements/1").get_data(as_text=True)
    assert "수량이 빈 줄 1개" in detail and "그대로 확정할까요" in detail


def test_cancel_waiting_statements_bulk(client, app, tmp_path):
    _setup(client, tmp_path)
    client.post("/statements/generate", data={"month": "2026-11"})
    with app.app_context():
        db = get_db()
        ids = [r[0] for r in db.execute("SELECT id FROM statements ORDER BY id")]
        db.execute("UPDATE statements SET status = '확정' WHERE id = ?", (ids[1],))
        db.commit()
    page = client.get("/statements?month=2026-11").get_data(as_text=True)
    assert "발행 대기 전부 취소" in page and 'name="sid"' in page
    client.post("/statements/cancel", data={"month": "2026-11", "sid": [str(ids[0]), str(ids[1])]})
    with app.app_context():
        assert [tuple(r) for r in get_db().execute("SELECT id, status FROM statements")] == [(ids[1], "확정")]
    # 지운 명세서의 작업은 다시 명세서 만들기에 쓰인다
    client.post("/statements/generate", data={"month": "2026-11"})
    client.post("/statements/cancel", data={"month": "2026-11", "all": "1"})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM statements WHERE status = '대기'").fetchone()[0] == 0
        assert get_db().execute("SELECT COUNT(*) FROM statements").fetchone()[0] == 1


def test_client_default_vat_follows_new_statements(client, app, tmp_path):
    _setup(client, tmp_path)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE clients SET vat_mode = '포함' WHERE id = 1")
        db.commit()
    client.post("/statements/generate", data={"month": "2026-11"})
    with app.app_context():
        modes = dict(get_db().execute("SELECT client_id, vat_mode FROM statements").fetchall())
    assert modes[1] == "포함" and modes[2] == ""
    page = client.get("/clients/1/slip?kind=판매").get_data(as_text=True)
    assert '<option value="포함" selected' in page


def test_delete_lines_by_kind_stay_out_and_can_restore(client, app, tmp_path):
    _setup(client, tmp_path)
    client.post("/statements/generate", data={"month": "2026-11"})
    with app.app_context():
        ls = get_db().execute("SELECT * FROM statement_lines WHERE statement_id = 1").fetchall()
    assert {stm.line_kind(l) for l in ls} == {"인쇄"}
    page = client.get("/statements/1").get_data(as_text=True)
    assert 'data-kind="인쇄"' in page and "고른 줄 지우기" in page
    client.post("/statements/1/save", data={"issue_date": "2026-11-30", "op": "delmany", "pick": [str(ls[0]["id"])],
                                            "line_id": [str(l["id"]) for l in ls]})
    client.post("/statements/generate", data={"month": "2026-11"})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM statement_lines WHERE statement_id = 1").fetchone()[0] == len(ls) - 1
    assert "뺀 줄 1개" in client.get("/statements/1").get_data(as_text=True)
    client.post("/statements/1/skips/restore")
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM statement_lines WHERE statement_id = 1").fetchone()[0] == len(ls)


def test_duplicate_with_issued_sale_is_flagged(client, app, tmp_path):
    _setup(client, tmp_path)
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO pb_slips (id, client_id, slip_date, kind) VALUES (9, 1, '2026-11-20', '판매')")
        db.execute("INSERT INTO pb_lines (slip_id, item_name) VALUES (9, '11/9-바람막이 인쇄')")
        db.commit()
    res = client.post("/statements/generate", data={"month": "2026-11"}, follow_redirects=True)
    assert "겹칠 수 있는 줄 1개" in res.get_data(as_text=True)
    with app.app_context():
        flags = dict(get_db().execute("SELECT item_name, flag FROM statement_lines").fetchall())
    assert stm.DUP_MARK in flags["11/9-바람막이"] and "판매박사" in flags["11/9-바람막이"]
    assert stm.DUP_MARK not in (flags["11/10-MCP"] or "")
    # 검사 버튼은 같은 표시를 두 번 붙이지 않는다
    client.post("/statements/dupcheck", data={"month": "2026-11"})
    with app.app_context():
        f = get_db().execute("SELECT flag FROM statement_lines WHERE item_name = '11/9-바람막이'").fetchone()[0]
    assert f.count(stm.DUP_MARK) == 1


def test_sort_lines_by_date_kind_name(client, app, tmp_path):
    _setup(client, tmp_path)
    client.post("/statements/generate", data={"month": "2026-11"})
    with app.app_context():
        db = get_db()
        for i, (name, unit) in enumerate([("11/10-나", "야드"), ("메모 줄", ""), ("11/9-다", "벌"), ("11/2-가택배비", "건")]):
            db.execute("INSERT INTO statement_lines (statement_id, item_name, unit, qty, unit_price, sort_order) "
                       "VALUES (1, ?, ?, 1, 1, ?)", (name, unit, 100 - i))
        db.execute("DELETE FROM statement_lines WHERE statement_id = 1 AND work_log_id IS NOT NULL")
        db.commit()

    def names():
        with app.app_context():
            return [r[0] for r in get_db().execute(
                "SELECT item_name FROM statement_lines WHERE statement_id = 1 ORDER BY sort_order, id")]
    client.post("/statements/1/save", data={"issue_date": "2026-11-30", "op": "sort:date"})
    assert names() == ["11/2-가택배비", "11/9-다", "11/10-나", "메모 줄"]
    client.post("/statements/1/save", data={"issue_date": "2026-11-30", "op": "sort:kind"})
    assert names() == ["11/10-나", "메모 줄", "11/9-다", "11/2-가택배비"]
    client.post("/statements/1/save", data={"issue_date": "2026-11-30", "op": "sort:name"})
    assert names() == ["11/2-가택배비", "11/10-나", "11/9-다", "메모 줄"]


def test_order_garments_not_dropped_and_bill_basis():
    w = {"ledger_name": "12/2-가나 샘플", "work_qty": 7.9, "unit": "야드", "order_qty": "반팔세트 4벌"}
    both = stm.guess_lines(w, [])
    assert [(l["unit"], l["qty"]) for l in both] == [("야드", 7.9), ("벌", 4)]  # 프리셋 없어도 벌 줄이 빠지지 않음
    assert [(l["unit"], l["qty"]) for l in stm.guess_lines(w, [], "yard")] == [("야드", 7.9)]
    assert [(l["unit"], l["qty"]) for l in stm.guess_lines(w, [], "garment")] == [("벌", 4)]
    only = stm.guess_lines(dict(w, work_qty=None, order_qty="반팔상의 1장"), [], "yard")
    assert len(only) == 1 and "청구 기준" in only[0]["flag"]  # 기준에 맞는 수량이 없어도 말없이 빠지지 않음


def test_order_items_all_read_even_without_commas_or_with_sample_words():
    presets = [{"id": 1, "name": "반팔세트", "unit": "벌", "unit_price": 1800, "category": "유니폼"}]
    for order, want in [("하의 1장(샘플)", ["하의 1장"]), ("반팔상의1장/하의1장", ["반팔상의 1장", "하의 1장"]),
                        ("반팔세트 4벌+하의 1장", ["반팔세트 4벌", "하의 1장"]), ("반팔상의 1장 하의 1장", ["반팔상의 1장", "하의 1장"])]:
        got = stm.guess_lines({"ledger_name": "12/2-가", "work_qty": 2, "unit": "야드", "order_qty": order}, presets)
        assert [l["spec"] for l in got[1:]] == want, order
    got = stm.guess_lines({"ledger_name": "12/2-가", "work_qty": 2, "unit": "야드", "order_qty": "반팔세트 4벌, 하의 1장"}, presets)
    assert got[1]["unit_price"] == 1800 and got[2]["unit_price"] == 0 and "단가 없음" in got[2]["flag"]
    got = stm.guess_lines({"ledger_name": "12/2-가", "work_qty": 2, "unit": "야드", "order_qty": "긴팔상의 10장 외 3"}, [])
    assert "읽지 못한 부분" in got[-1]["flag"]


def test_order_names_without_units_read_by_registered_prices():
    presets = [{"id": 1, "name": "소", "unit": "장", "unit_price": 1000, "category": "기타"},
               {"id": 2, "name": "대", "unit": "장", "unit_price": 2000, "category": "유니폼"}]
    for order in ("소_9, 대_1", "소9,대1", "소 9 대 1", "소-9/대-1", "소:9 대:1"):
        got = stm.guess_lines({"ledger_name": "12/4-발주", "work_qty": 3, "unit": "야드", "order_qty": order}, presets)
        assert [(l["unit"], l["qty"], l["unit_price"]) for l in got] == [("야드", 3, 0), ("장", 9, 1000), ("장", 1, 2000)], order
    got = stm.guess_lines({"ledger_name": "12/4-발주", "work_qty": 3, "unit": "야드", "order_qty": "아센소 9"}, presets)
    assert len(got) == 1  # 다른 낱말 안의 '소' 는 안 읽음
    got = stm.guess_lines({"ledger_name": "12/4-발주", "work_qty": 3, "unit": "야드", "order_qty": "소_9, 대_1"}, [])
    assert "따로 읽지 못했습니다" in got[0]["flag"]  # 말없이 넘기지 않음


def test_order_name_rules_per_client(client, app, tmp_path):
    _setup(client, tmp_path)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE work_logs SET order_qty = '소_9, 대_1, 중자 2' WHERE client_id = 1")
        db.commit()
        assert [u["name"] for u in stm.unmapped_order_names(db, 1)] == ["대", "소", "중자"]
    assert "발주량 이름 정리 필요" in client.get("/statements?month=2026-11").get_data(as_text=True)
    client.post("/clients/1/order-names", data={"act": "new", "name": "소", "unit": "장", "unit_price": "1000", "category": "유니폼"})
    with app.app_context():
        pid = get_db().execute("SELECT id FROM presets WHERE client_id = 1 AND name = '소'").fetchone()[0]
    client.post("/clients/1/order-names", data={"act": "link", "name": "중자", "preset_id": str(pid)})
    client.post("/clients/1/order-names", data={"act": "skip", "name": "대"})
    with app.app_context():
        db = get_db()
        assert stm.unmapped_order_names(db, 1) == [] and stm.unmapped_order_names(db, 2) == []
    client.post("/statements/generate", data={"month": "2026-11"})
    with app.app_context():
        specs = [r[0] for r in get_db().execute(
            "SELECT spec FROM statement_lines l JOIN statements s ON s.id = l.statement_id WHERE s.client_id = 1")]
    assert "소 9장" in specs and "소 2장" in specs and not any(s.startswith("대") for s in specs)
    # 되돌리기
    with app.app_context():
        rid = get_db().execute("SELECT id FROM order_names WHERE name = '대'").fetchone()[0]
    client.post("/clients/1/order-names", data={"act": "undo", "rid": str(rid)})
    with app.app_context():
        assert [u["name"] for u in stm.unmapped_order_names(get_db(), 1)] == ["대"]
    page = client.get("/clients/1/prices").get_data(as_text=True)
    assert "발주량 이름 정리" in page and "data-soft" in page


def test_temp_save_keeps_unreviewed_flags(client, app, tmp_path):
    _setup(client, tmp_path)
    client.post("/statements/generate", data={"month": "2026-11"})
    with app.app_context():
        ls = get_db().execute("SELECT * FROM statement_lines WHERE statement_id = 2 ORDER BY sort_order").fetchall()
    assert ls[0]["flag"]
    same = {"issue_date": "2026-11-30", "line_id": [str(l["id"]) for l in ls], "item_name": [l["item_name"] for l in ls],
            "spec": [l["spec"] for l in ls], "unit": [l["unit"] for l in ls], "qty": [f"{l['qty']:g}" for l in ls],
            "unit_price": [str(int(l["unit_price"])) for l in ls]}
    r = client.post("/statements/2/save", data=same, follow_redirects=True)
    assert "확인할 줄" in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT flag FROM statement_lines WHERE id = ?", (ls[0]["id"],)).fetchone()[0]
    assert 'data-unsaved="명세서 수정"' in client.get("/statements/2").get_data(as_text=True)
