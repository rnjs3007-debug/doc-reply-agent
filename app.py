"""6단계 화면: 문서 / 질의 / 검토 대기 3개 탭.  실행: streamlit run app.py

- 질의 탭: 질의 → 초안 → 문장별 검증 색(초록=통과, 빨강=문제) + 문장별 근거 펼치기.
  검증을 못 넘으면 사람 검토로 보내고 '검토 대기' 탭에 쌓인다.
- 검토 대기 탭: 승인 / 반려 → 그래프를 이어서 실행(resume).
그래프와 대기 목록은 st.session_state에 둔다 (브라우저 세션마다 독립, MemorySaver는 메모리에만 저장 → 새로고침하면 대기 목록이 사라지는 것이 한계).
테스트에서는 st.session_state["graph"]에 가짜 그래프를 미리 넣어 API 호출 없이 화면 흐름만 확인한다.
"""
import json
import re
import time
import uuid
from collections import Counter
from pathlib import Path

import streamlit as st

from src.graph import build_graph, resume
from src.verify import citations

CHUNKS = Path("data/processed/chunks.jsonl")
PROCESSED = Path("data/processed")
st.set_page_config(page_title="공문서 답변서 초안 에이전트", layout="wide")

# 시연용 예시 질문 (버튼을 누르면 입력칸에 채워짐). 라벨의 기대 결과는 실제로 돌려 본 뒤 확인한 것만 적는다.
EXAMPLES = [
    ("AI 챔피언은 2030년까지 몇 명으로 늘리나?", "자동 통과 예시"),
    ("공공부문 AI 윤리 초안과 최종안의 점검 항목 수는?", "복합 질문 예시"),
    ("2027년 국방부 예산은 얼마인가?", "범위 밖 → 검토 예시"),
]
STEP_LABEL = {"retrieve": "근거 검색", "draft": "초안 작성", "verify": "검증", "human_review": "사람 검토 요청"}


@st.cache_resource(show_spinner="검색 모델과 색인을 불러오는 중...")
def warm_up() -> bool:
    """bge-m3 모델과 Chroma 컬렉션을 화면 시작 때 한 번만 불러온다 (첫 질의가 느려 보이지 않게). 로컬 파일만 쓴다."""
    from src.retrieve import COLLECTION, _collection, _embedder
    _embedder()
    _collection(COLLECTION)
    return True


def _load_short_titles() -> dict:
    p = Path("data/docs/short_titles.json")
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


FORMATS = {".hwpx": "HWPX", ".hwp": "HWP", ".pdf": "PDF"}


def doc_format(source_file: str) -> str:
    """파일 확장자로 본 문서 형식 (HWPX / HWP 5.0 / PDF). 문서 탭에서 어떤 변환기를 거쳤는지 보여 주려는 것."""
    return FORMATS.get(Path(source_file).suffix.lower(), "?")


def short_title(source_file: str, limit: int = 20) -> str:
    """손으로 정한 짧은 제목(data/docs/short_titles.json)을 쓰고, 표에 없으면 파일명에서 꼬리표를 떼어 자동으로 만든다."""
    manual = _load_short_titles().get(Path(source_file).name[:2])
    if manual:
        return manual
    t = re.sub(r"^\d+_\d+\s*", "", Path(source_file).stem)
    t = re.sub(r"\([^)]*\)$", "", t).strip()
    t = re.sub(r"^행안부 보도자료\s*", "", t)
    return t if len(t) <= limit else t[:limit - 1] + "…"


def fill_example(text: str) -> None:
    st.session_state["question"] = text      # on_click은 위젯이 그려지기 전에 실행되므로 입력칸 값을 바꿀 수 있다


def get_graph():
    """조사 에이전트를 켜면 별도 그래프(옵션). 끄면 기존 '검색 한 번' 그래프 — 두 그래프는 세션에 따로 보관한다."""
    key = "graph_research" if st.session_state.get("use_research") else "graph"
    if key not in st.session_state:
        st.session_state[key] = build_graph(prompt="v2", research=key == "graph_research")
    return st.session_state[key]


