"""그룹웨어: 기능 켜기/끄기, 여러 기록장(인사기록·4대보험·교육·경비·자산·주소록·결재 등)을 한 틀로,
달력, 문서함, 접근 기록.

기록장은 KINDS 표에 칸(필드)만 적으면 목록·입력 창·엑셀·삭제가 같은 모양으로 만들어진다.
"""
import datetime as dt
import io
import json
import os
import re
from urllib.parse import quote

from flask import (Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for)

from .db import get_db, get_settings, save_settings

bp = Blueprint("gw", __name__, url_prefix="/gw")

SCHEMA = """
-- 그룹웨어 기록장 (KINDS 표의 칸 중 공통 칸은 열, 나머지는 data JSON)
CREATE TABLE IF NOT EXISTS gw_records (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    employee_id INTEGER REFERENCES employees(id) ON DELETE SET NULL,
    d TEXT DEFAULT '',                  -- 날짜 (YYYY-MM-DD)
    d2 TEXT DEFAULT '',                 -- 끝 날짜·기한 등
    title TEXT DEFAULT '',
    status TEXT DEFAULT '',
    amount REAL,
    data TEXT DEFAULT '{}',
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS gw_records_kind ON gw_records (kind, d);
CREATE INDEX IF NOT EXISTS gw_records_emp ON gw_records (employee_id);
-- 기록에 붙인 파일 (영수증, 문서함 파일 등). DB 안에 넣어 백업에 함께 들어간다
CREATE TABLE IF NOT EXISTS gw_files (
    id INTEGER PRIMARY KEY,
    record_id INTEGER NOT NULL REFERENCES gw_records(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    mime TEXT DEFAULT 'application/octet-stream',
    data BLOB NOT NULL,
    version INTEGER DEFAULT 1,
    uploaded_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS gw_files_rec ON gw_files (record_id);
-- 근태: 연차·반차·지각·조퇴·초과근무 등 (관리자가 직접 적는다)
CREATE TABLE IF NOT EXISTS attendance (
    id INTEGER PRIMARY KEY,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    d TEXT NOT NULL,
    kind TEXT NOT NULL,
    amount REAL DEFAULT 0,              -- 휴가는 일수, 초과근무는 시간, 지각·조퇴는 분
    status TEXT DEFAULT '',             -- '' 확정 / 신청 / 반려 (휴가 신청·승인을 켰을 때만)
    memo TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS attendance_d ON attendance (d);
-- 원천징수영수증 (세무사에게 받은 파일을 직원별·연도별로)
CREATE TABLE IF NOT EXISTS withholding (
    id INTEGER PRIMARY KEY,
    year INTEGER NOT NULL,
    employee_id INTEGER REFERENCES employees(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    mime TEXT NOT NULL,
    data BLOB NOT NULL,
    sent_at TEXT,
    sent_to TEXT DEFAULT '',
    error TEXT DEFAULT '',
    uploaded_at TEXT DEFAULT (datetime('now', 'localtime'))
);
-- 접근 기록: 저장·삭제 같은 동작과 다른 PC에서 들어온 것 (입력한 값은 남기지 않는다)
CREATE TABLE IF NOT EXISTS access_log (
    id INTEGER PRIMARY KEY,
    ts TEXT DEFAULT (datetime('now', 'localtime')),
    ip TEXT DEFAULT '',
    method TEXT DEFAULT '',
    path TEXT DEFAULT '',
    what TEXT DEFAULT ''
);
"""

# ---------- 기능 켜기/끄기 ----------
# (키, 이름, 설명, 처음 값). 사용자가 2026-12-20 고른 대로: 쓰는 것은 켜고, '미사용'은 만들어 두되 꺼 둔다.
FEATURE_GROUPS = [
    ("인사", [
        ("orgchart", "조직도·연락처", "부서별 조직도와 직원 연락처 표", True),
        ("hr_events", "입사·퇴사·부서 이동 기록", "직원 정보에서 바꾸면 자동으로 남고, 직접 적을 수도 있음", True),
        ("certs", "재직·경력·퇴직증명서 발급", "증명서 인쇄와 발급 대장", True),
        ("withholding", "원천징수영수증", "세무사에게 받은 파일을 직원별로 올려 메일로 보내기", True),
        ("insurance", "4대보험 취득·상실 기록", "신고는 4대보험 EDI에서, 여기는 기록과 '신고 필요' 알림", True),
        ("edu", "교육 이수·자격증·인사평가", "", True),
    ]),
    ("근태·휴가", [
        ("attendance", "근태 기록", "연차·반차·지각·조퇴·초과근무·휴가 날짜를 관리자가 직접 적기", True),
        ("leave_calc", "연차 자동 발생·남은 연차", "입사일 기준으로 근로기준법대로 계산", False),
        ("leave_promo", "연차 사용 촉진 알림", "연차 기간 끝나기 6개월 안에 남은 연차가 있으면 표시", False),
        ("leave_request", "휴가 신청·승인", "근태 기록에 신청/승인/반려 상태 붙이기", False),
        ("trip", "외근·출장", "근태 기록에 외근·출장 종류 추가", False),
        ("workhours", "주 52시간 관리", "한 주 초과근무가 12시간 넘으면 표시", False),
        ("att_payroll", "월별 근태 집계 엑셀 (급여 연계)", "월 집계를 엑셀로 내려받기", False),
    ]),
    ("일정", [
        ("calendar", "달력 (생일·입사기념일·휴가자)", "", True),
        ("shared_cal", "회사·부서 공유 일정", "달력에 일정 직접 넣기", False),
        ("booking", "회의실·차량·장비 예약", "", False),
    ]),
    ("문서·경비·기타", [
        ("docs", "문서함 (작업지시서·작업일지·양식·규정)", "", True),
        ("doc_versions", "문서 판 관리", "같은 문서에 새 파일을 올리면 이전 판을 남겨 두기", False),
        ("expense", "경비·자산", "법인카드 사용 내역, 경비 정산, 비품 지급, 자산 대장·수리 기록", True),
        ("contacts", "주소록", "원부자재·외주 업체 연락처 + 거래처 연락처 함께 보기", True),
        ("visitors", "방문객 기록", "", True),
        ("access_log", "접근 기록", "저장·삭제한 기록과 다른 PC에서 들어온 기록", True),
    ]),
    ("소통·업무 (지금은 안 씀)", [
        ("approval", "전자결재", "품의서·지출결의서·구매요청·휴가·출장 신청, 결재선, 직인, 인쇄·PDF", False),
        ("comm", "공지사항·게시판·설문", "", False),
        ("tasks", "할 일·업무 보고·회의록", "할 일 보드, 업무일지·주간 보고, 회의록", False),
    ]),
]
FEATURES = {k: (label, desc, default) for _, items in FEATURE_GROUPS for k, label, desc, default in items}


