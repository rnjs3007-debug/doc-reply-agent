"""PDF → Block 목록 (PyMuPDF). 문단마다 시작 쪽 번호를 남긴다.

한글 PDF는 '줄 단위'로 글이 나온다(문장 중간에서 줄이 끊김). 줄을 문단으로 다시 이어 붙이는 게 핵심이다.
"""
import re
from collections import Counter
from pathlib import Path

import pymupdf

from .common import DROPPED_TEXT as DROPPED
from .common import Block, Converted, classify, clean, md_dims, md_table, normalize_for_compare

PAGE_NO = re.compile(r"^-\s*\d+\s*-$")                       # '- 1 -' 쪽번호 줄
NEW_PARA = re.compile(r"^(?:□|○|ㅇ|>>|-\s|※|\*|<\s*붙\s*임|《|참\s*고(?!\w))")


def _lines(page, tables):
    """(글, 크기, 굵게, y0) 줄 목록. 표 안의 줄은 표로 따로 만들 것이므로 뺀다."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            raw = "".join(s["text"] for s in l["spans"])
            x0, y0, x1, y1 = l["bbox"]
            if any(t.bbox[0] - 2 <= (x0 + x1) / 2 <= t.bbox[2] + 2 and t.bbox[1] - 2 <= (y0 + y1) / 2 <= t.bbox[3] + 2
                   for t in tables):
                continue
            if not raw.strip() or PAGE_NO.match(raw.strip()) or raw.strip() in DROPPED:
                continue
            size = Counter()
            for s in l["spans"]:
                size[round(s["size"])] += len(s["text"])
            bold = all(s["flags"] & 16 for s in l["spans"] if s["text"].strip())
            out.append((raw, size.most_common(1)[0][0], bold, y0))
    return out


def _table_rows(t) -> list[list[str]]:
    """셀 병합으로 None이 된 칸은 위 칸 값을 복사 (HWPX 변환기의 '세로병합=값 반복' 규칙과 같게)."""
    rows = []
    for r in t.extract():
        row = []
        for c, cell in enumerate(r):
            if cell is None:
                cell = rows[-1][c] if rows else ""
            row.append(clean(cell.replace("\n", "<br>")))
        rows.append(row)
    return rows


def convert_pdf(path: Path) -> Converted:
    blocks, warnings, dims, stats = [], [], [], Counter()
    cur: list[str] | None = None      # 지금 쌓는 문단의 줄들
    cur_page, cur_kind, prev_y = 0, "para", None

    def end_para():
        nonlocal cur
        if cur:
            text = clean("".join(cur))
            if text:
                blocks.append(Block("heading", text, 1, cur_page) if cur_kind == "title" else Block("para", text, 0, cur_page))
        cur = None

    with pymupdf.open(path) as doc:
        for pno, page in enumerate(doc, start=1):
            tables = page.find_tables().tables
            pending = sorted(tables, key=lambda t: t.bbox[1])
            lines = _lines(page, tables)
            stats["그림"] += len(page.get_images())
            if len(page.get_text().strip()) < 100 and page.get_images():
                warnings.append(f"{pno}쪽: 그림 위주 쪽(글자 {len(page.get_text().strip())}자) — 그림 속 글자는 변환하지 못함")

            def put_tables(upto_y):
                while pending and pending[0].bbox[1] <= upto_y:
                    t = pending.pop(0)
                    rows = _table_rows(t)
                    end_para()
                    md = md_table(rows)
                    blocks.append(Block("table", md, 0, pno, rows))
                    dims.append(((len(rows), max(map(len, rows))), md_dims(md)))
                    stats["표_데이터"] += 1

            for raw, size, bold, y0 in lines:
                put_tables(y0)
                kind = "title" if bold and size >= 20 else "para"   # 보도자료 제목은 큰 굵은 글씨
                text = raw.strip()
                is_new = (cur is None or kind != cur_kind or raw.startswith(" ") or NEW_PARA.match(text)
                          or size <= 10 or (prev_y is not None and 0 < y0 - prev_y > size * 1.9))
                # (쪽이 바뀐 직후 첫 줄은 y 간격 비교를 하지 않는다: 문장이 쪽을 넘어 이어질 수 있음)
                if is_new:
                    end_para()
                    cur, cur_page, cur_kind = [], pno, kind
                cur.append(raw)
                prev_y = y0
            put_tables(float("inf"))
            prev_y = None
        end_para()
        stats["쪽"] = len(doc)
    return Converted(classify(blocks), dict(stats), warnings, dims)


def source_chars(path: Path) -> Counter:
    """원본 PDF의 글자(글자·숫자만) 개수. 변환기가 일부러 버리는 쪽번호·머리말 글자는 뺀다."""
    with pymupdf.open(path) as doc:
        lines = [l for p in doc for l in p.get_text().splitlines()]
    kept = [l for l in lines if not PAGE_NO.match(l.strip()) and l.strip() not in DROPPED]
    return Counter(normalize_for_compare("\n".join(kept)))
