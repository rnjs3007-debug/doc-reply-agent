"""1단계 문서 변환 테스트. 앞부분은 직접 만든 작은 HWPX로 규칙을 하나씩, 뒷부분은 data/docs 실제 파일 전체로 확인한다."""
import json
import zipfile
from pathlib import Path

import pytest

from src.ingest.chunk import MAX_CHARS, make_chunks
from src.ingest.common import DOCS_DIR, Block, Source, blocks_to_markdown, classify, load_sources
from src.ingest.hwpx import convert_hwpx, source_paragraphs
from src.ingest.pdf import convert_pdf

# ---------- 합성 HWPX 만들기 ----------
NS = 'xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'


def P(text="", extra=""):
    return f"<hp:p><hp:run><hp:t>{text}</hp:t>{extra}</hp:run></hp:p>"


def TC(r, c, inner, rs=1, cs=1):
    return (f'<hp:tc><hp:subList>{inner}</hp:subList><hp:cellAddr rowAddr="{r}" colAddr="{c}"/>'
            f'<hp:cellSpan rowSpan="{rs}" colSpan="{cs}"/></hp:tc>')


def TBL(rows, cols, cells):
    """cells: {(행, 열): 안쪽 XML 또는 (안쪽 XML, 세로병합, 가로병합)}"""
    trs = ""
    for r in range(rows):
        tcs = ""
        for (rr, c), v in sorted(cells.items()):
            if rr == r:
                inner, rs, cs = v if isinstance(v, tuple) else (v, 1, 1)
                tcs += TC(r, c, inner, rs, cs)
        trs += f"<hp:tr>{tcs}</hp:tr>"
    return f'<hp:tbl rowCnt="{rows}" colCnt="{cols}">{trs}</hp:tbl>'


def make_hwpx(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "t.hwpx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Contents/section0.xml", f'<?xml version="1.0" encoding="UTF-8"?><hs:sec {NS}>{body}</hs:sec>')
    return path


def md_of(tmp_path, body):
    return blocks_to_markdown(convert_hwpx(make_hwpx(tmp_path, body)).blocks)


# ---------- 글자 추출 ----------
def test_text_after_inline_element_is_kept(tmp_path):
    # <hp:t>앞<hp:fwSpace/>뒤</hp:t> 처럼 요소 뒤에 오는 글(tail)이 단순 추출에서는 사라진다
    body = '<hp:p><hp:run><hp:t>앞<hp:fwSpace/>뒤</hp:t></hp:run></hp:p>'
    assert md_of(tmp_path, body).strip() == "앞 뒤"


def test_private_use_bullet_replaced(tmp_path):
    assert md_of(tmp_path, P("\U000f02fb서비스 제공")).strip() == "·서비스 제공"


def test_decoration_only_paragraph_dropped(tmp_path):
    assert md_of(tmp_path, P("▸") + P("본문")).strip() == "본문"


# ---------- 제목·목록 ----------
def test_heading_levels_from_markers():
    blocks = classify([Block("para", t) for t in ["□ 개요", "○ 항목", "- 세부", "< 붙임 1 > 평가", "□ 방법"]])
    assert [(b.kind, b.level, b.text) for b in blocks] == [
        ("heading", 2, "개요"), ("para", 0, "- 항목"), ("para", 0, "  - 세부"),
        ("heading", 2, "< 붙임 1 > 평가"), ("heading", 3, "방법")]   # 붙임 안의 □는 한 단계 아래


def test_long_sentence_starting_with_marker_is_not_heading():
    long = "□ " + "가" * 100
    assert classify([Block("para", long)])[0].kind == "para"


# ---------- 표 ----------
def test_data_table_becomes_markdown(tmp_path):
    body = P() + "<hp:p><hp:run>" + TBL(2, 2, {(0, 0): P("구분"), (0, 1): P("값"), (1, 0): P("A"), (1, 1): P("1,000억")}) + "</hp:run></hp:p>"
    md = md_of(tmp_path, body)
    assert "| 구분 | 값 |\n|---|---|\n| A | 1,000억 |" in md


