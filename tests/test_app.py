import io


def upload(client, path, name="11월 작업일지.xlsx"):
    with open(path, "rb") as fh:
        return client.post("/works/import", data={"file": (io.BytesIO(fh.read()), name)},
                           content_type="multipart/form-data", follow_redirects=True)


def test_pages_render_empty(client):
    for url in ["/", "/clients", "/clients/new", "/presets", "/works", "/works/import", "/settings"]:
        assert client.get(url).status_code == 200, url


def test_import_then_list_and_filter(client, worklog):
    res = upload(client, worklog)
    text = res.get_data(as_text=True)
    assert "새로 추가 3건" in text and "새 거래처 2곳" in text
    assert "11/9-바람막이" in text
    filtered = client.get("/works?status=서비스").get_data(as_text=True)
    assert "11/10-반팔세트" in filtered and "11/9-바람막이" not in filtered


def test_rejects_non_excel(client):
    res = client.post("/works/import", data={"file": (io.BytesIO(b"x"), "a.csv")},
                      content_type="multipart/form-data", follow_redirects=True)
    assert ".xlsx" in res.get_data(as_text=True)


def test_presets_per_client_and_copy(client, app, worklog):
    upload(client, worklog)
    client.post("/presets/add", data={"client_id": "1", "category": "인쇄", "name": "인쇄", "unit": "야드", "unit_price": "3,700"})
    client.post("/presets/add", data={"client_id": "1", "category": "유니폼", "name": "반팔세트", "unit": "벌", "unit_price": "1800"})
    client.post("/presets/add", data={"client_id": "1", "category": "재단", "name": "재단", "unit": "장", "unit_price": "200"})
    page = client.get("/clients/1/prices").get_data(as_text=True)
    assert "반팔세트" in page and "3,700" in page

    client.post("/clients/2/presets/copy", data={"source": "1"})
    client.post("/clients/2/presets/copy", data={"source": "1"})  # 두 번 복사해도 중복 없음
    with app.app_context():
        from iclearbook.db import get_db
        n = get_db().execute("SELECT COUNT(*) FROM presets WHERE client_id = 2").fetchone()[0]
    assert n == 3


def test_common_preset_and_bad_price(client):
    client.post("/presets/add", data={"client_id": "", "category": "기타", "name": "종이출력", "unit": "야드", "unit_price": "3000"})
    assert "종이출력" in client.get("/presets").get_data(as_text=True)
    res = client.post("/presets/add", data={"client_id": "", "category": "기타", "name": "x", "unit": "장", "unit_price": "abc"},
                      follow_redirects=True)
    assert "숫자로" in res.get_data(as_text=True)


def test_client_edit_and_delete_guard(client, worklog):
    upload(client, worklog)
    client.post("/clients/1", data={"name": "가나상사", "biz_no": "123-45-67890", "email": "a@b.c"})
    assert "123-45-67890" in client.get("/clients").get_data(as_text=True)
    res = client.post("/clients/1/delete", follow_redirects=True)
    assert "삭제할 수 없습니다" in res.get_data(as_text=True)


def test_settings_save(client):
    client.post("/settings", data={"company_name": "테스트상사", "mail_address": "x@daum.net",
                                   "mail_subject": "[전달] {월}월 거래명세서"})
    page = client.get("/settings").get_data(as_text=True)
    assert "테스트상사" in page and "x@daum.net" in page and "[전달] {월}월 거래명세서" in page