def features(db=None):
    """켜진 기능 {키: True/False}. 한 요청 안에서는 한 번만 읽는다."""
    if db is None and "gw_feat" in g:
        return g.gw_feat
    s = get_settings(db or get_db())
    out = {k: (s.get("feat_" + k, "1" if default else "0") == "1") for k, (_, _, default) in FEATURES.items()}
    if db is None:
        g.gw_feat = out
    return out


def on(key):
    return features().get(key, False)


# ---------- 기록장 정의 ----------
# 칸: (키, 이름, 종류, 선택지) 종류: text, textarea, date, time, number, money, select, multi, check, employee, client, asset
# 키가 employee / d / d2 / title / status / amount 이면 표의 열에, 나머지는 data(JSON)에 저장
COLS = {"d", "d2", "title", "status", "amount"}
ABSENCE_TYPES = ["육아휴직", "출산전후휴가", "배우자 출산휴가", "유산·사산휴가", "난임치료휴가", "가족돌봄휴직",
                 "육아기 근로시간 단축", "질병휴직", "산재 요양", "병역휴직", "개인 사유 휴직", "무급휴직", "기타 휴직"]
POSITIONS = ["대표", "이사", "실장", "부장", "차장", "과장", "팀장", "대리", "주임", "사원", "수습"]

