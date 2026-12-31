"""SQLite 저장소. 데이터는 PC의 data/iclearbook.db 파일 하나에 저장된다."""
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,          -- 상호
    biz_no TEXT DEFAULT '',             -- 사업자번호
    ceo TEXT DEFAULT '',                -- 대표자
    phone TEXT DEFAULT '',
    email TEXT DEFAULT '',              -- 명세서 받을 메일
    address TEXT DEFAULT '',
    memo TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 업체별 단가 프리셋. client_id 가 NULL 이면 모든 업체 공통 프리셋.
CREATE TABLE IF NOT EXISTS presets (
    id INTEGER PRIMARY KEY,
    client_id INTEGER REFERENCES clients(id) ON DELETE CASCADE,
    category TEXT NOT NULL,             -- 인쇄 / 재단 / 유니폼 / 부속 / 기타
    name TEXT NOT NULL,                 -- 명세서에 찍힐 품목명 (예: 인쇄, 반팔세트)
    unit TEXT NOT NULL,                 -- 야드 / 미터 / 장 / 벌 / 개
    unit_price INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0
);

-- 세트 구성: 유니폼 세트(set_id)가 어떤 재단 부위(part_id)로 이루어지는지. 세트 단가 = 부위 단가 x 수량 합
CREATE TABLE IF NOT EXISTS preset_parts (
    id INTEGER PRIMARY KEY,
    set_id INTEGER NOT NULL REFERENCES presets(id) ON DELETE CASCADE,
    part_id INTEGER NOT NULL REFERENCES presets(id) ON DELETE CASCADE,
    qty INTEGER NOT NULL DEFAULT 1
);

-- 생산 작업일지 한 줄
CREATE TABLE IF NOT EXISTS work_logs (
    id INTEGER PRIMARY KEY,
    source_file TEXT NOT NULL,
    source_no INTEGER NOT NULL,         -- 작업일지 No.
    work_date TEXT,                     -- 일자 (YYYY-MM-DD)
    writer TEXT DEFAULT '',
    client_id INTEGER REFERENCES clients(id),
    client_name TEXT DEFAULT '',        -- 업체(원청) 원문
    job_name TEXT DEFAULT '',           -- 작업명
    ledger_name TEXT DEFAULT '',        -- 장부 복사본 (예: 11/2-대보 캐디)
    order_qty TEXT DEFAULT '',          -- 발주량 (자유 입력)
    print_writer TEXT DEFAULT '',
    work_qty REAL,                      -- 작업량
    unit TEXT DEFAULT '',
    equipment TEXT DEFAULT '',
    machine TEXT DEFAULT '',
    profile TEXT DEFAULT '',
    material TEXT DEFAULT '',
    print_done TEXT,
    print_note TEXT DEFAULT '',
    fabric TEXT DEFAULT '',
    press_machine TEXT DEFAULT '',
    temperature TEXT DEFAULT '',
    speed TEXT DEFAULT '',
    press_done TEXT,
    press_note TEXT DEFAULT '',
    note TEXT DEFAULT '',
    ledger_status TEXT DEFAULT '',      -- 작업일지의 장부 입력 상태 (완료 / 서비스)
    imported_at TEXT DEFAULT (datetime('now', 'localtime')),
    UNIQUE (source_file, source_no)
);

