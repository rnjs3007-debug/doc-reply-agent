"""HWP 5.0 바이너리 파서 테스트: 레코드·제어 문자·표 단위 테스트 + 실제 HWP/HWPX 쌍 1개로 숫자 재현율 기준."""
import struct
import sys
import types
from pathlib import Path

import pytest

from src.ingest import hwp
from src.ingest.hwp import (TAG_CTRL_HEADER, TAG_LIST_HEADER, TAG_PARA_HEADER, TAG_PARA_TEXT, TAG_TABLE, HwpError, build_tree,
                            decode_para_text, parse_records)


def rec(tag: int, level: int, data: bytes = b"") -> bytes:
    size = len(data)
    if size >= 0xFFF:
        return struct.pack("<II", tag | level << 10 | 0xFFF << 20, size) + data
    return struct.pack("<I", tag | level << 10 | size << 20) + data


def text(s: str) -> bytes:
    return s.encode("utf-16-le")


# ---------- 레코드 ----------
def test_parse_records_header_fields():
    buf = rec(TAG_PARA_HEADER, 0, b"\x01\x02") + rec(TAG_PARA_TEXT, 1, text("가"))
    assert parse_records(buf) == [(TAG_PARA_HEADER, 0, b"\x01\x02"), (TAG_PARA_TEXT, 1, text("가"))]


def test_parse_records_extended_size():
    big = b"x" * 5000                               # 크기 필드가 0xFFF면 뒤 4바이트가 실제 크기
    assert parse_records(rec(TAG_PARA_TEXT, 2, big)) == [(TAG_PARA_TEXT, 2, big)]


def test_parse_records_truncated_raises():
    with pytest.raises(HwpError):
        parse_records(rec(TAG_PARA_TEXT, 0, b"abcd")[:-2])


def test_build_tree_by_level():
    t = build_tree(parse_records(rec(0x42, 0) + rec(0x43, 1) + rec(0x47, 1) + rec(0x4D, 2) + rec(0x42, 0)))
    assert [r.tag for r in t] == [0x42, 0x42] and [k.tag for k in t[0].kids] == [0x43, 0x47] and t[0].kids[1].kids[0].tag == 0x4D


# ---------- 제어 문자 ----------
def test_para_text_plain_and_para_end():
    assert decode_para_text(text("안녕 12") + b"\r\x00") == ("안녕 12", [])


def test_para_text_skips_inline_and_extended_controls():
    ext = struct.pack("<H", 11) + b"\x00" * 12 + struct.pack("<H", 11)       # 확장 컨트롤: 16바이트
    inline = struct.pack("<H", 4) + b"\x00" * 12 + struct.pack("<H", 4)      # 인라인 컨트롤: 16바이트(CTRL_HEADER 없음)
    s, marks = decode_para_text(text("가") + ext + text("나") + inline + text("다") + b"\r\x00")
    assert s == "가나다" and marks == [1]                                    # 확장 컨트롤 위치만 기록


def test_para_text_tab_hyphen_nbsp_linebreak():
    tab = struct.pack("<H", 9) + b"\x00" * 12 + struct.pack("<H", 9)
    raw = text("a") + tab + text("b") + struct.pack("<H", 10) + text("c") + struct.pack("<HHH", 24, 30, 31) + text("d")
    assert decode_para_text(raw)[0] == "a b\nc- " + " d"


def test_para_text_surrogate_pair_kept():
    assert decode_para_text(text("가😀나"))[0] == "가😀나"


# ---------- 표 ----------
def _cell(col, row, cs, rs, s):
    lh = struct.pack("<iIHHHH", 1, 0, col, row, cs, rs) + b"\x00" * 14        # 문단수 4 + 속성 4 + 주소·병합 8 + 나머지
    return rec(TAG_LIST_HEADER, 2, lh) + rec(TAG_PARA_HEADER, 2) + rec(TAG_PARA_TEXT, 3, text(s) + b"\r\x00")


