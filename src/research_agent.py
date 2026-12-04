"""7단계 조사 에이전트: 질의를 하위 질문으로 나누고, 도구로 필요한 만큼 검색한 뒤 "근거가 모였다"고 판단하면 초안 단계로 넘긴다.

도구 2개 (LLM이 직접 고르는 자유 도구 호출이 아니라, 코드가 정한 순서 안에서 LLM이 '무엇을 찾을지'만 정한다 → 호출 수 상한이 코드로 보장됨):
  search_docs(query)      : 벡터 검색 상위 k개
  read_section(chunk_id)  : 같은 문서의 앞뒤 문단(표·목록이 청크 경계에서 잘렸을 때)

종료 조건 (하나라도 해당하면 멈춤, 모두 코드에 상수로 있음):
  ① 점검 단계가 enough=true  ② 검색 라운드가 MAX_ROUNDS에 도달  ③ 새 검색이 새 청크를 하나도 못 가져옴(진전 없음)
  ④ 계획·점검 응답을 못 읽음(그때까지 모은 근거로 진행)  ⑤ 검색 횟수가 MAX_SEARCHES에 도달
LLM 호출: 계획 1회 + 점검 라운드당 1회 → 최소 2회, 최대 1 + MAX_ROUNDS = 3회.
"""
import re

from . import prompts
from .guard import sanitize_evidence

MAX_SUB = 3          # 하위 질문 수 상한
MAX_ROUNDS = 2       # 검색→점검 반복 상한 (두 번째 라운드까지만 보충 검색)
MAX_SEARCHES = 6     # 한 질의에서 search_docs를 부르는 총 횟수 상한
MAX_EVIDENCE = 8     # 초안에 넘기는 근거 수 상한 (프롬프트가 길어지면 잘림·비용 증가)
K_MAIN, K_SUB = 5, 3


def read_section(chunk_id: str, chunks: list[dict], span: int = 1) -> list[dict]:
    """chunk_id의 앞뒤 span개 청크 (같은 문서만). 없는 id면 빈 목록."""
    ids = [c["chunk_id"] for c in chunks]
    if chunk_id not in ids:
        return []
    i = ids.index(chunk_id)
    doc = chunks[i]["doc_id"]
    return [chunks[j] for j in range(max(0, i - span), min(len(chunks), i + span + 1)) if j != i and chunks[j]["doc_id"] == doc]


def _json(llm, prompt: str) -> dict | None:
    from .graph import _text, parse_json
    try:
        return parse_json(_text(llm.invoke(prompt)))
    except (ValueError, TypeError):
        return None
    except Exception as e:      # json.JSONDecodeError는 ValueError의 하위 클래스. 그 밖(API 오류)은 위로 올린다
        raise e


def _interleave(lists: list[list[dict]]) -> list[dict]:
    """질의별 결과를 1위끼리, 2위끼리 번갈아 합친다 (중복 청크는 처음 나온 것만). 하위 질문의 정답이 앞 5개 안에 들어오게 하려는 순서."""
    out, seen = [], set()
    for rank in range(max(map(len, lists), default=0)):
        for lst in lists:
            if rank < len(lst) and lst[rank]["chunk_id"] not in seen:
                seen.add(lst[rank]["chunk_id"])
                out.append(lst[rank])
    return out


def gather(question: str, llm, search, chunks: list[dict]) -> dict:
    """근거를 모아 {hits, calls, searches, rounds, stop, subs, log}를 돌려준다. hits는 graph의 retrieve와 같은 모양."""
    calls, searches, log = 0, 0, []
    lists: list[list[dict]] = []

    def do_search(q: str, k: int) -> list[dict]:
        nonlocal searches
        searches += 1
        res = search(q, k=k)
        log.append(f"search_docs({q[:40]!r}) → {[h['chunk_id'] for h in res]}")
        return res

    plan = _json(llm, prompts.PLAN.format(notice=prompts.DATA_NOTICE, max_sub=MAX_SUB, question=question)); calls += 1
    subs = [str(x) for x in (plan or {}).get("sub_questions", []) if str(x).strip()][:MAX_SUB]
    stop = "계획 응답을 못 읽음(원 질의만 검색)" if plan is None else None
    lists.append(do_search(question, K_MAIN))                                  # 원 질의 검색은 항상 포함 → 기준선보다 나빠지지 않게
    for s in subs:
        if s.strip() != question.strip() and searches < MAX_SEARCHES:
            lists.append(do_search(s, K_SUB))
    pool = _interleave(lists)
    rounds = 0
    while stop is None:
        rounds += 1
        ev = "\n".join(f"{n}: {h['source_file'][:30]} · {h['section'][:30]} — {re.sub(chr(10), ' ', sanitize_evidence(h['text'])[0])[:90]}" for n, h in enumerate(pool[:MAX_EVIDENCE], 1))
        chk = _json(llm, prompts.CHECK.format(notice=prompts.DATA_NOTICE, question=question, subs=subs or "(없음)", evidence=ev, max_new=2)); calls += 1
        if chk is None:
            stop = "점검 응답을 못 읽음(모은 근거로 진행)"
        elif chk.get("enough", True):
            stop = "근거가 모였다고 판단"
        elif rounds >= MAX_ROUNDS:
            stop = f"최대 {MAX_ROUNDS}라운드 도달"
        else:
            before = {h["chunk_id"] for h in pool}
            new: list[list[dict]] = []
            for qq in [str(x) for x in chk.get("missing_queries", [])][:2]:
                if searches < MAX_SEARCHES:
                    new.append(do_search(qq, K_SUB))
            for n in chk.get("expand", [])[:2]:
                if isinstance(n, int) and 1 <= n <= len(pool[:MAX_EVIDENCE]):
                    nb = read_section(pool[n - 1]["chunk_id"], chunks)
                    log.append(f"read_section({pool[n - 1]['chunk_id']}) → {[c['chunk_id'] for c in nb]}")
                    new.append([{**c, "score": pool[n - 1]["score"]} for c in nb])   # 이웃 청크는 원 청크의 유사도를 물려받는다(문턱 계산에는 쓰이지 않음)
            pool = _interleave([pool, *new])
            if {h["chunk_id"] for h in pool} == before:
                stop = "진전 없음(새 근거가 없음)"
            elif searches >= MAX_SEARCHES:
                stop = f"검색 횟수 상한({MAX_SEARCHES}) 도달"
    return {"hits": pool[:MAX_EVIDENCE], "calls": calls, "searches": searches, "rounds": rounds, "stop": stop, "subs": subs, "log": log}
