"""1단계 원본 대조(자동 부분): 우리 변환본(data/processed/NN.md)을 '공식 PDF본'과 비교한다. LLM 호출 0회.

  python -m eval.compare_official  → eval/outputs/parsing_check.xlsx 에 '공식 PDF 대조' 열 + '공식 PDF 대조 상세' 시트 추가

왜 공식 PDF인가: HWPX를 같은 코드로 다시 읽으면 변환 오류도 똑같이 따라온다. PDF본은 변환 코드와 독립된 원본이다.
방법(사람이 눈으로 확인할 후보를 뽑는 용도이지, 오류 판정이 아니다):
  ① 문단: 공백·기호를 뺀 글자열의 8글자 조각이 상대에 없으면 '차이 구간'으로 묶어 양쪽 원문을 나란히 적는다 (PDF에만 / 변환본에만)
  ② 숫자: 양쪽에서 숫자 토큰을 세어 개수가 다른 것
  ③ 표: PDF 표(PyMuPDF find_tables)의 칸 값이 가장 비슷한 변환본 표의 칸에 있는지
PDF 쪽 번호·머리글 같은 레이아웃 글자와, PDF가 표를 글자 줄로 푸는 방식 때문에 '차이'로 잡히는 것이 많다 → 사람이 위치를 보고 판단.
"""
import re
import sys
from collections import Counter
from pathlib import Path

import openpyxl
import pymupdf

PAIRS = {d: f"eval/originals/official_{d}.pdf" for d in ["01", "02", "03", "04", "05", "08", "09", "10", "12", "13"]}   # 06·07·11은 원래 PDF 문서라 제외
K = 8                      # 조각 길이(글자). 짧으면 우연 일치, 길면 사소한 표기 차이에도 어긋남
MIN_SPAN = 10              # 이보다 짧은 차이 구간은 버림(조사·기호 차이)
NL = chr(10)
KEEP = re.compile(r"[0-9A-Za-z가-힣]")


def norm_map(raw: str) -> tuple[str, list[int]]:
    """글자·숫자만 남긴 문자열과, 각 글자가 원문 몇 번째였는지의 목록."""
    idx = [i for i, ch in enumerate(raw) if KEEP.match(ch)]
    return "".join(raw[i] for i in idx), idx


def uncovered_spans(a: str, b: str, k: int = K, min_len: int = MIN_SPAN) -> list[tuple[int, int]]:
    """a(정규화 글)에서 b에 없는 구간 [시작, 끝) 목록."""
    grams = {b[i:i + k] for i in range(len(b) - k + 1)}
    bad = [a[i:i + k] not in grams for i in range(len(a) - k + 1)]
    spans, i = [], 0
    while i < len(bad):
        if bad[i]:
            j = i
            while j < len(bad) and bad[j]:
                j += 1
            if (j - 1 + k) - i >= min_len:
                spans.append((i, j - 1 + k))
            i = j
        else:
            i += 1
    return spans


def numbers(raw: str) -> Counter:
    return Counter(t.rstrip(".,") for t in re.findall(r"\d[\d,\.]*\d|\d", raw))


def md_tables(md: str) -> list[list[list[str]]]:
    tabs, cur = [], []
    for line in md.splitlines() + [""]:
        if line.startswith("|"):
            if not re.fullmatch(r"\|[\s\-|:]+\|?", line):
                cur.append([c.strip().replace("<br>", " ") for c in line.strip().strip("|").split("|")])
        elif cur:
            tabs.append(cur); cur = []
    return tabs


def table_cells(t: list[list[str]]) -> set[str]:
    return {norm_map(c)[0] for r in t for c in r if norm_map(c)[0]}


def table_text(t: list[list[str]]) -> str:
    """표 전체를 행 순서대로 이은 정규화 글. PDF가 서로 다른 칸을 한 칸으로 합쳐 읽어도(예: '과장 김동현(044-…)') 포함 검사로 통과시킨다."""
    return "".join(norm_map(c)[0] for r in t for c in r)


PAGE_NO = re.compile(r"^\s*-\s*\d+\s*-\s*$")
LABEL = re.compile(r"^\s*보도자료\s*$")      # 1단계 설계: 쪽번호와 머리말 라벨 '보도자료'는 변환 때 버린다 (DECISIONS) → 차이가 아니라 설계상 제외