def _table_para(cells, n_rows, n_cols):
    ctrl_text = struct.pack("<H", 11) + b"\x00" * 12 + struct.pack("<H", 11)
    return (rec(TAG_PARA_HEADER, 0) + rec(TAG_PARA_TEXT, 1, ctrl_text + b"\r\x00")
            + rec(TAG_CTRL_HEADER, 1, b" lbt" + b"\x00" * 4)
            + rec(TAG_TABLE, 2, struct.pack("<IHH", 0, n_rows, n_cols) + b"\x00" * 10) + b"".join(cells))


def _convert(buf: bytes):
    ctx = hwp._Ctx()
    blocks = []
    for node in build_tree(parse_records(buf)):
        blocks += hwp._paragraph(node, ctx)
    return blocks, ctx


def test_data_table_becomes_markdown_with_all_cell_text():
    cells = [_cell(0, 0, 1, 1, "구분"), _cell(1, 0, 1, 1, "금액"), _cell(0, 1, 1, 1, "예산"), _cell(1, 1, 1, 1, "86조 2,971억 원"),
             _cell(0, 2, 1, 1, "인원"), _cell(1, 2, 1, 1, "3.2만 명")]
    blocks, ctx = _convert(_table_para(cells, 3, 2))
    assert [b.kind for b in blocks] == ["table"] and ctx.stats["표_데이터"] == 1
    assert blocks[0].rows == [["구분", "금액"], ["예산", "86조 2,971억 원"], ["인원", "3.2만 명"]]
    assert blocks[0].text.startswith("| 구분 | 금액 |")


def test_merged_cell_repeats_value_vertically():
    cells = [_cell(0, 0, 1, 2, "분야"), _cell(1, 0, 1, 1, "가"), _cell(1, 1, 1, 1, "나"), _cell(0, 2, 1, 1, "기타"), _cell(1, 2, 1, 1, "다")]
    blocks, _ = _convert(_table_para(cells, 3, 2))
    assert blocks[0].rows == [["분야", "가"], ["분야", "나"], ["기타", "다"]]        # HWPX 변환기와 같은 규칙(세로 병합=값 반복)


def test_empty_table_dropped_and_text_around_table_kept_in_order():
    ctrl_text = text("앞") + struct.pack("<H", 11) + b"\x00" * 12 + struct.pack("<H", 11) + text("뒤") + b"\r\x00"
    buf = (rec(TAG_PARA_HEADER, 0) + rec(TAG_PARA_TEXT, 1, ctrl_text) + rec(TAG_CTRL_HEADER, 1, b" lbt" + b"\x00" * 4)
           + rec(TAG_TABLE, 2, struct.pack("<IHH", 0, 2, 2) + b"\x00" * 10)
           + _cell(0, 0, 1, 1, "") + _cell(1, 0, 1, 1, "") + _cell(0, 1, 1, 1, "") + _cell(1, 1, 1, 1, ""))
    blocks, ctx = _convert(buf)
    assert [b.text for b in blocks] == ["앞", "뒤"] and ctx.stats["표_빈표(버림)"] == 1


def test_other_controls_do_not_split_paragraph():
    """덧말·머리말 같은 컨트롤은 문단을 끊지 않는다 (끊으면 셀 안에서 <br>이 생김: 벤치마크에서 찾은 버그)."""
    ext = struct.pack("<H", 23) + b"\x00" * 12 + struct.pack("<H", 23)
    buf = rec(TAG_PARA_HEADER, 0) + rec(TAG_PARA_TEXT, 1, text("12. ") + ext + text("밭농업") + b"\r\x00") + rec(TAG_CTRL_HEADER, 1, b"mtud" + b"\x00" * 4)
    blocks, _ = _convert(buf)
    assert [b.text for b in blocks] == ["12. 밭농업"]


# ---------- 열 수 없는 파일 ----------
def test_not_ole_and_hwp3_messages(tmp_path):
    f = tmp_path / "a.hwp"
    f.write_bytes(b"HWP Document File V3.00 " + b"\x00" * 100)
    with pytest.raises(HwpError, match="3.0"):
        hwp.read_streams(f)
    f.write_bytes(b"not an ole file")
    with pytest.raises(HwpError, match="HWP 5.0 파일이 아님"):
        hwp.read_streams(f)