KINDS = {
    # ---- 인사 (ERP 메뉴) ----
    "hr": dict(label="인사기록", feature="hr_events", menu="erp", tab="hr", order="d DESC, id DESC",
               fields=[("d", "날짜", "date", None), ("employee", "직원", "employee", None),
                       ("title", "구분", "select", ["입사", "퇴사", "부서 이동", "직급 변경", "휴직", "복직", "휴직 연장", "기타"]),
                       ("from_to", "변경 내용", "text", None),
                       ("dept", "새 부서", "text", None), ("position", "새 직급", "text", None),
                       ("memo", "메모", "textarea", None)],
               list=["d", "employee", "title", "from_to", "memo"], filters=["title"],
               help="직원 정보에서 입사일·퇴사·부서·직급을 바꾸면 여기에 자동으로 남습니다. "
                    "여기서 '부서 이동'·'직급 변경'을 직접 적으면 직원 정보도 함께 바뀝니다."),
    "absence": dict(label="휴직", feature="hr_events", menu="erp", tab="hr", order="(status = '복직'), d DESC",
                    fields=[("employee", "직원", "employee", None),
                            ("title", "휴직 종류", "select", ABSENCE_TYPES),
                            ("d", "시작일", "date", None), ("d2", "끝나는 날 (복직 예정 전날)", "date", None),
                            ("status", "상태", "select", ["휴직 중", "예정", "복직"]),
                            ("returned", "실제 복직일", "date", None),
                            ("paid", "급여", "select", ["무급", "유급", "일부 지급"]),
                            ("memo", "메모 (예: 첫째 자녀, 육아휴직급여 신청함)", "textarea", None)],
                    list=["employee", "title", "d", "d2", "status", "returned", "paid", "memo", "_files"],
                    filters=["title", "status"], files=True,
                    help="휴직을 적으면 인사기록에 '휴직'이 남고, 4대보험에 '휴직 신고 필요'(건강보험 납부예외·국민연금 납부예외·"
                         "고용보험 휴직 신고)가 생깁니다. 상태를 '복직'으로 바꾸고 실제 복직일을 넣으면 '복직'과 복직 신고도 남습니다. "
                         "휴직 중인 직원은 직원 목록·근태 표에 표시됩니다. 육아휴직 기간은 연차 계산 때 출근한 것으로 봅니다."),
    "insurance": dict(label="4대보험", feature="insurance", menu="erp", tab="insurance", order="status = '신고 완료', d DESC",
                      fields=[("d", "사유 발생일", "date", None), ("employee", "직원", "employee", None),
                              ("title", "구분", "select", ["취득", "상실", "휴직", "복직", "보수월액 변경", "기타"]),
                              ("kinds", "보험", "multi", ["국민연금", "건강보험", "고용보험", "산재보험"]),
                              ("amount", "보수월액", "money", None),
                              ("status", "신고", "select", ["신고 필요", "신고 완료"]),
                              ("d2", "신고일", "date", None),
                              ("reason", "상실 사유", "text", None), ("memo", "메모", "textarea", None)],
                      list=["d", "employee", "title", "kinds", "amount", "status", "d2", "memo"], filters=["status", "title"],
                      help="4대보험 신고(취득·상실)는 4대사회보험 정보연계센터 EDI(edi.4insure.or.kr)에서 공동인증서로 하거나 "
                           "세무사에게 맡깁니다. 무료로 연결할 수 있는 공개 API가 없어 여기서는 기록만 합니다. "
                           "입사·퇴사를 기록하면 '신고 필요'가 자동으로 생깁니다. 취득은 입사한 달의 다음 달 15일까지, "
                           "상실은 퇴사한 다음 날이 속한 달의 다음 달 15일까지가 기한입니다."),
    "training": dict(label="교육 이수", feature="edu", menu="erp", tab="edu", order="d DESC",
                     fields=[("d", "교육일", "date", None), ("employee", "직원", "employee", None),
                             ("category", "분류", "select", ["법정의무교육", "직무교육", "안전교육", "외부교육", "기타"]),
                             ("title", "교육명", "text", None), ("org", "기관", "text", None),
                             ("hours", "시간", "number", None),
                             ("status", "이수", "select", ["이수", "미이수", "예정"]),
                             ("d2", "다음 교육 예정일", "date", None), ("memo", "메모", "textarea", None)],
                     list=["d", "employee", "category", "title", "org", "hours", "status", "d2"], filters=["category", "status"],
                     files=True,
                     help="법정의무교육(해마다): 직장 내 성희롱 예방, 개인정보보호, 직장 내 장애인 인식개선, 퇴직연금(가입 회사), "
                          "산업안전보건교육. 수료증은 파일로 붙여 둘 수 있습니다."),
    "license": dict(label="자격증", feature="edu", menu="erp", tab="edu", order="d DESC",
                    fields=[("employee", "직원", "employee", None), ("title", "자격증", "text", None),
                            ("org", "발급 기관", "text", None), ("number", "자격번호", "text", None),
                            ("d", "취득일", "date", None), ("d2", "만료일", "date", None),
                            ("memo", "메모", "textarea", None)],
                    list=["employee", "title", "org", "number", "d", "d2"], files=True),
    "review": dict(label="인사평가", feature="edu", menu="erp", tab="edu", order="d DESC",
                   fields=[("d", "평가일", "date", None), ("employee", "직원", "employee", None),
                           ("title", "평가 기간", "text", None), ("rater", "평가자", "text", None),
                           ("amount", "점수", "number", None),
                           ("status", "등급", "select", ["S", "A", "B", "C", "D"]),
                           ("good", "잘한 점", "textarea", None), ("todo", "보완할 점", "textarea", None)],
                   list=["d", "employee", "title", "rater", "amount", "status"], filters=["status"]),
    # ---- 일정 ----
    "event": dict(label="일정", feature="shared_cal", menu="gw", tab="calendar", order="d DESC",
                  fields=[("d", "날짜", "date", None), ("d2", "끝 날짜", "date", None), ("title", "일정", "text", None),
                          ("status", "범위", "select", ["회사", "부서", "개인"]), ("employee", "직원", "employee", None),
                          ("memo", "메모", "textarea", None)],
                  list=["d", "d2", "title", "status", "employee"], filters=["status"]),
    "booking": dict(label="예약", feature="booking", menu="gw", tab="calendar", order="d DESC, json_extract(data, '$.t1')",
                    fields=[("d", "날짜", "date", None), ("t1", "시작", "time", None), ("t2", "끝", "time", None),
                            ("status", "구분", "select", ["회의실", "차량", "장비", "기타"]),
                            ("title", "대상 (예: 1호차, 프레스 2호기)", "text", None), ("employee", "예약한 사람", "employee", None),
                            ("memo", "목적", "text", None)],
                    list=["d", "t1", "t2", "status", "title", "employee", "memo"], filters=["status"]),
    # ---- 문서 ----
    "doc": dict(label="문서함", feature="docs", menu="gw", tab="docs", order="d DESC, id DESC",
                fields=[("status", "분류", "select", ["작업지시서", "작업일지", "양식", "매뉴얼", "규정", "기타"]),
                        ("title", "제목", "text", None), ("d", "날짜", "date", None),
                        ("client", "거래처", "client", None), ("employee", "담당", "employee", None),
                        ("memo", "메모", "textarea", None)],
                list=["status", "title", "d", "client", "employee", "_files"], filters=["status"], files=True),
    # ---- 경비·자산 ----
    "card": dict(label="법인카드", feature="expense", menu="gw", tab="expense", order="d DESC",
                 fields=[("d", "사용일", "date", None), ("card", "카드", "text", None), ("title", "가맹점", "text", None),
                         ("amount", "금액", "money", None),
                         ("category", "용도", "select", ["식대", "주유·교통", "원부자재", "소모품", "택배·운송", "접대", "기타"]),
                         ("employee", "사용자", "employee", None),
                         ("status", "정리", "select", ["", "영수증 받음", "정산 완료"]), ("memo", "메모", "text", None)],
                 list=["d", "card", "title", "amount", "category", "employee", "status", "_files"],
                 filters=["category", "status"], files=True, sum="amount"),
    "expense": dict(label="경비 정산", feature="expense", menu="gw", tab="expense", order="d DESC",
                    fields=[("d", "쓴 날", "date", None), ("employee", "직원", "employee", None),
                            ("title", "내용", "text", None), ("amount", "금액", "money", None),
                            ("category", "항목", "select", ["교통비", "식대", "소모품", "택배·운송", "기타"]),
                            ("status", "상태", "select", ["신청", "지급 완료", "반려"]),
                            ("d2", "지급일", "date", None), ("memo", "메모", "text", None)],
                    list=["d", "employee", "title", "amount", "category", "status", "d2", "_files"],
                    filters=["status", "category"], files=True, sum="amount"),
    "supply": dict(label="비품 신청·지급", feature="expense", menu="gw", tab="expense", order="d DESC",
                   fields=[("d", "신청일", "date", None), ("employee", "신청한 직원", "employee", None),
                           ("title", "품목", "text", None), ("qty", "수량", "number", None),
                           ("amount", "금액", "money", None),
                           ("status", "상태", "select", ["신청", "구매함", "지급 완료", "반려"]),
                           ("d2", "지급일", "date", None), ("memo", "메모", "text", None)],
                   list=["d", "employee", "title", "qty", "amount", "status", "d2"], filters=["status"], sum="amount"),
    "asset": dict(label="자산 대장", feature="expense", menu="gw", tab="expense", order="title",
                  fields=[("code", "자산번호", "text", None),
                          ("category", "분류", "select", ["PC", "모니터", "노트북", "프린터·플로터", "프레스·기계", "차량", "가구", "기타"]),
                          ("title", "이름", "text", None), ("model", "모델·사양", "text", None),
                          ("d", "구입일", "date", None), ("amount", "구입가", "money", None),
                          ("vendor", "구입처", "text", None), ("employee", "사용자", "employee", None),
                          ("place", "위치", "text", None),
                          ("status", "상태", "select", ["사용", "보관", "수리 중", "폐기"]),
                          ("memo", "메모", "textarea", None)],
                  list=["code", "category", "title", "model", "d", "amount", "employee", "place", "status"],
                  filters=["category", "status"], files=True, sum="amount"),
    "repair": dict(label="수리 기록", feature="expense", menu="gw", tab="expense", order="d DESC",
                   fields=[("d", "날짜", "date", None), ("asset", "자산", "asset", None), ("title", "내용", "text", None),
                           ("vendor", "수리 업체", "text", None), ("amount", "비용", "money", None),
                           ("memo", "메모", "textarea", None)],
                   list=["d", "asset", "title", "vendor", "amount"], files=True, sum="amount"),
    # ---- 기타 ----
    "contact": dict(label="주소록", feature="contacts", menu="gw", tab="contacts", order="title",
                    fields=[("category", "분류", "select", ["원부자재", "외주", "거래처", "장비·수리", "운송", "관공서", "기타"]),
                            ("title", "이름", "text", None), ("company", "회사", "text", None),
                            ("role", "부서·직급", "text", None), ("phone", "전화", "text", None),
                            ("mobile", "휴대폰", "text", None), ("email", "메일", "text", None),
                            ("address", "주소", "text", None), ("memo", "메모", "textarea", None)],
                    list=["category", "title", "company", "role", "phone", "mobile", "email", "memo"], filters=["category"]),
    "visitor": dict(label="방문객", feature="visitors", menu="gw", tab="contacts", order="d DESC, json_extract(data, '$.t1') DESC",
                    fields=[("d", "날짜", "date", None), ("t1", "들어온 시간", "time", None), ("t2", "나간 시간", "time", None),
                            ("title", "방문자", "text", None), ("company", "소속", "text", None),
                            ("phone", "연락처", "text", None), ("employee", "만난 직원", "employee", None),
                            ("memo", "목적", "text", None)],
                    list=["d", "t1", "t2", "title", "company", "phone", "employee", "memo"]),
    # ---- 전자결재 ----
    "approval": dict(label="전자결재", feature="approval", menu="gw", tab="approval", order="d DESC, id DESC",
                     fields=[("status", "상태", "select", ["기안", "진행 중", "승인", "반려"]),
                             ("form", "양식", "select", ["품의서", "지출결의서", "구매요청서", "휴가신청서", "출장신청서", "기타"]),
                             ("title", "제목", "text", None), ("d", "기안일", "date", None),
                             ("employee", "기안자", "employee", None), ("amount", "금액", "money", None),
                             ("line", "결재선 (순서대로, 쉼표)", "text", None), ("agree", "합의", "text", None),
                             ("cc", "참조", "text", None), ("signed", "결재한 사람 (쉼표)", "text", None),
                             ("d2", "결재 완료일", "date", None), ("body", "내용", "textarea", None)],
                     list=["d", "form", "title", "employee", "amount", "line", "status", "_files"],
                     filters=["status", "form"], files=True, sum="amount", printable=True,
                     help="결재선에 '팀장, 대표'처럼 적으면 인쇄할 때 결재란이 그 순서로 생깁니다. 결재한 사람 칸에 적은 이름은 "
                          "'승인'으로, 상태가 승인이면 회사 도장이 찍힙니다. 대결·전결은 결재한 사람 칸에 '대표(전결)'처럼 적으세요."),
    # ---- 소통 ----
    "notice": dict(label="공지사항", feature="comm", menu="gw", tab="comm", order="status = '중요' DESC, d DESC",
                   fields=[("d", "날짜", "date", None), ("title", "제목", "text", None),
                           ("status", "표시", "select", ["", "중요"]), ("body", "내용", "textarea", None),
                           ("read_by", "읽은 사람 (쉼표)", "text", None)],
                   list=["d", "status", "title", "read_by"], files=True),
    "board": dict(label="게시판", feature="comm", menu="gw", tab="comm", order="d DESC, id DESC",
                  fields=[("d", "날짜", "date", None), ("title", "제목", "text", None),
                          ("employee", "작성자", "employee", None), ("body", "내용", "textarea", None)],
                  list=["d", "title", "employee"], files=True),
    "survey": dict(label="설문·투표", feature="comm", menu="gw", tab="comm", order="d DESC",
                   fields=[("d", "날짜", "date", None), ("d2", "마감", "date", None), ("title", "질문", "text", None),
                           ("choices", "선택지 (한 줄에 하나)", "textarea", None),
                           ("result", "결과 (예: 1번 3표, 2번 2표)", "textarea", None),
                           ("status", "상태", "select", ["진행 중", "마감"])],
                   list=["d", "d2", "title", "status", "result"], filters=["status"]),
    # ---- 업무 ----
    "task": dict(label="할 일", feature="tasks", menu="gw", tab="tasks", order="d2 = '', d2, id", board=True,
                 fields=[("title", "할 일", "text", None), ("employee", "담당", "employee", None),
                         ("requester", "요청한 사람", "text", None), ("d", "요청일", "date", None),
                         ("d2", "기한", "date", None),
                         ("status", "진행", "select", ["할 일", "진행 중", "완료", "보류"]),
                         ("priority", "중요도", "select", ["보통", "높음", "낮음"]),
                         ("client", "거래처", "client", None), ("memo", "내용", "textarea", None)],
                 list=["title", "employee", "requester", "d2", "status", "priority", "client"], filters=["status"]),
    "report": dict(label="업무일지·주간 보고", feature="tasks", menu="gw", tab="tasks", order="d DESC",
                   fields=[("d", "날짜 (주간이면 그 주 월요일)", "date", None), ("employee", "직원", "employee", None),
                           ("status", "구분", "select", ["일일", "주간", "월간"]),
                           ("done", "한 일", "textarea", None), ("plan", "할 일", "textarea", None),
                           ("issue", "특이사항", "textarea", None)],
                   list=["d", "employee", "status", "done", "plan"], filters=["status"]),
    "meeting": dict(label="회의록", feature="tasks", menu="gw", tab="tasks", order="d DESC",
                    fields=[("d", "날짜", "date", None), ("title", "회의", "text", None),
                            ("people", "참석자", "text", None), ("body", "내용", "textarea", None),
                            ("decided", "결정 사항", "textarea", None), ("todo", "할 일·담당", "textarea", None)],
                    list=["d", "title", "people", "decided"], files=True),
}
TAB_LABELS = {"hr": "인사기록", "insurance": "4대보험", "edu": "교육·자격·평가", "calendar": "달력", "docs": "문서함",
              "expense": "경비·자산", "contacts": "주소록·방문객", "approval": "전자결재", "comm": "공지·게시판",
              "tasks": "업무 관리"}


