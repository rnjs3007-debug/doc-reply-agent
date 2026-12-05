"""LangGraph: retrieve → draft → verify → (통과) finalize
                                   ↘ (실패) draft 1회 재작성 → 그래도 실패 / 근거 부족 → human_review(interrupt) → finalize

LLM 호출: draft 1 + judge 1, 재작성하면 +2 → 질의 1건당 최대 4회. 검색 점수로 근거 부족이면 0회로 바로 사람에게.
"""
import json
import re
from typing import TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import prompts
from .guard import mask_pii, sanitize_evidence
from .schemas import DraftOut, VerdictList
from .style import STYLE_SPEC
from .verify import check_answer, evidence_insufficient

MAX_REWRITES = 1
K = 5


class State(TypedDict, total=False):
    question: str
    hits: list[dict]
    evidence: dict[int, str]      # {근거 번호: 원문}
    draft: dict                    # summary / sufficient / sentences / needs_check
    issues: list[dict]
    rewrites: int
    insufficient: bool
    human: dict                    # 사람이 내린 결정 {action, note}
    result: dict                   # 최종 결과 {status, text}
    llm_calls: int
    research: dict                 # 조사 에이전트 기록 (옵션을 켠 경우)
    guard: dict                    # 가드레일 기록 {pii: [...], removed: [{chunk_id, sentence}]}


