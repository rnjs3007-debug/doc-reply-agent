"""HWPX(zip + XML) → Block 목록.

한글 문서의 표는 '진짜 데이터 표'와 '모양용 표(제목 상자·로고 줄·메모 상자)'가 섞여 있다.
표를 전부 마크다운 표로 만들면 모양용 표가 노이즈가 되므로 _table()에서 종류를 나눠 처리한다.
"""
import re
import zipfile
from collections import Counter
from pathlib import Path

from lxml import etree

from .common import (DROPPED_TEXT, Block, Converted, classify, clean, flatten_table, has_content, md_dims, md_table,
                     normalize_for_compare)

_PARSER = etree.XMLParser(remove_comments=True, resolve_entities=False)  # 문서는 데이터일 뿐: 외부 엔티티 해석 안 함
_SPACE_TAGS = {"fwSpace", "nbSpace", "tab", "lineBreak"}


def _ln(e) -> str:
    return etree.QName(e).localname


def _t_text(t) -> str:
    """<hp:t> 안에는 글자 사이에 탭·줄바꿈·고정폭 공백 요소가 끼어 있을 수 있다. 꼬리글(tail)까지 읽어야 글자가 안 잘린다."""
    out = [t.text or ""]
    for c in t:
        out.append(" " if _ln(c) in _SPACE_TAGS else "")
        out.append(c.tail or "")
    return "".join(out)


def _sublists(el):
    """el 아래 가장 바깥쪽 subList들. 글상자(rect) 같은 도형 안의 문단을 찾기 위함."""
    for c in el:
        if _ln(c) == "subList":
            yield c
        else:
            yield from _sublists(c)


class _Ctx:
    def __init__(self):
        self.stats = Counter()
        self.warnings: list[str] = []
        self.table_dims: list = []
        self.has_title = False


def _container(el, ctx: _Ctx) -> list[Block]:
    """subList(또는 section 루트) 아래의 문단들을 순서대로 Block으로."""
    blocks = []
    for p in el:
        if _ln(p) == "p":
            blocks += _paragraph(p, ctx)
    return blocks


def _paragraph(p, ctx: _Ctx) -> list[Block]:
    out, buf = [], []

    def flush():
        text = clean("".join(buf))
        buf.clear()
        if text:
            out.append(Block("para", text))

    for run in p:
        if _ln(run) != "run":
            continue
        for x in run:
            n = _ln(x)
            if n == "t":
                buf.append(_t_text(x))
            elif n == "tbl":                 # 문단 중간의 표: 앞 글을 먼저 끊고 표를 넣는다
                flush()
                out += _table(x, ctx)
            elif n == "pic":
                ctx.stats["그림"] += 1        # 그림 속 글자는 못 읽는다 (한계로 보고)
            elif n != "ctrl":                # 글상자 등 도형: 안의 문단을 꺼낸다
                for sl in _sublists(x):
                    flush()
                    out += _container(sl, ctx)
    flush()
    return out


def _cell_text(blocks: list[Block]) -> str:
    parts = [flatten_table(b.rows) if b.kind == "table" else b.text for b in blocks]
    return "<br>".join(parts)


