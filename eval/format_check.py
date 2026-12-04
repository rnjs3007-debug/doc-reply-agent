"""양식 중 코드가 만드는 부분의 통과/실패 검사 (순수 파이썬). 점수가 아니라 O/X.
4개 항목 틀·근거 목록은 graph.finalize가 만들고, [근거n] 표시는 verify가 이미 강제한다. 여기서는 최종 답변서 글에서 그걸 다시 확인해 기록만 한다."""
import re

SECTIONS = ["1. 질의 요지:", "2. 답변:", "3. 근거 목록:", "4. 확인 필요 사항:"]


def split_sections(text: str) -> dict[str, str] | None:
    """네 제목이 이 순서로 모두 있으면 {제목: 본문}, 아니면 None."""
    pos = [text.find(s) for s in SECTIONS]
    if any(p < 0 for p in pos) or pos != sorted(pos):
        return None
    ends = pos[1:] + [len(text)]
    return {s: text[p + len(s):e].strip() for s, p, e in zip(SECTIONS, pos, ends)}


def check_format(text: str) -> dict[str, bool]:
    """sections: 네 항목이 순서대로 있음 / cites: 답변 문장마다 [근거n] (답변이 비면 해당 없음=True) /
    evidence_list: 답변이 인용한 [근거n]이 모두 근거 목록에 있음"""
    secs = split_sections(text)
    if secs is None:
        return {"sections": False, "cites": False, "evidence_list": False}
    bullets = [l.strip()[2:] for l in secs["2. 답변:"].splitlines() if l.strip().startswith("- ")]
    cites = all(re.search(r"\[근거\d+\]", b) for b in bullets)
    used = set(re.findall(r"\[근거(\d+)\]", secs["2. 답변:"]))
    listed = set(re.findall(r"\[근거(\d+)\]", secs["3. 근거 목록:"]))
    return {"sections": True, "cites": cites, "evidence_list": used <= listed}
