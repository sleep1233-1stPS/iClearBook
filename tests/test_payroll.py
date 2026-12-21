import io

from iclearbook import payroll

from .payroll_fixture import make_payroll_xlsx

import importlib.util as _ilu
import pytest as _pt
needs_pymupdf = _pt.mark.skipif(not (_ilu.find_spec("pymupdf") or _ilu.find_spec("fitz")), reason="pymupdf 없음 (윈도우7·파이썬 3.8)")


def test_parse_reads_people_items_totals():
    r = payroll.parse_xlsx(make_payroll_xlsx())
    assert r["month"] == "2026-11" and r["company"] == "(주)테스트"
    a, b = r["people"]
    assert (a["name"], a["code"], a["dept"], a["hire_date"], a["pay_date"]) == ("가나다", "2", "영업부", "2014-11-01", "2026-11-30")
    assert a.get("position") is None  # 빈 칸 오른쪽의 "호 봉 :" 을 값으로 읽지 않음
    assert a["earnings"] == [("기본급", 3000000), ("직책수당", 200000)]
    assert ("지방소득세", 4000) in a["deductions"]
    assert (a["gross"], a["deduction"], a["net"]) == (3200000, 224000, 2976000)
    assert b.get("dept") is None and ("고용보험정산", -10000) in b["deductions"] and b["net"] == 2387000
    assert not a["warnings"] and not b["warnings"]


def test_parse_survives_shifted_cells_and_renamed_items():
    r = payroll.parse_xlsx(make_payroll_xlsx(shift=1, rename={"기본급": "기본 급여", "소득세": "근로소득세"}))
    a = r["people"][0]
    assert a["earnings"][0] == ("기본 급여", 3000000) and ("근로소득세", 40000) in a["deductions"]
    assert a["net"] == 2976000 and not a["warnings"]


def test_parse_rejects_other_files():
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active["A1"] = "아무거나"
    buf = io.BytesIO()
    wb.save(buf)
    try:
        payroll.parse_xlsx(buf.getvalue())
        assert False
    except payroll.PayrollError as exc:
        assert "사원명" in str(exc)


@needs_pymupdf
def test_render_image():
    r = payroll.parse_xlsx(make_payroll_xlsx())
    data, mime, ext = payroll.render_image(r["people"][0], r["month"], r["company"])
    assert (mime, ext) == ("image/png", ".png") and data[:4] == b"\x89PNG"


@needs_pymupdf
def test_from_excel_creates_payslips(client):
    client.post("/erp/employees/new", data={"name": "가나다", "email": "a@example.com"})
    res = client.post("/erp/payslips/from-excel", data={"month": "2026-10", "add_missing": "1",
                                                          "file": (io.BytesIO(make_payroll_xlsx()), "11월 급여명세서(개인별).xlsx")},
                      content_type="multipart/form-data", follow_redirects=True)
    page = res.get_data(as_text=True)
    assert "2026년 11월 급여명세서 2장을 만들었습니다" in page and "새로 등록: 마바사" in page
    assert "실지급 2,976,000원" in page
    assert client.get("/erp/payslips/1/file").data[:4] == b"\x89PNG"
    # 다시 올리면 안 보낸 것은 바뀌고 늘어나지 않음
    page = client.post("/erp/payslips/from-excel", data={"file": (io.BytesIO(make_payroll_xlsx()), "x.xlsx")},
                       content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "2장은 새것으로 바꿈" in page
    assert page.count("실지급 ") == 2


def test_from_excel_without_adding(client):
    page = client.post("/erp/payslips/from-excel", data={"file": (io.BytesIO(make_payroll_xlsx()), "x.xlsx")},
                       content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "못 찾은 사람: 가나다, 마바사" in page
