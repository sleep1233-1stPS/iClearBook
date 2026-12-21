import datetime as dt
import io
import sqlite3

import openpyxl

from iclearbook import bank, ledger, mailer
from iclearbook.db import get_db, init_db
from tests.conftest import make_worklog, row

import importlib.util as _ilu
import pytest as _pt
needs_pymupdf = _pt.mark.skipif(not (_ilu.find_spec("pymupdf") or _ilu.find_spec("fitz")), reason="pymupdf 없음 (윈도우7·파이썬 3.8)")


class FakeSMTP:
    sent = []

    def __init__(self, host, port):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, pw):
        if pw == "wrong":
            import smtplib
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    def send_message(self, msg):
        FakeSMTP.sent.append((self.host, self.port, msg))


def upload(client, path, name="w.xlsx"):
    with open(path, "rb") as fh:
        client.post("/works/import", data={"file": (io.BytesIO(fh.read()), name)}, content_type="multipart/form-data")


def confirmed_month(client, app, tmp_path):
    """가나상사(1) 11월 10야드 x 3,700 = 37,000 + 3,700 = 40,700 확정"""
    upload(client, make_worklog(tmp_path / "w.xlsx", [row(1, (2026, 11, 12), "가나상사", "에코백", 10)]))
    client.post("/presets/add", data={"client_id": "1", "category": "인쇄", "name": "인쇄", "unit": "야드", "unit_price": "3700"})
    client.post("/statements/generate", data={"month": "2026-11"})
    client.post("/statements/1/status", data={"action": "confirm"})
    client.post("/settings", data={"company_name": "우리회사", "mail_address": "me@daum.net", "mail_password": "pw",
                                   "mail_subject": "[전달] 안녕하세요. {회사명} 입니다. {월}월 거래명세서 전달드립니다.",
                                   "mail_body": "{업체명} 님, 합계 {합계}원"})


