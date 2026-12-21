import datetime as dt
import io

from iclearbook import groupware as gwm
from iclearbook import hr
from iclearbook.db import get_db, save_settings


def all_on(app):
    with app.app_context():
        save_settings(get_db(), {"feat_" + k: "1" for k in gwm.FEATURES})


def add_emp(client, **kw):
    data = {"name": "홍길동", "dept": "생산", "position": "사원", "hire_date": "2025-03-02", "email": "a@example.com"}
    data.update(kw)
    client.post("/erp/employees/new", data=data)


def records(app, kind):
    with app.app_context():
        return [gwm.record_dict(r) for r in get_db().execute("SELECT * FROM gw_records WHERE kind = ? ORDER BY id", (kind,))]


def test_defaults_follow_user_choice(app):
    with app.app_context():
        f = gwm.features(get_db())
    assert f["certs"] and f["attendance"] and f["calendar"] and f["expense"]
    assert not f["approval"] and not f["comm"] and not f["tasks"] and not f["leave_calc"]


def test_menu_hides_disabled_and_features_page_toggles(app, client):
    html = client.get("/erp/employees").get_data(as_text=True)
    assert "증명서" in html and "그룹웨어" in html and "전자결재" not in html
    # 꺼진 기능 화면은 켜기 화면으로 보낸다
    assert client.get("/gw/r/approval").status_code == 302
    client.post("/gw/features", data={"approval": "1", "certs": "1"})
    html = client.get("/erp/employees").get_data(as_text=True)
    assert "전자결재" in html and "근태·휴가" not in html  # attendance 꺼짐 (체크 안 함)
    assert client.get("/gw/r/approval").status_code == 200


def test_every_page_renders_with_everything_on(app, client):
    all_on(app)
    add_emp(client)
    pages = ["/gw/features", "/gw/access", "/gw/calendar", "/erp/org", "/erp/attendance", "/erp/certs",
             "/erp/withholding", "/erp/employees/1/card", "/settings", "/erp/employees"]
    pages += [f"/gw/r/{k}" for k in gwm.KINDS] + [f"/gw/r/{k}/new" for k in gwm.KINDS]
    pages += [f"/gw/r/{k}/xlsx" for k in ("card", "asset")] + ["/erp/attendance/xlsx", "/gw/r/task?view=list",
                                                               "/gw/r/contact?clients=1"]
    for p in pages:
        r = client.get(p)
        assert r.status_code == 200, p


def test_hire_and_leave_create_hr_and_insurance_records(app, client):
    add_emp(client)
    hrs = records(app, "hr")
    assert [r["title"] for r in hrs] == ["입사"]
    ins = records(app, "insurance")
    assert ins[0]["title"] == "취득" and ins[0]["status"] == "신고 필요" and "2025-04-15" in ins[0]["memo"]
    client.post("/erp/employees/1", data={"name": "홍길동", "dept": "디자인", "position": "주임", "hire_date": "2025-03-02",
                                          "has_left": "1", "left": "1", "leave_date": "2026-12-31"})
    titles = [r["title"] for r in records(app, "hr")]
    assert titles == ["입사", "부서 이동", "직급 변경", "퇴사"]
    assert records(app, "hr")[1]["from_to"] == "생산 → 디자인"
    ins = records(app, "insurance")
    assert ins[-1]["title"] == "상실" and "2027-02-15" in ins[-1]["memo"]


def test_manual_hr_record_updates_employee(app, client):
    add_emp(client)
    client.post("/gw/r/hr/new", data={"d": "2026-12-01", "employee": "1", "title": "부서 이동", "dept": "출력"})
    with app.app_context():
        assert get_db().execute("SELECT dept FROM employees").fetchone()[0] == "출력"
    assert records(app, "hr")[-1]["from_to"] == "생산 → 출력"


def test_generic_record_with_file_and_filters(app, client):
    client.post("/gw/r/card/new", data={"d": "2026-12-03", "card": "기업 1234", "title": "주유소", "amount": "55,000",
                                        "category": "주유·교통", "files": (io.BytesIO(b"img"), "영수증.jpg")},
                content_type="multipart/form-data")
    client.post("/gw/r/card/new", data={"d": "2026-11-03", "title": "식당", "amount": "12000", "category": "식대"})
    html = client.get("/gw/r/card?category=주유·교통").get_data(as_text=True)
    assert "주유소" in html and "식당" not in html and "55,000" in html and "📎 1" in html
    html = client.get("/gw/r/card?q=식당").get_data(as_text=True)
    assert "식당" in html and "주유소" not in html
    with app.app_context():
        fid = get_db().execute("SELECT id FROM gw_files").fetchone()[0]
    assert client.get(f"/gw/file/{fid}").data == b"img"
    client.post("/gw/r/card/delete", data={"ids": ["1"]})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM gw_files").fetchone()[0] == 0  # 파일도 함께 지워짐


