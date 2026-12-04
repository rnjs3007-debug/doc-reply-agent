from eval.compare_official import md_tables, norm_map, numbers, uncovered_spans


def test_norm_map_drops_spaces_and_symbols():
    assert norm_map("86조 2,971억 (확정)")[0] == "86조2971억확정"


def test_uncovered_spans_finds_missing_sentence():
    a = norm_map("첫 문장은 같다. 이 문장은 변환본에 빠졌다. 마지막 문장도 같다.")[0]
    b = norm_map("첫 문장은 같다. 마지막 문장도 같다.")[0]
    spans = uncovered_spans(a, b)
    assert spans and "빠졌" in a[spans[0][0]:spans[0][1]]
    assert uncovered_spans(a, a) == []


def test_numbers_counts_tokens():
    assert numbers("1,035팀 1,610명 1,035개")["1,035"] == 2


def test_md_tables_parses_rows_and_skips_separator():
    t = md_tables("글\n| a | b<br>c |\n|---|---|\n| 1 | 2 |\n글")
    assert t == [[["a", "b c"], ["1", "2"]]]
