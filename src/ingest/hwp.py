"""옛 HWP(5.0 바이너리) → Block 목록. olefile(BSD)만 쓰고 직접 구현한다 (pyhwp는 AGPL이라 쓰지 않음).

구조 (HWP 5.0 공개 문서 기준):
  OLE 파일 → FileHeader(속성 비트: 압축·암호·배포용·DRM) → BodyText/Section0.. (압축이면 raw deflate)
  스트림은 '레코드'의 연속: 4바이트 머리(태그 10비트 | 수준 10비트 | 크기 12비트, 크기 0xFFF면 뒤 4바이트가 실제 크기) + 내용.
  수준(level)으로 부모-자식 트리가 된다: PARA_HEADER 아래에 PARA_TEXT·CTRL_HEADER(표·글상자 등)가 달린다.
  표: CTRL_HEADER 'tbl ' 아래에 TABLE 레코드 + 셀마다 LIST_HEADER(셀 주소·병합) 뒤에 셀 안 문단들(같은 수준).
표는 HWPX 변환기(hwpx.py)와 같은 규칙으로 처리한다(빈 표 버림·보도시점 표·제목 상자 풀기·데이터 표→마크다운).
"""
import re
import struct
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .common import (DROPPED_TEXT, Block, Converted, classify, clean, flatten_table, has_content, md_dims, md_table)

# 태그 ID (HWPTAG_BEGIN = 0x10)
TAG_PARA_HEADER, TAG_PARA_TEXT, TAG_CTRL_HEADER, TAG_LIST_HEADER, TAG_TABLE = 0x42, 0x43, 0x47, 0x48, 0x4D


class HwpError(ValueError):
    """읽을 수 없는 HWP(배포용·암호·DRM·옛 3.0 등). 메시지는 사용자에게 그대로 보여 줄 수 있게 쓴다."""


@dataclass
class Rec:
    tag: int
    level: int
    data: bytes
    kids: list = field(default_factory=list)