def test_rowspan_value_is_repeated_and_colspan_is_blank(tmp_path):
    cells = {(0, 0): P("분류"), (0, 1): P("내용"), (1, 0): (P("OSI"), 2, 1), (1, 1): P("가"), (2, 1): P("나")}
    md = md_of(tmp_path, "<hp:p><hp:run>" + TBL(3, 2, cells) + "</hp:run></hp:p>")
    assert "| OSI | 가 |" in md and "| OSI | 나 |" in md


def test_nested_table_is_flattened_into_cell(tmp_path):
    inner = "<hp:p><hp:run>" + TBL(2, 2, {(0, 0): P("a"), (0, 1): P("b"), (1, 0): P("c"), (1, 1): P("d")}) + "</hp:run></hp:p>"
    outer = TBL(2, 2, {(0, 0): P("h1"), (0, 1): P("h2"), (1, 0): P("x"), (1, 1): inner})
    conv = convert_hwpx(make_hwpx(tmp_path, "<hp:p><hp:run>" + outer + "</hp:run></hp:p>"))
    assert conv.stats["표_중첩표(글로 풂)"] == 1
    assert "[표: a / b ; c / d]" in blocks_to_markdown(conv.blocks)


def test_empty_table_is_dropped(tmp_path):
    conv = convert_hwpx(make_hwpx(tmp_path, "<hp:p><hp:run>" + TBL(1, 3, {(0, 0): P(), (0, 1): P(), (0, 2): P()}) + "</hp:run></hp:p>"))
    assert conv.blocks == [] and conv.stats["표_빈표(버림)"] == 1


def test_one_cell_box_is_unwrapped_not_a_table(tmp_path):
    box = TBL(1, 1, {(0, 0): P("첫 줄") + P("둘째 줄")})
    md = md_of(tmp_path, "<hp:p><hp:run>" + box + "</hp:run></hp:p>")
    assert "|" not in md and "첫 줄" in md and "둘째 줄" in md


def test_2x1_table_gives_title_and_subtitle(tmp_path):
    t = TBL(2, 1, {(0, 0): P("제목입니다"), (1, 0): P("- 부제")})
    blocks = convert_hwpx(make_hwpx(tmp_path, "<hp:p><hp:run>" + t + "</hp:run></hp:p>")).blocks
    assert blocks[0].kind == "heading" and blocks[0].level == 1 and blocks[0].text == "제목입니다"


def test_heading_inside_box_does_not_leak_out_of_box(tmp_path):
    box = TBL(1, 1, {(0, 0): P("《 예산 》") + P("□ 안전") + P("① 사업 : 70억")})
    body = "<hp:p><hp:run>" + box + "</hp:run></hp:p>" + P("상자 밖 본문")
    conv = convert_hwpx(make_hwpx(tmp_path, body))
    src = Source("99", "기관", "2026-01-01")
    chunks = make_chunks(conv.blocks, src, "t.hwpx")
    assert chunks[0]["section"] == "《 예산 》 > 안전"
    assert chunks[-1]["text"] == "상자 밖 본문" and "안전" not in chunks[-1]["section"]


def test_not_a_hwpx_raises(tmp_path):
    path = tmp_path / "x.hwpx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("hello.txt", "x")
    with pytest.raises(ValueError):
        convert_hwpx(path)


# ---------- 청크 ----------
SRC = Source("03", "행정안전부", "2026-08-24")


def test_chunk_id_and_metadata():
    ch = make_chunks([Block("heading", "제목", 1), Block("para", "본문")], SRC, "03_x.hwpx")
    assert ch[0] == {"chunk_id": "03_0001", "doc_id": "03", "source_file": "03_x.hwpx", "agency": "행정안전부",
                     "date": "2026-08-24", "section": "제목", "page": None, "text": "본문"}


