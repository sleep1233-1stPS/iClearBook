import sqlite3

import pytest

from iclearbook.db import init_db
from iclearbook.importer import ImportError_, import_worklog, read_worklog
from tests.conftest import make_worklog, row


def test_reads_rows_and_skips_blank_formula_rows(worklog):
    rows = read_worklog(worklog)
    assert [r["source_no"] for r in rows] == [1, 2, 3]
    first = rows[0]
    assert first["work_date"] == "2026-11-03"
    assert first["client_name"] == "가나상사"
    assert first["ledger_name"] == "11/3-에코백"
    assert first["work_qty"] == 51.6
    assert first["writer"] == "작성자A" and first["print_writer"] == "작성자B"
    assert first["machine"] == "1호" and first["press_machine"] == "1호"
    assert first["temperature"] == "206"
    assert first["ledger_status"] == "완료"


def test_missing_ledger_name_is_generated(worklog):
    assert read_worklog(worklog)[2]["ledger_name"] == "11/10-반팔세트"


def test_import_creates_clients_and_is_idempotent(worklog, tmp_path):
    path = tmp_path / "db.sqlite"
    init_db(path)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    first = import_worklog(db, worklog)
    assert first == {"rows": 3, "added": 3, "updated": 0, "new_clients": 2}
    again = import_worklog(db, worklog)
    assert again == {"rows": 3, "added": 0, "updated": 3, "new_clients": 0}
    assert db.execute("SELECT COUNT(*) FROM work_logs").fetchone()[0] == 3


def test_reimport_with_new_rows_adds_only_new(tmp_path):
    path = tmp_path / "db.sqlite"
    init_db(path)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    f = tmp_path / "w.xlsx"
    make_worklog(f, [row(1, (2026, 11, 3), "가나상사", "에코백", 5)])
    import_worklog(db, f)
    make_worklog(f, [row(1, (2026, 11, 3), "가나상사", "에코백", 6), row(2, (2026, 11, 4), "가나상사", "파우치", 2)])
    assert import_worklog(db, f) == {"rows": 2, "added": 1, "updated": 1, "new_clients": 0}
    assert db.execute("SELECT work_qty FROM work_logs WHERE source_no = 1").fetchone()[0] == 6


def test_wrong_sheet_gives_clear_error(tmp_path):
    import openpyxl
    f = tmp_path / "x.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "Sheet1"
    wb.save(f)
    with pytest.raises(ImportError_, match="생산 작업 이력"):
        read_worklog(f)