def kind_or_404(kind):
    k = KINDS.get(kind)
    if k is None:
        abort(404)
    return k


def field_map(k):
    return {f[0]: f for f in k["fields"]}


# ---------- 메뉴 ----------

def nav_items(feat):
    """위 메뉴 ERP / 그룹웨어 하위 항목 (url, 이름, 이 항목이 지금 화면인지 판단할 함수)"""
    ep = request.endpoint or ""
    va = request.view_args or {}
    cur_kind = va.get("kind") or ""
    cur_tab = KINDS[cur_kind]["tab"] if cur_kind in KINDS else ""

    def kind_tab(tab):
        return cur_tab == tab

    erp = [(url_for("erp.employees"), "직원", ep.startswith("erp.employee") or ep == "hr.card")]
    if feat["orgchart"]:
        erp.append((url_for("hr.org"), "조직도", ep == "hr.org"))
    if feat["hr_events"]:
        erp.append((url_for("gw.records", kind="hr"), "인사기록", kind_tab("hr")))
    if feat["attendance"]:
        erp.append((url_for("hr.attendance"), "근태·휴가", ep.startswith("hr.att")))
    if feat["certs"]:
        erp.append((url_for("hr.certs"), "증명서", ep.startswith("hr.cert")))
    erp.append((url_for("erp.payslips"), "급여명세서", ep.startswith("erp.payslip")))
    if feat["withholding"]:
        erp.append((url_for("hr.withholding"), "원천징수", ep.startswith("hr.wh")))
    if feat["insurance"]:
        erp.append((url_for("gw.records", kind="insurance"), "4대보험", kind_tab("insurance")))
    if feat["edu"]:
        erp.append((url_for("gw.records", kind="training"), "교육·자격·평가", kind_tab("edu")))
    erp.append((url_for("daily.index"), "일용직", ep.startswith("daily.")))

    gw = []
    if feat["calendar"] or feat["shared_cal"] or feat["booking"]:
        gw.append((url_for("gw.calendar"), "달력", ep == "gw.calendar" or kind_tab("calendar")))
    if feat["docs"]:
        gw.append((url_for("gw.records", kind="doc"), "문서함", kind_tab("docs")))
    if feat["expense"]:
        gw.append((url_for("gw.records", kind="card"), "경비·자산", kind_tab("expense")))
    if feat["contacts"] or feat["visitors"]:
        gw.append((url_for("gw.records", kind="contact" if feat["contacts"] else "visitor"), "주소록·방문객",
                   kind_tab("contacts")))
    if feat["approval"]:
        gw.append((url_for("gw.records", kind="approval"), "전자결재", kind_tab("approval")))
    if feat["comm"]:
        gw.append((url_for("gw.records", kind="notice"), "공지·게시판", kind_tab("comm")))
    if feat["tasks"]:
        gw.append((url_for("gw.records", kind="task"), "업무 관리", kind_tab("tasks")))
    if feat["access_log"]:
        gw.append((url_for("gw.access"), "접근 기록", ep == "gw.access"))
    gw.append((url_for("gw.features"), "기능 켜기/끄기", ep == "gw.features"))
    in_erp = ep.startswith(("erp.", "daily.", "hr.")) or (cur_kind in KINDS and KINDS[cur_kind]["menu"] == "erp")
    in_gw = not in_erp and ep.startswith("gw.")
    return {"erp": erp, "gw": gw, "in_erp": in_erp, "in_gw": in_gw}