def test_annual_leave_calculation(app, client):
    add_emp(client, hire_date="2024-03-02")
    all_on(app)
    client.post("/erp/attendance/add", data={"employee_id": "1", "kind": "연차", "d": "2026-03-10", "d2": "2026-03-13"})
    client.post("/erp/attendance/add", data={"employee_id": "1", "kind": "반차", "d": "2026-04-01"})
    client.post("/erp/attendance/add", data={"employee_id": "1", "kind": "병가", "d": "2026-04-02"})
    with app.app_context():
        db = get_db()
        emp = db.execute("SELECT * FROM employees").fetchone()
        L = hr.annual_leave(db, emp, dt.date(2026, 6, 1))
    assert L["granted"] == 15 and L["used"] == 4.5 and L["left"] == 10.5  # 병가는 연차에서 안 빠짐
    assert L["start"] == dt.date(2026, 3, 2) and L["end"] == dt.date(2027, 3, 1)
    with app.app_context():
        L1 = hr.annual_leave(get_db(), {"id": 1, "hire_date": "2026-07-15"}, dt.date(2026, 12, 20))
    assert L1["granted"] == 5  # 1년 미만: 한 달마다 1일
    html = client.get("/erp/attendance?month=2026-03").get_data(as_text=True)
    assert "남은 연차" in html


def test_attendance_range_skips_weekends(app, client):
    add_emp(client)
    client.post("/erp/attendance/add", data={"employee_id": "1", "kind": "여름휴가", "d": "2026-08-07", "d2": "2026-08-11"})
    with app.app_context():
        days = [r[0] for r in get_db().execute("SELECT d FROM attendance ORDER BY d")]
    assert days == ["2026-08-07", "2026-08-10", "2026-08-11"]


def test_certificate_issue_and_print(app, client):
    add_emp(client, rrn_front="900315", job="승화 인쇄")
    save_settings_app(app, company_name="테스트회사", company_ceo="대표자")
    r = client.post("/erp/certs/new", data={"employee_id": "1", "kind": "재직증명서", "purpose": "은행 제출용"})
    assert r.status_code == 302
    cert = records(app, "cert")[0]
    assert cert["no"].startswith("제 ") and cert["emp"]["name"] == "홍길동"
    html = client.get(f"/erp/certs/{cert['id']}/print").get_data(as_text=True)
    assert "재직하고 있음을" in html and "900315-*******" in html and "테스트회사" in html and "승화 인쇄" in html
    # 퇴사일 없는 사람은 퇴직증명서 안 됨
    client.post("/erp/certs/new", data={"employee_id": "1", "kind": "퇴직증명서"})
    assert len(records(app, "cert")) == 1


def save_settings_app(app, **kw):
    with app.app_context():
        save_settings(get_db(), kw)


def test_withholding_upload_and_send(app, client):
    from tests.test_erp import FakeSMTP
    app.config["SMTP_FACTORY"] = FakeSMTP
    FakeSMTP.sent = []
    add_emp(client)
    save_settings_app(app, mail_address="me@daum.net", mail_password="pw", company_name="회사")
    client.post("/erp/withholding/upload", data={"year": "2025", "files": (io.BytesIO(b"%PDF-1"), "원천징수_홍길동.pdf")},
                content_type="multipart/form-data")
    html = client.get("/erp/withholding?year=2025").get_data(as_text=True)
    assert "원천징수_홍길동.pdf" in html
    client.post("/erp/withholding/send", data={"year": "2025", "ids": ["1"]})
    assert len(FakeSMTP.sent) == 1 and "2025년 귀속" in FakeSMTP.sent[0]["Subject"]


def test_calendar_shows_birthday_leave_and_anniversary(app, client):
    add_emp(client, birth_date="1990-12-25", hire_date="2020-12-10")
    client.post("/erp/attendance/add", data={"employee_id": "1", "kind": "연차", "d": "2026-12-15"})
    html = client.get("/gw/calendar?month=2026-12").get_data(as_text=True)
    assert "🎂 홍길동" in html and "입사 6주년" in html and "홍길동 연차" in html


def test_access_log_records_posts_without_values(app, client):
    add_emp(client, memo="비밀메모")
    html = client.get("/gw/access").get_data(as_text=True)
    assert "직원 정보 저장" in html and "비밀메모" not in html


