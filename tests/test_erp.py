import datetime as dt
import io

from iclearbook import erp
from iclearbook.db import save_settings

import importlib.util as _ilu
import pytest as _pt
needs_pymupdf = _pt.mark.skipif(not (_ilu.find_spec("pymupdf") or _ilu.find_spec("fitz")), reason="pymupdf 없음 (윈도우7·파이썬 3.8)")

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


class FakeSMTP:
    sent = []

    def __init__(self, host, port):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, pw):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def emp(**kw):
    base = {"name": "", "rrn_front": "", "birth_date": "", "lunar": 0}
    base.update(kw)
    return base


def test_birth_from_rrn_century():
    today = dt.date(2026, 12, 19)
    assert erp.birth_from_rrn("900315", today) == dt.date(1990, 3, 15)
    assert erp.birth_from_rrn("050101", today) == dt.date(2005, 1, 1)
    assert erp.birth_from_rrn("991399", today) is None


def test_next_birthday_and_age():
    today = dt.date(2026, 12, 19)
    e = emp(rrn_front="900105")
    assert erp.next_birthday(e, today) == dt.date(2027, 1, 5)
    assert erp.age_of(e, today) == 36
    # 생일 칸이 주민번호보다 우선
    e = emp(rrn_front="900105", birth_date="1990-12-25")
    assert erp.next_birthday(e, today) == dt.date(2026, 12, 25)
    # 2월 29일생은 평년에 2월 28일
    assert erp.next_birthday(emp(birth_date="2000-02-29"), dt.date(2027, 1, 1)) == dt.date(2027, 2, 28)


def test_lunar_birthday_converts_to_solar():
    # 음력 1월 15일 → 2027년 양력 2월 21일
    e = emp(birth_date="1990-01-15", lunar=1)
    assert erp.next_birthday(e, dt.date(2026, 12, 19)) == dt.date(2027, 2, 21)


def test_tenure():
    assert erp.tenure("2023-10-01", dt.date(2026, 12, 19)) == "3년 2개월"
    assert erp.tenure("2026-12-01", dt.date(2026, 12, 19)) == "0개월"
    assert erp.tenure("", dt.date(2026, 12, 19)) == ""


def test_match_employee_by_filename():
    emps = [{"id": 1, "name": "김철"}, {"id": 2, "name": "김철수"}, {"id": 3, "name": "이영희"}, {"id": 4, "name": "이영희"}]
    assert erp.match_employee("12월_김철수.png", emps) == 2
    assert erp.match_employee("급여 김철.jpg", emps) == 1
    assert erp.match_employee("이영희.png", emps) is None  # 동명이인
    assert erp.match_employee("명세서.png", emps) is None


def test_employee_crud_keeps_only_rrn_front(client, app):
    res = client.post("/erp/employees/new", data={"name": "홍길동", "rrn_front": "900315-1234567", "dept": "생산",
                                                   "email": "hong@example.com"}, follow_redirects=True)
    page = res.get_data(as_text=True)
    assert "홍길동" in page and "900315" in page and "1234567" not in page
    with app.app_context():
        from iclearbook.db import get_db
        row = get_db().execute("SELECT rrn_front FROM employees").fetchone()
        assert row["rrn_front"] == "900315"
    # 퇴사 처리하면 재직 목록에서 빠짐
    client.post("/erp/employees/1", data={"name": "홍길동", "rrn_front": "900315", "leave_date": "2026-12-01"}, follow_redirects=True)
    assert "홍길동" not in client.get("/erp/employees?show=active").get_data(as_text=True).split("<main>")[1]
    assert "홍길동" in client.get("/erp/employees?show=left").get_data(as_text=True)
    assert "님을 지웠습니다" in client.post("/erp/employees/1/delete", follow_redirects=True).get_data(as_text=True)
    assert "홍길동" not in client.get("/erp/employees?show=all").get_data(as_text=True)


def test_employee_validation(client):
    page = client.post("/erp/employees/new", data={"name": "김", "rrn_front": "12"}).get_data(as_text=True)
    assert "6자리" in page