def text_outside_tables(page, dropped: list | None = None) -> str:
    """표 영역과 겹치는 글 블록과 '- 2 -' 같은 쪽 번호 줄을 뺀 PDF 글."""
    boxes = [pymupdf.Rect(t.bbox) for t in page.find_tables().tables]
    out = []
    for x0, y0, x1, y1, txt, *_ in page.get_text("blocks", sort=True):
        if any(pymupdf.Rect(x0, y0, x1, y1).intersects(b) for b in boxes):
            continue
        lines = txt.splitlines()
        if dropped is not None and any(LABEL.match(l) for l in lines):
            dropped.append(page.number + 1)
        out.append(NL.join(l for l in lines if not PAGE_NO.match(l) and not LABEL.match(l)))
    return NL.join(out)


def auto_note(doc: str, kind: str, loc: str, a: str, b: str) -> tuple[str, str]:
    """(자동 분류, 직접 볼 우선순위). 사람 확인 전의 참고용 분류이며, 키워드로 알려진 레이아웃 차이를 걸러낼 뿐 판정이 아니다."""
    t = f"{a} {b}"
    if kind.startswith("설계상"):
        return "DECISIONS 1단계: 쪽번호·'보도자료' 머리말 라벨은 의도적으로 버림", "낮음(설계)"
    if kind == "숫자 개수 차이" and (doc, loc) in {("08", "'204'"), ("03", "'9'")}:
        return "변환본이 더 많음: 세로 병합 셀 값을 모든 행에 반복하는 설계(DECISIONS 1단계 '병합 셀')의 결과로 확인(08: 204호 3행, 03: 9월 2행 + 중첩표 요약 줄)", "낮음(설계)"
    if kind == "표 값 누락 후보" and doc == "12":
        return "변환본 27행에 이름·전화가 각각 있음(PDF가 이름+전화를 한 칸으로 합쳐 읽음) → 값 있음", "낮음(오탐)"
    if "보도시점" in t or "(지  면)" in t:
        return "1쪽 머리부: '보도시점' 라벨과 일시 줄의 배치 차이(내용 같음, 변환본은 한 줄로 이음)", "낮음(레이아웃)"
    if "행정혁신*" in t and doc in ("01", "05"):
        return "PDF는 글로 읽은 상자가 변환본에는 표 줄로 있음(01.md 53행 '목표' 표에서 같은 문장 확인) → 오탐", "낮음(오탐)"
    if "담당 부서" in t:
        return "'담당 부서' 제목과 그 아래 표의 경계 차이(PDF는 표 영역을 글에서 뺐음). 표 자체는 값·위치 대조 통과", "낮음(레이아웃)"
    if doc in ("01", "05") and ("목표" in t or "구성" in t or "붙임" in t or "참고" in t or ("행정혁신" in t and "국민신뢰" in t) or "국민신뢰" in t):
        return "붙임/참고 부분의 상자·표 배치 차이(PDF는 표로 인식하지 못한 상자를 글 순서로 풀어 읽음)", "중간(눈으로 확인)"
    if doc == "03":
        return "<참고> 적용 전/후 예시 문서: 겹친 상자·말풍선을 PDF가 글 순서로 풀어 읽는 읽기 순서 차이(예: '내vv용'은 PDF 글자 겹침 잡음)", "중간(눈으로 확인)"
    return "", "높음(자동 분류 못 함)"


