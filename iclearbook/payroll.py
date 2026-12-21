"""세무사 사무실 급여명세서(개인별) 엑셀 읽기 → 직원별 급여명세서 그림 만들기.

세무사 양식은 달마다 항목 이름·위치가 조금씩 바뀌고 칸이 한 칸씩 밀리기도 해서,
칸 위치가 아니라 글자("사원명", "지급내역", "공제액계" …)를 찾아 그 오른쪽 숫자를 읽는다.
"""
import io
import re

from reportlab.lib.colors import HexColor
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from . import pdf as pdfmod


class PayrollError(Exception):
    pass


def norm(v):
    return re.sub(r"[\s:：]", "", str(v)) if v is not None else ""


def to_number(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        s = v.strip().replace(",", "").replace("원", "")
        if re.fullmatch(r"[-+]?\d+(\.\d+)?", s):
            return float(s) if "." in s else int(s)
    return None


def _text(v):
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


INFO_LABELS = {  # 화면에 쓸 이름: 엑셀에 나올 수 있는 글자들
    "code": ("사원코드", "사번", "사원번호"),
    "name": ("사원명", "성명", "이름", "사원이름"),
    "hire_date": ("입사일", "입사일자"),
    "dept": ("부서", "부서명"),
    "position": ("직위", "직급", "직책"),
    "pay_date": ("지급일", "지급일자"),
}
TOTAL_LABELS = {
    "gross": ("지급액계", "지급합계", "지급총액", "총지급액"),
    "deduction": ("공제액계", "공제합계", "공제총액", "총공제액"),
    "net": ("차인지급액", "실지급액", "실수령액", "차감지급액"),
}
ALL_LABELS = {lab for labs in list(INFO_LABELS.values()) + list(TOTAL_LABELS.values()) for lab in labs}


def _label_of(text, table):
    t = norm(text)
    for key, labs in table.items():
        if t in labs:
            return key
    return None


def _right_value(row, col, numeric=False):
    """같은 줄에서 col 오른쪽 첫 값 (다른 항목 이름이 먼저 나오면 없음)"""
    for c in sorted(k for k in row if k > col):
        v = row[c]
        if numeric:
            n = to_number(v)
            if n is not None:
                return n
            if isinstance(v, str) and norm(v):
                return None
        else:
            if norm(v) in ALL_LABELS or (isinstance(v, str) and v.rstrip().endswith((":", "："))):
                return None  # 다른 항목 이름 (예: "호    봉 :") → 이 칸은 비어 있음
            return _text(v)
    return None


def _rows_of(ws):
    rows = {}
    for r in ws.iter_rows():
        for c in r:
            if c.value is not None and (not isinstance(c.value, str) or c.value.strip()):
                rows.setdefault(c.row, {})[c.column] = c.value
    return rows


def _parse_block(rows, rnums):
    person = {"earnings": [], "deductions": [], "warnings": []}
    head_row = end_row = None
    split_col = None
    for r in rnums:
        row = rows[r]
        texts = {c: norm(v) for c, v in row.items() if isinstance(v, str)}
        for c, t in texts.items():
            key = _label_of(t, INFO_LABELS)
            if key and key not in person:
                val = _right_value(row, c)
                if val:
                    person[key] = val
            key = _label_of(t, TOTAL_LABELS)
            if key and key not in person:
                person[key] = _right_value(row, c, numeric=True)
                if key == "gross" and end_row is None:
                    end_row = r
        if head_row is None and any("지급내역" in t for t in texts.values()) and any("공제내역" in t for t in texts.values()):
            head_row = r
            split_col = min(c for c, t in texts.items() if "공제내역" in t)
    if head_row is not None:
        stop = end_row or (rnums[-1] + 1)
        for r in rnums:
            if r <= head_row or r >= stop:
                continue
            row = rows[r]
            label = None
            for c in sorted(row):
                v = row[c]
                n = to_number(v)
                if n is None and isinstance(v, str) and norm(v):
                    label = (c, v.strip())
                elif n is not None and label:
                    side = "deductions" if label[0] >= split_col else "earnings"
                    person[side].append((re.sub(r"\s+", " ", label[1]), n))
                    label = None
    eg, dd = sum(a for _, a in person["earnings"]), sum(a for _, a in person["deductions"])
    if person.get("gross") is None:
        person["gross"] = eg
    elif round(eg) != round(person["gross"]):
        person["warnings"].append(f"지급 항목 합 {eg:,.0f}원이 지급액계 {person['gross']:,.0f}원과 다릅니다")
    if person.get("deduction") is None:
        person["deduction"] = dd
    elif round(dd) != round(person["deduction"]):
        person["warnings"].append(f"공제 항목 합 {dd:,.0f}원이 공제액계 {person['deduction']:,.0f}원과 다릅니다")
    if person.get("net") is None:
        person["net"] = person["gross"] - person["deduction"]
    elif round(person["gross"] - person["deduction"]) != round(person["net"]):
        person["warnings"].append("지급액계 - 공제액계 가 차인지급액과 다릅니다")
    return person


def parse_xlsx(data):
    """엑셀 bytes → {"month": "YYYY-MM" 또는 "", "company": .., "people": [...]}"""
    import openpyxl
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise PayrollError(f"엑셀 파일을 열 수 없습니다 (.xlsx 만 됩니다): {exc}") from exc
    month, company, people = "", "", []
    for ws in wb.worksheets:
        rows = _rows_of(ws)
        if not rows:
            continue
        # 사람마다 '사원명' 칸이 하나씩 있다 → 그 줄 위쪽 제목부터 다음 사람 전까지가 한 사람
        name_rows = [r for r in sorted(rows) if any(_label_of(v, {"n": INFO_LABELS["name"]})
                                                    for v in rows[r].values() if isinstance(v, str))]
        titles = [r for r in sorted(rows) if any(isinstance(v, str) and "명세서" in v for v in rows[r].values())]
        for r in sorted(rows):
            for v in rows[r].values():
                if isinstance(v, str):
                    m = re.search(r"(\d{4})\s*년\s*(\d{1,2})\s*월", v)
                    if m and not month and "명세서" in v:
                        month = f"{m.group(1)}-{int(m.group(2)):02d}"
                    if not company and norm(v).startswith("회사명"):
                        company = re.sub(r"^\s*회\s*사\s*명\s*[:：]?\s*", "", v).strip()
        starts = []
        for nr in name_rows:
            before = [t for t in titles if t <= nr and (not starts or t > starts[-1])]
            starts.append(before[-1] if before else nr)
        all_rows = sorted(rows)
        for i, s in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else all_rows[-1] + 1
            block = [r for r in all_rows if s <= r < end]
            p = _parse_block(rows, block)
            if p.get("name"):
                people.append(p)
    if not people:
        raise PayrollError("급여명세서에서 '사원명' 칸을 찾지 못했습니다. 세무사 사무실의 '개인별 급여명세서' 엑셀이 맞는지 확인해 주세요.")
    return {"month": month, "company": company, "people": people}


# ---------- 그림 만들기 ----------

INK = HexColor("#1d2433")
HEAD = HexColor("#e6eef8")
LINE = HexColor("#9aa8b8")
ACCENT = HexColor("#1e3a5f")


def _won(n):
    return f"{int(round(n or 0)):,}"


def render_pdf(p, month, company):
    font = pdfmod.font_name()
    n_rows = max(len(p["earnings"]), len(p["deductions"]), 6)
    W = 170 * mm
    H = (118 + n_rows * 7.5) * mm
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"{month} 급여명세서 {p.get('name', '')}")
    x0, x1 = 10 * mm, W - 10 * mm
    y = H - 16 * mm
    y_txt, m_txt = (month.split("-") + [""])[:2] if month else ("", "")
    c.setFillColor(ACCENT)
    c.setFont(font, 17)
    title = f"{y_txt}년 {int(m_txt)}월분 급여명세서" if m_txt else "급여명세서"
    c.drawCentredString(W / 2, y, title)
    y -= 9 * mm
    c.setFillColor(INK)
    c.setFont(font, 9.5)
    c.drawString(x0, y, f"회사명: {company}")
    if p.get("pay_date"):
        c.drawRightString(x1, y, f"지급일: {p['pay_date']}")
    y -= 5 * mm

    def box(x, yy, w, h, text="", align="left", fill=None, size=9.5, bold_color=None):
        if fill is not None:
            c.setFillColor(fill)
            c.rect(x, yy - h, w, h, stroke=0, fill=1)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.rect(x, yy - h, w, h, stroke=1, fill=0)
        c.setFillColor(bold_color or INK)
        c.setFont(font, size)
        ty = yy - h / 2 - size * 0.35
        text = str(text or "")
        if align == "right":
            c.drawRightString(x + w - 2.5 * mm, ty, text)
        elif align == "center":
            c.drawCentredString(x + w / 2, ty, text)
        else:
            c.drawString(x + 2.5 * mm, ty, text)

    # 인적 사항
    rh = 8 * mm
    lw, vw = 20 * mm, (x1 - x0) / 2 - 20 * mm
    info = [("성명", p.get("name", "")), ("사원코드", p.get("code", "")), ("부서", p.get("dept", "")),
            ("직위", p.get("position", "")), ("입사일", p.get("hire_date", "")), ("귀속월", f"{y_txt}-{m_txt}" if m_txt else "")]
    for i in range(0, len(info), 2):
        for j, (k, v) in enumerate(info[i:i + 2]):
            x = x0 + j * (lw + vw)
            box(x, y, lw, rh, k, "center", HEAD)
            box(x + lw, y, vw, rh, v)
        y -= rh
    y -= 5 * mm

    # 지급 / 공제
    half = (x1 - x0) / 2
    nw, aw = half * 0.58, half * 0.42
    for j, t in enumerate(("지급 내역", "공제 내역")):
        box(x0 + j * half, y, nw, rh, t, "center", HEAD)
        box(x0 + j * half + nw, y, aw, rh, "금액", "center", HEAD)
    y -= rh
    ih = 7.5 * mm
    for i in range(n_rows):
        for j, items in enumerate((p["earnings"], p["deductions"])):
            name, amt = items[i] if i < len(items) else ("", None)
            box(x0 + j * half, y, nw, ih, name)
            box(x0 + j * half + nw, y, aw, ih, _won(amt) if amt is not None else "", "right")
        y -= ih
    for j, (t, v) in enumerate((("지급액 계", p["gross"]), ("공제액 계", p["deduction"]))):
        box(x0 + j * half, y, nw, rh, t, "center", HEAD)
        box(x0 + j * half + nw, y, aw, rh, _won(v), "right", size=10)
    y -= rh + 4 * mm
    box(x0, y, half, 11 * mm, "실 지급액 (차인지급액)", "center", ACCENT, size=11, bold_color=HexColor("#ffffff"))
    box(x0 + half, y, half, 11 * mm, _won(p["net"]) + " 원", "right", size=14, bold_color=ACCENT)
    y -= 11 * mm + 9 * mm
    c.setFillColor(INK)
    c.setFont(font, 10)
    c.drawCentredString(W / 2, y, "귀하의 노고에 감사드립니다.")
    c.showPage()
    c.save()
    return buf.getvalue()


def render_image(p, month, company):
    """(파일 데이터, mime, 확장자). pymupdf 가 없으면 PDF."""
    data = render_pdf(p, month, company)
    imgs = pdfmod.to_images(data, "png", dpi=170)
    if imgs:
        return imgs[0], "image/png", ".png"
    return data, "application/pdf", ".pdf"
