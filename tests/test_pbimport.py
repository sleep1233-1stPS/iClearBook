import datetime as dt

from iclearbook import ledger, pbimport
from iclearbook.db import get_db


def fake_data(last="2026-11-30"):
    return {
        "clients": [
            {"pb_id": 1001, "name": "(주) 가나다상사(라마)", "biz_no": "000-81-00001", "ceo": "대표", "biz_type": "제조업",
             "biz_item": "생활용품", "phone": "02-1", "mobile": "", "fax": "", "email": "a@daum.net", "address": "부천",
             "contact": "", "memo": "재단비 600원", "created": "2019-02-09"},
            {"pb_id": 1002, "name": "가나상사", "biz_no": "111-11-11111", "ceo": "", "biz_type": "", "biz_item": "",
             "phone": "", "mobile": "", "fax": "", "email": "", "address": "", "contact": "", "memo": "", "created": ""},
        ],
        "slips": [
            {"pb_id": 10, "client_pb_id": 1001, "client_name": "", "date": "2026-10-30", "kind": "판매",
             "title": "10/13-담요 외 1건", "sale": 110000, "receipt": 0, "supply": 100000, "vat": 10000,
             "vat_mode": "부가세처리", "method": "", "tax_serial": "R1", "memo": ""},
            {"pb_id": 11, "client_pb_id": 1001, "client_name": "", "date": "2026-10-31", "kind": "수금",
             "title": "통장 수금", "sale": 0, "receipt": 110000, "supply": 0, "vat": 0, "vat_mode": "",
             "method": "통장", "tax_serial": "", "memo": ""},
            {"pb_id": 12, "client_pb_id": 1001, "client_name": "", "date": last, "kind": "판매",
             "title": "11/4-큐브 쿠션", "sale": 50000, "receipt": 0, "supply": 50000, "vat": 0,
             "vat_mode": "부가세없음", "method": "", "tax_serial": "", "memo": ""},
            {"pb_id": 13, "client_pb_id": 1002, "client_name": "", "date": "2026-11-15", "kind": "판매",
             "title": "에코백", "sale": 33000, "receipt": 0, "supply": 30000, "vat": 3000,
             "vat_mode": "부가세처리", "method": "", "tax_serial": "", "memo": ""},
        ],
        "lines": [
            {"pb_id": 1, "slip_pb_id": 10, "no": 1, "item_name": "10/13-담요", "spec": "인쇄", "qty": 20, "unit": "야드",
             "unit_price": 3500, "amount": 70000, "vat": 7000, "note": ""},
            {"pb_id": 2, "slip_pb_id": 10, "no": 2, "item_name": "10/13-담요", "spec": "재단", "qty": 30, "unit": "세트",
             "unit_price": 1000, "amount": 30000, "vat": 3000, "note": ""},
        ],
        "last_date": last,
    }