def test_birthday_badge_in_menu(client):
    soon = dt.date.today() + dt.timedelta(days=3)
    client.post("/erp/employees/new", data={"name": "생일자", "birth_date": soon.replace(year=1995).isoformat()
                                             if not (soon.month == 2 and soon.day == 29) else "1996-02-29"})
    page = client.get("/").get_data(as_text=True)
    assert "🎂" in page


def test_payslip_upload_match_and_send(client, app):
    FakeSMTP.sent.clear()
    app.config["SMTP_FACTORY"] = FakeSMTP
    client.post("/erp/employees/new", data={"name": "홍길동", "email": "hong@example.com"})
    client.post("/erp/employees/new", data={"name": "김영희", "email": "kim@example.com"})
    client.post("/erp/employees/new", data={"name": "박메일없음"})
    with app.app_context():
        from iclearbook.db import get_db
        save_settings(get_db(), {"company_name": "테스트회사", "mail_address": "me@daum.net", "mail_password": "pw"})
    res = client.post("/erp/payslips/upload", data={"month": "2026-11", "files": [
        (io.BytesIO(PNG), "11월_홍길동.png"), (io.BytesIO(PNG), "11월_김영희.jpg"),
        (io.BytesIO(PNG), "누군지모름.png"), (io.BytesIO(b"xx"), "메모.txt")]},
        content_type="multipart/form-data", follow_redirects=True)
    page = res.get_data(as_text=True)
    assert "3개 올렸습니다" in page and "1개는 파일 이름으로 직원을 못 찾았습니다" in page and "메모.txt" in page
    assert "박메일없음" in page  # 명세서 없는 직원 안내
    assert client.get("/erp/payslips/1/file").data == PNG
    # 못 찾은 파일을 직원에게 연결
    client.post("/erp/payslips/3/assign", data={"employee_id": "3"})
    preview = client.get("/erp/payslips/1/preview").get_data(as_text=True)
    assert "[테스트회사] 2026년 11월 급여명세서" in preview and "홍길동님 안녕하세요" in preview
    res = client.post("/erp/payslips/send", data={"month": "2026-11", "ids": ["1", "2", "3"]}, follow_redirects=True)
    page = res.get_data(as_text=True)
    assert "2명에게 보냈습니다" in page and "메일 주소가 없습니다" in page
    assert [m["To"] for m in FakeSMTP.sent] == ["hong@example.com", "kim@example.com"]
    att = list(FakeSMTP.sent[0].iter_attachments())[0]
    assert att.get_filename() == "2026년11월_급여명세서_홍길동.png"
    assert "보냄" in page


def test_payslip_template_saved(client):
    client.post("/erp/payslips/template", data={"month": "2026-11", "payslip_subject": "{이름} {월}월 급여",
                                                  "payslip_body": "본문"})
    assert "{이름} {월}월 급여" in client.get("/erp/payslips?month=2026-11").get_data(as_text=True)


def test_erp_pages_render(client):
    for url in ["/erp/employees", "/erp/employees?show=all", "/erp/employees/new", "/erp/employees/new?popup=1",
                "/erp/payslips", "/"]:
        assert client.get(url).status_code == 200, url