def issue_map(issues: list[dict]) -> dict[int, list[str]]:
    m: dict[int, list[str]] = {}
    for i in issues:
        if i.get("sentence", -1) >= 0:
            m.setdefault(i["sentence"], []).append(i["detail"])
    return m


CITE = re.compile(r"\s*\[근거(\d+)\]")


def with_tags(sent: str) -> tuple[str, str]:
    """문장 속 [근거n]을 떼어 문장 끝에 작은 회색 태그로 붙일 글을 만든다. (태그 없는 문장, 태그 마크다운)"""
    nums = CITE.findall(sent)
    return CITE.sub("", sent).strip(), " ".join(f":gray-background[:small[근거{n}]]" for n in nums)


def show_draft(draft: dict, issues: list[dict], evidence: list[dict]) -> None:
    """답변서를 테두리 카드 안에 공문서 양식으로 보여 준다: 질의 요지 / 답변 / 확인 필요 사항.
    문장마다 검증 색(초록=통과, 빨강=문제)과 [근거n] 태그를 붙이고, 인용한 근거는 펼쳐 볼 수 있다. evidence: [{n, source, section, score, text}]"""
    bad = issue_map(issues)
    with st.container(border=True):
        st.markdown("##### 답변서 초안")
        st.markdown(f"**1. 질의 요지**  \n{draft.get('summary') or '-'}")
        st.markdown("**2. 답변**")
        for k, sent in enumerate(draft.get("sentences", [])):
            text, tags = with_tags(sent)
            st.markdown((f":red[✖ {text}]" if k in bad else f":green[✔ {text}]") + " " + tags)
            if k in bad:
                st.caption("검증 문제: " + " / ".join(bad[k]))
            for n in citations(sent):
                ev = next((e for e in evidence if e["n"] == n), None)
                if ev:
                    with st.expander(f"[근거{n}] {ev['source']} · {ev['section']} (유사도 {ev['score']})"):
                        st.text(ev["text"])
        if draft.get("needs_check"):
            st.markdown("**3. 확인 필요 사항**")
            for t in draft["needs_check"]:
                st.markdown(f"- {t}")


def run_with_status(graph, question: str, tid: str) -> dict:
    """ask()와 같은 일을 하되 노드가 끝날 때마다 단계를 화면에 보여 준다. 그래프·로직은 그대로, 보이는 부분만 추가."""
    cfg = {"configurable": {"thread_id": tid}}
    t0 = time.perf_counter()
    with st.status("근거 검색 중...", expanded=True) as status:
        for upd in graph.stream({"question": question}, cfg, stream_mode="updates"):
            for node, val in upd.items():
                if node in STEP_LABEL:
                    extra = f" ({len(val['hits'])}개)" if node == "retrieve" and val and val.get("hits") else ""
                    st.write(f"✔ {STEP_LABEL[node]} 완료{extra}")
        status.update(label="완료", state="complete", expanded=False)
    elapsed = time.perf_counter() - t0
    state = graph.get_state(cfg)
    if state.next:                                   # 사람 검토에서 멈춘 경우
        return {"interrupt": state.tasks[0].interrupts[0].value, "llm_calls": state.values.get("llm_calls", 0), "elapsed": elapsed}
    return {**state.values, "elapsed": elapsed}


def summary_card(status_text: str, calls: int, elapsed: float, review: bool) -> None:
    """결과 위 요약 카드: 상태 배지(자동 통과=초록 / 검토 필요=주황), LLM 호출 수, 걸린 시간."""
    with st.container(border=True):
        c1, c2, c3 = st.columns([2, 1, 1])
        c1.markdown((":orange-background[**검토 필요**]" if review else ":green-background[**자동 통과**]") + f"  {status_text}")
        c2.metric("LLM 호출", f"{calls}회")
        c3.metric("걸린 시간", f"{elapsed:.1f}초")