def test_chunks_do_not_cross_section_boundary():
    blocks = [Block("heading", "A", 2), Block("para", "가"), Block("heading", "B", 2), Block("para", "나")]
    ch = make_chunks(blocks, SRC, "f")
    assert [(c["section"], c["text"]) for c in ch] == [("A", "가"), ("B", "나")]


def test_table_is_its_own_chunk_with_caption():
    md = "| a | b |\n|---|---|\n| 1 | 2 |"
    ch = make_chunks([Block("para", "앞 문단"), Block("para", "< 표 제목 >"), Block("table", md, rows=[])], SRC, "f")
    assert ch[0]["text"] == "앞 문단" and ch[1]["text"] == "< 표 제목 >\n" + md


def test_big_table_is_split_by_rows_with_header_repeated():
    rows = "\n".join(f"| {i} | {'x' * 100} |" for i in range(20))
    md = "| h1 | h2 |\n|---|---|\n" + rows
    ch = make_chunks([Block("table", md, rows=[])], SRC, "f")
    assert len(ch) > 1 and all(c["text"].startswith("| h1 | h2 |\n|---|---|") for c in ch)
    assert all(len(c["text"]) <= MAX_CHARS + 120 for c in ch)


def test_long_paragraph_split_at_sentence_not_in_date():
    sent = "2026. 12. 3. 확정되었다. "
    ch = make_chunks([Block("para", (sent * 60).strip())], SRC, "f")
    assert len(ch) > 1 and all(len(c["text"]) <= MAX_CHARS for c in ch)
    assert all(c["text"].endswith("확정되었다.") for c in ch)        # 날짜 중간(“2026.”)에서 안 잘림


def test_page_is_start_page_of_chunk():
    ch = make_chunks([Block("para", "가", page=2), Block("para", "나", page=3)], SRC, "f")
    assert ch[0]["page"] == 2


# ---------- 출처 메타데이터 ----------
def test_sources_parse():
    s = load_sources()
    assert len(s) == 31      # 01~13 + 14~31(2026-12-05에 추가)
    assert (s["03"].agency, s["03"].date) == ("행정안전부", "2026-08-24")
    assert (s["11"].agency, s["12"].agency) == ("법제처", "지식재산처")


# ---------- 실제 문서 전체 ----------
FILES = sorted(p for p in DOCS_DIR.glob("*") if p.suffix in {".hwpx", ".pdf"})


@pytest.fixture(scope="module")
def converted():
    return {p.name[:2]: (p, convert_hwpx(p) if p.suffix == ".hwpx" else convert_pdf(p)) for p in FILES}


def test_all_31_documents_convert(converted):
    assert len(FILES) == 31 and len(converted) == 31
    assert all(any(b.kind == "para" for b in c.blocks) for _, c in converted.values())


def test_hwpx_no_paragraph_lost(converted):
    for doc_id, (path, conv) in converted.items():
        if path.suffix != ".hwpx":
            continue
        md = "".join(c for c in blocks_to_markdown(conv.blocks) if c.isalnum())
        missing = [p[:20] for p in source_paragraphs(path) if p not in md]
        assert missing == [], f"{doc_id} 누락: {missing}"


def test_table_size_matches_source(converted):
    for doc_id, (_, conv) in converted.items():
        assert all(src == out for src, out in conv.table_dims), f"{doc_id}: {conv.table_dims}"


def test_real_tables_preserved_as_markdown(converted):
    _, conv = converted["13"]
    md = blocks_to_markdown(conv.blocks)
    assert "| 2026<br>순위 | 국가 |" in md                       # 11행 7열 순위표
    assert "| 1 | 대한민국 | 0.9794 |" in md
    assert conv.stats["표_데이터"] >= 4