def test_absence_records_hr_insurance_and_shows_on_lists(app, client):
    add_emp(client)
    today = dt.date.today()
    start, end = (today - dt.timedelta(days=30)).isoformat(), (today + dt.timedelta(days=200)).isoformat()
    client.post("/gw/r/absence/new", data={"employee": "1", "title": "육아휴직", "d": start, "d2": end, "status": "휴직 중",
                                           "paid": "무급"})
    assert [r["title"] for r in records(app, "hr")][-1] == "휴직"
    ins = records(app, "insurance")[-1]
    assert ins["title"] == "휴직" and ins["status"] == "신고 필요" and "납부예외" in ins["memo"]
    assert "육아휴직 중" in client.get("/erp/employees").get_data(as_text=True)
    assert "away" in client.get(f"/erp/attendance?month={today:%Y-%m}").get_data(as_text=True)
    rid = records(app, "absence")[0]["id"]
    client.post(f"/gw/r/absence/{rid}", data={"employee": "1", "title": "육아휴직", "d": start, "d2": end, "status": "복직",
                                              "returned": today.isoformat()})
    assert [r["title"] for r in records(app, "hr")][-1] == "복직"
    assert records(app, "insurance")[-1]["title"] == "복직"
    assert "육아휴직 중" not in client.get("/erp/employees").get_data(as_text=True)


def test_more_certificates(app, client):
    add_emp(client, rrn_front="900315")
    save_settings_app(app, company_name="테스트회사")
    client.post("/gw/r/absence/new", data={"employee": "1", "title": "육아휴직", "d": "2026-06-01", "d2": "2027-05-31",
                                           "status": "휴직 중"})
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO payslips (month, employee_id, filename, data, gross, deduction, net) "
                   "VALUES ('2026-10', 1, 'a.png', x'00', 3000000, 300000, 2700000)")
        db.commit()
    cases = [
        ({"kind": "육아휴직 확인서", "abs_from": "2026-06-01", "abs_to": "2027-05-31", "child_name": "아기"}, "육아휴직 중임을"),
        ({"kind": "근무확인서 (맞벌이 증빙)", "work_days": "월~금", "work_hours": "09:00 ~ 18:00"}, "근무하고 있음을"),
        ({"kind": "급여(소득)증명서", "pay_from": "2026-10", "pay_to": "2026-11"}, "3,000,000"),
        ({"kind": "영문 재직증명서", "name_en": "HONG GILDONG"}, "CERTIFICATE OF EMPLOYMENT"),
        ({"kind": "사직서", "reason": "개인 사정", "wish_date": "2027-01-31"}, "사직하고자"),
        ({"kind": "휴직 신청서", "abs_type": "육아휴직", "abs_from": "2027-01-01", "abs_to": "2027-12-31"}, "휴직하고자"),
    ]
    for data, text in cases:
        r = client.post("/erp/certs/new", data={"employee_id": "1", **data})
        assert r.status_code == 302, data["kind"]
        rid = records(app, "cert")[-1]["id"]
        html = client.get(f"/erp/certs/{rid}/print").get_data(as_text=True)
        assert text in html, data["kind"]
    certs = records(app, "cert")
    assert certs[-1]["no"] == "" and certs[0]["no"].startswith("제 ")  # 신청서 양식은 번호 없음
    # 휴직 시작일 없이 휴직증명서는 안 됨
    client.post("/erp/certs/new", data={"employee_id": "1", "kind": "휴직증명서"})
    assert len(records(app, "cert")) == len(cases)
    assert "육아휴직" in client.get("/erp/certs").get_data(as_text=True)


def test_nameplate_upload_used_on_certificates_and_backup(app, client, tmp_path):
    import zipfile
    from iclearbook import backup
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    client.post("/settings", data={"stamp": (io.BytesIO(png), "인감.png"), "nameplate": (io.BytesIO(png), "명판.png")},
                content_type="multipart/form-data")
    assert client.get("/nameplate.png").data == png
    add_emp(client)
    client.post("/erp/certs/new", data={"employee_id": "1", "kind": "재직증명서"})
    rid = records(app, "cert")[0]["id"]
    html = client.get(f"/erp/certs/{rid}/print").get_data(as_text=True)
    assert "/nameplate.png" in html and "/stamp.png" in html
    path = backup.make_backup(app.config["DATABASE"], str(tmp_path / "bk"))
    assert {"stamp.png", "nameplate.png"} <= set(zipfile.ZipFile(path).namelist())