@bp.app_context_processor
def gw_context():
    if not request.endpoint or request.endpoint == "static" or request.endpoint.startswith("work."):
        return {}
    try:
        feat = features()
        return {"feat": feat, "gw_nav": nav_items(feat)}
    except Exception:  # noqa: BLE001 - 메뉴 때문에 화면이 안 뜨면 안 됨
        return {}


# ---------- 접근 기록 ----------

def log_access():
    """저장·삭제(POST)는 모두, 화면 보기는 다른 PC에서 들어온 것만 남긴다. 입력한 값은 남기지 않는다."""
    if request.endpoint in (None, "static") or request.endpoint.startswith("work."):
        return
    ip = request.remote_addr or ""
    local = ip in ("127.0.0.1", "::1", "localhost")
    if request.method != "POST" and local:
        return
    try:
        db = get_db()
        if not features(db).get("access_log"):
            return
        db.execute("INSERT INTO access_log (ip, method, path, what) VALUES (?, ?, ?, ?)",
                   (ip, request.method, request.path[:200], request.endpoint or ""))
        if db.execute("SELECT COUNT(*) FROM access_log").fetchone()[0] > 20000:
            db.execute("DELETE FROM access_log WHERE id IN (SELECT id FROM access_log ORDER BY id LIMIT 5000)")
        db.commit()
    except Exception:  # noqa: BLE001 - 기록 실패로 작업이 막히면 안 됨
        pass


ENDPOINT_NAMES = {
    "erp.employee_form": "직원 정보 저장", "erp.employees_delete": "직원 지우기", "erp.employee_delete": "직원 지우기",
    "erp.payslip_send": "급여명세서 메일 발송", "erp.payslip_upload": "급여명세서 올리기",
    "main.settings": "설정 저장", "main.backup_restore": "백업 복원", "gw.record_form": "기록 저장",
    "gw.records_delete": "기록 지우기", "gw.features": "기능 켜기/끄기", "hr.att_add": "근태 기록",
    "hr.cert_new": "증명서 발급", "hr.wh_send": "원천징수영수증 발송", "main.mail_send": "명세서 메일 발송",
}


@bp.route("/access")
def access():
    db = get_db()
    ip = request.args.get("ip", "")
    where, args = ("WHERE ip = ?", [ip]) if ip else ("", [])
    rows = [dict(r) for r in db.execute(f"SELECT * FROM access_log {where} ORDER BY id DESC LIMIT 500", args)]
    for r in rows:
        r["name"] = ENDPOINT_NAMES.get(r["what"], r["what"])
    ips = db.execute("SELECT ip, COUNT(*) n, MAX(ts) last FROM access_log GROUP BY ip ORDER BY last DESC").fetchall()
    return render_template("gw_access.html", rows=rows, ips=ips, ip=ip)


# ---------- 기능 켜기/끄기 화면 ----------

def features_page():
    db = get_db()
    if request.method == "POST":
        save_settings(db, {"feat_" + k: "1" if request.form.get(k) else "0" for k in FEATURES})
        g.pop("gw_feat", None)
        flash("기능 설정을 저장했습니다. 위 메뉴에 바로 반영됩니다.")
        return redirect(url_for("gw.features"))
    return render_template("gw_features.html", groups=FEATURE_GROUPS, feat=features(db))


# 이름을 'features' 로 쓰면 위 함수 이름과 겹쳐서 엔드포인트만 따로 붙인다
bp.add_url_rule("/features", endpoint="features", view_func=features_page, methods=["GET", "POST"])


# ---------- 기록장 공통 ----------

def employees_for_select(db):
    return db.execute("SELECT id, name, dept, position, leave_date FROM employees "
                      "ORDER BY COALESCE(leave_date, '') != '', name").fetchall()