def compare_doc(doc_id: str, pdf_path: str, md_path: str) -> dict:
    pdf = pymupdf.open(pdf_path)
    dropped: list[int] = []
    pages = [text_outside_tables(p, dropped) for p in pdf]       # 표는 ③에서 따로 비교 (칸 읽는 순서가 달라 글 비교에는 오탐이 쏟아짐)
    praw, offs = "", []
    for n, t in enumerate(pages, 1):
        offs.append((len(praw), n)); praw += t + "\n"
    mfull = Path(md_path).read_text(encoding="utf-8")
    mraw = NL.join("" if l.startswith("|") else l for l in mfull.splitlines())    # 줄 번호를 유지하려고 표 줄은 비운다
    pn, pidx = norm_map(praw)
    mn, midx = norm_map(mraw)
    page_of = lambda pos: next(n for o, n in reversed(offs) if o <= pos)
    line_of = lambda pos: mraw.count("\n", 0, pos) + 1
    rows = [("설계상 제외(실제 차이 아님)", f"PDF {n}쪽", "머리말 라벨 '보도자료'(쪽번호 '- n -' 포함)", "변환본은 DECISIONS 1단계 규칙대로 버림") for n in dropped]
    for s, e in uncovered_spans(pn, mn):          # PDF에만 있는 구간
        a, b = pidx[s], pidx[e - 1] + 1
        anchor = mn.find(pn[max(0, s - K):s]) if s >= K else -1       # 바로 앞 글이 변환본의 어디인지
        mpos = midx[anchor + K] if anchor >= 0 and anchor + K < len(midx) else None
        rows.append(("PDF에만 있는 글(문단 누락 후보)", f"PDF {page_of(a)}쪽", praw[a:b].strip().replace("\n", " ⏎ "),
                     f"변환본 {line_of(mpos)}행 근처: " + mraw[mpos:mpos + 80].replace("\n", " ⏎ ") if mpos is not None else "(앞글 위치를 못 찾음)"))
    for s, e in uncovered_spans(mn, pn):          # 변환본에만 있는 구간
        a, b = midx[s], midx[e - 1] + 1
        anchor = pn.find(mn[max(0, s - K):s]) if s >= K else -1
        ppos = pidx[anchor + K] if anchor >= 0 and anchor + K < len(pidx) else None
        rows.append(("변환본에만 있는 글", f"변환본 {line_of(a)}행", mraw[a:b].strip().replace("\n", " ⏎ "),
                     f"PDF {page_of(ppos)}쪽 근처: " + praw[ppos:ppos + 80].replace("\n", " ⏎ ") if ppos is not None else "(앞글 위치를 못 찾음)"))
    # 숫자는 표 안팎 전부 비교 (PDF가 표로 인식하지 못한 표가 글로 남고, 변환본은 표로 가진 경우가 있어 글만 비교하면 어긋남). 쪽번호 줄은 뺀다
    pfull = NL.join(l for p in pdf for l in p.get_text().splitlines() if not PAGE_NO.match(l))
    pc, mc = numbers(pfull), numbers(mfull)
    for tok in sorted(set(pc) | set(mc)):
        if pc[tok] != mc[tok]:
            rows.append(("숫자 개수 차이", f"'{tok}'", f"PDF {pc[tok]}회", f"변환본 {mc[tok]}회"))
    mt, shape = md_tables(mfull), []
    for pi, page in enumerate(pdf, 1):
        for t in page.find_tables().tables:
            raw = [[(c or "").strip() for c in r] for r in t.extract()]
            parts = {norm_map(x)[0] for r in raw for c in r for x in c.split(NL) if norm_map(x)[0]}   # 칸 안 줄바꿈은 합쳐진 여러 칸으로 보고 줄마다 따로 검사
            hit = lambda m: sum(x in table_text(m) for x in parts)
            best = max(mt, key=hit, default=None)
            miss = sorted(x for x in parts if best is None or x not in table_text(best))
            # 모양이 같으면 칸 위치까지 대조: 한 칸 안 줄바꿈은 행으로 풀어서(예: 'OSI/TII/HCI' 한 칸 = 3행) 변환본 행과 순서대로 비교
            grid = []
            for r in raw:
                lines = [c.split(NL) for c in r]
                grid += [[(l[k] if k < len(l) else "") for l in lines] for k in range(max(map(len, lines)))]
            positional = None
            same = lambda g: best and len(g) == len(best) and all(len(a) == len(b) for a, b in zip(g, best))
            if same(raw):                       # 모양이 그대로 같으면 칸을 줄바꿈 없이 이어서 비교 (변환본은 칸 안 줄바꿈을 <br>→공백으로 둠)
                grid = [[c.replace(NL, " ") for c in r] for r in raw]
            if same(grid):
                bad = [(i, j, g, best[i][j]) for i, (gr, mr) in enumerate(zip(grid, best)) for j, (g, m) in enumerate(zip(gr, mr))
                       if norm_map(g)[0] and norm_map(g)[0] != norm_map(m)[0]]
                positional = len(bad)
                for i, j, g, m in bad:
                    rows.append(("표 칸 위치 불일치", f"PDF {pi}쪽 표 {i + 1}행 {j + 1}열", g, m))
            shape.append((pi, len(raw), max(map(len, raw)), len(best) if best else 0, max(map(len, best)) if best else 0, len(parts), len(miss),
                          "행·열 같음 → 칸마다 대조" if positional is not None else "모양 다름(PDF가 칸을 합쳐 읽음) → 값 포함 여부만 대조", positional))
            for c in miss:
                rows.append(("표 값 누락 후보", f"PDF {pi}쪽 표", c, "가장 비슷한 변환본 표에서 못 찾음"))
    return {"doc": doc_id, "rows": rows, "pdf_chars": len(pn), "md_chars": len(mn), "tables": shape, "n_pdf_tables": len(shape)}


