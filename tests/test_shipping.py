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
