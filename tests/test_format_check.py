from eval.format_check import check_format

OK = """1. 질의 요지: 예산을 묻는 질의임
2. 답변:
   - 예산은 86조 2,971억 원으로 확정됨 [근거1]
3. 근거 목록:
   - [근거1] 10.hwpx · 예산 · 원문…
4. 확인 필요 사항:
   - 없음"""


def test_ok():
    assert check_format(OK) == {"sections": True, "cites": True, "evidence_list": True}


def test_missing_section():
    r = check_format(OK.replace("4. 확인 필요 사항:", "확인:"))
    assert r["sections"] is False


def test_wrong_order():
    swapped = OK.replace("2. 답변:", "TMP").replace("3. 근거 목록:", "2. 답변:").replace("TMP", "3. 근거 목록:")
    assert check_format(swapped)["sections"] is False


def test_sentence_without_cite():
    assert check_format(OK.replace("확정됨 [근거1]", "확정됨"))["cites"] is False


def test_cite_not_in_evidence_list():
    assert check_format(OK.replace("[근거1] 10.hwpx", "[근거2] 10.hwpx"))["evidence_list"] is False


def test_empty_answer_has_no_cite_problem():
    empty = OK.replace("   - 예산은 86조 2,971억 원으로 확정됨 [근거1]\n", "").replace("   - [근거1] 10.hwpx · 예산 · 원문…", "   (인용된 근거 없음)")
    assert check_format(empty) == {"sections": True, "cites": True, "evidence_list": True}