def record_dict(r, names=None):
    d = dict(r)
    try:
        d.update({k: v for k, v in json.loads(r["data"] or "{}").items() if k not in d})
    except (TypeError, ValueError):
        pass
    d["employee"] = d.get("employee_id")
    return d


def lookups(db):
    emps = {r["id"]: r["name"] for r in db.execute("SELECT id, name FROM employees")}
    clients = {r["id"]: r["name"] for r in db.execute("SELECT id, name FROM clients")}
    assets = {r["id"]: r["title"] for r in db.execute("SELECT id, title FROM gw_records WHERE kind = 'asset'")}
    return {"employee": emps, "client": clients, "asset": assets}


def show_value(rec, key, ftype, lk):
    v = rec.get("employee_id") if key == "employee" else rec.get(key)
    if v in (None, ""):
        return ""
    if ftype in ("employee", "client", "asset"):
        try:
            return lk[ftype].get(int(v), "")
        except (TypeError, ValueError):
            return ""
    if ftype == "money":
        try:
            return f"{int(round(float(v))):,}"
        except (TypeError, ValueError):
            return v
    if ftype == "number":
        try:
            return f"{float(v):g}"
        except (TypeError, ValueError):
            return v
    if ftype == "multi":
        return ", ".join(v) if isinstance(v, list) else v
    if ftype == "check":
        return "✔" if v else ""
    return v