def test_import_links_clients_and_builds_ledger(app, client):
    client.post("/clients/new", data={"name": "가나상사", "phone": "010-9"})
    app.config["PB_READER"] = lambda path, data_dir: fake_data()
    import io
    r = client.post("/pb", data={"file": (io.BytesIO(b"x"), "R_SALE_ACE_DATA.FDB")},
                    content_type="multipart/form-data", follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "판매박사 자료를 가져왔습니다" in page and "기존과 연결 1" in page
    with app.app_context():
        db = get_db()
        ganada = db.execute("SELECT * FROM clients WHERE name = '가나상사'").fetchone()
        assert ganada["pb_id"] == 1002 and ganada["biz_no"] == "111-11-11111" and ganada["phone"] == "010-9"
        mj = db.execute("SELECT * FROM clients WHERE pb_id = 1001").fetchone()
        assert mj["memo"] == "재단비 600원" and mj["biz_type"] == "제조업"
        assert ledger.dues(db) == {mj["id"]: 50000, ganada["id"]: 33000}
    page = client.get(f"/clients/{mj['id']}/ledger").get_data(as_text=True)
    assert "10/13-담요 외 1건" in page and "통장 수금" in page and "3,500" in page and "판매박사" in page
    # 다시 가져와도 두 번 들어가지 않는다
    client.post("/pb", data={"file": (io.BytesIO(b"x"), "again.FDB")}, content_type="multipart/form-data")
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM pb_slips").fetchone()[0] == 4
        assert sum(ledger.dues(db).values()) == 83000


def test_cutoff_switches_between_pb_and_own_records(app, client):
    with app.app_context():
        db = get_db()
        pbimport.import_data(db, fake_data(last="2026-11-30"))
        cid = db.execute("SELECT id FROM clients WHERE pb_id = 1002").fetchone()[0]
    # iClearBook 쪽 수금: 기준일 전(11/20)은 판매박사가 맡으니 빠지고, 기준일 뒤(12/5)는 들어간다
    client.post(f"/clients/{cid}/receipts", data={"rec_date": "2026-11-20", "method": "현금", "amount": "1000"})
    client.post(f"/clients/{cid}/receipts", data={"rec_date": "2026-12-05", "method": "현금", "amount": "3000"})
    with app.app_context():
        db = get_db()
        assert ledger.dues(db)[cid] == 30000
        assert ledger.ledger(db, cid)["end_balance"] == 30000
    client.post("/pb/cutoff", data={"cutoff": "2026-11-10"})
    with app.app_context():
        db = get_db()
        # 11/15 판매박사 판매는 빠지고, 11/20·12/5 iClearBook 수금이 들어간다
        assert ledger.dues(db)[cid] == -4000
        assert ledger.ledger(db, cid)["end_balance"] == -4000
    assert client.get("/pb").status_code == 200
    assert client.get("/reports?view=monthly&year=2026").status_code == 200


def test_reader_error_is_shown(app, client):
    def boom(path, data_dir):
        raise pbimport.PBError("판매박사 백업 파일이 아닙니다")
    app.config["PB_READER"] = boom
    import io
    r = client.post("/pb", data={"file": (io.BytesIO(b"x"), "a.fdb")}, content_type="multipart/form-data",
                    follow_redirects=True)
    assert "판매박사 백업 파일이 아닙니다" in r.get_data(as_text=True)
    assert dt.date.today()


def test_purchase_and_payment_net_into_balance(app, client):
    data = fake_data()
    data["slips"] += [
        {"pb_id": 20, "client_pb_id": 1002, "client_name": "", "date": "2026-11-16", "kind": "구매",
         "title": "원단 구매", "sale": 0, "receipt": 0, "buy": 20000, "paid": 0, "supply": 0, "vat": 0,
         "vat_mode": "", "method": "", "tax_serial": "", "memo": ""},
        {"pb_id": 21, "client_pb_id": 1002, "client_name": "", "date": "2026-11-17", "kind": "지불",
         "title": "통장 지불", "sale": 0, "receipt": 0, "buy": 0, "paid": 5000, "supply": 0, "vat": 0,
         "vat_mode": "", "method": "통장", "tax_serial": "", "memo": ""},
    ]
    with app.app_context():
        db = get_db()
        pbimport.import_data(db, data)
        cid = db.execute("SELECT id FROM clients WHERE pb_id = 1002").fetchone()[0]
        assert ledger.dues(db)[cid] == 33000 - 20000 + 5000
        led = ledger.ledger(db, cid)
        assert led["end_balance"] == 18000 and led["buys"] == 20000 and led["pays"] == 5000
        assert [r["other"] for r in ledger.receivables(db) if r["id"] == cid] == [-15000]
    page = client.get(f"/clients/{cid}/ledger").get_data(as_text=True)
    assert "원단 구매" in page and "통장 지불" in page and "18,000" in page
    page = client.get("/reports?view=due&asof=2026-12-31").get_data(as_text=True)
    assert "-15,000" in page


def test_edit_pb_slips_survives_reimport(app, client):
    with app.app_context():
        pbimport.import_data(get_db(), fake_data())
        cid = get_db().execute("SELECT id FROM clients WHERE pb_id = 1001").fetchone()["id"]
    page = client.get(f"/clients/{cid}/slip?kind=판매&edit=10&pb=1&popup=1").get_data(as_text=True)
    assert "(판매박사 전표)" in page and 'name="pb" value="1"' in page and '"unit_price": 3500' in page
    # 판매 전표 고치기: 품목 1줄, 부가세 없음 → 40,000
    client.post(f"/clients/{cid}/slip", data={"kind": "판매", "edit_id": "10", "pb": "1", "date": "2026-10-30",
                                              "vat_mode": "없음", "item_name": ["10/13-담요"], "spec": ["인쇄"],
                                              "qty": ["10"], "unit": ["야드"], "unit_price": ["4000"]})
    # 수금 고치기
    assert "110,000" in client.get(f"/clients/{cid}/money?kind=수금&edit=11&pb=1").get_data(as_text=True)
    client.post(f"/clients/{cid}/receipts", data={"edit_id": "11", "pb": "1", "r_date": "2026-10-31",
                                                  "r_method": "현금", "r_amount": "30,000", "r_memo": ""})
    client.post("/pb/slips/12/delete")
    with app.app_context():
        db = get_db()
        assert ledger.dues(db)[cid] == 40000 - 30000
        pbimport.import_data(db, fake_data())  # 다시 가져와도 고친 내용 유지
        assert ledger.dues(db)[cid] == 10000
        assert db.execute("SELECT COUNT(*) FROM pb_lines WHERE slip_id = 10").fetchone()[0] == 1
        assert db.execute("SELECT title FROM pb_slips WHERE id = 11").fetchone()["title"] == "현금 수금"


def test_combined_money_popup(client, app):
    client.post("/clients/new", data={"name": "돈상사"})
    page = client.get("/clients/1/money?popup=1").get_data(as_text=True)
    assert 'name="r_amount"' in page and 'name="p_amount"' in page
    client.post("/clients/1/receipts", data={"r_date": "2026-12-18", "r_method": "통장", "r_amount": "5,000", "r_memo": "",
                                             "p_date": "2026-12-18", "p_method": "통장", "p_amount": "", "p_memo": ""})
    client.post("/clients/1/receipts", data={"r_date": "2026-12-18", "r_method": "통장", "r_amount": "", "r_memo": "",
                                             "p_date": "2026-12-18", "p_method": "현금", "p_amount": "2,000", "p_memo": "택배"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 1
        assert db.execute("SELECT amount, method, memo FROM payments").fetchone()[:] == (2000, "현금", "택배")
        assert ledger.dues(db)[1] == -5000 + 2000


def test_pb_slips_as_statements(app, client):
    with app.app_context():
        pbimport.import_data(get_db(), fake_data())
        cid = get_db().execute("SELECT id FROM clients WHERE pb_id = 1001").fetchone()["id"]
    # 이전 달(판매박사) 고르기
    assert "2026-10" in client.get("/statements?month=2026-10").get_data(as_text=True)
    page = client.get("/statements?month=2026-10").get_data(as_text=True)
    assert "판매박사 판매 전표" in page and "10/13-담요 외 1건" in page
    assert "10/13-담요 외 1건" in client.get("/mail?month=2026-10").get_data(as_text=True)
    tax = client.get("/tax?month=2026-10").get_data(as_text=True)
    assert "11월" not in tax and "10월 인쇄 외 1건" in tax
    # 인쇄 → 명세서 표시, 계산서 표시
    r = client.get("/pb/slips/10/print")
    assert r.status_code == 200 and "110,000" in r.get_data(as_text=True)
    client.post("/pb/slips/10/marks", data={"what": "tax", "on": "1"})
    with app.app_context():
        e = [x for x in ledger.entries(get_db(), cid) if x["ref"] == ("pb", 10)][0]
        assert e["marks"] == ["전자", "명세서"]
        pbimport.import_data(get_db(), fake_data())  # 다시 가져와도 유지
        e = [x for x in ledger.entries(get_db(), cid) if x["ref"] == ("pb", 10)][0]
        assert e["marks"] == ["전자", "명세서"]
    assert client.get("/pb/slips/10/pdf").mimetype == "application/pdf"
    assert "거래명세서 메일" in client.get("/mail/pb/10").get_data(as_text=True)
    # 거래처 오른쪽 사이드바
    page = client.get(f"/clients/{cid}/ledger").get_data(as_text=True)
    assert 'id="rail-doc"' in page and "/pb/slips/10/print" in page and "/mail/pb/10" in page


def test_tax_and_mail_popups(app, client):
    with app.app_context():
        pbimport.import_data(get_db(), fake_data())
    page = client.get("/tax/doc/pb/10?popup=1").get_data(as_text=True)
    assert "아무것도 발행·전송되지 않습니다" in page and "발급 완료 표시" in page
    r = client.post("/tax/doc/pb/10", data={"popup": "1"})
    assert "icb-saved" in r.get_data(as_text=True)
    assert "발급 표시 취소" in client.get("/tax/doc/pb/10?popup=1").get_data(as_text=True)
    page = client.get("/mail/pb/10?popup=1").get_data(as_text=True)
    assert "아직 보내지 않았습니다" in page and 'name="popup" value="1"' in page