def evidence_of(out: dict) -> list[dict]:
    return [{"n": n, "source": h["source_file"], "section": h["section"], "score": round(h["score"], 3), "text": h["text"]}
            for n, h in enumerate(out.get("hits", []), 1)]


if "graph" not in st.session_state:             # 테스트처럼 그래프를 미리 넣은 경우는 모델을 따로 불러오지 않는다
    warm_up()

with st.sidebar:
    st.header("공문서 답변서 초안 에이전트")
    st.write("공문서를 근거로 답변서 초안을 쓰고, 문장마다 근거를 검증하며, 근거가 부족하면 사람에게 승인받는 에이전트입니다.")
    st.info("처리 흐름: 검색 → 초안 → 검증 → 사람 검토")
    if CHUNKS.exists():
        seen = {}
        for l in CHUNKS.read_text(encoding="utf-8").splitlines():
            if l.strip():
                c = json.loads(l)
                seen.setdefault(c["doc_id"], (c.get("agency", ""), c.get("date", ""), c["source_file"]))
        st.subheader(f"문서 {len(seen)}개")
        for did, (ag, dt, f) in sorted(seen.items()):
            st.caption(f"{did} · {short_title(f)} · {dt}")
    st.subheader("측정값 (eval/outputs)")
    st.markdown("- 검색 Recall@5 (31개 문서·40문항): 단일 **0.917** / 복합 **0.854**")
    st.markdown("- 검증기 판정: **20/20** (쉬운 표본 20쌍)")
    st.caption("답변 품질·사람 채점 일치는 화면 위 카드 참고")
    st.caption("표본이 작아 통계적 결론은 아닙니다. 자세한 내용은 README 참고.")

st.title("공문서 답변서 초안 에이전트")
m1, m2, m3 = st.columns(3)    # README 측정값 그대로 (eval/outputs)
m1.metric("답변 품질 (V2, 5점 만점 AI 채점, 31개 문서·40문항)", "4.48", "13개 문서·20문항 4.75 대비 -0.27", delta_color="off")
m2.metric("검색 Recall@5 (31개 문서·40문항)", "0.892", "13개 문서·20문항 0.933 대비 -0.041", delta_color="off")
m3.metric("사람-AI 채점 일치 (1차 5문항·20칸)", "19/20칸", "±1점 이내", delta_color="off")
st.session_state.setdefault("pending", {})   # {thread_id: 검토 요청 내용}
st.session_state.setdefault("done", [])      # 처리 끝난 검토 [(질의, 상태)]
tab_q, tab_review, tab_doc = st.tabs(["질의", f"검토 대기 ({len(st.session_state['pending'])})", "문서"])

with tab_doc:
    if not CHUNKS.exists():
        st.warning("변환된 문서가 없습니다. `python -m src.ingest`를 먼저 실행하세요.")
    else:
        chunks = [json.loads(l) for l in CHUNKS.read_text(encoding="utf-8").splitlines() if l.strip()]
        by_file = Counter(c["source_file"] for c in chunks)
        fmts = Counter(doc_format(f) for f in by_file)
        st.write(f"문서 {len(by_file)}개 ({' · '.join(f'{k} {v}' for k, v in sorted(fmts.items()))}), 청크 {len(chunks)}개")
        st.dataframe([{"파일": f, "형식": doc_format(f), "청크 수": n} for f, n in sorted(by_file.items())], use_container_width=True, hide_index=True)
        titles = {f: f"{f[:2]} · {short_title(f)} [{doc_format(f)}]" for f in by_file}
        doc_pick = st.selectbox("변환 결과 보기 (마크다운)", sorted(by_file), format_func=lambda f: titles.get(f, f))
        md_path = PROCESSED / f"{doc_pick[:2]}.md"
        if md_path.exists():
            # 표가 표로 보이도록 마크다운으로 렌더링. 셀 안 <br>은 HTML을 허용하지 않으므로 ' / '로 바꿔 보여 준다
            st.markdown(md_path.read_text(encoding="utf-8").replace("<br>", " / "))
        else:
            st.warning(f"{md_path} 가 없습니다. `python -m src.ingest`를 실행하세요.")
        st.divider()
        pick = st.selectbox("청크 단위로 보기", sorted(by_file))
        for c in (c for c in chunks if c["source_file"] == pick):
            with st.expander(f"{c['chunk_id']} · {c['section'] or '-'}" + (f" · p.{c['page']}" if c.get("page") else "")):
                st.text(c["text"])