def test_one_cell_budget_box_in_doc10_is_text_not_table(converted):
    md = blocks_to_markdown(converted["10"][1].blocks)
    assert "'27년2조 5,600억" in md and "| ① 지역사랑상품권" not in md


def test_pdf_keeps_page_numbers(converted):
    for doc_id in ("06", "07", "11"):
        blocks = converted[doc_id][1].blocks
        pages = {b.page for b in blocks if b.kind != "scope"}
        assert pages <= {1, 2, 3} and {1, 2} <= pages
    assert all(b.page is None for b in converted["03"][1].blocks)    # HWPX는 쪽 정보가 없다


def test_pdf_lines_joined_into_sentences(converted):
    md = blocks_to_markdown(converted["06"][1].blocks)
    assert "참가작을 11월 11일까지 접수한다고 밝혔다." in md           # 줄 끝에서 끊긴 문장이 이어짐
    assert "정부혁신박람회" in md                                     # 단어 중간 줄바꿈에서 공백이 안 생김


def test_real_chunks_file_fields_and_metadata():
    path = Path("data/processed/chunks.jsonl")
    if not path.exists():
        pytest.skip("python -m src.ingest 를 먼저 실행")
    chunks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    fields = {"chunk_id", "doc_id", "source_file", "agency", "date", "section", "page", "text"}
    assert chunks and all(set(c) == fields for c in chunks)
    assert len({c["chunk_id"] for c in chunks}) == len(chunks)
    assert {c["doc_id"] for c in chunks} == {f"{i:02d}" for i in range(1, 32)}
    assert all(c["text"].strip() and c["agency"] and c["date"] for c in chunks)
    assert all(c["section"] for c in chunks)       # 제목 상자를 못 찾은 18·22·24번도 첫 문단을 제목으로 써서 비지 않음
    assert all(c["chunk_id"].startswith(c["doc_id"] + "_") for c in chunks)
    ten = [c for c in chunks if c["doc_id"] == "10"]
    assert (ten[0]["agency"], ten[0]["date"]) == ("행정안전부", "2026-12-03")
    body = next(c for c in ten if c["text"].startswith("첫째"))
    assert "국민안전" not in body["section"]          # 상자 안 제목이 본문 절 이름으로 새지 않음


def test_title_fallback_when_no_title_box():
    """제목 상자(단계 1 제목)가 없으면 '보도시점' 다음 첫 문단을 제목(section)으로 쓰고, 본문 청크에는 넣지 않는다."""
    blocks = [Block("para", "보도시점 즉시 배포 2026. 11. 25.(수)"), Block("para", "법령정보 실험실에 초대합니다!"), Block("para", "본문 한 문단")]
    ch = make_chunks(blocks, SRC, "f")
    assert [(c["section"], c["text"]) for c in ch] == [("법령정보 실험실에 초대합니다!", "보도시점 즉시 배포 2026. 11. 25.(수)\n본문 한 문단")]


def test_title_fallback_not_used_when_title_exists():
    ch = make_chunks([Block("heading", "진짜 제목", 1), Block("para", "첫 문단입니다 길어요")], SRC, "f")
    assert [(c["section"], c["text"]) for c in ch] == [("진짜 제목", "첫 문단입니다 길어요")]


def test_chunks_01_to_13_byte_identical_to_first_ingest():
    """제목 대비 로직·문서 추가 뒤에도 01~13번 청크(ID·텍스트·section·메타 전부)가 처음 변환 결과와 같아야 기존 시험지 정답이 유효하다."""
    import hashlib
    path = Path("data/processed/chunks.jsonl")
    if not path.exists():
        pytest.skip("python -m src.ingest 를 먼저 실행")
    want = json.loads(Path("tests/fixtures/chunks_01_13.sha256.json").read_text())
    got = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        c = json.loads(line)
        if int(c["doc_id"]) <= 13:
            got[c["chunk_id"]] = hashlib.sha256(json.dumps(c, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert got == want