class _FakeOle:
    """FileHeader 속성 비트별 오류 메시지를 확인하기 위한 가짜 OLE (olefile.OleFileIO 흉내)."""
    flags = 0

    def __init__(self, path):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def exists(self, name):
        return name == "FileHeader"

    def openstream(self, name):
        return types.SimpleNamespace(read=lambda: b"HWP Document File".ljust(36, b"\x00") + struct.pack("<I", type(self).flags))

    def listdir(self):
        return []


@pytest.mark.parametrize("flags,msg", [(2, "암호"), (4, "배포용"), (16, "DRM")])
def test_encrypted_distribution_drm_have_clear_errors(monkeypatch, tmp_path, flags, msg):
    import olefile
    monkeypatch.setattr(olefile, "isOleFile", lambda p: True)
    monkeypatch.setattr(olefile, "OleFileIO", type("O", (_FakeOle,), {"flags": flags}))
    with pytest.raises(HwpError, match=msg):
        hwp.read_streams(tmp_path / "x.hwp")


# ---------- 실제 파일 (벤치마크 쌍) ----------
PAIR = "156759501"       # 농촌진흥청 보도자료: 표 2개·그림 포함
BENCH = Path("data/hwp_bench")


@pytest.mark.skipif(not (BENCH / f"{PAIR}.hwp").exists(), reason="data/hwp_bench 파일 없음")
def test_real_pair_number_recall_and_text_similarity():
    from eval.hwp_bench import blocks_text, char_similarity, number_recall, table_recall
    from src.ingest.hwpx import convert_hwpx
    a, b = hwp.convert_hwp(BENCH / f"{PAIR}.hwp"), convert_hwpx(BENCH / f"{PAIR}.hwpx")
    ta, tb = blocks_text(a.blocks), blocks_text(b.blocks)
    recall, n_tokens = number_recall(tb, ta)
    assert n_tokens >= 20 and recall >= 0.95                      # 기준: 숫자·금액·날짜 토큰의 95% 이상
    assert char_similarity(tb, ta)[0] >= 0.95
    assert table_recall(b.blocks, a.blocks)["char_recall"] >= 0.95


@pytest.mark.skipif(not (BENCH / f"{PAIR}.hwp").exists(), reason="data/hwp_bench 파일 없음")
def test_benchmark_metrics_discriminate_unrelated_documents():
    """대조군: 서로 다른 문서끼리 비교하면 점수가 낮아야 한다 (점수가 항상 높게 나오는 지표가 아님을 확인)."""
    from eval.hwp_bench import blocks_text, char_similarity, number_recall
    from src.ingest.hwpx import convert_hwpx
    other = hwp.convert_hwp(BENCH / "156737447.hwp")
    ta, tb = blocks_text(other.blocks), blocks_text(convert_hwpx(BENCH / "156737456.hwpx").blocks)
    assert char_similarity(tb, ta)[0] < 0.3 and number_recall(tb, ta)[0] < 0.3


@pytest.mark.skipif(not (BENCH / f"{PAIR}.hwp").exists(), reason="data/hwp_bench 파일 없음")
def test_ingest_accepts_hwp_and_chunks_have_same_format(tmp_path, monkeypatch):
    """ingest가 .hwp를 받아 HWPX와 같은 형식(마크다운 + chunks.jsonl)으로 낸다. 기존 data/docs는 건드리지 않음(임시 폴더)."""
    import json
    import shutil
    import src.ingest.__main__ as ing
    docs = tmp_path / "docs"
    docs.mkdir()
    shutil.copy(BENCH / f"{PAIR}.hwp", docs / "01_테스트.hwp")
    (docs / "bad.hwp").write_bytes(b"x")                              # 깨진 파일은 건너뛰고 나머지는 계속
    monkeypatch.setattr(ing, "DOCS_DIR", docs)
    monkeypatch.setattr(ing, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(ing, "XLSX", tmp_path / "check.xlsx")
    ing.main()
    chunks = [json.loads(l) for l in (tmp_path / "out" / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
    assert chunks and all(set(c) == {"chunk_id", "doc_id", "source_file", "agency", "date", "section", "page", "text"} for c in chunks)
    assert chunks[0]["chunk_id"] == "01_0001" and chunks[0]["source_file"].endswith(".hwp") and chunks[0]["section"]
