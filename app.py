"""6단계 화면: 문서 / 질의 / 검토 대기 3개 탭.  실행: streamlit run app.py

- 질의 탭: 질의 → 초안 → 문장별 검증 색(초록=통과, 빨강=문제) + 문장별 근거 펼치기.
  검증을 못 넘으면 사람 검토로 보내고 '검토 대기' 탭에 쌓인다.
- 검토 대기 탭: 승인 / 반려 → 그래프를 이어서 실행(resume).
그래프와 대기 목록은 st.session_state에 둔다 (브라우저 세션마다 독립, MemorySaver는 메모리에만 저장 → 새로고침하면 대기 목록이 사라지는 것이 한계).
테스트에서는 st.session_state["graph"]에 가짜 그래프를 미리 넣어 API 호출 없이 화면 흐름만 확인한다.
"""
import json
import uuid
from collections import Counter
from pathlib import Path

import streamlit as st

from src.graph import ask, build_graph, resume
from src.verify import citations

CHUNKS = Path("data/processed/chunks.jsonl")
st.set_page_config(page_title="공문서 답변서 초안 에이전트", layout="wide")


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


def show_draft(draft: dict, issues: list[dict], evidence: list[dict]) -> None:
    """문장마다 검증 색을 붙이고, 문장이 인용한 근거를 펼쳐 볼 수 있게 한다. evidence: [{n, source, section, score, text}]"""
    bad = issue_map(issues)
    st.markdown(f"**질의 요지**: {draft.get('summary') or '-'}")
    for k, sent in enumerate(draft.get("sentences", [])):
        if k in bad:
            st.markdown(f":red[✖ {sent}]")
            st.caption("검증 문제: " + " / ".join(bad[k]))
        else:
            st.markdown(f":green[✔ {sent}]")
        for n in citations(sent):
            ev = next((e for e in evidence if e["n"] == n), None)
            if ev:
                with st.expander(f"[근거{n}] {ev['source']} · {ev['section']} (유사도 {ev['score']})"):
                    st.text(ev["text"])
    if draft.get("needs_check"):
        st.markdown("**확인 필요 사항**")
        for t in draft["needs_check"]:
            st.markdown(f"- {t}")


def evidence_of(out: dict) -> list[dict]:
    return [{"n": n, "source": h["source_file"], "section": h["section"], "score": round(h["score"], 3), "text": h["text"]}
            for n, h in enumerate(out.get("hits", []), 1)]


st.title("공문서 답변서 초안 에이전트")
st.session_state.setdefault("pending", {})   # {thread_id: 검토 요청 내용}
st.session_state.setdefault("done", [])      # 처리 끝난 검토 [(질의, 상태)]
tab_doc, tab_q, tab_review = st.tabs(["문서", "질의", f"검토 대기 ({len(st.session_state['pending'])})"])

with tab_doc:
    if not CHUNKS.exists():
        st.warning("변환된 문서가 없습니다. `python -m src.ingest`를 먼저 실행하세요.")
    else:
        chunks = [json.loads(l) for l in CHUNKS.read_text(encoding="utf-8").splitlines() if l.strip()]
        by_file = Counter(c["source_file"] for c in chunks)
        st.write(f"문서 {len(by_file)}개, 청크 {len(chunks)}개")
        st.dataframe([{"파일": f, "청크 수": n} for f, n in sorted(by_file.items())], use_container_width=True, hide_index=True)
        pick = st.selectbox("문서 내용 보기", sorted(by_file))
        for c in (c for c in chunks if c["source_file"] == pick):
            with st.expander(f"{c['chunk_id']} · {c['section'] or '-'}" + (f" · p.{c['page']}" if c.get("page") else "")):
                st.text(c["text"])

with tab_q:
    st.checkbox("조사 에이전트 사용 (하위 질문 분해·보충 검색, LLM 호출이 약 2배)", key="use_research")
    q = st.text_input("질의", placeholder="예: 2027년도 행정안전부 예산은 얼마로 확정됐나요?", key="question")
    if st.button("초안 만들기", type="primary") and q.strip():
        tid = f"q-{uuid.uuid4().hex[:8]}"
        with st.spinner("근거를 찾고 초안을 만드는 중..."):
            out = ask(get_graph(), q.strip(), tid)
        if "interrupt" in out:
            st.session_state["pending"][tid] = out["interrupt"]
            st.session_state["last"] = {"kind": "interrupt", "tid": tid, "payload": out["interrupt"]}
        else:
            st.session_state["last"] = {"kind": "done", "out": out}
        st.rerun()
    last = st.session_state.get("last")
    if last and last["kind"] == "done":
        out = last["out"]
        st.success(f"{out['result']['status']} · LLM 호출 {out['llm_calls']}회")
        if out.get("guard", {}).get("removed"):
            st.warning(f"문서 속 지시문 {len(out['guard']['removed'])}개를 근거에서 제외했습니다.")
        show_draft(out["draft"], out.get("issues", []), evidence_of(out))
        with st.expander("답변서 전문"):
            st.text(out["result"]["text"])
    elif last and last["kind"] == "interrupt":
        p = last["payload"]
        st.info(f"검토가 필요합니다 ({p['reason']}). '검토 대기' 탭에서 승인 또는 반려해 주세요.")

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
