import io

import openpyxl

from tests.test_step3 import confirmed_month


def test_client_head_memo_and_ledger_lines(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    client.post("/clients/1/memo", data={"memo": "재단비 - 1장 600원"})
    page = client.get("/clients/1/ledger").get_data(as_text=True)
    assert "재단비 - 1장 600원" in page
    assert "40,700" in page            # 총미수금
    assert "11/12-에코백" in page and "37,000" in page and "3,700" in page  # 펼치는 품목, 공급가, 부가세


def test_reports_monthly_due_daily(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    client.post("/clients/1/receipts", data={"rec_date": "2026-12-05", "method": "현금", "amount": "10000"})
    issue = client.get("/clients/1/ledger").get_data(as_text=True)
    page = client.get("/reports?view=monthly&year=2026").get_data(as_text=True)
    assert "가나상사" in page and "40,700" in page
    page = client.get("/reports?view=monthly&year=2026&kind=receipt").get_data(as_text=True)
    assert "10,000" in page

    page = client.get("/reports?view=due&asof=2026-12-31").get_data(as_text=True)
    assert "30,700" in page
    page = client.get("/reports?view=due&asof=2026-01-01&hide_zero=1").get_data(as_text=True)
    assert "가나상사" not in page.split("<table")[-1] or "미수가 있는 거래처가 없습니다" in page

    page = client.get("/reports?view=daily&start=2026-12-01&end=2026-12-31").get_data(as_text=True)
    assert "현금" in page and "10,000" in page
    assert issue

    res = client.get("/reports?view=monthly&year=2026&format=xlsx")
    ws = openpyxl.load_workbook(io.BytesIO(res.data)).active
    assert ws["A2"].value == "가나상사" and ws["N2"].value == 40700
    res = client.get("/reports?view=due&asof=2026-12-31&format=xlsx")
    assert openpyxl.load_workbook(io.BytesIO(res.data)).active["E2"].value == 30700


def test_client_extra_fields(client):
    client.post("/clients/new", data={"name": "테스트회사", "biz_type": "제조업,도매", "biz_item": "컴퓨터관련용품",
                                      "mobile": "010-1234-5678", "fax": "02-000-0000", "contact": "김담당",
                                      "memo": "재단비 메모"})
    page = client.get("/clients/1").get_data(as_text=True)
    for v in ("제조업,도매", "컴퓨터관련용품", "010-1234-5678", "02-000-0000", "김담당", "재단비 메모"):
        assert v in page


def test_receivables_hides_zero_by_default(client):
    client.post("/clients/new", data={"name": "영원상사", "opening_balance": "1000", "opening_date": "2026-01-01"})
    client.post("/clients/1/receipts", data={"rec_date": "2026-02-01", "method": "현금", "amount": "1000"})
    client.post("/clients/new", data={"name": "미수상사", "opening_balance": "5000", "opening_date": "2026-01-01"})
    page = client.get("/receivables").get_data(as_text=True)
    table = page.split('<table class="grid">')[1]
    assert "미수상사" in table and "영원상사" not in table and "1곳 숨김" in page
    table = client.get("/receivables?hide_zero=0").get_data(as_text=True).split('<table class="grid">')[1]
    assert "영원상사" in table


def test_manual_sale_purchase_payment(client, app):
    from iclearbook import ledger
    from iclearbook.db import get_db
    client.post("/clients/new", data={"name": "수동상사"})
    client.post("/presets/add", data={"client_id": "1", "category": "인쇄", "name": "인쇄", "unit": "야드", "unit_price": "3500"})
    assert '"unit_price": 3500' in client.get("/clients/1/slip").get_data(as_text=True)
    r = client.post("/clients/1/slip", data={"kind": "판매", "date": "2026-12-18", "vat_mode": "",
                                             "item_name": ["12/1-쿠션", "12/1-쿠션", ""], "spec": ["인쇄", "재단", ""],
                                             "qty": ["10", "20", ""], "unit": ["야드", "세트", ""],
                                             "unit_price": ["3,500", "1,000", ""], "then": "ledger"},
                    follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "판매 전표를 저장했습니다" in page and "60,500" in page  # (35,000 + 20,000) x 1.1
    client.post("/clients/1/slip", data={"kind": "구매", "date": "2026-12-18", "vat_mode": "없음",
                                         "item_name": ["원단"], "spec": [""], "qty": ["2"], "unit": ["롤"],
                                         "unit_price": ["5000"]})
    client.post("/clients/1/receipts", data={"direction": "지불", "rec_date": "2026-12-18", "method": "통장", "amount": "3000"})
    with app.app_context():
        db = get_db()
        assert ledger.dues(db)[1] == 60500 - 10000 + 3000
        led = ledger.ledger(db, 1)
        assert led["end_balance"] == 53500 and led["buys"] == 10000 and led["pays"] == 3000
        st = db.execute("SELECT * FROM statements").fetchone()
        assert st["status"] == "확정" and st["memo"] == "12/1-쿠션 외 1건"
    page = client.get("/clients/1/ledger").get_data(as_text=True)
    assert "원단" in page and "구매 전표 삭제" in page and "통장 지불" in page
    assert client.get(f"/statements/{st['id']}/print").status_code == 200
    # 부가세 없음 판매
    client.post("/clients/1/slip", data={"kind": "판매", "date": "2026-12-19", "vat_mode": "없음",
                                         "item_name": ["샘플"], "spec": [""], "qty": ["1"], "unit": ["개"],
                                         "unit_price": ["7000"]})
    with app.app_context():
        assert ledger.dues(get_db())[1] == 53500 + 7000
    pid = 1
    client.post(f"/purchases/{pid}/delete")
    with app.app_context():
        assert ledger.dues(get_db())[1] == 70500


def test_popup_entry_and_previous_slip_search(client, app):
    from iclearbook import ledger
    from iclearbook.db import get_db
    client.post("/clients/new", data={"name": "팝업상사"})
    client.post("/clients/new", data={"name": "다른상사"})
    page = client.get("/clients/1/slip?kind=판매&popup=1").get_data(as_text=True)
    assert "판매 (매출) 전표 작성" in page and 'id="side-list"' not in page and "이전 전표 불러오기" in page
    r = client.post("/clients/2/slip", data={"kind": "판매", "popup": "1", "date": "2026-12-18", "vat_mode": "",
                                             "item_name": ["옛날 쿠션"], "spec": ["인쇄"], "qty": ["3"], "unit": ["야드"],
                                             "unit_price": ["3500"], "then": "print"})
    assert "icb-saved" in r.get_data(as_text=True) and "/statements/1/print" in r.get_data(as_text=True)
    r = client.post("/clients/1/slip", data={"kind": "구매", "popup": "1", "date": "2026-12-18", "vat_mode": "없음",
                                             "item_name": ["원단"], "spec": [""], "qty": ["1"], "unit": ["롤"],
                                             "unit_price": ["9000"], "then": "more"})
    assert r.status_code == 302 and "dirty=1" in r.headers["Location"]
    page = client.get("/clients/1/money?kind=지불&popup=1").get_data(as_text=True)
    assert "우리가 준 돈" in page
    r = client.post("/clients/1/receipts", data={"direction": "지불", "popup": "1", "rec_date": "2026-12-18",
                                                 "method": "통장", "amount": "4000"})
    assert "icb-saved" in r.get_data(as_text=True)
    with app.app_context():
        assert ledger.dues(get_db())[1] == -9000 + 4000
    # 이전 전표: 기본은 지금 거래처, 검색하면 다른 거래처
    assert client.get("/slips/search?kind=판매&cid=1").get_json()["slips"] == []
    found = client.get("/slips/search?kind=판매&cid=1&q=다른").get_json()["slips"]
    assert found[0]["client"] == "다른상사" and found[0]["lines"][0]["item_name"] == "옛날 쿠션"
    assert client.get("/slips/search?kind=구매&cid=1").get_json()["slips"][0]["total"] == 9000
    page = client.get("/clients/1/ledger").get_data(as_text=True)
    assert "data-popup" in page and "구매 입력" in page


def test_ledger_marks_and_detail_panel(client, app):
    from iclearbook import ledger
    from iclearbook.db import get_db
    client.post("/clients/new", data={"name": "표시상사"})
    client.post("/clients/1/slip", data={"kind": "판매", "date": "2026-12-18", "vat_mode": "",
                                         "item_name": ["쿠션"], "spec": ["인쇄"], "qty": ["2"], "unit": ["야드"],
                                         "unit_price": ["1000"]})
    with app.app_context():
        assert ledger.entries(get_db(), 1)[0]["marks"] == []
    page = client.get("/clients/1/ledger").get_data(as_text=True)
    assert 'id="ledger-detail"' in page and 'class="lines-row"' not in page and "<title>표시상사 원장" in page
    client.get("/statements/1/print")  # 출력 화면을 열면 '명세서'
    client.post("/statements/1/marks", data={"what": "tax", "on": "1"})  # 세금계산서 발급 → '전자'
    with app.app_context():
        assert ledger.entries(get_db(), 1)[0]["marks"] == ["전자", "명세서"]
    client.post("/statements/1/marks", data={"what": "printed", "on": "0"})
    with app.app_context():
        assert ledger.entries(get_db(), 1)[0]["marks"] == ["전자"]
    assert 'class="mark mark-tax">전자' in client.get("/clients/1/ledger").get_data(as_text=True)


def test_edit_slips_and_money(client, app):
    from iclearbook import ledger
    from iclearbook.db import get_db
    client.post("/clients/new", data={"name": "수정상사"})
    client.post("/clients/1/slip", data={"kind": "판매", "date": "2026-12-18", "vat_mode": "없음",
                                         "item_name": ["쿠션"], "spec": ["인쇄"], "qty": ["2"], "unit": ["야드"],
                                         "unit_price": ["1000"]})
    client.post("/clients/1/slip", data={"kind": "구매", "date": "2026-12-18", "vat_mode": "없음",
                                         "item_name": ["원단"], "spec": [""], "qty": ["1"], "unit": ["롤"],
                                         "unit_price": ["500"]})
    client.post("/clients/1/receipts", data={"rec_date": "2026-12-18", "method": "현금", "amount": "300"})
    page = client.get("/clients/1/slip?kind=판매&edit=1&popup=1").get_data(as_text=True)
    assert "판매 (매출) 전표 수정" in page and 'name="edit_id" value="1"' in page and '"unit_price": 1000}]' in page
    client.post("/clients/1/slip", data={"kind": "판매", "edit_id": "1", "date": "2026-12-19", "vat_mode": "없음",
                                         "item_name": ["쿠션", "샘플"], "spec": ["인쇄", ""], "qty": ["3", "1"],
                                         "unit": ["야드", "개"], "unit_price": ["1000", "2,000"]})
    client.post("/clients/1/slip", data={"kind": "구매", "edit_id": "1", "date": "2026-12-18", "vat_mode": "없음",
                                         "item_name": ["원단"], "spec": [""], "qty": ["2"], "unit": ["롤"],
                                         "unit_price": ["500"]})
    assert "300" in client.get("/clients/1/money?kind=수금&edit=1").get_data(as_text=True)
    client.post("/clients/1/receipts", data={"edit_id": "1", "direction": "수금", "rec_date": "2026-12-18",
                                             "method": "현금", "amount": "1,000"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM statements").fetchone()[0] == 1
        st = db.execute("SELECT * FROM statements").fetchone()
        assert st["issue_date"] == "2026-12-19" and st["memo"] == "쿠션 외 1건"
        assert ledger.dues(db)[1] == 5000 - 1000 - 1000
    page = client.get("/clients/1/ledger").get_data(as_text=True)
    assert page.count("✏ 수정") == 3
    client.post("/statements/1/remove")
    with app.app_context():
        assert ledger.dues(get_db())[1] == -2000