def main() -> None:
    results = [compare_doc(d, p, f"data/processed/{d}.md") for d, p in PAIRS.items()]
    wb = openpyxl.load_workbook("eval/outputs/parsing_check.xlsx")
    ws = wb["parsing_check"]
    col = ws.max_column + 1
    if ws.cell(1, col - 1).value == "공식 PDF 대조":
        col -= 1
    ws.cell(1, col, "공식 PDF 대조")
    summary = {}
    for r in results:
        kinds = Counter(x[0] for x in r["rows"])
        tbl_ok = sum(1 for t in r["tables"] if t[6] == 0 and not t[8])
        real = [x for x in r["rows"] if not x[0].startswith("설계상")]
        summary[r["doc"]] = (f"차이 후보 {len(real)}건 (설계상 제외 {len(r['rows']) - len(real)}건 별도) (PDF에만 {kinds['PDF에만 있는 글(문단 누락 후보)']}, 변환본에만 {kinds['변환본에만 있는 글']}, "
                             f"숫자 {kinds['숫자 개수 차이']}, 표 {kinds['표 값 누락 후보'] + kinds['표 칸 위치 불일치']}) / PDF 표 {r['n_pdf_tables']}개 중 값·위치 모두 일치 {tbl_ok}개 → '공식 PDF 대조 상세' 시트에서 눈으로 확인")
    for row in ws.iter_rows(min_row=2):
        doc = str(row[0].value)
        ws.cell(row[0].row, col, summary.get(doc, "대조 제외 (원래 PDF 문서라 변환 대조 대상 아님)"))
    if "공식 PDF 대조 상세" in wb.sheetnames:
        del wb["공식 PDF 대조 상세"]
    d = wb.create_sheet("공식 PDF 대조 상세")
    d.append(["문서", "구분", "위치", "한쪽 원문", "다른 쪽 원문(근처)", "자동 분류(참고)", "직접 볼 우선순위", "사람 확인 (진짜 차이 / 레이아웃 / 표기 차이 / 설계상 제외)", "메모"])
    for r in results:
        for x in r["rows"]:
            d.append([r["doc"], *x, *auto_note(r["doc"], x[0], x[1], x[2], x[3])])
    t = wb["공식 PDF 대조 상세"] if False else None
    shp = wb.create_sheet("공식 PDF 표 모양") if "공식 PDF 표 모양" not in wb.sheetnames else wb["공식 PDF 표 모양"]
    shp.delete_rows(1, shp.max_row)
    shp.append(["문서", "PDF 쪽", "PDF 표 행×열", "변환본 가장 비슷한 표 행×열", "PDF 표의 서로 다른 값 수", "그중 변환본에 없는 값 수", "대조 방식", "칸 위치 불일치 수"])
    for r in results:
        for s in r["tables"]:
            shp.append([r["doc"], s[0], f"{s[1]}×{s[2]}", f"{s[3]}×{s[4]}", s[5], s[6], s[7], s[8] if s[8] is not None else "-"])
    wb.save("eval/outputs/parsing_check.xlsx")
    for r in results:
        print(r["doc"], summary[r["doc"]])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