def test_pdf_download(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    res = client.get("/statements/1/pdf")
    assert res.status_code == 200 and res.data[:4] == b"%PDF" and len(res.data) > 2000


@needs_pymupdf
def test_mail_compose_fills_template_and_sends_with_pdf(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    app.config["SMTP_FACTORY"] = FakeSMTP
    page = client.get("/mail/1").get_data(as_text=True)
    assert "[전달] 안녕하세요. 우리회사 입니다. 11월 거래명세서 전달드립니다." in page
    assert "가나상사 님, 합계 40,700원" in page
    FakeSMTP.sent.clear()
    res = client.post("/mail/1", data={"to": "ganada@example.com", "subject": "제목", "body": "본문", "save_email": "1"},
                      follow_redirects=True)
    assert "보냈습니다" in res.get_data(as_text=True)
    host, port, msg = FakeSMTP.sent[0]
    assert (host, port) == ("smtp.daum.net", 465)  # 다음 메일은 서버 자동
    att = list(msg.iter_attachments())
    assert att[0].get_filename() == "거래명세서_가나상사_2026-11.png"  # 기본은 그림(PNG)
    assert att[0].get_content()[:8] == b"\x89PNG\r\n\x1a\n"
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT email FROM clients WHERE id = 1").fetchone()[0] == "ganada@example.com"
        assert db.execute("SELECT sent_at FROM statements WHERE id = 1").fetchone()[0]
    assert "보냄" in client.get("/mail?month=2026-11").get_data(as_text=True)


@needs_pymupdf
def test_mail_attach_format_option(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    app.config["SMTP_FACTORY"] = FakeSMTP
    for fmt, name, head in [("jpg", "거래명세서_가나상사_2026-11.jpg", b"\xff\xd8"),
                            ("pdf", "거래명세서_가나상사_2026-11.pdf", b"%PDF")]:
        with app.app_context():
            db = get_db()
            db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('mail_attach_format', ?)", (fmt,))
            db.commit()
        assert name in client.get("/mail/1").get_data(as_text=True)
        FakeSMTP.sent.clear()
        client.post("/mail/1", data={"to": "a@example.com", "subject": "s", "body": "b"})
        att = list(FakeSMTP.sent[0][2].iter_attachments())
        assert att[0].get_filename() == name and att[0].get_content()[:len(head)] == head
    img = client.get("/statements/1/attach?page=1")
    assert img.status_code == 200


def test_mail_failure_is_logged(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    app.config["SMTP_FACTORY"] = FakeSMTP
    client.post("/settings", data={"mail_address": "me@daum.net", "mail_password": "wrong"})
    res = client.post("/mail/1", data={"to": "a@b.com", "subject": "s", "body": "b"}, follow_redirects=True)
    assert "로그인에 실패" in res.get_data(as_text=True)


def test_unconfirmed_cannot_be_mailed(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    client.post("/statements/1/status", data={"action": "unconfirm"})
    res = client.get("/mail/1", follow_redirects=True)
    assert "확정된 명세서만" in res.get_data(as_text=True)


def test_fill_template():
    assert mailer.fill("{업체명} {월}월 {없는값}", {"업체명": "가", "월": 11}) == "가 11월 {없는값}"


def test_tax_mark_and_summary(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    page = client.get("/tax?month=2026-11").get_data(as_text=True)
    assert "37,000" in page and "3,700" in page and "남은 발급: <b>1건</b>" in page
    s = client.get("/tax/summary?year=2026&quarter=2기 확정 (10~12월)").get_data(as_text=True)
    assert "해당하는 세금계산서가 없습니다" in s  # 아직 발급 표시 전
    client.post("/tax/1", data={"issued_at": "2026-11-30", "approval_no": "20261130-1234"})
    assert "남은 발급: <b>0건</b>" in client.get("/tax?month=2026-11").get_data(as_text=True)
    s = client.get("/tax/summary?year=2026&quarter=2기 확정 (10~12월)").get_data(as_text=True)
    assert "가나상사" in s and "40,700" in s
    assert "해당하는 세금계산서가 없습니다" in client.get("/tax/summary?year=2026&quarter=2기 예정 (7~9월)").get_data(as_text=True)


def _bank_xlsx(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["기업은행 거래내역조회"])
    ws.append(["계좌번호", "000-000000-00-000"])
    ws.append([])
    ws.append(["거래일시", "출금", "입금", "거래후 잔액", "거래내용", "상대계좌예금주명", "메모"])
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def test_bank_parse_xlsx_html_csv(tmp_path):
    x = _bank_xlsx(tmp_path / "b.xlsx", [[dt.datetime(2026, 12, 5, 10, 1, 2), 0, 40700, 140700, "타행이체", "가나상사", ""],
                                          ["2026.12.06 09:00:00", "5,000", "", "135,700", "수수료", "", ""]])
    rows = bank.parse(str(x))
    assert rows[0] == {"tx_date": "2026-12-05", "tx_time": "10:01:02", "description": "타행이체 | 가나상사",
                       "deposit": 40700, "withdrawal": 0, "balance": 140700}
    assert rows[1]["withdrawal"] == 5000 and rows[1]["tx_date"] == "2026-12-06"
    html = ("<html><table><tr><td>거래일자</td><td>적요</td><td>맡기신금액</td><td>찾으신금액</td><td>잔액</td></tr>"
            "<tr><td>2026-12-07</td><td>홍길동</td><td>1,000</td><td>0</td><td>2,000</td></tr></table></html>")
    (tmp_path / "b.xls").write_bytes(html.encode("cp949"))
    assert bank.parse(str(tmp_path / "b.xls"))[0]["deposit"] == 1000
    (tmp_path / "b.csv").write_text("거래일,입금액,출금액,내용\n20261208,500,,김씨\n", encoding="cp949")
    assert bank.parse(str(tmp_path / "b.csv"))[0] == {"tx_date": "2026-12-08", "tx_time": "", "description": "김씨",
                                                      "deposit": 500, "withdrawal": 0, "balance": None}


def test_bank_import_match_and_receivables(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    f = _bank_xlsx(tmp_path / "b.xlsx", [[dt.datetime(2026, 12, 5), 0, 30000, 1, "", "가나상사", ""],
                                          [dt.datetime(2026, 12, 6), 0, 700, 2, "", "홍길동", ""],
                                          [dt.datetime(2026, 12, 6), 0, 700, 2, "", "홍길동", ""]])  # 같은 거래 2번

    def up():
        with open(f, "rb") as fh:
            return client.post("/bank", data={"account": "기업 세금포함", "file": (io.BytesIO(fh.read()), "b.xlsx")},
                               content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "새로 추가 3건" in up() 
    assert "새로 추가 0건, 이미 있던 거래 3건" in up()
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT client_id, match_type FROM bank_transactions WHERE deposit = 30000").fetchone()[:] == (1, "auto")
        tid = db.execute("SELECT id FROM bank_transactions WHERE description = '홍길동'").fetchone()[0]
    # 홍길동 = 가나상사 사장님. 기억하면 같은 이름 입금도 함께 연결
    res = client.post(f"/bank/{tid}/match", data={"client": "1", "remember": "1"}, follow_redirects=True)
    assert "함께 연결" in res.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT payer_names FROM clients WHERE id = 1").fetchone()[0] == "홍길동"
        assert db.execute("SELECT COUNT(*) FROM bank_transactions WHERE client_id = 1").fetchone()[0] == 3
    # 40,700 - 31,400 = 9,300
    assert "9,300" in client.get("/receivables").get_data(as_text=True)


def test_ledger_opening_receipts_and_statement_balance(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    client.post("/clients/1", data={"name": "가나상사", "opening_balance": "100,000", "opening_date": "2026-10-31"})
    client.post("/clients/1/receipts", data={"rec_date": "2026-11-15", "amount": "50,000", "method": "현금", "memo": ""})
    client.post("/clients/1/receipts", data={"rec_date": "2026-12-03", "amount": "20000", "method": "어음", "memo": "만기 3/31"})
    with app.app_context():
        db = get_db()
        led = ledger.ledger(db, 1)
        assert [(e["kind"], e["balance"]) for e in led["rows"]] == [("기초", 100000), ("현금", 50000), ("매출", 90700), ("어음", 70700)]
        nov = ledger.ledger(db, 1, "2026-11-01", "2026-11-30")
        assert (nov["carry"], nov["sales"], nov["receipts"], nov["end_balance"]) == (100000, 40700, 50000, 90700)
        st = db.execute("SELECT * FROM statements WHERE id = 1").fetchone()
        assert ledger.statement_balances(db, st) == {"prev": 100000, "received": 50000, "balance": 90700}
    page = client.get("/clients/1/ledger?start=2026-11-01&end=2026-11-30").get_data(as_text=True)
    assert "90,700" in page and "기간 전 잔액" in page
    client.post("/settings", data={"show_balance": "1"})
    printed = client.get("/statements/1/print").get_data(as_text=True)
    assert "100,000" in printed and "50,000" in printed and "90,700" in printed


def test_old_database_gets_new_columns(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE clients (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)")
    con.execute("INSERT INTO clients (name) VALUES ('옛거래처')")
    con.commit()
    con.close()
    init_db(path)
    con = sqlite3.connect(path)
    cols = {r[1] for r in con.execute("PRAGMA table_info(clients)")}
    assert {"payer_names", "opening_balance", "opening_date"} <= cols
    assert con.execute("SELECT name FROM clients").fetchone()[0] == "옛거래처"


def test_ibk_export_layout(tmp_path):
    """기업은행 '거래내역조회_입출식 예금' 내보내기 모양: 제목 줄, 여러 줄 계좌정보 칸, 첫 열이 빈 머리글, 전각 괄호"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["거래내역조회_입출식 예금"])
    ws.append(["계좌번호:000-000000-00-000 ((주)우리회사)\n예금주명:(주)우리회사\n조회시작일자:2025-12-13"])
    ws.append([" ", "거래일시", "출금", "입금", "거래후 잔액", "거래내용", "상대계좌번호", "상대은행", "메모", "거래구분",
               "수표어음금액", "CMS코드", "상대계좌예금주명"])
    ws.append([1, "2026-12-12 15:51:42", 0, 90000, 1090000, "이해원(투비스포츠)", None, "국민은행", None, "타행이체", 0, None, "이해원（투비스포츠）"])
    ws.append([2, "2026-12-09 15:42:56", 0, 370000, None, "(주)한빛상사", None, "신한은행", None, "타행이체", 0, None, "（주）한빛상사업"])
    ws.append([3, "2026-12-08 10:00:00", 5000, 0, 1085000, "수수료", None, None, None, "기타", 0, None, None])
    f = tmp_path / "ibk.xlsx"
    wb.save(f)
    rows = bank.parse(str(f))
    assert rows[0] == {"tx_date": "2026-12-12", "tx_time": "15:51:42", "description": "이해원(투비스포츠)",
                       "deposit": 90000, "withdrawal": 0, "balance": 1090000}
    assert rows[1]["description"] == "(주)한빛상사 | (주)한빛상사업" and rows[1]["balance"] is None
    assert rows[2]["withdrawal"] == 5000


def test_remember_uses_bank_text_only(client, app, tmp_path):
    upload(client, make_worklog(tmp_path / "w.xlsx", [row(1, (2026, 11, 12), "테스트업체", "티셔츠", 3)]))
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO bank_transactions (account, tx_date, description, deposit, uniq) VALUES ('a', '2026-12-01', '권종문 | 권종문2', 100, 'u1')")
        db.execute("INSERT INTO bank_transactions (account, tx_date, description, deposit, uniq) VALUES ('a', '2026-12-02', '권종문', 200, 'u2')")
        db.commit()
    client.post("/bank/1/match", data={"client": "1", "remember": "1"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT payer_names FROM clients WHERE id = 1").fetchone()[0] == "권종문"
        assert db.execute("SELECT client_id FROM bank_transactions WHERE id = 2").fetchone()[0] == 1


def test_settings_page_has_test_mail_button_that_saves_first(client, app):
    assert "테스트 메일 보내기" in client.get("/settings").get_data(as_text=True)
    app.config["SMTP_FACTORY"] = FakeSMTP
    FakeSMTP.sent.clear()
    res = client.post("/settings/mail-test", data={"mail_address": "me@daum.net", "mail_password": "pw"}, follow_redirects=True)
    assert "테스트 메일을 보냈습니다" in res.get_data(as_text=True)
    assert FakeSMTP.sent[0][2]["To"] == "me@daum.net"


def test_login_retries_with_id_part():
    import smtplib
    tried = []

    class S(FakeSMTP):
        def login(self, user, pw):
            tried.append(user)
            if "@" in user:
                raise smtplib.SMTPAuthenticationError(535, b"bad")

    FakeSMTP.sent.clear()
    mailer.send({"mail_address": "me@daum.net", "mail_password": "pw"}, "a@b.com", "s", "b", smtp_factory=S)
    assert tried == ["me@daum.net", "me"] and len(FakeSMTP.sent) == 1


def test_login_failure_message_explains_app_password():
    import pytest

    class S(FakeSMTP):
        def login(self, user, pw):
            import smtplib
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")

    with pytest.raises(mailer.MailError) as e:
        mailer.send({"mail_address": "me@daum.net", "mail_password": "pw"}, "a@b.com", "s", "b", smtp_factory=S)
    assert "앱 비밀번호" in str(e.value) and "535" in str(e.value)


def test_sidebar_lists_clients_with_due_and_tabs(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    page = client.get("/works").get_data(as_text=True)
    assert 'id="side-list"' in page and 'data-name="가나상사"' in page and "+40,700</span>" not in page  # 기본: 금액 숨김
    client.post("/settings", data={"side_show_due": "1"})
    assert "+40,700</span>" in client.get("/works").get_data(as_text=True)
    detail = client.get("/clients/1").get_data(as_text=True)
    assert '<li class="on" data-name="가나상사" data-due="40700" data-overdue="0">' in detail and "원장·수금" in detail
    st = client.get("/clients/1/statements").get_data(as_text=True)
    assert "2026-11" in st and "40,700" in st
    assert 'id="side-list"' not in client.get("/statements/1/print").get_data(as_text=True)
    assert '<li class="on"' in client.get("/statements/1").get_data(as_text=True)


def test_client_excel_attachment(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    app.config["SMTP_FACTORY"] = FakeSMTP
    with app.app_context():
        db = get_db()
        db.execute("UPDATE clients SET mail_excel = 1 WHERE id = 1")
        db.commit()
    assert "거래명세서_가나상사_2026-11.xlsx" in client.get("/mail/1").get_data(as_text=True)
    FakeSMTP.sent.clear()
    client.post("/mail/1", data={"to": "a@example.com", "subject": "s", "body": "b"})
    att = list(FakeSMTP.sent[0][2].iter_attachments())
    names = [a.get_filename() for a in att]
    assert names[-1] == "거래명세서_가나상사_2026-11.xlsx" and len(names) == 2
    import io
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(att[-1].get_content())).active
    values = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
    assert "가나상사" in values and 40700 in values


def test_client_form_saves_excel_flag(client, app):
    client.post("/clients/new", data={"name": "엑셀상사", "mail_excel": "1"})
    with app.app_context():
        assert get_db().execute("SELECT mail_excel FROM clients WHERE name='엑셀상사'").fetchone()[0] == 1


def test_hometax_bulk_excel_and_mark(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE clients SET biz_no = '123-45-67890', address = '서울', biz_type = '도매', email = 'g@ex.com' WHERE id = 1")
        db.commit()
    res = client.post("/tax/hometax", data={"month": "2026-11", "pick": "statement:1", "action": "excel"},
                      follow_redirects=True)
    assert "우리 회사 사업자번호" in res.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('company_biz_no', '111-22-33333')")
        db.commit()
    page = client.get("/tax?month=2026-11").get_data(as_text=True)
    assert 'value="statement:1" checked' in page
    res = client.post("/tax/hometax", data={"month": "2026-11", "pick": "statement:1", "action": "excel"})
    import io
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(res.data))["엑셀업로드양식"]
    row = [c.value for c in ws[7]]
    assert len([c for c in ws[6] if c.value]) == 59
    assert row[0] == "01" and row[2] == "1112233333" and row[10] == "1234567890" and row[12] == "가나상사"
    assert row[19] == "37000" and row[20] == "3700" and row[58] == "02" and row[1].startswith("2026")
    client.post("/tax/hometax", data={"month": "2026-11", "pick": "statement:1", "action": "mark"})
    assert "남은 발급: <b>0건</b>" in client.get("/tax?month=2026-11").get_data(as_text=True)


def test_hometax_excel_single_from_popup(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    with app.app_context():
        db = get_db()
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('company_biz_no', '1112233333')")
        db.commit()
    assert "이 건 홈택스 엑셀 만들기" in client.get("/tax/doc/statement/1?popup=1").get_data(as_text=True)
    res = client.post("/tax/hometax", data={"pick": "statement:1", "client": "1", "action": "excel"})
    assert res.status_code == 200 and res.mimetype.endswith("sheet")


def test_client_totals_tab(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    page = client.get("/clients/1/totals").get_data(as_text=True)
    assert "해마다" in page and "2026" in page and "+40,700" in page and "11월" in page
    assert "+40,700" in client.get("/clients/1/ledger").get_data(as_text=True)  # 위 잔액 +표시


def test_long_overdue_client(client, app, tmp_path):
    confirmed_month(client, app, tmp_path)
    client.post("/clients/1", data={"name": "가나상사", "long_overdue": "1", "overdue_note": "1월 말 입금 약속"})
    page = client.get("/clients/1/ledger").get_data(as_text=True)
    assert "장기미수 관리대상" in page and "1월 말 입금 약속" in page and 'data-overdue="1"' in page
    assert "1월 말 입금 약속" in client.get("/receivables").get_data(as_text=True)
    client.post("/clients/1/overdue", data={"note": "2월로 미룸"})
    assert "2월로 미룸" in client.get("/clients/1").get_data(as_text=True)
    client.post("/clients/1/overdue", data={"on": "0"})
    assert "장기미수 관리대상</b>" not in client.get("/clients/1/ledger").get_data(as_text=True)
