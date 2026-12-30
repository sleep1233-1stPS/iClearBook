"""작업일지 엑셀 줄을 판매 입력에 붙여 넣기 (업체·작업 이름은 모두 지어낸 것)."""
import datetime as dt

import pytest

from iclearbook import slip_paste as sp
from iclearbook.db import get_db

TODAY = dt.date(2027, 1, 5)
HEAD = ["No.", '"장부\n담당자입력"', "일자", "작성자", "업체(원청)", "작업명", "장부 복사본", "발주량", "작성자", "작업량", "단위",
        "장비", "호기", "프로파일", "원자재", '"인쇄\n완료날짜"', "프린트 특이사항", "원단"]


def xl(client, job, order="", qty="10", unit="야드", note="", status="", date="1/4", fabric=""):
    return ["1", status, date, "가", client, job, f"{date}-{job}", order, "나", qty, unit, "장비", "1호", "p", "지", date, note,
            fabric, "1호", "206", "13", date, "", ""]


def tsv(*rows):
    return "\r\n".join("\t".join(r) for r in rows) + "\r\n"


@pytest.fixture
def db(app):
    with app.app_context():
        d = get_db()
        d.execute("INSERT INTO clients (id, name) VALUES (1, '가나상사'), (2, '다라상사')")
        d.execute("INSERT INTO presets (client_id, category, name, unit, unit_price) VALUES "
                  "(1,'인쇄','인쇄','야드',3000), (1,'재단','소','장',500), (1,'재단','대','장',900)")
        d.commit()
        yield d


def build(db, *rows, **kw):
    c = db.execute("SELECT * FROM clients WHERE id = 1").fetchone()
    return sp.build(db, c, tsv(*rows), today=TODAY, **kw)


def brief(r):
    return [("빈 줄",) if "room" in l else (l["spec"], l["qty"], l["unit"], l["unit_price"]) for l in r["lines"]]


def test_named_counts_become_lines(db):
    r = build(db, HEAD, xl("가나상사", "발주", "소_9, 대_1", "11.5", note="커팅 포함"))
    assert brief(r) == [("인쇄", "11.5", "야드", 3000), ("소 9장", "9", "장", 500), ("대 1장", "1", "장", 900)]
    assert {l["item_name"] for l in r["lines"]} == {"1/4-발주"} and not any(l["ask"] or l["dup"] for l in r["lines"])


def test_unregistered_name_next_to_registered_is_not_lost(db):
    r = build(db, xl("가나상사", "발주", "소_9, 파란 특대_2", note="커팅 포함"))
    assert brief(r)[1:] == [("소 9장", "9", "장", 500), ("파란 특대", "2", "장", "")]
    assert "단가 없음" in r["lines"][2]["ask"]


@pytest.mark.parametrize("order,note,want", [
    ("", "커팅 대16 소30 중30", [("대", "16", "장", 900), ("소", "30", "장", 500), ("중", "30", "장", "")]),
    ("대_350, 소_100", "커팅 대 357 소 102", [("대", "357", "장", 900), ("소", "102", "장", 500)]),
    ("2400개", "커팅 2,433", [("커팅", "2433", "개", "")]),
    ("5야드", "커팅 270set(540컷)", [("커팅", "270", "세트", "")]),
    ("100개", "커팅 포함", [("커팅", "100", "개", "")]),
    ("418야드", "커팅 포함", [("빈 줄",)]),
    ("", "커팅 포함", [("빈 줄",)]),
    ("100개", "", []),
])
def test_cut_counts(db, order, note, want):
    assert brief(build(db, xl("가나상사", "작업", order, note=note)))[1:] == want


def test_total_that_differs_is_asked(db):
    same = build(db, xl("가나상사", "작업", "소_71, 대_1", note="커팅 72세트"))
    differ = build(db, xl("가나상사", "작업", "소_10, 대_10", note="커팅 10"))
    assert not same["lines"][-1]["ask"] and "수량 확인" in differ["lines"][-1]["ask"]


def test_bill_basis_and_skip_rule(db):
    db.execute("UPDATE clients SET bill_basis = 'garment' WHERE id = 1")
    db.execute("INSERT INTO order_names (client_id, name, skip) VALUES (1, '중', 1)")
    assert brief(build(db, xl("가나상사", "작업", "소_9, 중_3", note="커팅 포함"))) == [("소 9장", "9", "장", 500)]
    db.execute("UPDATE clients SET bill_basis = 'yard' WHERE id = 1")
    assert brief(build(db, xl("가나상사", "작업", "소_9", note="커팅 포함"))) == [("인쇄", "10", "야드", 3000)]


def test_other_clients_service_and_unreadable(db):
    r = build(db, xl("가나상사", "A"), xl("다라상사", "B"), xl("가나 상사", "C", status="서비스"), xl("가나상사", "D", qty="####"),
              ["2"] + [""] * 5 + ["1/0-"])
    assert r["works"] == 2 and r["others"] == [{"name": "다라상사", "n": 1}] and r["service"] == ["1/4-C"]
    assert "####" in r["lines"][-1]["ask"]
    assert [l["item_name"] for l in build(db, xl("다라상사", "B"), as_client="다라상사")["lines"]] == ["1/4-B"]


def test_partial_columns_and_plain_paste(db):
    row = xl("가나상사", "A", "소_2", "7")
    r = build(db, row[4:11])  # 업체 ~ 단위
    assert brief(r) == [("인쇄", "7", "야드", 3000), ("소 2장", "2", "장", 500)] and r["short"]
    assert build(db, ["12/3-에코백", "인쇄", "5", "야드", "3000"]) == {"worklog": False}  # 품명부터 단가까지: 예전 방식
    assert build(db, ["에코백", "인쇄", "5"]) == {"worklog": False}


def test_duplicate_with_issued_and_waiting(db):
    db.execute("INSERT INTO work_logs (id, source_file, source_no, client_id) VALUES (7, 't', 1, 1)")
    for sid, status, wid, name in ((1, "확정", None, "1/4-에코백"), (2, "대기", 7, "1/4-파우치")):
        db.execute("INSERT INTO statements (id, client_id, period_start, period_end, issue_date, status) "
                   "VALUES (?, 1, '2027-01-01', '2027-01-31', '2027-01-31', ?)", (sid, status))
        db.execute("INSERT INTO statement_lines (statement_id, work_log_id, item_name) VALUES (?, ?, ?)", (sid, wid, name))
    r = build(db, xl("가나상사", "에코백"), xl("가나상사", "파우치"), xl("가나상사", "새 작업"))
    assert ["확정" in r["lines"][0]["dup"], "대기" in r["lines"][1]["dup"], r["lines"][2]["dup"]] == [True, True, ""]


def test_year_is_nearest():
    assert sp._near("12/30", TODAY) == "2026-12-30" and sp._near("1/4", dt.date(2026, 12, 30)) == "2027-01-04"


def test_endpoint_and_blank_rows_not_saved(db, client):
    res = client.post("/clients/1/slip/paste", data={"text": tsv(xl("가나상사", "A"))}).get_json()
    assert res["worklog"] and res["works"] == 1
    client.post("/clients/1/slip", data={"kind": "판매", "date": "2027-01-05", "item_name": ["1/4-A", ""], "spec": ["인쇄", ""],
                                         "qty": ["10", ""], "unit": ["야드", ""], "unit_price": ["3,000", ""]})
    assert db.execute("SELECT COUNT(*) FROM statement_lines").fetchone()[0] == 1