-- 거래명세서 (거래처 + 기간 단위). status: 대기 -> 확정
CREATE TABLE IF NOT EXISTS statements (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    period_start TEXT NOT NULL,         -- YYYY-MM-DD
    period_end TEXT NOT NULL,
    issue_date TEXT NOT NULL,           -- 전표일자
    status TEXT NOT NULL DEFAULT '대기',
    memo TEXT DEFAULT '',
    confirmed_at TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 명세서 품목 줄. 작업 1건이 여러 줄(인쇄 야드 + 재단 장 등)이 될 수 있다.
CREATE TABLE IF NOT EXISTS statement_lines (
    id INTEGER PRIMARY KEY,
    statement_id INTEGER NOT NULL REFERENCES statements(id) ON DELETE CASCADE,
    work_log_id INTEGER REFERENCES work_logs(id) ON DELETE SET NULL,
    preset_id INTEGER REFERENCES presets(id) ON DELETE SET NULL,
    item_name TEXT NOT NULL DEFAULT '', -- 품명 (예: 11/9-바람막이)
    spec TEXT NOT NULL DEFAULT '',      -- 규격 (예: 인쇄(언더지), 반팔세트 8벌)
    unit TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL DEFAULT 0,
    unit_price INTEGER NOT NULL DEFAULT 0,
    flag TEXT NOT NULL DEFAULT '',      -- 확인 필요 사유 (단가 없음, 수량 추정 등)
    sort_order INTEGER NOT NULL DEFAULT 0
);

-- 은행 거래내역 (은행에서 내려받은 엑셀을 불러온 것)
CREATE TABLE IF NOT EXISTS bank_transactions (
    id INTEGER PRIMARY KEY,
    account TEXT NOT NULL DEFAULT '',   -- 계좌 이름 (예: 기업은행 세금포함)
    tx_date TEXT NOT NULL,              -- YYYY-MM-DD
    tx_time TEXT DEFAULT '',
    description TEXT DEFAULT '',        -- 적요·입금자명 등
    deposit INTEGER NOT NULL DEFAULT 0,
    withdrawal INTEGER NOT NULL DEFAULT 0,
    balance INTEGER,
    client_id INTEGER REFERENCES clients(id) ON DELETE SET NULL,
    match_type TEXT NOT NULL DEFAULT '', -- auto / manual / ignore
    source_file TEXT DEFAULT '',
    uniq TEXT NOT NULL UNIQUE,
    imported_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 은행 연동 외 수금 (현금, 어음 등) 직접 입력
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    rec_date TEXT NOT NULL,
    amount INTEGER NOT NULL,
    method TEXT NOT NULL DEFAULT '현금',   -- 현금 / 어음 / 카드 / 기타
    memo TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 메일 발송 기록
CREATE TABLE IF NOT EXISTS mail_log (
    id INTEGER PRIMARY KEY,
    statement_id INTEGER REFERENCES statements(id) ON DELETE SET NULL,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    ok INTEGER NOT NULL,
    error TEXT DEFAULT '',
    sent_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 직접 입력한 구매(매입) 전표와 품목
CREATE TABLE IF NOT EXISTS purchases (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    buy_date TEXT NOT NULL,
    vat_mode TEXT NOT NULL DEFAULT '',  -- '' 부가세 별도 / 없음 / 포함
    memo TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS purchase_lines (
    id INTEGER PRIMARY KEY,
    purchase_id INTEGER NOT NULL REFERENCES purchases(id) ON DELETE CASCADE,
    item_name TEXT NOT NULL DEFAULT '',
    spec TEXT NOT NULL DEFAULT '',
    unit TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL DEFAULT 0,
    unit_price INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0
);
-- 우리가 거래처에 준 돈 (지불)
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    pay_date TEXT NOT NULL,
    method TEXT NOT NULL DEFAULT '통장',
    amount INTEGER NOT NULL DEFAULT 0,
    memo TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 판매박사에서 가져온 전표 (다시 가져오면 통째로 바뀜). id = 판매박사 전표 번호
CREATE TABLE IF NOT EXISTS pb_slips (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    slip_date TEXT NOT NULL,
    kind TEXT NOT NULL,                 -- 판매 / 수금 / 구매 / 지불
    title TEXT DEFAULT '',
    sale REAL NOT NULL DEFAULT 0,       -- 매출 (부가세 포함)
    receipt REAL NOT NULL DEFAULT 0,    -- 수금 + 할인
    supply REAL DEFAULT 0,
    vat REAL DEFAULT 0,
    vat_mode TEXT DEFAULT '',           -- 부가세처리 / 부가세없음 / 상품에세액
    method TEXT DEFAULT '',             -- 통장 / 현금 / 카드 / 어음 / 할인
    tax_serial TEXT DEFAULT '',
    memo TEXT DEFAULT ''
);
-- 판매박사 판매 전표의 명세서 출력·메일 기록 (다시 가져와도 남도록 pb_slips 와 따로)
CREATE TABLE IF NOT EXISTS pb_marks (
    pb_id INTEGER PRIMARY KEY,
    printed_at TEXT,
    sent_at TEXT
);

-- iClearBook에서 고친 판매박사 전표. 판매박사 백업을 다시 가져와도 이 내용을 다시 덮어씌운다.
CREATE TABLE IF NOT EXISTS pb_edits (
    pb_id INTEGER PRIMARY KEY,          -- pb_slips.id (판매박사 전표 번호)
    data TEXT NOT NULL,                 -- JSON: {"slip": {바뀐 칸}, "lines": [...] 또는 없음, "deleted": true/false}
    edited_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS pb_slips_client ON pb_slips (client_id, slip_date);

CREATE TABLE IF NOT EXISTS pb_lines (
    id INTEGER PRIMARY KEY,
    slip_id INTEGER NOT NULL REFERENCES pb_slips(id) ON DELETE CASCADE,
    no INTEGER DEFAULT 0,
    item_name TEXT DEFAULT '',
    spec TEXT DEFAULT '',
    qty REAL DEFAULT 0,
    unit TEXT DEFAULT '',
    unit_price REAL DEFAULT 0,
    amount REAL DEFAULT 0,
    vat REAL DEFAULT 0,
    note TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS pb_lines_slip ON pb_lines (slip_id);

-- ERP: 직원 인적사항. 주민등록번호는 앞 6자리(생년월일)만 저장한다.
CREATE TABLE IF NOT EXISTS employees (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    dept TEXT DEFAULT '',               -- 부서
    position TEXT DEFAULT '',           -- 직급
    rrn_front TEXT DEFAULT '',          -- 주민번호 앞 6자리 (YYMMDD)
    birth_date TEXT DEFAULT '',         -- 생일 YYYY-MM-DD (비우면 주민번호 앞자리로 계산)
    lunar INTEGER DEFAULT 0,            -- 1 = 음력 생일
    hire_date TEXT DEFAULT '',          -- 입사일
    leave_date TEXT DEFAULT '',         -- 퇴사일 (있으면 퇴사자)
    mobile TEXT DEFAULT '',
    email TEXT DEFAULT '',              -- 급여명세서 받을 메일
    address TEXT DEFAULT '',
    emergency TEXT DEFAULT '',          -- 비상연락처 (관계·전화)
    bank_account TEXT DEFAULT '',       -- 급여 계좌 (참고용)
    memo TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- ERP: 급여명세서 이미지 (DB 안에 넣어 백업에 함께 들어가게)
CREATE TABLE IF NOT EXISTS payslips (
    id INTEGER PRIMARY KEY,
    month TEXT NOT NULL,                -- YYYY-MM (급여 귀속월)
    employee_id INTEGER REFERENCES employees(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    mime TEXT NOT NULL DEFAULT 'image/png',
    data BLOB NOT NULL,
    sent_at TEXT,
    sent_to TEXT DEFAULT '',
    error TEXT DEFAULT '',
    uploaded_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS payslips_month ON payslips (month);

-- ERP: 일용직 명단과 날짜별 근무 시간, 달마다 공제·지급
CREATE TABLE IF NOT EXISTS daily_workers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    rrn_front TEXT DEFAULT '',          -- 주민번호 앞 6자리만
    phone TEXT DEFAULT '',
    bank TEXT DEFAULT '',               -- 입금 은행
    account TEXT DEFAULT '',            -- 계좌번호
    address TEXT DEFAULT '',
    job TEXT DEFAULT '일용직',           -- 직종
    hire_date TEXT DEFAULT '',
    hourly_wage INTEGER NOT NULL DEFAULT 10320,  -- 시급
    ot_rate REAL NOT NULL DEFAULT 1.5,  -- 연장 배율
    employment_ins INTEGER NOT NULL DEFAULT 0,   -- 1 = 고용보험 0.9% 공제
    active INTEGER NOT NULL DEFAULT 1,
    memo TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS daily_work (
    id INTEGER PRIMARY KEY,
    worker_id INTEGER NOT NULL REFERENCES daily_workers(id) ON DELETE CASCADE,
    work_date TEXT NOT NULL,            -- YYYY-MM-DD
    hours REAL NOT NULL DEFAULT 0,
    UNIQUE (worker_id, work_date)
);
CREATE TABLE IF NOT EXISTS daily_month (
    id INTEGER PRIMARY KEY,
    worker_id INTEGER NOT NULL REFERENCES daily_workers(id) ON DELETE CASCADE,
    month TEXT NOT NULL,                -- YYYY-MM
    ot_hours REAL NOT NULL DEFAULT 0,   -- 연장 시간
    pension INTEGER,                    -- 국민연금 (비우면 0)
    health INTEGER,                     -- 건강보험
    care INTEGER,                       -- 요양보험
    income_tax INTEGER,                 -- 소득세등 (비우면 자동: 일당 15만원 넘는 부분 2.7% + 지방세)
    employment INTEGER,                 -- 고용보험 (비우면 자동)
    other INTEGER,                      -- 기타공제
    paid INTEGER NOT NULL DEFAULT 0,    -- 결제 여부
    memo TEXT DEFAULT '',
    UNIQUE (worker_id, month)
);

-- 작업일지 기준 목록 (직원이 고르기만 하게): 장비, 호기(부모=장비), 프로파일(부모=장비|호기), 원자재(부모=장비), 원단, 단위, 프레스 호기
CREATE TABLE IF NOT EXISTS work_options (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    parent TEXT NOT NULL DEFAULT '',
    value TEXT NOT NULL,
    sort_order INTEGER DEFAULT 0,
    active INTEGER DEFAULT 1,
    status TEXT DEFAULT '',             -- '' 확정 / '확인 필요' (직원이 새로 넣은 원단)
    client_id INTEGER REFERENCES clients(id) ON DELETE SET NULL,  -- 원단 주인(거래처가 맡긴 원단). 비우면 회사 원단
    UNIQUE (kind, parent, value)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

-- 관리자가 정리한 이름 바꾸기 기억 (kind = client: 직원이 쓴 업체 이름 → 장부 거래처 이름, fabric: 원단 이름).
-- 서버 작업일지를 다시 가져와도, 직원이 예전 이름으로 새로 써도 이 표대로 바꿔 넣는다.
-- 명세서에서 뺀 줄(작업·택배): 명세서 만들기를 다시 눌러도 되살아나지 않게. 그 명세서를 지우면 함께 지워져 다시 들어간다.
CREATE TABLE IF NOT EXISTS statement_skips (
    id INTEGER PRIMARY KEY,
    statement_id INTEGER NOT NULL REFERENCES statements(id) ON DELETE CASCADE,
    work_log_id INTEGER,
    ship_key TEXT,
    item_name TEXT,
    unit TEXT,
    qty REAL,
    at TEXT
);

-- 발주량에 적힌 이름 정리 (거래처마다): 이미 있는 단가로 연결(preset_id) 또는 청구 안 함(skip=1)
CREATE TABLE IF NOT EXISTS order_names (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    preset_id INTEGER REFERENCES presets(id) ON DELETE CASCADE,
    skip INTEGER NOT NULL DEFAULT 0,
    UNIQUE (client_id, name)
);

-- 거래처 단가표의 칸: 원단(fabric)과 특정 팀·지점샘플 같은 특별 단가(special). keys = 작업일지에서 찾을 글자(쉼표)
CREATE TABLE IF NOT EXISTS price_axes (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    keys TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0
);

-- 품목(presets) x 특별 단가 x 원단의 단가. 0 = 일반 / 모든 원단. 일반·모든 원단 단가는 presets.unit_price
CREATE TABLE IF NOT EXISTS price_cells (
    preset_id INTEGER NOT NULL REFERENCES presets(id) ON DELETE CASCADE,
    special_id INTEGER NOT NULL DEFAULT 0,
    fabric_id INTEGER NOT NULL DEFAULT 0,
    price INTEGER NOT NULL,
    PRIMARY KEY (preset_id, special_id, fabric_id)
);

-- 인쇄 추가 단가 (필요한 거래처만, 사용자 요청 2026-12-30): 샘플비(sample) / 수량 구간(range, lo 이상 hi 미만)
CREATE TABLE IF NOT EXISTS print_tiers (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    lo REAL NOT NULL DEFAULT 0,
    hi REAL,                            -- 비우면 lo 이상 전부
    price INTEGER NOT NULL,             -- 일반
    under INTEGER,                      -- 언더지 (비우면 일반 + 기본 단가의 언더지 차액)
    per TEXT NOT NULL DEFAULT ''        -- '' 야드(단위)마다 / job 한 건 금액
);

CREATE TABLE IF NOT EXISTS name_alias (
    kind TEXT NOT NULL,
    old TEXT NOT NULL,
    new TEXT NOT NULL,
    PRIMARY KEY (kind, old)
);
"""


# 이미 만들어진 DB 파일에 나중에 추가된 열 (프로그램을 업데이트해도 기존 데이터가 그대로 쓰이도록)
ADDED_COLUMNS = [
    ("statement_lines", "ship_key", "TEXT DEFAULT ''"),     # 택배비 줄: 어느 택배 이력에서 왔는지 (두 번 청구 안 하게)
    ("wl_contacts", "meta", "TEXT DEFAULT ''"),              # 택배·연락처 표 꾸밈(수식·색), 표로 입력과 같은 모양
    ("wl_shipments", "meta", "TEXT DEFAULT ''"),
    ("clients", "payer_names", "TEXT DEFAULT ''"),          # 통장에 찍히는 입금자명 (쉼표로 여러 개)
    ("statements", "tax_status", "TEXT DEFAULT ''"),         # '' / 발급
    ("statements", "tax_issued_at", "TEXT"),
    ("statements", "tax_approval_no", "TEXT DEFAULT ''"),
    ("statements", "sent_at", "TEXT"),
    ("clients", "opening_balance", "INTEGER DEFAULT 0"),    # 프로그램 쓰기 전부터 있던 미수금
    ("clients", "opening_date", "TEXT DEFAULT ''"),         # 그 미수금 기준일
    ("clients", "mobile", "TEXT DEFAULT ''"),               # 휴대폰
    ("clients", "fax", "TEXT DEFAULT ''"),                  # 팩스
    ("clients", "biz_type", "TEXT DEFAULT ''"),             # 업태 (세금계산서용)
    ("clients", "biz_item", "TEXT DEFAULT ''"),             # 종목
    ("clients", "contact", "TEXT DEFAULT ''"),              # 담당자 (메일 받는 분)
    ("clients", "pb_id", "INTEGER"),                        # 판매박사 거래처 번호
    ("statements", "vat_mode", "TEXT DEFAULT ''"),           # '' 부가세 별도 / 없음 / 포함
    ("pb_slips", "buy", "REAL DEFAULT 0"),                  # 판매박사 구매(매입) 금액 → 잔액에서 뺌
    ("pb_slips", "paid", "REAL DEFAULT 0"),                 # 판매박사 지불(우리가 준 돈) → 잔액에 더함
    ("pb_slips", "tax_mark", "TEXT DEFAULT ''"),             # 판매박사 계산서 표시: 전자 / 세금 / 매입
    ("statements", "printed_at", "TEXT"),
    ("clients", "mail_excel", "INTEGER DEFAULT 0"),
    ("clients", "vat_mode", "TEXT DEFAULT ''"),
    ("clients", "bill_basis", "TEXT DEFAULT ''"),            # 명세서 청구 기준 ('' 둘 다 / yard 인쇄만 / garment 장·벌만)              # 이 거래처 기본 부가세 ('' 별도 / 없음 / 포함) → 새 명세서·판매 입력

    ("pb_slips", "dc", "REAL DEFAULT 0"),                    # 판매박사 DC(할인) 금액: 수금·지불 금액 안에 들어 있음
    ("clients", "long_overdue", "INTEGER DEFAULT 0"),          # 장기미수(관리대상)
    ("clients", "overdue_note", "TEXT DEFAULT ''"),            # 장기미수 현재 상황 메모            # 명세서 메일에 엑셀 파일도 붙이기
    ("mail_log", "pb_slip_id", "INTEGER"),
    ("payslips", "source", "TEXT DEFAULT ''"),               # '' 직접 올린 그림 / 세무사엑셀 (엑셀로 만든 명세서)
    ("payslips", "gross", "INTEGER"),                       # 지급액계 (엑셀로 만든 것만)
    ("payslips", "deduction", "INTEGER"),                   # 공제액계
    ("payslips", "net", "INTEGER"),                         # 실지급액
    ("daily_month", "paid_date", "TEXT DEFAULT ''"),          # 일용직 송금한 날
    ("daily_workers", "use_min_wage", "INTEGER DEFAULT 0"),
    ("employees", "bank", "TEXT DEFAULT ''"),
    ("employees", "emp_type", "TEXT DEFAULT ''"),              # 고용 형태 (정규직·계약직·파트타임·수습)
    ("employees", "job", "TEXT DEFAULT ''"),                   # 담당 업무 (경력증명서에 들어감)
    ("work_logs", "created_by", "TEXT DEFAULT ''"),            # 작업일지 프로그램에서 처음 입력한 직원
    ("work_logs", "updated_by", "TEXT DEFAULT ''"),
    ("work_logs", "updated_at", "TEXT"),
    ("work_logs", "sample", "INTEGER DEFAULT 0"),
    ("work_logs", "uid", "TEXT"),
    ("work_logs", "sheet_meta", "TEXT DEFAULT ''"),
    *[("work_logs", f"x{i}", "TEXT DEFAULT ''") for i in range(1, 21)],  # 새로 만든 양식의 자유 칸 (sheetform)
    ("work_logs", "folder", "TEXT DEFAULT ''"),                # 작업 폴더 경로 (표에서 📂 로 열기)            # 표 입력의 수식·칸/줄 색 (JSON)                              # 작업일지 폴더와 관리자 장부를 맞춰 보는 고유 번호               # 샘플·테스트 표시 (빨간색). 돈 받을 때도 있어 명세서에서 빼지 않음                       # 마지막 저장 시각 (두 사람이 같은 작업을 동시에 고칠 때 확인)                  # 급여 계좌 은행 (계좌번호는 bank_account)    # 1 = 시급을 그해 최저시급으로                    # 판매박사 판매 전표를 보낸 기록                    # 명세서 출력(인쇄·PDF) 한 때
]


def get_db():
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DATABASE"])
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")  # 직원 여러 명이 동시에 저장해도 잠깐 기다렸다 쓴다
        g.db = conn
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db(path):
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    from .groupware import SCHEMA as GW_SCHEMA
    conn.executescript(GW_SCHEMA)
    from .shipping import SCHEMA as SHIP_SCHEMA
    conn.executescript(SHIP_SCHEMA)  # 작업일지 › 거래처 연락처·택배 이력
    for table, column, decl in ADDED_COLUMNS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    # 작업일지 프로그램에서 샘플을 '서비스'로 적던 것을 샘플 표시로 옮긴다 (명세서에서 빠지지 않게)
    conn.execute("UPDATE work_logs SET sample = 1, ledger_status = '' WHERE source_file = '프로그램' "
                 "AND ledger_status = '서비스'")
    conn.execute("UPDATE work_logs SET uid = lower(hex(randomblob(16))) WHERE uid IS NULL AND source_file = '프로그램'")
    from .worklog import seed_defaults
    seed_defaults(conn)  # 작업일지 기준 목록이 비어 있으면 회사 작업일지의 기준정보 값으로 채운다
    conn.commit()
    conn.close()


def get_settings(db):
    return {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM settings")}


def save_settings(db, values):
    db.executemany(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        list(values.items()),
    )
    db.commit()
