from src.verify import (Issue, check_answer, check_sentence, citations, evidence_insufficient, number_in_evidence,
                        numbers_with_unit)

EV = {1: "2027년도 예산은 86조 2,971억 원으로 확정됐다. 증가율은 12.2%이다.",
      2: "결선은 11월 25일(수) 열리며 1,035팀 1,610명이 참가했다."}


def kinds(issues):
    return [i.kind for i in issues]


def test_citations():
    assert citations("가나다 [근거1][근거 2].") == [1, 2]
    assert citations("없음") == []


def test_numbers_with_unit_strip_commas_and_cites():
    assert numbers_with_unit("1,035팀과 12.2% [근거1]") == ["1035팀", "12.2%"]


def test_pass_case():
    s = "예산은 86조 2,971억 원으로 확정됐다. [근거1]"
    assert check_sentence(0, s, EV) == []


def test_pass_multiple_cites():
    s = "1,035팀 1,610명이 참가했고 증가율은 12.2%였다. [근거1][근거2]"
    assert check_sentence(0, s, EV) == []


def test_fail_no_cite():
    assert kinds(check_sentence(0, "근거 표시 없는 문장이다.", EV)) == ["no_cite"]


def test_fail_cite_not_retrieved():
    assert kinds(check_sentence(0, "예산이 확정됐다. [근거9]", EV)) == ["bad_cite"]


def test_fail_number_not_in_evidence():
    iss = check_sentence(0, "예산은 87조 원이다. [근거1]", EV)
    assert kinds(iss) == ["number"] and "87조" in iss[0].detail


def test_number_must_be_in_cited_evidence_not_other():
    # 1,610명은 근거2에만 있다. 근거1만 인용하면 실패해야 한다
    assert kinds(check_sentence(0, "1,610명이 참가했다. [근거1]", EV)) == ["number"]


def test_unit_matters():
    assert not number_in_evidence("12.2명", EV[1])
    assert number_in_evidence("12.2%", EV[1])


def test_plain_number_boundary():
    # '2'는 '2027' '2,971'의 일부로 통과하면 안 됨
    assert not number_in_evidence("2", "2027년 2,971억")
    assert number_in_evidence("25", "11월 25일")


def test_date_in_answer():
    assert check_sentence(0, "결선은 11월 25일에 열린다. [근거2]", EV) == []
    assert kinds(check_sentence(0, "결선은 11월 26일에 열린다. [근거2]", EV)) == ["number"]


def test_empty_answer():
    assert kinds(check_answer([], EV)) == ["empty"]


def test_check_answer_indexes_sentences():
    iss = check_answer(["맞는 문장 [근거1]", "표시 없음"], EV)
    assert iss == [Issue("no_cite", 1, "[근거n] 표시가 없음")]


def test_evidence_insufficient():
    assert evidence_insufficient([])
    assert evidence_insufficient([0.2, 0.3])
    assert not evidence_insufficient([0.2, 0.6])


def test_dotted_date_not_false_positive():
    ev = {1: "(일정) ’26. 11. 25.(수) 09:40~15:20"}
    assert check_sentence(0, "결선은 ’26. 11. 25.(수) 09:40에 열린다. [근거1]", ev) == []
    assert kinds(check_sentence(0, "결선은 ’26. 11. 26.에 열린다. [근거1]", ev)) == ["number"]


def test_decimal_compared_as_whole():
    assert not number_in_evidence("0.97", "지수는 0.9794이다")


# ---- 숫자 정규화: 같은 값은 표기가 달라도 같고, 값이나 단위가 다르면 다르다 ----
import pytest

from src.verify import normalize_numbers


@pytest.mark.parametrize("a,b", [
    ("2조 5,600억", "25,600억"),
    ("2조 5,600억", "2.56조"),
    ("86조 2,971억 원", "862,971억 원"),
    ("86조 2,971억 원", "86조 2,971억"),          # 뒤의 '원' 유무
    ("1,035개", "1035개"),
    ("1,720만원", "1,720만 원"),
    ("3.2만 명", "32,000명"),
    ("0.50%", "0.5%"),
])
def test_same_value_different_notation(a, b):
    assert normalize_numbers(a) == normalize_numbers(b)


@pytest.mark.parametrize("a,b", [
    ("2조 5,600억", "2조 5,601억"),
    ("86조 2,971억 원", "86조 2,917억 원"),
    ("1,035개", "1,036개"),
    ("12.2%", "12.3%"),
])
def test_different_value_differs(a, b):
    assert normalize_numbers(a) != normalize_numbers(b)


@pytest.mark.parametrize("a,b", [
    ("68개", "68%"), ("68개", "68명"), ("68원", "68%"), ("68명", "68원"), ("3.2만 명", "3.2만 원"),
])
def test_different_unit_differs(a, b):
    assert normalize_numbers(a) != normalize_numbers(b)


def test_money_vs_people_with_man():
    # '3.2만 명'은 금액이 아니다
    assert normalize_numbers("3.2만 명") == ["32000명"]
    assert normalize_numbers("3.2만 원") == ["M:32000"]


def test_sentence_passes_with_other_notation():
    ev = {1: "'27년 2조 5,600억, 총 86조 2,971억 원, 1,035팀"}
    assert check_sentence(0, "금액은 25,600억 원이다. [근거1]", ev) == []
    assert check_sentence(0, "총액은 862,971억 원이다. [근거1]", ev) == []
    assert check_sentence(0, "2.56조 원이 편성됐다. [근거1]", ev) == []
    assert check_sentence(0, "1035팀이 참가했다. [근거1]", ev) == []


def test_sentence_fails_with_wrong_value_or_unit():
    ev = {1: "'27년 2조 5,600억, 1,035팀"}
    assert kinds(check_sentence(0, "금액은 25,700억 원이다. [근거1]", ev)) == ["number"]
    assert kinds(check_sentence(0, "1,035명이 참가했다. [근거1]", ev)) == ["number"]
    assert kinds(check_sentence(0, "1,035%가 늘었다. [근거1]", ev)) == ["number"]


def test_dotdate_year_normalization():
    ev = {1: "(일정) ’26. 11. 25.(수)"}
    assert check_sentence(0, "결선은 2026. 11. 25.에 열린다. [근거1]", ev) == []
