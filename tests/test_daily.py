import io

import openpyxl

from iclearbook import daily


def test_auto_income_tax():
    assert daily.auto_income_tax([129000]) == 0                 # 15만원 이하
    assert daily.auto_income_tax([180000]) == 0                 # 30,000 x 2.7% = 810 → 1,000원 미만 안 뗌
    # 200,000: 50,000 x 2.7% = 1,350 + 지방 130 = 1,480
    assert daily.auto_income_tax([200000, 200000]) == 2960


def _add(client, **kw):
    data = {"name": "갑돌", "hourly_wage": "10,320", "ot_rate": "1.5"}
    data.update(kw)
    client.post("/erp/daily/workers/new", data=data)


def test_month_grid_save_and_calc(client):
    _add(client)
    _add(client, name="을순", hourly_wage="25,000", employment_ins="1")
    form = {"month": "2026-11", "wid": ["1", "2"], "h_1_11": "4.5", "h_1_12": "8",
            "h_2_3": "8", "h_2_4": "8", "ot_2": "2", "other_2": "1,000", "paid_1": "1"}
    page = client.post("/erp/daily/save", data=form, follow_redirects=True).get_data(as_text=True)
    assert "일용직 근무를 저장했습니다" in page
    # 갑돌: 12.5h x 10,320 = 129,000, 공제 없음 (그 회사 엑셀과 같은 결과)
    assert "129,000" in page
    # 을순: 16h x 25,000 + 2h x 25,000 x 1.5 = 475,000. 일당 200,000 → 소득세등 1,480 x 2 = 2,960, 고용보험 4,270, 기타 1,000
    assert "475,000" in page and "466,770" in page
    with client.application.app_context():
        from iclearbook.db import get_db
        rows, _ = daily.month_rows(get_db(), "2026-11")
        r = {x["w"]["name"]: x for x in rows}
        assert r["갑돌"]["days"] == 12.5 / 8 and r["갑돌"]["paid"]
        assert r["을순"]["ded"]["income_tax"] == 2960 and r["을순"]["ded"]["employment"] == 4270
    # 직접 넣은 공제가 자동보다 우선, 빈 칸은 근무 삭제
    form.update({"income_tax_2": "0", "h_1_11": ""})
    client.post("/erp/daily/save", data=form)
    with client.application.app_context():
        from iclearbook.db import get_db
        r = {x["w"]["name"]: x for x in daily.month_rows(get_db(), "2026-11")[0]}
        assert r["을순"]["ded"]["income_tax"] == 0 and r["갑돌"]["normal"] == 8


def test_excel_export(client):
    _add(client, rrn_front="900315-1234567", bank="국민은행", account="000-00-000")
    client.post("/erp/daily/save", data={"month": "2026-11", "wid": ["1"], "h_1_11": "8", "h_1_20": "8"})
    res = client.get("/erp/daily/excel?month=2026-11")
    assert res.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(res.data)).active
    assert ws["B2"].value == "11월 일용직 급여 지급명세서"
    assert ws["B7"].value == "갑돌" and ws["E6"].value == "900315-*******"
    assert ws["R6"].value == 8 and ws["L7"].value == 8   # 11일 / 20일
    assert ws["AA6"].value == 165120
    assert "1234567" not in str([c.value for row in ws.iter_rows() for c in row])


def test_inactive_hidden_when_no_work(client):
    _add(client, name="쉬는분", inactive="1")
    assert "쉬는분" not in client.get("/erp/daily?month=2026-11").get_data(as_text=True).split("<main>")[1]
    assert client.get("/erp/daily/workers/new?popup=1").status_code == 200


def test_paid_date_and_tax_excel(client):
    _add(client, name="병철", hourly_wage="25,000", rrn_front="850101")
    client.post("/erp/daily/save", data={"month": "2026-11", "wid": ["1"], "h_1_3": "8", "h_1_9": "8", "paid_1": "1",
                                         "paid_date_1": "2026-12-05"})
    page = client.get("/erp/daily?month=2026-11").get_data(as_text=True)
    assert 'value="2026-12-05"' in page and "송금 완료 1명" in page
    res = client.get("/erp/daily/tax-excel?month=2026-11")
    ws = openpyxl.load_workbook(io.BytesIO(res.data)).active
    rows = [[c.value for c in r] for r in ws.iter_rows(min_row=5)]
    assert rows[0][:3] == ["번호", "성명", "주민등록번호"]
    # 400,000원, 일당 200,000 → 소득세 1,350 x 2, 지방 130 x 2
    assert rows[1][1:3] == ["병철", "850101-"] and rows[1][6] == 2 and rows[1][7] == "2026-11-09"
    assert rows[1][8:12] == [400000, 0, 2700, 260] and rows[1][15] == "2026-12-05"


def test_min_wage_by_year(client):
    client.post("/erp/daily/workers/new", data={"name": "최저", "use_min_wage": "1"})
    client.post("/erp/daily/save", data={"month": "2026-11", "wid": ["1"], "h_1_3": "10"})
    client.post("/erp/daily/save", data={"month": "2027-01", "wid": ["1"], "h_1_4": "10"})
    assert "103,200" in client.get("/erp/daily?month=2026-11").get_data(as_text=True)   # 10,320
    assert "107,000" in client.get("/erp/daily?month=2027-01").get_data(as_text=True)   # 10,700
    page = client.get("/erp/daily?month=2028-01").get_data(as_text=True)
    assert "2028년 값이 없어" in page
    client.post("/erp/daily/min-wage", data={"month": "2028-01", "year": "2028", "min_wage": "11,000", "action": "save"})
    client.post("/erp/daily/save", data={"month": "2028-01", "wid": ["1"], "h_1_4": "10"})
    page = client.get("/erp/daily?month=2028-01").get_data(as_text=True)
    assert "110,000" in page and "값이 없어" not in page


def test_worker_list_and_toggle(client):
    _add(client, name="고정분", phone="010-0000-0000")
    page = client.get("/erp/daily/workers?month=2026-11").get_data(as_text=True)
    assert "고정분" in page and "나옴" in page
    assert "고정분" in client.get("/erp/daily?month=2027-03").get_data(as_text=True)  # 다음 달에도 자동으로
    client.post("/erp/daily/workers/1/active", data={"month": "2026-11"})
    assert "안 나옴" in client.get("/erp/daily/workers").get_data(as_text=True)
    assert "고정분" not in client.get("/erp/daily?month=2027-03").get_data(as_text=True).split("<main>")[1]


def test_workers_bulk_delete(client):
    _add(client, name="하나")
    _add(client, name="둘")
    client.post("/erp/daily/save", data={"month": "2026-11", "wid": ["1"], "h_1_3": "8"})
    page = client.post("/erp/daily/workers/delete", data={"ids": ["1"]}, follow_redirects=True).get_data(as_text=True)
    assert "1명을 지웠습니다: 하나" in page
    with client.application.app_context():
        from iclearbook.db import get_db
        assert get_db().execute("SELECT COUNT(*) FROM daily_work").fetchone()[0] == 0
