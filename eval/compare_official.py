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

PAIRS = {"10": "eval/originals/official_10.pdf", "13": "eval/originals/official_13.pdf"}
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


def text_outside_tables(page) -> str:
    """표 영역과 겹치는 글 블록과 '- 2 -' 같은 쪽 번호 줄을 뺀 PDF 글."""
    boxes = [pymupdf.Rect(t.bbox) for t in page.find_tables().tables]
    out = []
    for x0, y0, x1, y1, txt, *_ in page.get_text("blocks", sort=True):
        if any(pymupdf.Rect(x0, y0, x1, y1).intersects(b) for b in boxes):
            continue
        out.append(NL.join(l for l in txt.splitlines() if not PAGE_NO.match(l)))
    return NL.join(out)


def compare_doc(doc_id: str, pdf_path: str, md_path: str) -> dict:
    pdf = pymupdf.open(pdf_path)
    pages = [text_outside_tables(p) for p in pdf]       # 표는 ③에서 따로 비교 (칸 읽는 순서가 달라 글 비교에는 오탐이 쏟아짐)
    praw, offs = "", []
    for n, t in enumerate(pages, 1):
        offs.append((len(praw), n)); praw += t + "\n"
    mfull = Path(md_path).read_text(encoding="utf-8")
    mraw = NL.join("" if l.startswith("|") else l for l in mfull.splitlines())    # 줄 번호를 유지하려고 표 줄은 비운다
    pn, pidx = norm_map(praw)
    mn, midx = norm_map(mraw)
    page_of = lambda pos: next(n for o, n in reversed(offs) if o <= pos)
    line_of = lambda pos: mraw.count("\n", 0, pos) + 1
    rows = []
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
    pc, mc = numbers(praw), numbers(mraw)       # 숫자도 표 밖 글만 비교 (표 안 숫자는 ③)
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
        summary[r["doc"]] = (f"차이 후보 {len(r['rows'])}건 (PDF에만 {kinds['PDF에만 있는 글(문단 누락 후보)']}, 변환본에만 {kinds['변환본에만 있는 글']}, "
                             f"숫자 {kinds['숫자 개수 차이']}, 표 칸 {kinds['표 칸 값 불일치 후보']}) / PDF 표 {r['n_pdf_tables']}개 중 값·위치 모두 일치 {tbl_ok}개 → '공식 PDF 대조 상세' 시트에서 눈으로 확인")
    for row in ws.iter_rows(min_row=2):
        doc = str(row[0].value)
        ws.cell(row[0].row, col, summary.get(doc, "대조 안 함 (공식 PDF 미확보)"))
    if "공식 PDF 대조 상세" in wb.sheetnames:
        del wb["공식 PDF 대조 상세"]
    d = wb.create_sheet("공식 PDF 대조 상세")
    d.append(["문서", "구분", "위치", "한쪽 원문", "다른 쪽 원문(근처)", "사람 확인 (진짜 차이 / 레이아웃 글자 / 표기 차이)", "메모"])
    for r in results:
        for x in r["rows"]:
            d.append([r["doc"], *x])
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