def parse_json(text: str) -> dict:
    """모델이 앞뒤에 말을 붙이거나 ```json 으로 감싸도 첫 JSON 객체를 꺼낸다. 못 읽으면 ValueError."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("JSON을 찾지 못함")
    return json.loads(m.group())


STRUCT_FAILS = 0     # 구조화 출력을 못 읽은 누적 횟수 (평가에서 '형식 오류 건수'로 센다)


def invoke_structured(llm, schema, prompt: str):
    """호출 실패를 STRUCT_FAILS에 세고 그대로 다시 던진다."""
    global STRUCT_FAILS
    try:
        return _invoke_structured(llm, schema, prompt)
    except ValueError:
        STRUCT_FAILS += 1
        raise


def _invoke_structured(llm, schema, prompt: str):
    """LLM 답을 Pydantic 객체로 받는다. 실제 모델(ChatAnthropic)은 with_structured_output으로 형식을 강제하고,
    그 기능이 없는 가짜 모델(테스트)·다른 제공자는 예전처럼 JSON을 잘라 읽어 같은 검증을 거친다. 못 읽으면 ValueError."""
    if hasattr(llm, "with_structured_output"):
        try:
            out = llm.with_structured_output(schema).invoke(prompt)
        except Exception as e:                         # 형식 오류·API 오류 모두 '못 읽음'으로 처리해 호출 쪽 기존 처리(빈 답/판정 없음)를 탄다
            raise ValueError(f"구조화 출력 실패: {e}") from e
        if out is None:
            raise ValueError("구조화 출력이 비어 있음")
        return out
    try:
        return schema.model_validate(parse_json(_text(llm.invoke(prompt))))
    except Exception as e:
        raise ValueError(f"JSON 검증 실패: {e}") from e


def _text(msg) -> str:
    c = msg.content
    return c if isinstance(c, str) else "".join(b.get("text", "") for b in c if isinstance(b, dict))


def _all_chunks():
    from .retrieve import load_chunks
    return load_chunks()


def _strip_cites(t: str) -> str:
    return re.sub(r"\s*\[근거\d+\]", "", t).strip()


def _one_line(t: str) -> str:
    return re.sub(r"\s+", " ", t)


def _evidence_block(evidence: dict[int, str], hits: list[dict]) -> str:
    return "\n\n".join(f"[근거{n}] ({h['source_file']} · {h['section']})\n{evidence[n]}" for n, h in enumerate(hits, 1))


def build_graph(llm=None, search=None, checkpointer=None, prompt: str = "v1", research: bool = False, chunks=None, k: int = K):
    """llm / search를 밖에서 넣을 수 있게 해 둔다 (테스트에서 가짜로 바꾸기 위함). 기본은 실제 모델·검색."""
    if llm is None:
        from .llm import make_llm
        llm = make_llm("agent")
    if search is None:
        from .retrieve import search as _search
        search = _search

    prompt_version = prompt

    def retrieve(s: State):
        question, pii = mask_pii(s["question"])      # 개인정보는 검색·모델에 닿기 전에 가린다
        hits, removed, calls0, info = [], [], 0, None
        if research:                                  # 7단계: 하위 질문 분해 + 보충 검색 (옵션. 끄면 기존 한 번 검색)
            from .research_agent import gather
            info = gather(question, llm, search, chunks or _all_chunks())
            raw, calls0 = info["hits"], info["calls"]
        else:
            raw = search(question, k=k)
        for h in raw:
            clean, rem = sanitize_evidence(h["text"])  # 근거 속 지시문을 모델에 보여 주기 전에 도려낸다
            removed += [{"chunk_id": h["chunk_id"], "sentence": x} for x in rem]
            hits.append({**h, "text": clean})
        return {"question": question, "guard": {"pii": pii, "removed": removed}, "hits": hits,
                "evidence": {n: h["text"] for n, h in enumerate(hits, 1)}, "rewrites": 0, "llm_calls": calls0,
                "research": ({k: info[k] for k in ("calls", "searches", "rounds", "stop", "subs", "log")} if info else None),
                "insufficient": evidence_insufficient([h["score"] for h in hits])}

    def draft(s: State):
        fb = prompts.FEEDBACK.format(issues="\n".join(f"- {i['detail']}" for i in s["issues"])) if s.get("issues") else ""
        prompt = prompts.DRAFTS[prompt_version].format(notice=prompts.DATA_NOTICE, style=STYLE_SPEC, feedback=fb, question=s["question"],
                                         evidence=_evidence_block(s["evidence"], s["hits"]))
        calls = s["llm_calls"] + 1
        try:
            d = invoke_structured(llm, DraftOut, prompt).model_dump()
        except ValueError:
            d = {"summary": "", "sufficient": True, "sentences": [], "needs_check": []}   # 빈 답 → verify가 empty로 잡는다
        return {"draft": d, "llm_calls": calls, "rewrites": s["rewrites"] + (1 if s.get("issues") else 0)}

    def verify(s: State):
        d = s["draft"]
        if not d["sufficient"]:
            return {"insufficient": True, "issues": [{"kind": "insufficient", "detail": "모델이 근거만으로 답할 수 없다고 판단"}]}
        issues = [i.__dict__ for i in check_answer(d["sentences"], s["evidence"])]
        calls = s["llm_calls"]
        if not issues:   # 코드 검사를 통과한 것만 LLM에게 의미 판정을 맡긴다 (호출 절약)
            sents = "\n".join(f"{k}. {t}" for k, t in enumerate(d["sentences"]))
            prompt = prompts.JUDGE_V1.format(notice=prompts.DATA_NOTICE, sentences=sents,
                                             evidence=_evidence_block(s["evidence"], s["hits"]))
            calls += 1
            try:
                judged = {r["i"]: r for r in invoke_structured(llm, VerdictList, prompt).model_dump()["results"]}
            except ValueError:
                judged = {}
            for k in range(len(d["sentences"])):
                r = judged.get(k)
                if r is None:   # 판정이 안 온 문장은 통과시키지 않는다
                    issues.append({"kind": "unsupported", "sentence": k, "detail": "LLM 판정 결과 없음"})
                elif not r.get("supported"):
                    issues.append({"kind": "unsupported", "sentence": k, "detail": f"근거가 뒷받침하지 않음: {r.get('reason', '')}"})
        return {"issues": issues, "llm_calls": calls}

    def route_after_retrieve(s: State):
        return "human_review" if s["insufficient"] else "draft"

    def route_after_verify(s: State):
        if not s["issues"]:
            return "finalize"
        if s.get("insufficient") or s["rewrites"] >= MAX_REWRITES:
            return "human_review"
        return "draft"

    def human_review(s: State):
        # interrupt: 여기서 멈추고 체크포인트에 저장. Command(resume=...)으로 이어서 실행된다
        decision = interrupt({"question": s["question"], "reason": "근거 부족" if s["insufficient"] else "검증 실패",
                              "issues": s.get("issues", []), "draft": s.get("draft"),
                              "evidence": [{"n": n, "source": h["source_file"], "section": h["section"], "score": round(h["score"], 3), "text": h["text"]}
                                           for n, h in enumerate(s["hits"], 1)]})
        return {"human": decision}

    def finalize(s: State):
        human = s.get("human")
        if human and human.get("action") != "approve":
            return {"result": {"status": "반려", "text": f"담당자가 반려했습니다. 사유: {human.get('note', '')}"}}
        d = s["draft"]
        # 출력 가드레일: 마지막 검증에서 문제가 난 문장은 담당자가 승인해도 답변 본문에 두지 않고 '확인 필요 사항'으로 옮긴다
        bad = {i["sentence"] for i in s.get("issues", []) if i.get("sentence", -1) >= 0}
        moved = [f"검증 미통과(담당자 확인 필요): {_strip_cites(t)}" for k, t in enumerate(d["sentences"]) if k in bad]
        d = {**d, "sentences": [t for k, t in enumerate(d["sentences"]) if k not in bad], "needs_check": list(d["needs_check"]) + moved}
        status = "자동 검증 통과" if not human else ("담당자 승인" if d["sentences"] else "답변 없음(근거 부족) — 담당자 확인 필요")
        sources = "\n".join(
            f"   - [근거{n}] {h['source_file']} · {('p.%s' % h['page']) if h.get('page') else h['section']} · "
            f"{_one_line(h['text'])[:80]}…" for n, h in enumerate(s["hits"], 1)
            if f"[근거{n}]" in " ".join(d["sentences"]))
        needs = list(d["needs_check"]) + ([f"담당자 메모: {human['note']}"] if human and human.get("note") else [])
        if not d["sentences"]:
            needs.append("근거 문서에서 답을 찾지 못함. 담당자 직접 확인 필요함")
        text = (f"1. 질의 요지: {d['summary'] or s['question']}\n2. 답변:\n"
                + "\n".join(f"   - {t}" for t in d["sentences"])
                + f"\n3. 근거 목록:\n{sources or '   (인용된 근거 없음)'}\n4. 확인 필요 사항:\n"
                + ("\n".join(f"   - {n}" for n in needs) or "   - 없음"))
        return {"result": {"status": status, "text": text}}

    g = StateGraph(State)
    for name, fn in [("retrieve", retrieve), ("draft", draft), ("verify", verify), ("human_review", human_review), ("finalize", finalize)]:
        g.add_node(name, fn)
    g.add_edge(START, "retrieve")
    g.add_conditional_edges("retrieve", route_after_retrieve, ["human_review", "draft"])
    g.add_edge("draft", "verify")
    g.add_conditional_edges("verify", route_after_verify, ["finalize", "human_review", "draft"])
    g.add_edge("human_review", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


def ask(graph, question: str, thread_id: str):
    """질의 실행. 결과 dict 또는 중단 시 {'interrupt': 검토 요청 내용}."""
    cfg = {"configurable": {"thread_id": thread_id}}
    out = graph.invoke({"question": question}, cfg)
    return {"interrupt": out["__interrupt__"][0].value} if "__interrupt__" in out else out


def resume(graph, thread_id: str, action: str, note: str = ""):
    cfg = {"configurable": {"thread_id": thread_id}}
    return graph.invoke(Command(resume={"action": action, "note": note}), cfg)
