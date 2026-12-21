"""세무사 '개인별 급여명세서' 엑셀과 같은 모양의 가짜 파일 (이름·금액은 지어낸 것)."""
import io

import openpyxl


def _block(ws, top, code, name, dept, hire, earn, ded, shift=0, rename=None):
    rename = rename or {}
    c = lambda col: openpyxl.utils.get_column_letter(openpyxl.utils.column_index_from_string(col) + shift)  # noqa: E731
    ws[f"E{top}"] = "2026년 11월분 급상여명세서"
    ws[f"C{top + 1}"] = "회사명 :  (주)테스트"
    ws[f"L{top + 2}"] = "지 급 일 :"
    ws[f"P{top + 2}"] = "2026-11-30"
    ws[f"B{top + 4}"], ws[f"D{top + 4}"] = "사원코드 :", code
    ws[f"G{top + 4}"], ws[f"I{top + 4}"] = "사 원 명 :", name
    ws[f"K{top + 4}"], ws[f"O{top + 4}"] = "입 사 일 :", hire
    ws[f"B{top + 5}"] = "부    서 :"
    if dept:
        ws[f"D{top + 5}"] = dept
    ws[f"G{top + 5}"], ws[f"K{top + 5}"] = "직    위 :", "호    봉 :"
    r = top + 6
    ws[f"B{r}"], ws[f"{c('F')}{r}"], ws[f"H{r}"], ws[f"{c('M')}{r}"] = "지  급  내  역", "지  급  액", "공  제  내  역", "공  제  액"
    earn_names = ["기본급", "상여", "직책수당", "월차수당", "식대", "자가운전보조금", "연장근로수당", "기타수당"]
    ded_names = ["국민연금", "건강보험", "장기요양보험", "고용보험", "고용보험정산", "선지급금", "학자금공제", "소득세", "지방소득세", "농특세"]
    for i in range(10):
        rr = r + 1 + i
        if i < len(earn_names):
            ws[f"B{rr}"] = rename.get(earn_names[i], earn_names[i])
            if earn_names[i] in earn:
                ws[f"{c('F')}{rr}"] = f"{earn[earn_names[i]]:,}"
        ws[f"H{rr}"] = rename.get(ded_names[i], ded_names[i])
        if ded_names[i] in ded:
            ws[f"{c('M')}{rr}"] = f"{ded[ded_names[i]]:,}"
    g, d = sum(earn.values()), sum(ded.values())
    ws[f"B{top + 27}"], ws[f"{c('F')}{top + 27}"] = "지  급  액  계", f"{g:,}"
    ws[f"H{top + 27}"], ws[f"{c('M')}{top + 27}"] = "공  제  액  계", f"{d:,}"
    ws[f"B{top + 28}"], ws[f"H{top + 28}"] = "차 인 지 급 액", f"{g - d:,}"
    ws[f"B{top + 30}"] = "귀하의 노고에 감사드립니다."


def make_payroll_xlsx(shift=0, rename=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    _block(ws, 2, "2", "가나다", "영업부", "2014-11-01",
           {"기본급": 3000000, "직책수당": 200000}, {"국민연금": 100000, "건강보험": 80000, "소득세": 40000, "지방소득세": 4000},
           shift, rename)
    _block(ws, 37, "10", "마바사", "", "2020-03-02",
           {"기본급": 2500000}, {"건강보험": 90000, "고용보험정산": -10000, "소득세": 30000, "지방소득세": 3000}, shift, rename)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