# ---------- 1. 레코드 ----------
def parse_records(buf: bytes) -> list[tuple[int, int, bytes]]:
    """바이트열 → [(태그, 수준, 내용)]. 머리 32비트: 태그(0~9) | 수준(10~19) | 크기(20~31)."""
    out, pos = [], 0
    while pos + 4 <= len(buf):
        (h,) = struct.unpack_from("<I", buf, pos)
        tag, level, size = h & 0x3FF, (h >> 10) & 0x3FF, h >> 20
        pos += 4
        if size == 0xFFF:                       # 큰 레코드: 실제 크기는 뒤 4바이트
            (size,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        if pos + size > len(buf):
            raise HwpError("레코드가 파일 끝을 넘음 (손상된 파일이거나 압축·암호 처리 오류)")
        out.append((tag, level, buf[pos:pos + size]))
        pos += size
    return out


def build_tree(records: list[tuple[int, int, bytes]]) -> list[Rec]:
    """수준 값으로 부모-자식을 묶는다. 반환: 최상위(수준 0) 레코드들."""
    roots, stack = [], []
    for tag, level, data in records:
        r = Rec(tag, level, data)
        while stack and stack[-1].level >= level:
            stack.pop()
        (stack[-1].kids if stack else roots).append(r)
        stack.append(r)
    return roots


# ---------- 2. 문단 글자 ----------
# 한 글자(2바이트)짜리 제어 문자, 8글자(16바이트)를 차지하는 확장·인라인 컨트롤
_EXTENDED = {1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23}     # 뒤따르는 CTRL_HEADER가 있는 컨트롤 (표·도형·머리말·각주 …)
_INLINE = {4, 5, 6, 7, 8, 19, 20}                                 # 8글자를 차지하지만 CTRL_HEADER는 없음 (필드 끝 등)


def decode_para_text(data: bytes) -> tuple[str, list[int]]:
    """PARA_TEXT → (글, 확장 컨트롤이 글 속에서 놓인 위치들).
    위치는 반환하는 글의 글자 번호이고, n번째 위치가 문단의 n번째 확장 컨트롤(CTRL_HEADER)과 짝이다."""
    out, marks, i = [], [], 0
    while i + 1 < len(data):
        c = data[i] | data[i + 1] << 8
        if c >= 32:
            # 서로게이트 쌍(이모지 등)은 UTF-16으로 같이 읽는다
            if 0xD800 <= c < 0xDC00 and i + 3 < len(data):
                out.append(data[i:i + 4].decode("utf-16-le", "replace"))
                i += 4
            else:
                out.append(chr(c))
                i += 2
        elif c in _EXTENDED:
            marks.append(len("".join(out)))
            i += 16
        elif c in _INLINE:
            i += 16
        elif c == 9:                      # 탭(인라인 컨트롤이지만 8글자 차지) → 공백
            out.append(" ")
            i += 16
        elif c in (10, 13):               # 줄바꿈·문단 끝
            out.append("\n" if c == 10 else "")
            i += 2
        elif c in (24, 30, 31):           # 하이픈·묶음 빈칸·고정폭 빈칸
            out.append("-" if c == 24 else " ")
            i += 2
        else:                             # 0·25~29: 쓰지 않는 제어 문자
            i += 2
    return "".join(out), marks


# ---------- 3. 문서 트리 → Block ----------
class _Ctx:
    def __init__(self):
        self.stats = Counter()
        self.warnings: list[str] = []
        self.table_dims: list = []
        self.has_title = False


def _ctrl_id(r: Rec) -> str:
    return r.data[:4][::-1].decode("latin-1")        # 'tbl ' 등: 파일에는 거꾸로 저장됨


def _paragraph(p: Rec, ctx: _Ctx) -> list[Block]:
    """PARA_HEADER 하나 → Block들. 글과 표(확장 컨트롤)를 놓인 순서대로 낸다."""
    text, marks = "", []
    for k in p.kids:
        if k.tag == TAG_PARA_TEXT:
            text, marks = decode_para_text(k.data)
    ctrls = [k for k in p.kids if k.tag == TAG_CTRL_HEADER]
    out, pos = [], 0

    def flush(seg: str):
        t = clean(seg.replace("\n", " "))          # 줄바꿈(Shift+Enter)은 HWPX처럼 공백으로 합친다
        if t:
            out.append(Block("para", t))

    for n, ctrl in enumerate(ctrls):
        cid = _ctrl_id(ctrl)
        if cid not in ("tbl ", "gso "):          # 덧말·구역 정의·머리말·각주 등은 문단을 끊지 않고 버린다 (HWPX 변환기와 같음)
            continue
        at = marks[n] if n < len(marks) else len(text)
        flush(text[pos:at])
        pos = at
        if cid == "tbl ":
            out += _table(ctrl, ctx)
        else:                                    # 그림·글상자: 글상자 안 문단만 꺼낸다 (그림 속 글자는 못 읽음)
            paras = list(_descendant_paragraphs(ctrl))
            if paras:
                for q in paras:
                    out += _paragraph(q, ctx)
            else:
                ctx.stats["그림"] += 1
    flush(text[pos:])
    return out


def _descendant_paragraphs(rec: Rec):
    """rec 아래에서 가장 바깥쪽 PARA_HEADER들 (그 안쪽은 _paragraph가 다시 파고든다)."""
    for k in rec.kids:
        if k.tag == TAG_PARA_HEADER:
            yield k
        else:
            yield from _descendant_paragraphs(k)


def _cell_text(blocks: list[Block]) -> str:
    return "<br>".join(flatten_table(b.rows) if b.kind == "table" else b.text for b in blocks)


def _table(ctrl: Rec, ctx: _Ctx) -> list[Block]:
    """CTRL_HEADER 'tbl ' → Block. hwpx.py의 _table과 같은 분류 규칙."""
    meta = next((k for k in ctrl.kids if k.tag == TAG_TABLE), None)
    decl = struct.unpack_from("<HH", meta.data, 4) if meta and len(meta.data) >= 8 else (0, 0)    # (선언 행수, 열수)
    cells, cur = [], None          # (행, 열, 세로병합, 가로병합, Block들)
    for k in ctrl.kids:
        if k.tag == TAG_LIST_HEADER and len(k.data) >= 16:
            col, row, cs, rs = struct.unpack_from("<HHHH", k.data, 8)
            cur = (row, col, max(rs, 1), max(cs, 1), [])
            cells.append(cur)
        elif k.tag == TAG_PARA_HEADER and cur is not None:
            cur[4].extend(_paragraph(k, ctx))
    n_rows = max((r + rs for r, _, rs, _, _ in cells), default=0)
    n_cols = max((c + cs for _, c, _, cs, _ in cells), default=0)
    if decl != (0, 0) and (n_rows, n_cols) != decl:
        ctx.warnings.append(f"표 크기 불일치: 선언 {decl[0]}x{decl[1]} / 셀 기준 {n_rows}x{n_cols}")
    texts = {(r, c): _cell_text(b) for r, c, _, _, b in cells}
    reading_order = [b for _, _, _, _, bl in sorted(cells, key=lambda x: (x[0], x[1])) for b in bl]

    if not any(texts.values()):
        ctx.stats["표_빈표(버림)"] += 1
        return []
    first = clean(texts.get((0, 0)) or next(t for t in texts.values() if t))
    if first.startswith(("보도시점", "배포")):
        ctx.stats["표_모양용(풀어씀)"] += 1
        return [Block("para", clean(" ".join(t for _, t in sorted(texts.items()) if t)))]
    if n_rows == 1 or n_cols == 1:
        ctx.stats["표_모양용(풀어씀)"] += 1
        first_cells = sorted(cells, key=lambda x: (x[0], x[1]))
        if n_rows == 2 and n_cols == 1 and not ctx.has_title:
            ctx.has_title = True
            title = clean(" ".join(b.text for b in first_cells[0][4] if b.kind == "para"))
            return [Block("heading", title, 1)] + first_cells[1][4]
        if n_rows == 1 and n_cols > 1:
            strip = clean(" ".join(b.text for b in reading_order if b.kind == "para"))
            return [] if strip in DROPPED_TEXT else [Block("para", strip)]
        if n_rows == 1 and n_cols == 1:
            return [Block("scope", "begin"), *reading_order, Block("scope", "end")]
        return reading_order
    grid = [[""] * n_cols for _ in range(n_rows)]
    for r, c, rs, cs, _ in cells:
        for dr in range(rs):
            for dc in range(cs):
                if r + dr < n_rows and c + dc < n_cols:
                    grid[r + dr][c + dc] = texts[(r, c)] if dc == 0 else ""
    if any(b.kind == "table" for _, _, _, _, bl in cells for b in bl):
        ctx.stats["표_중첩표(글로 풂)"] += 1
    ctx.stats["표_데이터"] += 1
    md = md_table(grid)
    ctx.table_dims.append(((n_rows, n_cols), md_dims(md)))
    return [Block("table", md, rows=grid)]


# ---------- 4. 파일 열기 ----------
def read_streams(path: Path) -> list[bytes]:
    """OLE를 열어 구역(BodyText/Section*) 스트림을 풀어 돌려준다. 읽을 수 없는 파일은 HwpError."""
    import olefile
    try:
        if not olefile.isOleFile(str(path)):
            head = Path(path).read_bytes()[:32]
            if head.startswith(b"HWP Document File V"):
                raise HwpError("HWP 3.0 이하(옛 형식)는 지원하지 않음")
            raise HwpError("HWP 5.0 파일이 아님 (OLE 구조가 아님)")
        ole = olefile.OleFileIO(str(path))
    except HwpError:
        raise
    except Exception as e:
        raise HwpError(f"HWP 파일을 열 수 없음: {e}") from e
    with ole:
        if not ole.exists("FileHeader"):
            raise HwpError("HWP 5.0 파일이 아님 (FileHeader 없음)")
        header = ole.openstream("FileHeader").read()
        if not header.startswith(b"HWP Document File"):
            raise HwpError("HWP 서명이 맞지 않음")
        (flags,) = struct.unpack_from("<I", header, 36)
        compressed, encrypted, distributed, drm = bool(flags & 1), bool(flags & 2), bool(flags & 4), bool(flags & 16)
        if encrypted:
            raise HwpError("암호가 걸린 문서는 지원하지 않음 (암호를 해제한 뒤 다시 저장해야 함)")
        if drm:
            raise HwpError("DRM이 걸린 문서는 지원하지 않음")
        if distributed:
            raise HwpError("배포용 문서(복사·편집 제한)는 본문이 암호화되어 있어 지원하지 않음")
        names = sorted((s for s in ole.listdir() if len(s) == 2 and s[0] == "BodyText" and s[1].startswith("Section")),
                       key=lambda s: int(re.findall(r"\d+", s[1])[0]))
        if not names:
            raise HwpError("본문(BodyText/Section*)이 없음")
        out = []
        for s in names:
            raw = ole.openstream(s).read()
            try:
                out.append(zlib.decompress(raw, -15) if compressed else raw)    # 압축은 zlib 머리 없는 raw deflate
            except zlib.error as e:
                raise HwpError(f"{'/'.join(s)} 압축 해제 실패: {e}") from e
        return out


def convert_hwp(path: Path) -> Converted:
    ctx, blocks = _Ctx(), []
    for buf in read_streams(path):
        for node in build_tree(parse_records(buf)):
            if node.tag == TAG_PARA_HEADER:
                blocks += _paragraph(node, ctx)
    if not ctx.has_title:
        ctx.warnings.append("제목 상자(2x1 표)를 못 찾음 → 제목 단계 1 없음")
    if ctx.stats["그림"]:
        ctx.warnings.append(f"그림 {ctx.stats['그림']}개: 그림 속 글자는 변환하지 못함")
    return Converted(classify(blocks), dict(ctx.stats), ctx.warnings, ctx.table_dims)


def source_paragraphs(path: Path) -> list[str]:
    """변환기와 별개 경로로 센 원본 글: PARA_TEXT 전부(표 셀 속 문단 포함)를 트리 없이 레코드 순서대로 읽어 글자·숫자만 남긴 것.
    ingest의 '원본 대비 남은 글' 점검용 (HWPX의 source_paragraphs와 같은 역할)."""
    from .common import normalize_for_compare
    out = []
    for buf in read_streams(path):
        for tag, _, data in parse_records(buf):
            if tag == TAG_PARA_TEXT:
                t = clean(decode_para_text(data)[0].replace("\n", " "))
                if has_content(t) and t not in DROPPED_TEXT:
                    out.append(normalize_for_compare(t))
    return out
