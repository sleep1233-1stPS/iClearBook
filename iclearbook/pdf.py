"""거래명세서 PDF (메일 첨부용). 화면 인쇄 양식과 같은 모양을 reportlab으로 그린다."""
import io
import os

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .statements import line_amount

GREEN = HexColor("#0b5a1e")
LIGHT = HexColor("#d6efd6")
ROWS = 30

FONT_CANDIDATES = [
    os.path.join(os.path.dirname(__file__), "fonts", "font.ttf"),  # 직접 넣은 글꼴
    r"C:\Windows\Fonts\malgun.ttf",                                 # 윈도우 맑은 고딕
    r"C:\Windows\Fonts\gulim.ttc",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]
_font = None


def font_name():
    global _font
    if _font:
        return _font
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("KR", path, subfontIndex=0))
                _font = "KR"
                return _font
            except Exception:  # 읽을 수 없는 글꼴이면 다음 후보
                continue
    pdfmetrics.registerFont(UnicodeCIDFont("HYGothic-Medium"))  # 글꼴 파일이 없을 때의 기본 한글 글꼴
    _font = "HYGothic-Medium"
    return _font


def _fmt(n):
    return f"{int(round(n or 0)):,}"


def _qty(q):
    return "" if q is None else f"{q:g}"


def _fit(c, text, width, size):
    text = text or ""
    while text and c.stringWidth(text, font_name(), size) > width:
        text = text[:-1]
    return text


def bank_lines(co):
    """명세서 하단 안내: 1줄 세금계산서 계좌, 2줄 현금결제 계좌 (예전 한 칸짜리 안내도 읽는다)"""
    lines = [co.get("company_bank_tax", "").strip(), co.get("company_bank_cash", "").strip()]
    if any(lines):
        return [l for l in lines if l]
    return [l for l in (co.get("company_bank_note") or "").splitlines() if l.strip()]


