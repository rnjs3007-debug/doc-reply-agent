"""그래프 흐름 테스트: 가짜 LLM·가짜 검색으로 분기만 확인한다 (API 호출 없음)."""
import json

from src.graph import ask, build_graph, parse_json, resume

HITS = [{"chunk_id": "10_0001", "source_file": "10.hwpx", "section": "예산", "page": None, "score": 0.8,
         "text": "2027년도 예산은 86조 2,971억 원으로 확정됐다."}]


class Msg:
    def __init__(self, c): self.content = c


class FakeLLM:
    """호출 순서대로 준비된 답을 돌려준다. 호출 수도 센다."""
    def __init__(self, *replies): self.replies, self.calls = list(replies), 0
    def invoke(self, prompt):
        self.calls += 1
        return Msg(self.replies.pop(0))


def draft(*sents, sufficient=True):
    return json.dumps({"summary": "예산", "sufficient": sufficient, "sentences": list(sents), "needs_check": []}, ensure_ascii=False)


JUDGE_OK = json.dumps({"results": [{"i": 0, "supported": True, "reason": ""}]})
JUDGE_NO = json.dumps({"results": [{"i": 0, "supported": False, "reason": "다름"}]})


def run(llm, hits=HITS):
    g = build_graph(llm=llm, search=lambda q, k=5: hits)
    return g, ask(g, "예산은?", "t")


def test_parse_json_with_wrapping():
    assert parse_json('설명 ```json\n{"a": 1}\n``` 끝') == {"a": 1}


def test_pass_goes_to_finalize():
    llm = FakeLLM(draft("예산은 86조 2,971억 원이다. [근거1]"), JUDGE_OK)
    _, out = run(llm)
    assert out["result"]["status"] == "자동 검증 통과" and llm.calls == 2
    assert "[근거1] 10.hwpx" in out["result"]["text"]


def test_rule_failure_rewrites_once_then_passes():
    llm = FakeLLM(draft("예산은 90조 원이다. [근거1]"), draft("예산은 86조 2,971억 원이다. [근거1]"), JUDGE_OK)
    _, out = run(llm)
    assert out["result"]["status"] == "자동 검증 통과" and llm.calls == 3   # 규칙 실패 시 judge는 부르지 않음


def test_still_failing_after_rewrite_interrupts_then_approve():
    llm = FakeLLM(draft("예산은 90조 원이다. [근거1]"), draft("예산은 91조 원이다. [근거1]"))
    g, out = run(llm)
    assert "interrupt" in out and out["interrupt"]["reason"] == "검증 실패"
    done = resume(g, "t", "approve", "숫자 확인함")
    # 5단계 출력 가드레일: 검증을 통과 못 한 문장은 승인돼도 답변 본문이 아니라 확인 필요 사항으로 간다
    t = done["result"]["text"]
    assert "담당자 메모: 숫자 확인함" in t and "검증 미통과(담당자 확인 필요): 예산은 91조 원이다." in t
    assert t.split("3. 근거 목록")[0].count("91조") == 0


def test_reject_after_interrupt():
    g, out = run(FakeLLM(draft("틀린 90조 원 [근거1]"), draft("틀린 91조 원 [근거1]")))
    assert resume(g, "t", "reject", "근거 다름")["result"]["status"] == "반려"


def test_judge_unsupported_counts_as_failure():
    llm = FakeLLM(draft("예산이 확정됐다. [근거1]"), JUDGE_NO, draft("예산이 확정됐다. [근거1]"), JUDGE_NO)
    _, out = run(llm)
    assert "interrupt" in out and llm.calls == 4   # 질의당 최대 4회


def test_low_score_skips_llm():
    llm = FakeLLM()
    _, out = run(llm, hits=[{**HITS[0], "score": 0.2}])
    assert "interrupt" in out and out["interrupt"]["reason"] == "근거 부족" and llm.calls == 0


def test_model_says_insufficient_goes_to_human_without_rewrite():
    llm = FakeLLM(draft(sufficient=False))
    _, out = run(llm)
    assert out["interrupt"]["reason"] == "근거 부족" and llm.calls == 1


def test_unparsable_draft_is_not_passed():
    llm = FakeLLM("이건 JSON이 아님", "역시 아님")
    _, out = run(llm)
    assert "interrupt" in out


# --- LangChain 구조화 출력 (with_structured_output) 경로 ---
import pytest
from src.graph import invoke_structured
from src.schemas import DraftOut, VerdictList


class StructuredFake:
    """with_structured_output을 지원하는 가짜 모델: 스키마 객체를 그대로 돌려준다."""
    def __init__(self, result=None, error=None): self.result, self.error = result, error
    def with_structured_output(self, schema):
        outer = self
        class _Runner:
            def invoke(self, prompt):
                if outer.error: raise outer.error
                return outer.result
        return _Runner()


def test_invoke_structured_uses_with_structured_output():
    out = invoke_structured(StructuredFake(DraftOut(summary="s", sentences=["a [근거1]"])), DraftOut, "p")
    assert out.sentences == ["a [근거1]"] and out.sufficient is True


def test_invoke_structured_errors_become_value_error():
    with pytest.raises(ValueError):
        invoke_structured(StructuredFake(error=RuntimeError("형식 오류")), DraftOut, "p")
    with pytest.raises(ValueError):
        invoke_structured(StructuredFake(None), DraftOut, "p")


def test_invoke_structured_fallback_validates_json_text():
    out = invoke_structured(FakeLLM('{"results": [{"i": 0, "supported": true}]}'), VerdictList, "p")
    assert out.results[0].supported is True
    with pytest.raises(ValueError):
        invoke_structured(FakeLLM('{"results": [{"i": "x"}]}'), VerdictList, "p")      # 형식 위반은 통과시키지 않음


def test_graph_runs_with_structured_model():
    hits = [{"chunk_id": "10_0001", "source_file": "10.hwpx", "section": "예산", "page": None, "score": 0.8, "text": "예산은 86조 2,971억 원임."}]
    class Both(StructuredFake):
        def __init__(self): self.n = 0
        def with_structured_output(self, schema):
            outer = self
            class R:
                def invoke(self, prompt):
                    outer.n += 1
                    return DraftOut(summary="예산을 묻는 질의임", sentences=["예산은 86조 2,971억 원임 [근거1]"]) if schema is DraftOut \
                        else VerdictList(results=[{"i": 0, "supported": True}])
            return R()
    llm = Both()
    out = ask(build_graph(llm=llm, search=lambda q, k=5: hits, prompt="v2"), "예산은?", "t1")
    assert out["result"]["status"] == "자동 검증 통과" and llm.n == 2


def test_struct_fails_counter_increments_on_unreadable_output():
    """형식 오류 건수(평가에서 센다): 못 읽으면 STRUCT_FAILS가 1 늘고 ValueError는 그대로 올라간다."""
    import src.graph as G
    from src.schemas import DraftOut

    class Bad:
        def invoke(self, p):
            return "JSON 아님"
    before = G.STRUCT_FAILS
    with pytest.raises(ValueError):
        G.invoke_structured(Bad(), DraftOut, "x")
    assert G.STRUCT_FAILS == before + 1
