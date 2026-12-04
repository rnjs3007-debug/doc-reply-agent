"""7단계 조사 에이전트: 가짜 LLM·검색으로 하위 질문 분해, 도구 호출, 종료 조건(상한)을 확인한다. API 호출 없음."""
import json

from src import research_agent as R
from src.graph import ask, build_graph


class Msg:
    def __init__(self, c): self.content = c


class Script:
    """호출 순서대로 JSON 답을 돌려준다 (프롬프트는 기록)."""
    def __init__(self, *replies): self.r, self.prompts = list(replies), []
    def invoke(self, prompt):
        self.prompts.append(prompt)
        return Msg(self.r.pop(0) if self.r else "{}")


CH = [{"chunk_id": f"A_{i:04d}", "doc_id": "A", "source_file": "a.hwpx", "section": f"절{i}", "page": None, "score": 0.9 - i / 100,
       "text": f"문단 {i}"} for i in range(1, 8)] + [{"chunk_id": "B_0001", "doc_id": "B", "source_file": "b.hwpx", "section": "다른문서", "page": None, "score": 0.5, "text": "다른 문서"}]
BY = {c["chunk_id"]: c for c in CH}


def search_by_query(table):
    calls = []
    def f(q, k=5):
        calls.append(q)
        return [BY[i] for i in table.get(q, ["A_0001"])][:k]
    f.calls = calls
    return f


def plan(*subs): return json.dumps({"sub_questions": list(subs)}, ensure_ascii=False)
def check(enough, missing=(), expand=()): return json.dumps({"enough": enough, "missing_queries": list(missing), "expand": list(expand)}, ensure_ascii=False)


def test_read_section_returns_neighbors_in_same_doc_only():
    assert [c["chunk_id"] for c in R.read_section("A_0007", CH)] == ["A_0006"]
    assert [c["chunk_id"] for c in R.read_section("A_0003", CH)] == ["A_0002", "A_0004"]
    assert R.read_section("없음", CH) == []


def test_stops_when_enough_after_plan_and_one_check():
    llm = Script(plan("하위1", "하위2"), check(True))
    s = search_by_query({"질의": ["A_0001", "A_0002"], "하위1": ["A_0003"], "하위2": ["A_0004"]})
    out = R.gather("질의", llm, s, CH)
    assert out["calls"] == 2 and out["stop"] == "근거가 모였다고 판단" and s.calls == ["질의", "하위1", "하위2"]
    assert [h["chunk_id"] for h in out["hits"]][:4] == ["A_0001", "A_0003", "A_0004", "A_0002"]   # 질의별 1위끼리 번갈아


def test_missing_query_triggers_second_round_then_stops_at_max_rounds():
    llm = Script(plan("하위1"), check(False, missing=["보충검색"]), check(False, missing=["또 보충"]))
    s = search_by_query({"질의": ["A_0001"], "하위1": ["A_0002"], "보충검색": ["A_0005"], "또 보충": ["A_0006"]})
    out = R.gather("질의", llm, s, CH)
    assert out["rounds"] == R.MAX_ROUNDS == 2 and out["calls"] == 3 and "보충검색" in s.calls and "또 보충" not in s.calls
    assert out["stop"] == "최대 2라운드 도달" and "A_0005" in [h["chunk_id"] for h in out["hits"]]


def test_no_progress_stops():
    llm = Script(plan("하위1"), check(False, missing=["같은결과"]), check(True))
    s = search_by_query({"질의": ["A_0001"], "하위1": ["A_0002"], "같은결과": ["A_0001"]})
    out = R.gather("질의", llm, s, CH)
    assert out["stop"] == "진전 없음(새 근거가 없음)" and out["calls"] == 2


def test_expand_uses_read_section():
    llm = Script(plan(), check(False, expand=[1]), check(True))
    s = search_by_query({"질의": ["A_0003"]})
    out = R.gather("질의", llm, s, CH)
    assert {"A_0002", "A_0004"} <= {h["chunk_id"] for h in out["hits"]} and any("read_section" in l for l in out["log"])


def test_unreadable_plan_falls_back_to_original_search():
    llm = Script("JSON 아님")
    s = search_by_query({"질의": ["A_0001", "A_0002"]})
    out = R.gather("질의", llm, s, CH)
    assert out["calls"] == 1 and s.calls == ["질의"] and out["stop"].startswith("계획 응답을 못 읽음") and len(out["hits"]) == 2


def test_evidence_and_sub_question_caps():
    llm = Script(plan("a", "b", "c", "d", "e"), check(True))
    s = search_by_query({"질의": [f"A_000{i}" for i in range(1, 6)]})
    out = R.gather("질의", llm, s, CH)
    assert len(out["hits"]) <= R.MAX_EVIDENCE and len(out["subs"]) == R.MAX_SUB and len(s.calls) <= R.MAX_SEARCHES


def test_graph_with_research_counts_extra_calls():
    draft = json.dumps({"summary": "x", "sufficient": True, "sentences": ["문단 1 확인됨 [근거1]"], "needs_check": []}, ensure_ascii=False)
    judge = json.dumps({"results": [{"i": 0, "supported": True, "reason": ""}]})
    llm = Script(plan("하위1"), check(True), draft, judge)
    g = build_graph(llm=llm, search=search_by_query({"질의": ["A_0001"], "하위1": ["A_0002"]}), research=True, chunks=CH)
    out = ask(g, "질의", "r")
    assert out["llm_calls"] == 4 and out["research"]["calls"] == 2 and out["result"]["status"] == "자동 검증 통과"


def test_research_off_is_unchanged():
    draft = json.dumps({"summary": "x", "sufficient": True, "sentences": ["문단 1 확인됨 [근거1]"], "needs_check": []}, ensure_ascii=False)
    llm = Script(draft, json.dumps({"results": [{"i": 0, "supported": True, "reason": ""}]}))
    g = build_graph(llm=llm, search=search_by_query({"질의": ["A_0001"]}))
    out = ask(g, "질의", "r")
    assert out["llm_calls"] == 2 and out["research"] is None