def render_statement(st, lines, t, co, stamp_path=None, balances=None):
    """PDF 바이트를 돌려준다. balances: {'prev','received','balance'} 또는 None"""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"거래명세서_{st['client_name']}_{st['period_start'][:7]}")
    f = font_name()
    W, H = A4
    left, width = 12 * mm, W - 24 * mm
    pages = [lines[i:i + ROWS] for i in range(0, max(len(lines), 1), ROWS)] or [[]]
    rh = 7 * mm

    def cell(x, y, w, h, text="", align="left", fill=None, size=8.5, color=None):
        if fill:
            c.setFillColor(fill)
            c.rect(x, y, w, h, stroke=0, fill=1)
        c.setStrokeColor(GREEN)
        c.rect(x, y, w, h, stroke=1, fill=0)
        c.setFillColor(color or HexColor("#000000"))
        c.setFont(f, size)
        text = _fit(c, str(text), w - 3 * mm, size)
        ty = y + (h - size * 0.8) / 2
        if align == "right":
            c.drawRightString(x + w - 1.5 * mm, ty, text)
        elif align == "center":
            c.drawCentredString(x + w / 2, ty, text)
        else:
            c.drawString(x + 1.5 * mm, ty, text)

    for pno, page in enumerate(pages, start=1):
        y = H - 20 * mm
        c.setFillColor(GREEN)
        c.setFont(f, 20)
        c.drawCentredString(W / 2, y, "거 래 명 세 서")
        c.setStrokeColor(GREEN)
        c.line(W / 2 - 45 * mm, y - 3 * mm, W / 2 + 45 * mm, y - 3 * mm)
        c.line(W / 2 - 45 * mm, y - 4 * mm, W / 2 + 45 * mm, y - 4 * mm)
        y -= 11 * mm
        c.setFillColor(HexColor("#000000"))
        c.setFont(f, 8.5)
        c.drawString(left, y, f"기간범위 : {st['period_start']} 부터 {st['period_end']} 까지")
        c.drawRightString(left + width, y, f"Page: {pno}/{len(pages)}")
        y -= 2 * mm

        # 공급자 / 공급받는자
        half = width / 2
        side, lab = 6 * mm, 16 * mm
        for i, (who, info) in enumerate((
            ("공급자", (co.get("company_biz_no", ""), co.get("company_name", ""), co.get("company_phone", ""),
                       co.get("company_ceo", ""), co.get("company_address", ""))),
            ("공급받는자", (st["biz_no"], st["client_name"], st["phone"], st["ceo"], st["address"])),
        )):
            x0 = left + i * half
            top = y - 4 * rh
            cell(x0, top, side, 4 * rh)
            c.setFillColor(GREEN)
            c.setFont(f, 8)
            for k, ch in enumerate(who):
                c.drawCentredString(x0 + side / 2, y - (k + 1) * (4 * rh) / (len(who) + 1) - 1, ch)
            biz, name, phone, ceo, addr = info
            rest = half - side - lab
            x1 = x0 + side
            cell(x1, y - rh, lab, rh, "사업번호", "center", color=GREEN)
            cell(x1 + lab, y - rh, rest, rh, biz)
            cell(x1, y - 2 * rh, lab, rh, "상 호", "center", color=GREEN)
            cell(x1 + lab, y - 2 * rh, rest, rh, name)
            cell(x1, y - 3 * rh, lab, rh, "전화번호", "center", color=GREEN)
            cell(x1 + lab, y - 3 * rh, rest / 2 - lab / 2, rh, phone)
            cell(x1 + lab + rest / 2 - lab / 2, y - 3 * rh, lab, rh, "대표자", "center", color=GREEN)
            cell(x1 + lab + rest / 2 + lab / 2, y - 3 * rh, rest / 2 - lab / 2, rh, ceo)
            cell(x1, y - 4 * rh, lab, rh, "주 소", "center", color=GREEN)
            cell(x1 + lab, y - 4 * rh, rest, rh, addr, size=7.5)
            if i == 0 and stamp_path and os.path.exists(stamp_path):
                c.drawImage(stamp_path, x1 + lab + rest - 20 * mm, y - 2 * rh - 5 * mm, 18 * mm, 18 * mm,
                            mask="auto", preserveAspectRatio=True)
        y -= 4 * rh + 4 * mm  # 공급자 칸과 품목 칸 사이를 띄운다

        # 품목: 금액은 1억 단위까지면 충분 → 품명·규격을 넓게
        cols = [15, 48, 60, 10, 13, 17]
        cols = [v * mm for v in cols] + [width - sum(v * mm for v in cols)]
        heads = ["전표일자", "품 명 / 규 격", "", "단 위", "수 량", "단 가", "금 액"]
        x = left
        cell(x, y - rh, cols[0], rh, heads[0], "center", LIGHT, color=GREEN)
        cell(x + cols[0], y - rh, cols[1] + cols[2], rh, heads[1], "center", LIGHT, color=GREEN)
        x = left + cols[0] + cols[1] + cols[2]
        for w, h in zip(cols[3:], heads[3:]):
            cell(x, y - rh, w, rh, h, "center", LIGHT, color=GREEN)
            x += w
        y -= rh
        date = (st["issue_date"] or "")[2:]
        for i in range(ROWS):
            l = page[i] if i < len(page) else None
            vals = ([date, l["item_name"], l["spec"], l["unit"], _qty(l["qty"]), _fmt(l["unit_price"]),
                     _fmt(line_amount(l["qty"], l["unit_price"]))] if l else [""] * 7)
            aligns = ["center", "left", "left", "center", "right", "right", "right"]
            x = left
            for w, v, a in zip(cols, vals, aligns):
                cell(x, y - rh * 0.9, w, rh * 0.9, v, a, size=8)
                x += w
            y -= rh * 0.9

        if pno == len(pages):
            w8 = width / 8
            b = balances or {}
            row1 = [("공급가", True), (_fmt(t["supply"]), False), ("부가세", True), (_fmt(t["vat"]), False),
                    ("합 계", True), (_fmt(t["total"]), False), ("인수자", True), ("(인)", False)]
            row2 = [("전미수", True), (_fmt(b["prev"]) if balances else "", False), ("수금액", True),
                    (_fmt(b["received"]) if balances else "", False), ("미수잔액", True),
                    (_fmt(b["balance"]) if balances else "", False), ("", True), ("", False)]
            for row in (row1, row2):
                for k, (v, is_lab) in enumerate(row):
                    cell(left + k * w8, y - rh, w8, rh, v, "center" if is_lab else "right",
                         LIGHT if is_lab else None, color=GREEN if is_lab else None)
                y -= rh
            c.setFillColor(HexColor("#000000"))
            c.setFont(f, 8)
            note_y = y - 4 * mm
            for k, line in enumerate(bank_lines(co)):
                c.drawString(left, note_y - k * 4 * mm, line)
            c.drawCentredString(W / 2 + 15 * mm, note_y, f"수량합계 : {_qty(t['qty_sum'])}")
            c.drawRightString(left + width, note_y, co.get("company_name", ""))
        c.showPage()
    c.save()
    return buf.getvalue()