def _table(tbl, ctx: _Ctx) -> list[Block]:
    cells = []   # (행, 열, 세로병합, 가로병합, 셀 안 Block들)
    for tr in tbl:
        if _ln(tr) != "tr":
            continue
        for tc in tr:
            if _ln(tc) != "tc":
                continue
            kids = {_ln(k): k for k in tc}
            addr, span = kids["cellAddr"], kids["cellSpan"]
            blocks = _container(kids["subList"], ctx) if "subList" in kids else []
            cells.append((int(addr.get("rowAddr")), int(addr.get("colAddr")),
                          int(span.get("rowSpan")), int(span.get("colSpan")), blocks))

    n_rows = max((r + rs for r, _, rs, _, _ in cells), default=0)
    n_cols = max((c + cs for _, c, _, cs, _ in cells), default=0)
    if (n_rows, n_cols) != (int(tbl.get("rowCnt")), int(tbl.get("colCnt"))):
        ctx.warnings.append(f"표 크기 불일치: 선언 {tbl.get('rowCnt')}x{tbl.get('colCnt')} / 셀 기준 {n_rows}x{n_cols}")
    texts = {(r, c): _cell_text(b) for r, c, _, _, b in cells}
    reading_order = [b for _, _, _, _, bl in sorted(cells, key=lambda x: (x[0], x[1])) for b in bl]

    # 1) 빈 표: 로고·구분선용
    if not any(texts.values()):
        ctx.stats["표_빈표(버림)"] += 1
        return []
    first = clean(texts.get((0, 0)) or next(t for t in texts.values() if t))
    # 2) 보도시점 표: 한 줄로 (날짜 질문에 답하려면 '보도시점'과 날짜가 같은 문단에 있어야 한다)
    if first.startswith(("보도시점", "배포")):
        ctx.stats["표_모양용(풀어씀)"] += 1
        return [Block("para", clean(" ".join(t for _, t in sorted(texts.items()) if t)))]
    # 3) 1행 또는 1열: 제목 상자·메모 상자 → 표를 풀어 문단으로. (2x1 중 첫 번째는 보도자료 제목)
    if n_rows == 1 or n_cols == 1:
        ctx.stats["표_모양용(풀어씀)"] += 1
        if n_rows == 2 and n_cols == 1 and not ctx.has_title:
            ctx.has_title = True
            title = clean(" ".join(b.text for b in cells[0][4] if b.kind == "para"))
            return [Block("heading", title, 1)] + cells[1][4]
        if n_rows == 1 and n_cols > 1:      # 한 줄짜리 띠(예: '참고 | 제목'): 한 문단으로 합친다
            strip = clean(" ".join(b.text for b in reading_order if b.kind == "para"))
            return [] if strip in DROPPED_TEXT else [Block("para", strip)]
        if n_rows == 1 and n_cols == 1:     # 1x1 상자: 안의 제목은 상자 안에서만 유효
            return [Block("scope", "begin"), *reading_order, Block("scope", "end")]
        return reading_order
    # 4) 데이터 표: 병합 셀은 세로병합=값 반복(행 하나만 봐도 뜻이 통하게), 가로병합=빈칸
    grid = [[""] * n_cols for _ in range(n_rows)]
    for r, c, rs, cs, _ in cells:
        for dr in range(rs):
            for dc in range(cs):
                grid[r + dr][c + dc] = texts[(r, c)] if dc == 0 else ""
    if any(b.kind == "table" for _, _, _, _, bl in cells for b in bl):
        ctx.stats["표_중첩표(글로 풂)"] += 1
    ctx.stats["표_데이터"] += 1
    md = md_table(grid)
    ctx.table_dims.append(((n_rows, n_cols), md_dims(md)))   # (원본 행·열, 결과 마크다운 행·열)
    return [Block("table", md, rows=grid)]


def _sections(z: zipfile.ZipFile) -> list[str]:
    names = [n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)]
    return sorted(names, key=lambda n: int(re.findall(r"\d+", n)[0]))


def source_paragraphs(path: Path) -> list[str]:
    """변환기와 별개 경로로 센 '원본 문단': 글자가 있는 모든 <hp:p> (표 셀 속 문단 포함)의 직계 글자."""
    with zipfile.ZipFile(path) as z:
        out = []
        for name in _sections(z):
            for p in etree.fromstring(z.read(name), _PARSER).iter():
                if isinstance(p.tag, str) and _ln(p) == "p":
                    # 변환기의 _t_text와 일부러 다른 방법(lxml itertext)으로 읽는다: 같은 버그를 둘이 같이 가지면 대조가 무의미
                    text = "".join("".join(t.itertext()) for run in p if _ln(run) == "run" for t in run if _ln(t) == "t")
                    if has_content(text) and clean(text) not in DROPPED_TEXT:
                        out.append(normalize_for_compare(clean(text)))
        return out


def convert_hwpx(path: Path) -> Converted:
    ctx, blocks = _Ctx(), []
    with zipfile.ZipFile(path) as z:
        sections = _sections(z)
        if not sections:
            raise ValueError("Contents/section*.xml 이 없음 (HWPX가 아니거나 옛 HWP 바이너리)")
        for name in sections:
            blocks += _container(etree.fromstring(z.read(name), _PARSER), ctx)
    if not ctx.has_title:
        ctx.warnings.append("제목 상자(2x1 표)를 못 찾음 → 제목 단계 1 없음")
    if ctx.stats["그림"]:
        ctx.warnings.append(f"그림 {ctx.stats['그림']}개: 그림 속 글자는 변환하지 못함")
    return Converted(classify(blocks), dict(ctx.stats), ctx.warnings, ctx.table_dims)
