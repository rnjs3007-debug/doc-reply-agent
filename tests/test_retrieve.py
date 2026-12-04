import pytest

from eval.run_eval import parse_gold, recall_at_k, summarize
from src.retrieve import embed_text


def test_parse_gold():
    assert parse_gold("a_1; b_2;;c_3 ") == [["a_1"], ["b_2"], ["c_3"]]
    assert parse_gold(None) == []


def test_parse_gold_alternatives():
    assert parse_gold("a|b|c") == [["a", "b", "c"]]
    assert parse_gold("a;b|c;d") == [["a"], ["b", "c"], ["d"]]
    assert parse_gold("a | b") == [["a", "b"]]


def test_parse_gold_primary_only_keeps_first_alternative():
    assert parse_gold("a|b|c;d|e", primary_only=True) == [["a"], ["d"]]


def test_alternative_counts_if_any_found():
    gold = parse_gold("05_0003|05_0001|05_0005")
    assert recall_at_k(["x", "05_0005"], gold) == 1.0
    assert recall_at_k(["x", "y"], gold) == 0.0


def test_compound_with_alternatives_needs_every_group():
    gold = parse_gold("a;b|c;d|c")          # 세 칸. c 하나로 두 칸(b|c, d|c)을 채울 수 있음
    assert recall_at_k(["a", "c"], gold) == 1.0
    assert recall_at_k(["c"], gold) == pytest.approx(2 / 3)
    assert recall_at_k(["a"], gold) == pytest.approx(1 / 3)


def test_old_scoring_is_never_higher_than_new():
    cell = "a|b;c|d"
    for got in (["a"], ["b"], ["d"], ["b", "d"], []):
        assert recall_at_k(got, parse_gold(cell, primary_only=True)) <= recall_at_k(got, parse_gold(cell))


def test_recall_single_and_compound():
    assert recall_at_k(["x", "a", "y"], ["a"]) == 1.0   # 문자열 원소도 허용
    assert recall_at_k(["x", "y"], ["a"]) == 0.0
    assert recall_at_k(["a", "x", "b"], ["a", "b", "c"]) == pytest.approx(2 / 3)


def test_recall_ignores_beyond_k():
    assert recall_at_k(["x", "y", "a"], ["a"], k=2) == 0.0


def test_recall_empty_gold_is_error():
    with pytest.raises(ValueError):
        recall_at_k(["a"], [])


def test_summarize_groups():
    rows = [{"type": "단일", "recall": 1.0}, {"type": "단일", "recall": 0.0}, {"type": "복합", "recall": 0.5}]
    s = summarize(rows)
    assert s["전체"]["recall"] == pytest.approx(0.5)
    assert s["단일"]["all_found"] == 0.5
    assert s["복합"]["all_found"] == 0.0


def test_summarize_empty_group():
    assert summarize([{"type": "단일", "recall": 1.0}])["복합"]["recall"] is None


def test_embed_text_with_section():
    c = {"section": "S", "text": "T"}
    assert embed_text(c, False) == "T" and embed_text(c, True) == "S\nT"


def test_search_real_index():
    """실제 bge-m3로 색인해 확실한 질문 하나가 정답 문서에서 나오는지 (모델 로딩 때문에 느림)."""
    from src.retrieve import build_index, search
    build_index(name="test_chunks")
    hits = search("2027년도 행정안전부 예산 확정 금액", k=5, name="test_chunks")
    assert any(h["chunk_id"] == "10_0001" for h in hits)
    assert all({"chunk_id", "source_file", "section", "text", "score"} <= h.keys() for h in hits)