def query_records(db, kind, k, args):
    where, params = ["kind = ?"], [kind]
    fm = field_map(k)
    year = args.get("year", "")
    if re.match(r"^\d{4}$", year) and "d" in fm:
        where.append("substr(d, 1, 4) = ?")
        params.append(year)
    emp = args.get("emp", type=int)
    if emp:
        where.append("employee_id = ?")
        params.append(emp)
    for f in k.get("filters", []):
        v = args.get(f, "")
        if v:
            if f in COLS:
                where.append(f"{f} = ?")
            else:
                where.append(f"json_extract(data, '$.{f}') = ?")
            params.append(v)
    q = (args.get("q") or "").strip()
    if q:
        where.append("(title LIKE ? OR data LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    return db.execute(f"SELECT * FROM gw_records WHERE {' AND '.join(where)} ORDER BY {k['order']}", params).fetchall()


def check_feature(k):
    if not on(k["feature"]):
        flash(f"'{FEATURES[k['feature']][0]}' 기능이 꺼져 있습니다. 쓰려면 여기서 켜 주세요.", "error")
        return redirect(url_for("gw.features"))
    return None


@bp.route("/r/<kind>")
def records(kind):
    k = kind_or_404(kind)
    stop = check_feature(k)
    if stop:
        return stop
    db = get_db()
    rows = query_records(db, kind, k, request.args)
    lk = lookups(db)
    fm = field_map(k)
    recs = [record_dict(r) for r in rows]
    nfiles = {r["record_id"]: r["n"] for r in db.execute(
        "SELECT record_id, COUNT(*) n FROM gw_files WHERE record_id IN (SELECT id FROM gw_records WHERE kind = ?) "
        "GROUP BY record_id", (kind,))} if k.get("files") else {}
    cols = [(c, ("파일" if c == "_files" else fm[c][1].split(" (")[0]), (fm[c][2] if c in fm else "files")) for c in k["list"]]
    table = [{"id": r["id"], "rec": r, "cells": [
        (nfiles.get(r["id"], 0) if c == "_files" else show_value(r, c, t, lk), t) for c, _, t in cols]} for r in recs]
    total = sum(float(r.get(k["sum"]) or 0) for r in recs) if k.get("sum") else None
    siblings = [(kk, v["label"]) for kk, v in KINDS.items() if v["tab"] == k["tab"] and on(v["feature"])]
    years = sorted({(r["d"] or "")[:4] for r in db.execute("SELECT d FROM gw_records WHERE kind = ?", (kind,))
                    if (r["d"] or "")[:4].isdigit()}, reverse=True)
    extra = []
    if kind == "contact" and request.args.get("clients"):
        q = (request.args.get("q") or "").strip()
        for c in db.execute("SELECT * FROM clients ORDER BY name"):
            text = " ".join(str(c[x] or "") for x in ("name", "contact", "phone", "mobile", "email"))
            if not q or q in text:
                extra.append(c)
    board = None
    if k.get("board") and request.args.get("view", "board") == "board":
        board = [(s, [t for t in table if (t["rec"].get("status") or "할 일") == s]) for s in fm["status"][3]]
    filters = [(f, fm[f][1], fm[f][3]) for f in k.get("filters", [])]
    return render_template("gw_list.html", kind=kind, k=k, cols=cols, table=table, total=total, siblings=siblings,
                           tab_label=TAB_LABELS.get(k["tab"], k["label"]), years=years, filters=filters,
                           emps=employees_for_select(db), extra=extra, board=board,
                           has_emp="employee" in fm, today=dt.date.today().isoformat())


def _parse_form(k, form):
    """입력 창 → (열 값, data JSON 값)"""
    cols, data = {"employee_id": None}, {}
    for key, label, ftype, opts in k["fields"]:
        if ftype == "multi":
            v = [o for o in opts if o in form.getlist(key)]
        elif ftype == "check":
            v = 1 if form.get(key) else 0
        else:
            v = (form.get(key) or "").strip()
            if ftype in ("money", "number") and v:
                try:
                    v = float(v.replace(",", ""))
                except ValueError:
                    raise ValueError(f"{label}: 숫자로 적어 주세요.")
            elif ftype == "date" and v:
                try:
                    dt.date.fromisoformat(v)
                except ValueError:
                    raise ValueError(f"{label}: 날짜가 올바르지 않습니다.")
            elif ftype in ("employee", "client", "asset"):
                v = int(v) if v.isdigit() else None
        if key == "employee":
            cols["employee_id"] = v
        elif key in COLS:
            cols[key] = (v if v != "" else None) if key == "amount" else (v or "")
        else:
            data[key] = v
    return cols, data


def save_record(db, kind, cols, data, rid=None):
    """기록 하나 저장. 새로 만들면 번호를 돌려준다."""
    names = ["employee_id"] + [c for c in ("d", "d2", "title", "status", "amount") if c in cols]
    vals = [cols.get(c) for c in names]
    if rid:
        db.execute(f"UPDATE gw_records SET {', '.join(n + ' = ?' for n in names)}, data = ?, "
                   "updated_at = datetime('now', 'localtime') WHERE id = ? AND kind = ?",
                   vals + [json.dumps(data, ensure_ascii=False), rid, kind])
        return rid
    cur = db.execute(f"INSERT INTO gw_records (kind, {', '.join(names)}, data) VALUES (?, {', '.join('?' * len(names))}, ?)",
                     [kind] + vals + [json.dumps(data, ensure_ascii=False)])
    return cur.lastrowid


def add_files(db, rid, files, new_version=False):
    """올린 파일 붙이기. 판 관리를 켜고 같은 이름이 있으면 판 번호를 올린다."""
    n = 0
    for fs in files:
        if not fs or not fs.filename:
            continue
        blob = fs.read()
        if not blob:
            continue
        name = os.path.basename(fs.filename)
        ver = 1
        if new_version:
            last = db.execute("SELECT MAX(version) FROM gw_files WHERE record_id = ?", (rid,)).fetchone()[0]
            ver = (last or 0) + 1
        db.execute("INSERT INTO gw_files (record_id, filename, mime, data, version) VALUES (?, ?, ?, ?, ?)",
                   (rid, name, fs.mimetype or "application/octet-stream", blob, ver))
        n += 1
    return n


HOOKS = {}  # 저장한 뒤 할 일 (kind → 함수(db, rid, cols, data, old))


@bp.route("/r/<kind>/new", methods=["GET", "POST"])
@bp.route("/r/<kind>/<int:rid>", methods=["GET", "POST"])
def record_form(kind, rid=None):
    k = kind_or_404(kind)
    stop = check_feature(k)
    if stop:
        return stop
    db = get_db()
    old = None
    if rid:
        old = db.execute("SELECT * FROM gw_records WHERE id = ? AND kind = ?", (rid, kind)).fetchone()
        if old is None:
            abort(404)
    popup = bool(request.values.get("popup"))
    if request.method == "POST":
        try:
            cols, data = _parse_form(k, request.form)
        except ValueError as exc:
            flash(str(exc), "error")
            rec = {**{f[0]: request.form.get(f[0], "") for f in k["fields"]}}
            return _render_form(db, kind, k, rec, rid, popup)
        new_rid = save_record(db, kind, cols, data, rid)
        if k.get("files"):
            add_files(db, new_rid, request.files.getlist("files"), new_version=on("doc_versions"))
        if kind in HOOKS:
            HOOKS[kind](db, new_rid, cols, data, record_dict(old) if old else None)
        db.commit()
        if popup:
            return render_template("popup_done.html", print_url="")
        flash(f"{k['label']}을(를) 저장했습니다.")
        return redirect(url_for("gw.records", kind=kind))
    rec = record_dict(old) if old else {}
    if not rid:  # 새 기록: 날짜는 오늘, 선택 칸은 주소에 넘어온 값 (예: ?employee=3)
        for key, _, ftype, opts in k["fields"]:
            if request.args.get(key):
                rec[key] = request.args.get(key)
            elif key == "d" and ftype == "date":
                rec[key] = dt.date.today().isoformat()
        if rec.get("employee"):
            rec["employee_id"] = int(rec["employee"]) if str(rec["employee"]).isdigit() else None
    return _render_form(db, kind, k, rec, rid, popup)


def _render_form(db, kind, k, rec, rid, popup):
    files = db.execute("SELECT id, filename, version, uploaded_at, length(data) size FROM gw_files WHERE record_id = ? "
                       "ORDER BY version DESC, id DESC", (rid,)).fetchall() if rid and k.get("files") else []
    opts = {"employee": employees_for_select(db),
            "client": db.execute("SELECT id, name FROM clients ORDER BY name").fetchall(),
            "asset": db.execute("SELECT id, title, data FROM gw_records WHERE kind = 'asset' ORDER BY title").fetchall()}
    repairs = []
    if kind == "asset" and rid:
        repairs = [record_dict(r) for r in db.execute(
            "SELECT * FROM gw_records WHERE kind = 'repair' AND json_extract(data, '$.asset') = ? ORDER BY d DESC", (rid,))]
    return render_template("gw_form.html", kind=kind, k=k, rec=rec, rid=rid, popup=popup, files=files, opts=opts,
                           versions=on("doc_versions"), repairs=repairs)


@bp.route("/r/<kind>/delete", methods=["POST"])
def records_delete(kind):
    kind_or_404(kind)
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if ids:
        n = db.execute(f"DELETE FROM gw_records WHERE kind = ? AND id IN ({','.join('?' * len(ids))})", [kind] + ids).rowcount
        db.commit()
        flash(f"{n}건을 지웠습니다.")
    if request.form.get("popup"):
        return render_template("popup_done.html", print_url="")
    return redirect(request.form.get("next") or url_for("gw.records", kind=kind))


@bp.route("/file/<int:fid>")
def file(fid):
    f = get_db().execute("SELECT filename, mime, data FROM gw_files WHERE id = ?", (fid,)).fetchone()
    if f is None:
        abort(404)
    inline = f["mime"].startswith("image/") or f["mime"] == "application/pdf"
    disp = "inline" if inline and not request.args.get("download") else "attachment"
    return Response(f["data"], mimetype=f["mime"],
                    headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(f['filename'])}"})


@bp.route("/file/<int:fid>/delete", methods=["POST"])
def file_delete(fid):
    db = get_db()
    db.execute("DELETE FROM gw_files WHERE id = ?", (fid,))
    db.commit()
    return redirect(request.referrer or url_for("gw.calendar"))


@bp.route("/r/<kind>/xlsx")
def records_xlsx(kind):
    """지금 목록(찾기·거르기 그대로)을 엑셀로"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    k = kind_or_404(kind)
    db = get_db()
    lk = lookups(db)
    wb = Workbook()
    ws = wb.active
    ws.title = k["label"][:30]
    fields = [f for f in k["fields"]]
    ws.append([f[1] for f in fields])
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="EEF2F6")
    for r in query_records(db, kind, k, request.args):
        rec = record_dict(r)
        row = []
        for key, _, ftype, _ in fields:
            v = show_value(rec, key, ftype, lk)
            if ftype in ("money", "number") and rec.get(key) not in (None, ""):
                v = rec.get(key)
            row.append(v)
        ws.append(row)
    for i, f in enumerate(fields, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = 30 if f[2] == "textarea" else 14
    buf = io.BytesIO()
    wb.save(buf)
    name = f"{k['label']}_{dt.date.today():%Y%m%d}.xlsx"
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@bp.route("/r/approval/<int:rid>/print")
def approval_print(rid):
    db = get_db()
    r = db.execute("SELECT * FROM gw_records WHERE id = ? AND kind = 'approval'", (rid,)).fetchone()
    if r is None:
        abort(404)
    rec = record_dict(r)
    lk = lookups(db)
    line = [s.strip() for s in (rec.get("line") or "").split(",") if s.strip()]
    signed = [s.strip() for s in (rec.get("signed") or "").split(",") if s.strip()]
    boxes = []
    for who in line:
        mark = next((s for s in signed if s.split("(")[0].strip() == who), None)
        boxes.append({"who": who, "mark": mark})
    from .views import _stamp_path
    return render_template("gw_approval_print.html", rec=rec, boxes=boxes, co=get_settings(db),
                           drafter=lk["employee"].get(rec.get("employee_id"), ""),
                           has_stamp=os.path.exists(_stamp_path()))


# ---------- 달력 ----------

def month_arg():
    m = request.args.get("month", "")
    if re.match(r"^\d{4}-\d{2}$", m):
        return int(m[:4]), int(m[5:])
    t = dt.date.today()
    return t.year, t.month


def birthday_in_year(emp, year):
    from .erp import _lunar_to_solar, birth_of
    b = birth_of(emp)
    if not b:
        return None
    _, mo, d = b
    if emp["lunar"]:
        return _lunar_to_solar(year, mo, d)
    try:
        return dt.date(year, mo, d)
    except ValueError:
        return dt.date(year, mo, 28)


def calendar_items(db, first, last, feat):
    """날짜 → [(종류, 글자, 링크)]"""
    items = {}

    def add(day, cls, text, link=None):
        if first <= day <= last:
            items.setdefault(day, []).append((cls, text, link))

    emps = db.execute("SELECT * FROM employees WHERE COALESCE(leave_date, '') = ''").fetchall()
    if feat["calendar"]:
        for e in emps:
            for y in {first.year, last.year}:
                b = birthday_in_year(e, y)
                if b:
                    add(b, "bday", f"🎂 {e['name']}" + (" (음력)" if e["lunar"] else ""))
                try:
                    h = dt.date.fromisoformat(e["hire_date"] or "")
                except ValueError:
                    continue
                if y > h.year:
                    try:
                        ann = h.replace(year=y)
                    except ValueError:
                        ann = dt.date(y, 2, 28)
                    add(ann, "anniv", f"🎉 {e['name']} 입사 {y - h.year}주년")
        for a in db.execute("SELECT a.*, e.name FROM attendance a JOIN employees e ON e.id = a.employee_id "
                            "WHERE a.d BETWEEN ? AND ? AND COALESCE(a.status, '') != '반려'",
                            (first.isoformat(), last.isoformat())):
            if a["kind"] in LEAVE_DAYS or a["kind"] in OTHER_LEAVE or a["kind"] in TRIP_KINDS:
                pend = " (신청)" if a["status"] == "신청" else ""
                add(dt.date.fromisoformat(a["d"]), "leave" if a["kind"] not in TRIP_KINDS else "trip",
                    f"{a['name']} {a['kind']}{pend}", url_for("hr.attendance", month=a["d"][:7]))
    for kind, flag, cls in (("event", "shared_cal", "event"), ("booking", "booking", "booking")):
        if not feat[flag]:
            continue
        for r in db.execute("SELECT * FROM gw_records WHERE kind = ? AND d <= ? AND (COALESCE(NULLIF(d2, ''), d) >= ?)",
                            (kind, last.isoformat(), first.isoformat())):
            rec = record_dict(r)
            try:
                s = dt.date.fromisoformat(r["d"])
                e = dt.date.fromisoformat(r["d2"]) if r["d2"] else s
            except ValueError:
                continue
            text = r["title"] if kind == "event" else f"{rec.get('t1') or ''} {r['status']} {r['title']}".strip()
            day = max(s, first)
            while day <= min(e, last):
                add(day, cls, text, url_for("gw.record_form", kind=kind, rid=r["id"]))
                day += dt.timedelta(days=1)
    return items


@bp.route("/calendar")
def calendar():
    feat = features()
    if not (feat["calendar"] or feat["shared_cal"] or feat["booking"]):
        flash("달력 기능이 꺼져 있습니다.", "error")
        return redirect(url_for("gw.features"))
    import calendar as cal
    y, m = month_arg()
    first = dt.date(y, m, 1)
    last = dt.date(y, m, cal.monthrange(y, m)[1])
    grid_start = first - dt.timedelta(days=first.weekday() + 1 if first.weekday() != 6 else 0)  # 일요일부터
    weeks, day = [], grid_start
    while day <= last or len(weeks) < 5:
        weeks.append([day + dt.timedelta(days=i) for i in range(7)])
        day += dt.timedelta(days=7)
        if day > last and len(weeks) >= 5:
            break
    db = get_db()
    items = calendar_items(db, weeks[0][0], weeks[-1][-1], feat)
    prev_m = (first - dt.timedelta(days=1)).strftime("%Y-%m")
    next_m = (last + dt.timedelta(days=1)).strftime("%Y-%m")
    return render_template("gw_calendar.html", weeks=weeks, items=items, first=first, prev_m=prev_m, next_m=next_m,
                           today=dt.date.today(), holidays=HOLIDAYS)


# 쉬는 날(양력 고정). 설·추석·대체공휴일은 해마다 달라 달력에 따로 적는다.
HOLIDAYS = {(1, 1): "신정", (3, 1): "삼일절", (5, 5): "어린이날", (6, 6): "현충일", (8, 15): "광복절",
            (10, 3): "개천절", (10, 9): "한글날", (12, 25): "성탄절"}

# 근태 종류 (hr.py 에서도 씀)
LEAVE_DAYS = {"연차": 1, "반차": 0.5, "반반차": 0.25}          # 연차에서 빠지는 것
OTHER_LEAVE = ["경조휴가", "병가", "공가", "여름휴가", "기타휴가"]  # 연차가 아닌 휴가 (날짜만 기록)
LATE_KINDS = ["지각", "조퇴", "외출", "결근"]                      # 분 (결근은 일)
OT_KINDS = ["연장근무", "야간근무", "휴일근무"]                       # 시간
TRIP_KINDS = ["외근", "출장"]
