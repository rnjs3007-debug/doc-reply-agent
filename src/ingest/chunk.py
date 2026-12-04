"""Block 목록 → 청크(chunks.jsonl 한 줄).

규칙: 같은 절 안의 문단을 모아 MAX_CHARS 이하로 묶는다. 제목이 바뀌면 끊는다. 표는 따로 한 청크
(너무 크면 머리글 행을 반복해 행 단위로 나눔). 한 문단이 MAX_CHARS보다 길면 문장 끝에서 나눈다.
"""
import re

from .common import Block, Source

MAX_CHARS = 700   # bge-m3 한도(8192토큰)보다 훨씬 작게: 청크가 한 주제에 집중해야 검색이 정확하다


def _split_long(text: str) -> list[str]:
    """'~다.' 같은 문장 끝에서 나눈다. 숫자 뒤 마침표(2026. 12. 3.)에서는 나누지 않는다."""
    pieces, cur = [], ""
    for s in re.split(r"(?<=[다요음함됨]\.)\s+", text):
        if cur and len(cur) + len(s) + 1 > MAX_CHARS:
            pieces.append(cur)
            cur = ""
        cur = f"{cur} {s}".strip()
    while len(cur) > MAX_CHARS:                      # 문장 하나가 한도를 넘는 경우: 공백에서 강제로 자름
        cut = cur.rfind(" ", 0, MAX_CHARS)
        cut = cut if cut > 0 else MAX_CHARS
        pieces.append(cur[:cut])
        cur = cur[cut:].strip()
    return pieces + [cur] if cur else pieces


def _split_table(md: str) -> list[str]:
    head, sep, *body = md.split("\n")
    out, cur = [], []
    for row in body:
        if cur and len("\n".join([head, sep, *cur, row])) > MAX_CHARS:
            out.append("\n".join([head, sep, *cur]))
            cur = []
        cur.append(row)
    return out + ["\n".join([head, sep, *cur])]


def make_chunks(blocks: list[Block], src: Source, source_file: str) -> list[dict]:
    chunks, buf, buf_page = [], [], None
    stack = []                     # (제목 단계, 제목 글) — 단계 2 이상만 절 경로가 된다
    # '보도시점' 문단은 제목보다 앞에 있으므로, 제목을 미리 찾아 둬야 그 청크의 section이 비지 않는다
    title = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), "")

    def section() -> str:
        return " > ".join(t for _, t in stack) or title

    def add(text: str, page, sec: str):
        chunks.append({"chunk_id": f"{src.doc_id}_{len(chunks) + 1:04d}", "doc_id": src.doc_id,
                       "source_file": source_file, "agency": src.agency, "date": src.date,
                       "section": sec, "page": page, "text": text})

    def flush():
        nonlocal buf, buf_page
        if buf:
            add("\n".join(buf), buf_page, section())
        buf, buf_page = [], None

    saved = []                     # 상자(scope) 시작 때의 제목 경로
    for b in blocks:
        if b.kind == "scope":
            flush()
            if b.text == "begin":
                saved.append(list(stack))
            elif saved:
                stack = saved.pop()
        elif b.kind == "heading":
            if b.level == 1:       # 제목은 절이 아니므로 끊지 않는다: 보도시점·부제·리드 문단이 한 청크로 모인다
                continue
            flush()
            while stack and stack[-1][0] >= b.level:
                stack.pop()
            stack.append((b.level, b.text))
        elif b.kind == "table":
            caption = None
            if buf and buf[-1].startswith("<") and len(buf[-1]) <= 80:   # '< 표 제목 >' 줄은 표와 같은 청크로
                caption = buf.pop()
            flush()
            for piece in _split_table(b.text):
                add((caption + "\n" if caption else "") + piece, b.page, section())
                caption = None
        else:
            for piece in (_split_long(b.text) if len(b.text) > MAX_CHARS else [b.text]):
                if buf and sum(map(len, buf)) + len(buf) + len(piece) > MAX_CHARS:
                    flush()
                if not buf:
                    buf_page = b.page
                buf.append(piece)
    flush()
    return chunks
