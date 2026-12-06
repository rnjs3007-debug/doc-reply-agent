"""6단계: Streamlit 화면을 AppTest로 실행해 오류 없이 도는지, 질의 → 초안 → 검토 승인 흐름이 되는지 확인 (가짜 LLM·검색, API 호출 없음)."""
import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from src.graph import build_graph


class Msg:
    def __init__(self, c): self.content = c


class Fake:
    def __init__(self, *r): self.r = list(r)
    def invoke(self, prompt): return Msg(self.r.pop(0) if len(self.r) > 1 else self.r[0])


HITS = [{"chunk_id": "10_0001", "source_file": "10.hwpx", "section": "예산", "page": None, "score": 0.8,
         "text": "2027년도 예산은 86조 2,971억 원으로 확정됐다."}]


def draft(*s):
    return json.dumps({"summary": "예산을 묻는 질의임", "sufficient": True, "sentences": list(s), "needs_check": []}, ensure_ascii=False)


JUDGE_OK = json.dumps({"results": [{"i": 0, "supported": True, "reason": ""}]})


def app(llm) -> AppTest:
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app.py"), default_timeout=30)
    at.session_state["graph"] = build_graph(llm=llm, search=lambda q, k=5: HITS, prompt="v2")
    return at.run()


def press(at, label):
    [b for b in at.button if b.label == label][0].click().run()


def test_example_button_fills_question_box():
    at = app(Fake(draft("x")))
    ex = [b for b in at.button if "자동 통과 예시" in b.label][0]
    ex.click().run()
    assert at.text_input(key="question").value == "AI 챔피언은 2030년까지 몇 명으로 늘리나?"
    assert len([b for b in at.button if "예시)" in b.label]) == 3


def test_summary_card_and_sidebar():
    at = app(Fake(draft("예산은 86조 2,971억 원으로 확정됨 [근거1]"), JUDGE_OK))
    at.text_input(key="question").set_value("예산은?")
    press(at, "초안 만들기")
    assert any("자동 통과" in m.value for m in at.markdown)
    assert [m.label for m in at.metric][-2:] == ["LLM 호출", "걸린 시간"] and at.metric[-2].value == "2회"
    assert [m.value for m in at.metric][:3] == ["4.48", "0.892", "19/20칸"]


def test_app_loads_without_error():
    at = app(Fake(draft("x")))
    assert not at.exception
    assert len(at.tabs) == 3


def test_query_to_draft_shows_green_sentence_and_status():
    at = app(Fake(draft("예산은 86조 2,971억 원으로 확정됨 [근거1]"), JUDGE_OK))
    at.text_input(key="question").set_value("예산은?")
    press(at, "초안 만들기")
    assert not at.exception
    assert any("✔ 예산은 86조 2,971억 원으로 확정됨" in m.value and ":small[근거1]" in m.value and "[근거1]" not in m.value.replace(":small[근거1]", "") for m in at.markdown)
    assert any("자동 검증 통과" in m.value for m in at.markdown)


def test_failed_verification_goes_to_review_and_approve_resumes():
    at = app(Fake(draft("예산은 90조 원임 [근거1]")))        # 숫자가 근거와 달라 재작성 후에도 실패 → 사람 검토
    at.text_input(key="question").set_value("예산은?")
    press(at, "초안 만들기")
    assert not at.exception and len(at.session_state["pending"]) == 1
    assert "검토 대기 (1)" in at.tabs[1].label
    approve = [b for b in at.button if b.label == "승인"][0]
    approve.click().run()
    assert not at.exception and len(at.session_state["pending"]) == 0
    assert at.session_state["done"][0][1].startswith("답변 없음")   # 검증 못 넘은 문장은 승인해도 본문에서 빠짐


def test_sidebar_shows_short_title_and_doc_tab_renders_markdown():
    at = app(Fake(draft("x")))
    caps = [c.value for c in at.sidebar.caption]
    assert "01 · 윤리원칙 마련 추진 · 2025-11-03" in caps
    assert sum(1 for c in caps if c[:2].isdigit() and " · " in c) >= 13
    sel = [s for s in at.selectbox if s.label.startswith("변환 결과 보기")][0]
    sel.select(sel.options[9]).run()               # 10번 문서(예산): 표가 있는 마크다운
    assert not at.exception
    assert any("2027년도 행정안전부 예산" in m.value for m in at.markdown)


def test_first_screen_guides_and_tab_order():
    at = app(Fake(draft("x")))
    assert [t.label for t in at.tabs] == ["질의", "검토 대기 (0)", "문서"]
    assert any("예시 질문을 눌러 시작하세요" in i.value for i in at.info)
    assert any("④ 사람 검토" in m.value for m in at.markdown)


def test_doc_tab_shows_format_per_document():
    """문서 탭: 문서 수 옆에 형식별 개수, 표에 형식 열, 선택 상자 이름에 [형식] (HWPX/HWP/PDF)."""
    import app as app_module
    assert [app_module.doc_format(f) for f in ("a.hwpx", "b.HWP", "c.pdf", "d.txt")] == ["HWPX", "HWP", "PDF", "?"]
    at = app(Fake(draft("x")))
    assert any(m.value.startswith("문서 31개 (HWPX 25 · PDF 6)") for m in at.markdown)
    sel = [s for s in at.selectbox if s.label.startswith("변환 결과 보기")][0]
    assert sel.options[0].endswith("[HWPX]") and any(o.endswith("[PDF]") for o in sel.options)
    assert at.dataframe[0].value.columns.tolist() == ["파일", "형식", "청크 수"]