IMAGE_FORMATS = {"png": ("png", "image/png"), "jpg": ("jpg", "image/jpeg")}


def to_images(pdf_bytes, fmt="png", dpi=150):
    """PDF → 쪽마다 그림 파일(bytes). PDF 뷰어 없이 휴대폰·PC 어디서나 바로 보이게. pymupdf 가 없으면 None."""
    try:
        import pymupdf
    except ImportError:
        try:
            import fitz as pymupdf
        except ImportError:
            return None
    ext, _ = IMAGE_FORMATS.get(fmt, IMAGE_FORMATS["png"])
    out = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            out.append(pix.tobytes("jpeg", jpg_quality=88) if ext == "jpg" else pix.tobytes("png"))
    return out


def statement_xlsx(st, lines, t, co, balances=None):
    """거래명세서를 엑셀(.xlsx)로: 엑셀로 달라는 업체용. 숫자 칸은 숫자 그대로 넣어 합계·복사가 되게."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "거래명세서"
    thin = Side(style="thin", color="1E6B3A")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    head = PatternFill("solid", fgColor="DCEFDC")
    bold = Font(bold=True)
    for col, w in zip("ABCDEFG", (11, 30, 30, 7, 10, 11, 14)):
        ws.column_dimensions[col].width = w

    ws.merge_cells("A1:G1")
    ws["A1"] = "거 래 명 세 서"
    ws["A1"].font = Font(bold=True, size=16, color="1E6B3A")
    ws["A1"].alignment = Alignment(horizontal="center")
    ws["A2"] = f"기간 : {st['period_start']} ~ {st['period_end']}"

    info = [("구분", "공급자", "공급받는자"),
            ("상호", co.get("company_name", ""), st["client_name"]),
            ("사업자번호", co.get("company_biz_no", ""), st["biz_no"]),
            ("대표자", co.get("company_ceo", ""), st["ceo"]),
            ("전화번호", co.get("company_phone", ""), st["phone"]),
            ("주소", co.get("company_address", ""), st["address"])]
    r = 4
    for k, (label, ours, theirs) in enumerate(info):
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=7)
        for col, v in ((1, label), (2, ours or ""), (3, theirs or "")):
            cl = ws.cell(r, col, v)
            if col == 1 or k == 0:
                cl.font, cl.fill = bold, head
        r += 1

    r += 1
    heads = ["전표일자", "품명", "규격", "단위", "수량", "단가", "금액"]
    for k, h in enumerate(heads, 1):
        cl = ws.cell(r, k, h)
        cl.font, cl.fill, cl.border = bold, head, box
        cl.alignment = Alignment(horizontal="center")
    first = r + 1
    date = st["issue_date"] or ""
    for l in lines:
        r += 1
        vals = [date, l["item_name"], l["spec"], l["unit"], l["qty"] or 0, l["unit_price"] or 0,
                line_amount(l["qty"], l["unit_price"])]
        for k, v in enumerate(vals, 1):
            cl = ws.cell(r, k, v)
            cl.border = box
            if k >= 5:
                cl.number_format = "#,##0.##" if k == 5 else "#,##0"
    r += 2
    rows = [("공급가", t["supply"]), ("부가세", t["vat"]), ("합계", t["total"])]
    if balances:
        rows += [("전미수", balances["prev"]), ("수금액", balances["received"]), ("미수잔액", balances["balance"])]
    for label, v in rows:
        ws.cell(r, 6, label).font = bold
        ws.cell(r, 6).fill = head
        cl = ws.cell(r, 7, v)
        cl.number_format = "#,##0"
        cl.font = bold
        r += 1
    r += 1
    for line in bank_lines(co):
        ws.cell(r, 1, line)
        r += 1
    ws.freeze_panes = ws.cell(first, 1)
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToHeight = 0
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