with tab_q:
    st.checkbox("조사 에이전트 사용 (하위 질문 분해·보충 검색, LLM 호출이 약 2배)", key="use_research")
    cols = st.columns(len(EXAMPLES))
    for col, (text, tag) in zip(cols, EXAMPLES):
        col.button(f"{text}\n({tag})", key=f"ex-{tag}", on_click=fill_example, args=(text,), use_container_width=True)
    q = st.text_input("질의", placeholder="예: 2027년도 행정안전부 예산은 얼마로 확정됐나요?", key="question")
    if st.button("초안 만들기", type="primary") and q.strip():
        tid = f"q-{uuid.uuid4().hex[:8]}"
        out = run_with_status(get_graph(), q.strip(), tid)
        if "interrupt" in out:
            st.session_state["pending"][tid] = out["interrupt"]
            st.session_state["last"] = {"kind": "interrupt", "tid": tid, "payload": out["interrupt"],
                                        "calls": out["llm_calls"], "elapsed": out["elapsed"]}
        else:
            st.session_state["last"] = {"kind": "done", "out": out, "elapsed": out["elapsed"]}
        st.rerun()
    last = st.session_state.get("last")
    if last and last["kind"] == "done":
        out = last["out"]
        summary_card(out["result"]["status"], out["llm_calls"], last["elapsed"], review=False)
        if out.get("guard", {}).get("removed"):
            st.warning(f"문서 속 지시문 {len(out['guard']['removed'])}개를 근거에서 제외했습니다.")
        show_draft(out["draft"], out.get("issues", []), evidence_of(out))
        with st.expander("답변서 전문"):
            st.text(out["result"]["text"])
    elif not last:
        st.info("예시 질문을 눌러 시작하세요.")
        steps = [("① 검색", "질의와 가까운 문서 조각을 찾음"), ("② 초안", "근거 번호를 달아 개조식으로 작성"),
                 ("③ 검증", "숫자·날짜 대조 후 의미 판정"), ("④ 사람 검토", "근거 부족 시 담당자가 승인·반려")]
        for col, (head, desc) in zip(st.columns(4), steps):
            with col.container(border=True):
                st.markdown(f"**{head}**")
                st.caption(desc)
    elif last and last["kind"] == "interrupt":
        p = last["payload"]
        summary_card(f"{p['reason']} — '검토 대기' 탭에서 승인 또는 반려해 주세요", last["calls"], last["elapsed"], review=True)

with tab_review:
    if not st.session_state["pending"]:
        st.write("검토 대기 중인 질의가 없습니다.")
    for tid, p in list(st.session_state["pending"].items()):
        st.subheader(p["question"])
        st.caption(f"사유: {p['reason']}")
        show_draft(p.get("draft") or {}, p.get("issues", []), p.get("evidence", []))
        note = st.text_input("담당자 메모", key=f"note-{tid}")
        c1, c2 = st.columns(2)
        for col, label, action in ((c1, "승인", "approve"), (c2, "반려", "reject")):
            if col.button(label, key=f"{action}-{tid}"):
                done = resume(get_graph(), tid, action, note)
                st.session_state["done"].append((p["question"], done["result"]["status"], done["result"]["text"]))
                del st.session_state["pending"][tid]
                st.rerun()
    if st.session_state["done"]:
        st.divider()
        st.markdown("**처리 완료**")
        for qq, status, text in st.session_state["done"]:
            with st.expander(f"{qq} → {status}"):
                st.text(text)
