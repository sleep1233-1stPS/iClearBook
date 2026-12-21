"""홈택스 「전자세금계산서 일괄발급」 엑셀 업로드 파일 만들기.

홈택스 양식 「세금계산서등록양식(일반)」의 '엑셀업로드양식' 시트 모양을 따른다:
6행 머리글, 7행부터 자료, A~BG 59칸, 값은 모두 글자. 한 파일 최대 100건, 한 건에 품목 최대 4줄.
홈택스 → 전자(세금)계산서 → 발급 → 일괄발급 → 엑셀 파일 선택 → 인증서 서명으로 한 번에 발급.
"""
import io

from openpyxl import Workbook
from openpyxl.styles import Font

MAX_ROWS = 100

HEADERS = (
    ["전자(세금)계산서 종류\n(01:일반, 02:영세율)", "작성일자", "공급자 등록번호\n(\"-\" 없이 입력)", "공급자\n 종사업장번호",
     "공급자 상호", "공급자 성명", "공급자 사업장주소", "공급자 업태", "공급자 종목", "공급자 이메일",
     "공급받는자 등록번호\n(\"-\" 없이 입력)", "공급받는자 \n종사업장번호", "공급받는자 상호", "공급받는자 성명",
     "공급받는자 사업장주소", "공급받는자 업태", "공급받는자 종목", "공급받는자 이메일1", "공급받는자 이메일2",
     "공급가액\n합계", "세액\n합계", "비고"]
    + [h for i in range(1, 5) for h in (f"일자{i}\n(2자리, 작성년월 제외)", f"품목{i}", f"규격{i}", f"수량{i}",
                                        f"단가{i}", f"공급가액{i}", f"세액{i}", f"품목비고{i}")]
    + ["현금", "수표", "어음", "외상미수금", "영수(01),\n청구(02)"]
)
assert len(HEADERS) == 59


def _digits(v):
    return "".join(ch for ch in str(v or "") if ch.isdigit())


def _cut(text, max_bytes):
    """홈택스 칸 길이(바이트, 한글 2~3바이트)를 넘지 않게 자른다."""
    text = str(text or "").strip()
    while len(text.encode("cp949", errors="replace")) > max_bytes:
        text = text[:-1]
    return text


def problems(d):
    """올리기 전에 홈택스에서 막힐 것들."""
    out = []
    if len(_digits(d.get("biz_no"))) != 10:
        out.append("사업자번호 없음")
    if not d.get("vat"):
        out.append("부가세 없음")
    return out


def row(d, co, c):
    """명세서 한 건(d: docs.month_docs 항목) → 59칸. c: 거래처 (주소·업태·종목·메일)."""
    date = _digits(d["date"])[:8]
    supply, vat = int(round(d["supply"] or 0)), int(round(d["vat"] or 0))
    r = ["01", date, _digits(co.get("company_biz_no")), "", _cut(co.get("company_name"), 70),
         _cut(co.get("company_ceo"), 30), _cut(co.get("company_address"), 150), _cut(co.get("company_biz_type"), 40),
         _cut(co.get("company_biz_item"), 40), _cut(co.get("company_email"), 40),
         _digits(d.get("biz_no")), "", _cut(d["client"], 70), _cut(d.get("ceo"), 30),
         _cut(c["address"] if c else "", 150), _cut(c["biz_type"] if c else "", 40), _cut(c["biz_item"] if c else "", 40),
         _cut(d.get("email"), 40), "", str(supply), str(vat), ""]
    r += [date[6:8], _cut(d["item"], 100), "", "", "", str(supply), str(vat), ""]
    r += [""] * 8 * 3
    r += ["", "", "", "", "02"]  # 청구
    return r


def build(items, co, clients):
    """items: 발급할 명세서들, clients: {client_id: 거래처 행}. → xlsx bytes"""
    wb = Workbook()
    ws = wb.active
    ws.title = "엑셀업로드양식"
    ws["A1"] = "iClearBook에서 만든 홈택스 전자세금계산서 일괄발급 파일 (6행 머리글, 7행부터 자료)"
    ws["A1"].font = Font(bold=True)
    for k, h in enumerate(HEADERS, 1):
        ws.cell(6, k, h).font = Font(bold=True)
    for i, d in enumerate(items):
        for k, v in enumerate(row(d, co, clients.get(d["client_id"])), 1):
            cell = ws.cell(7 + i, k, v)
            cell.number_format = "@"
    for col in ("B", "C", "K", "M", "X"):
        ws.column_dimensions[col].width = 16
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