@needs_pymupdf
def test_payslip_jpg_zip_print_and_no_double_send(client, app):
    import zipfile
    from PIL import Image
    FakeSMTP.sent.clear()
    app.config["SMTP_FACTORY"] = FakeSMTP
    client.post("/erp/employees/new", data={"name": "홍길동", "email": "hong@example.com"})
    client.post("/erp/employees/new", data={"name": "김영희"})
    with app.app_context():
        from iclearbook.db import get_db
        save_settings(get_db(), {"mail_address": "me@daum.net", "mail_password": "pw"})

    def png():
        b = io.BytesIO()
        Image.new("RGBA", (50, 70), (200, 200, 250, 255)).save(b, "PNG")
        return b.getvalue()
    client.post("/erp/payslips/upload", data={"month": "2026-11", "files": [(io.BytesIO(png()), "홍길동.png"), (io.BytesIO(png()), "김영희.png")]},
                content_type="multipart/form-data")
    res = client.get("/erp/payslips/1/jpg")
    assert res.mimetype == "image/jpeg" and res.data[:2] == b"\xff\xd8"
    assert "%ED%99%8D%EA%B8%B8%EB%8F%99" in res.headers["Content-Disposition"]  # 홍길동
    res = client.post("/erp/payslips/export", data={"month": "2026-11", "ids": ["1", "2"]})
    names = zipfile.ZipFile(io.BytesIO(res.data)).namelist()
    assert names == ["2026년11월_급여명세서_홍길동.jpg", "2026년11월_급여명세서_김영희.jpg"]
    page = client.get("/erp/payslips/print?ids=1&ids=2").get_data(as_text=True)
    assert page.count('class="page"') == 2 and "window.print" in page
    client.post("/erp/payslips/send", data={"month": "2026-11", "ids": ["1"]})
    page = client.post("/erp/payslips/send", data={"month": "2026-11", "ids": ["1"]}, follow_redirects=True).get_data(as_text=True)
    assert "이미 보낸 1장은 건너뛰었습니다" in page and len(FakeSMTP.sent) == 1
    client.post("/erp/payslips/send", data={"month": "2026-11", "ids": ["1"], "resend": "1"})
    assert len(FakeSMTP.sent) == 2


def test_email_saved_from_payslip_page_persists(client):
    client.post("/erp/employees/new", data={"name": "홍길동"})
    client.post("/erp/payslips/upload", data={"month": "2026-11", "files": [(io.BytesIO(PNG), "홍길동.png")]},
                content_type="multipart/form-data")
    assert 'placeholder="메일 주소 입력"' in client.get("/erp/payslips?month=2026-11").get_data(as_text=True)
    client.post("/erp/employees/1/email", data={"email": "hong@example.com", "month": "2026-11"})
    client.post("/erp/payslips/upload", data={"month": "2026-12", "files": [(io.BytesIO(PNG), "홍길동.png")]},
                content_type="multipart/form-data")
    assert "hong@example.com" in client.get("/erp/payslips?month=2026-12").get_data(as_text=True)


def test_bulk_delete_employees_and_payslips(client):
    for n in ["가", "나", "다"]:
        client.post("/erp/employees/new", data={"name": n + "직원"})
    page = client.post("/erp/employees/delete", data={"ids": ["1", "3"]}, follow_redirects=True).get_data(as_text=True)
    assert "2명을 지웠습니다" in page
    assert "2명을 지웠습니다: 가직원, 다직원" in page
    main = client.get("/erp/employees").get_data(as_text=True).split("<main>")[1]
    assert "나직원" in main and "가직원" not in main and "다직원" not in main
    client.post("/erp/payslips/upload", data={"month": "2026-11", "files": [(io.BytesIO(PNG), "a.png"), (io.BytesIO(PNG), "b.png"), (io.BytesIO(PNG), "c.png")]},
                content_type="multipart/form-data")
    page = client.post("/erp/payslips/delete", data={"month": "2026-11", "ids": ["1", "2"]}, follow_redirects=True).get_data(as_text=True)
    assert "2장을 지웠습니다" in page and "c.png" in page and "a.png" not in page


def test_leave_checkbox(client, app):
    client.post("/erp/employees/new", data={"name": "갑", "has_left": "1"})
    client.post("/erp/employees/1", data={"name": "갑", "has_left": "1", "left": "1"})
    with app.app_context():
        from iclearbook.db import get_db
        assert get_db().execute("SELECT leave_date FROM employees").fetchone()[0] == dt.date.today().isoformat()
    client.post("/erp/employees/1", data={"name": "갑", "has_left": "1", "leave_date": "2026-01-01"})  # 체크 해제
    with app.app_context():
        from iclearbook.db import get_db
        assert get_db().execute("SELECT leave_date FROM employees").fetchone()[0] == ""
