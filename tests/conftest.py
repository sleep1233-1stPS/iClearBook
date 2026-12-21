import datetime as dt
import os
import sys

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from iclearbook import create_app  # noqa: E402

HEADERS = [None, "No.", "장부\n담당자입력", "일자", "작성자", "업체(원청)", "작업명", "장부 복사본", "발주량",
           "작성자", "작업량", "단위", "장비", "호기", "프로파일", "원자재", "인쇄\n완료날짜", "프린트 특이사항",
           "원단", "호기", "온도", "속도", "프레스\n완료날짜", "프레스 특이사항", "특이사항"]


def make_worklog(path, rows):
    """실제 작업일지와 같은 모양(안내문 4줄 + 파트 줄 + 머리글)의 엑셀을 만든다."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "생산 작업 이력"
    for i in range(4):
        ws.append([None, None, None, f"※ 안내문 {i}"])
    ws.append([None, None, None, "날짜", None, "디자인 파트"])
    ws.append(HEADERS)
    for r in rows:
        ws.append(r)
    for n in range(len(rows) + 1, len(rows) + 4):  # 수식만 남은 빈 줄
        ws.append([None, n, None, None, None, None, None, "1/0-"])
    other = wb.create_sheet("기준정보_지우지말것")
    other.append(["x"])
    wb.save(path)
    return path


def row(no, date, client, job, qty, unit="야드", status="완료", ledger=None):
    d = dt.datetime(*date)
    return [None, no, status, d, "작성자A", client, job, ledger if ledger is not None else f"{d.month}/{d.day}-{job}",
            "10개", "작성자B", qty, unit, "엡손_승화", "1호", "3P RGB_230%", "한솔_70g", d, "커팅 포함",
            "광목", "1호", 206, 13, d, None, None]


@pytest.fixture
def worklog(tmp_path):
    return make_worklog(tmp_path / "11월 작업일지.xlsx", [
        row(1, (2026, 11, 3), "가나상사", "에코백", 51.6),
        row(2, (2026, 11, 9), "다라스포츠", "바람막이", 5.2),
        row(3, (2026, 11, 10), "다라스포츠", "반팔세트", 8, unit="벌", status="서비스", ledger=""),
    ])


@pytest.fixture
def app(tmp_path):
    return create_app({"TESTING": True, "DATABASE": str(tmp_path / "test.db")})


@pytest.fixture
def client(app):
    return app.test_client()
