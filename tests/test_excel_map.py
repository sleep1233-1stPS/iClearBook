"""다른 양식의 작업일지 엑셀: 열을 직접 맞춰 불러오기."""
import datetime as dt
import io
import os
import re
import sqlite3

import openpyxl
import pytest

from iclearbook import create_app, excel_map as em, wlsync
from tests.conftest import make_worklog, row

TODAY = dt.date(2027, 1, 5)
HEAD = ["주문일", "거래처명", "품명", "소", "대", "출력량", "비고", "색상"]
ROWS = [
    [dt.datetime(2026, 12, 3), "가나상사", "단체티", 9, 1, "51.6yd", "급함", "빨강"],
    ["12/4(금)", "다라스포츠", "현수막", None, None, "1,200", None, "파랑"],
    [None, None, "깃발", 2, None, 3, None, None],
    [None, "합계", None, 11, 1, 1254.6, None, None],
]


def book(*sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def other(rows=ROWS):
    return book(("12월", [["12월 작업 현황"], [], HEAD] + rows))


def send(client, url, data, name="작업현황.xlsx", **form):
    return client.post(url, data={"file": (io.BytesIO(data), name), **form}, content_type="multipart/form-data")


def picks(html):
    """화면에 골라진 값 그대로 (브라우저가 보내는 것)."""
    form = {n: v for n, v in re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', html)}
    for name, body in re.findall(r'<select name="(\w+)"[^>]*>(.*?)</select>', html, re.S):
        m = re.search(r'<option(?: value="([^"]*)")? selected>([^<]*)', body)
        form[name] = (m.group(1) if m.group(1) is not None else m.group(2)) if m else ""
    if re.search(r'name="fill" value="1" checked', html):
        form["fill"] = "1"
    return form


def works(app):
    con = sqlite3.connect(app.config["DATABASE"])
    con.row_factory = sqlite3.Row
    out = con.execute("SELECT * FROM work_logs ORDER BY source_no").fetchall()
    con.close()
    return out


def test_dates_and_quantities():
    for text in ("2026-12-03", "26.12.3", "2026년 12월 3일", "12/3", "12월 3일(목)", "20261203", 46359, 261203):
        assert em.to_date(text, TODAY) == "2026-12-03", text
    for text in ("12/3~12/5", "완료", "13/40", 3, None):
        assert em.to_date(text, TODAY) is None, text
    assert em.to_qty("51.6yd") == (51.6, "야드")
    assert em.to_qty("1,200") == (1200, "")
    assert em.to_qty("-") == (0, "")
    with pytest.raises(ValueError):
        em.to_qty("많음")


def test_other_format_is_mapped_previewed_and_saved(app, client):
    r = send(client, "/works/import", other())
    url = r.headers["Location"]
    html = client.get(url).get_data(as_text=True)
    form = picks(html)
    assert form["header"] == "2"
    assert [form[f"c{i}"] for i in range(8)] == ["work_date", "client_name", "job_name", "", "", "work_qty", "note", ""]
    assert works(app) == []  # 미리 보기만으로는 저장하지 않는다

    form.update(c3="order_qty", c4="order_qty", unit="장", fill="1")
    html = client.post(url, data={**form, "action": "preview"}).get_data(as_text=True)
    assert "3건 불러오기" in html and "소_9, 대_1" in html and "새 거래처로 등록될 업체 2곳" in html
    assert works(app) == []

    client.post(url, data={**form, "action": "import"})
    got = [(w["work_date"][5:], w["client_name"], w["job_name"], w["order_qty"], w["work_qty"], w["unit"]) for w in works(app)]
    assert got == [("12-03", "가나상사", "단체티", "소_9, 대_1", 51.6, "야드"), ("12-04", "다라스포츠", "현수막", "", 1200, "장"),
                   ("12-04", "다라스포츠", "깃발", "소_2", 3, "장")]
    assert works(app)[0]["ledger_name"] == "12/3-단체티"
    assert os.listdir(os.path.join(os.path.dirname(app.config["DATABASE"]), "import_tmp")) == []

    # 다시 넣으면 맞춘 내용을 기억하고, 두 번 들어가지 않는다. 중간에 줄이 끼어도 다른 작업을 덮어쓰지 않는다
    more = ROWS[:1] + [[dt.datetime(2026, 12, 3), "가나상사", "새 작업", 1, None, 5, None, None]] + ROWS[1:]
    url = send(client, "/works/import", other(more)).headers["Location"]
    html = client.get(url).get_data(as_text=True)
    assert "전에 맞춘 양식" in html
    form = picks(html)
    assert form["c3"] == form["c4"] == "order_qty" and form["unit"] == "장" and form["fill"] == "1"
    client.post(url, data={**form, "action": "import"})
    assert [w["job_name"] for w in works(app)] == ["단체티", "현수막", "깃발", "새 작업"]


def test_mapped_works_reach_the_statement(app, client):
    url = send(client, "/works/import", other(ROWS[:1])).headers["Location"]
    client.post(url, data={**picks(client.get(url).get_data(as_text=True)), "c3": "order_qty", "action": "import"})
    from iclearbook.db import get_db
    from iclearbook.statements import generate_for_month
    with app.app_context():
        assert generate_for_month(get_db(), "2026-12")["works"] == 1
        lines = get_db().execute("SELECT item_name, qty, unit FROM statement_lines").fetchall()
        assert tuple(lines[0]) == ("12/3-단체티", 51.6, "야드")


def test_missing_or_doubled_columns_cannot_be_saved(app, client):
    url = send(client, "/works/import", other()).headers["Location"]
    form = picks(client.get(url).get_data(as_text=True))
    for change, text in (({"c1": ""}, "열을 골라 주세요"), ({"c7": "job_name"}, "여러 열에 골랐습니다")):
        assert text in client.post(url, data={**form, **change, "action": "import"}).get_data(as_text=True)
    assert works(app) == []


def test_unreadable_rows_are_reported():
    keys = ["일자", "업체", "품명", "수량"]
    out, bad = em.build([keys, ["언젠가", "가", "나", 1], ["12/3", "가", "나", "많음"]], 0,
                        dict(enumerate(["work_date", "client_name", "job_name", "work_qty"])), today=TODAY)
    assert len(out) == 1 and out[0]["work_qty"] is None
    assert sorted(bad.values()) == [[2], [3]]


def test_sheets_of_one_file_do_not_overwrite_each_other(app, client):
    data = book(("11월", [HEAD, [dt.datetime(2026, 11, 3), "가나상사", "작업1", 1, 1, 5]]),
                ("12월", [HEAD, [dt.datetime(2026, 12, 3), "가나상사", "작업2", 1, 1, 5]]))
    for sheet in ("11월", "12월"):
        url = send(client, "/works/import", data).headers["Location"]
        form = picks(client.get(url).get_data(as_text=True))
        form = picks(client.post(url, data={**form, "sheet": sheet}).get_data(as_text=True))
        client.post(url, data={**form, "action": "import"})
    assert sorted(w["job_name"] for w in works(app)) == ["작업1", "작업2"]


def test_our_format_still_goes_straight_in(app, client, tmp_path):
    data = open(make_worklog(tmp_path / "w.xlsx", [row(1, (2026, 11, 3), "가나상사", "에코백", 5)]), "rb").read()
    assert send(client, "/works/import", data).headers["Location"].endswith("/works")
    before = [tuple(w)[:-1] for w in works(app)]
    # 같은 파일을 '열 직접 맞추기'로 넣어도 짐작이 모두 맞고, 두 번 들어가지 않는다
    url = send(client, "/works/import", data, map="1").headers["Location"]
    client.post(url, data={**picks(client.get(url).get_data(as_text=True)), "action": "import"})
    assert [tuple(w)[:-1] for w in works(app)] == before
    # 원단 열을 안 가져와도 이미 있는 원단은 지워지지 않는다
    url = send(client, "/works/import", data, map="1").headers["Location"]
    form = {k: "" if v == "fabric" else v for k, v in picks(client.get(url).get_data(as_text=True)).items()}
    client.post(url, data={**form, "action": "import"})
    assert [tuple(w)[:-1] for w in works(app)] == before


def test_server_import_keeps_equal_rows_once_each(tmp_path):
    app = create_app({"TESTING": True, "DATABASE": wlsync.db_path(str(tmp_path)), "WORKLOG_ONLY": True,
                      "WORKLOG_FOLDER": str(tmp_path)})
    client = app.test_client()
    twice = other([[dt.datetime(2026, 12, 3), "가나상사", "현수막", None, None, q] for q in (5, 7)])
    for _ in range(2):
        url = send(client, "/works/setup/excel", twice).headers["Location"]
        client.post(url, data={**picks(client.get(url).get_data(as_text=True)), "action": "import"})
        assert [w["work_qty"] for w in works(app)] == [5, 7]


def test_bad_files_and_old_links(client):
    assert "열 수 없습니다" in client.post("/works/import", data={"file": (io.BytesIO(b"x"), "a.xlsx")},
                                       follow_redirects=True).get_data(as_text=True)
    for token in ("0" * 32, "../../test"):
        assert "다시 골라 주세요" in client.get("/works/import", query_string={"f": token},
                                         follow_redirects=True).get_data(as_text=True)
