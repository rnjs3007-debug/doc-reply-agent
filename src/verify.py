"""답변 검증 규칙 — LangChain 없이 순수 파이썬 (CLAUDE.md 규칙 3).

LLM이 쓴 답변을 믿지 않고, 기계적으로 확인할 수 있는 것(근거 번호·숫자·날짜·금액)은 코드로 대조한다.
문장이 의미상 근거로 뒷받침되는지는 코드로 못 가려서 graph.py에서 LLM이 판정한다.
"""
import re
from dataclasses import dataclass
from decimal import Decimal

CITE_RE = re.compile(r"\[근거\s*(\d+)\]")
# 숫자: 1,035 / 0.9794 / 2026. 처럼 뒤에 점만 있는 것은 숫자에 넣지 않는다
NUM_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
# 숫자 바로 뒤 단위. 단위까지 같이 대조해야 '68개'가 '68%'로 통과하지 않는다
UNITS = "년월일시분명개팀점억만조천원%위배세곳차단호개월"
SCALE = {"조": Decimal(10) ** 12, "억": Decimal(10) ** 8, "만": Decimal(10) ** 4}
COUNT_UNITS = "명개팀점곳세배위차단호"          # '3.2만 명'처럼 큰 수 단위 뒤에 올 수 있는 셈 단위 (금액이 아님)
NEXT_SCALE_RE = re.compile(r"\s*(" + NUM_RE.pattern + r")(조|억|만)")   # '2조 5,600억'의 뒷부분
AFTER_SCALE_RE = re.compile(r"\s*(원|[" + COUNT_UNITS + r"])")
# 근거 부족 판정: 최고 유사도가 이보다 낮으면 근거 없음으로 본다 (범위 안 질문 최고점 최소 0.58, 범위 밖 질문 0.40~0.47 → 0.5. 단 국방 예산 같은 근처 주제는 0.60이라 이 규칙만으로는 못 거름)
MIN_SCORE = 0.5


@dataclass
class Issue:
    kind: str       # no_cite | bad_cite | number | unsupported | empty | low_score
    sentence: int   # 0부터. 문장과 무관하면 -1
    detail: str


def citations(text: str) -> list[int]:
    return [int(n) for n in CITE_RE.findall(text)]


# '’26. 11. 25.' 같은 점 표기 날짜는 숫자 따로따로가 아니라 한 덩어리로 대조한다
# (따로 보면 연도의 26이 있어 '11. 26.'으로 바뀐 날짜가 통과함)
DOT_DATE_RE = re.compile(r"(?<!\d)\d{1,4}\.\s+\d{1,2}\.(?:\s*\d{1,2}\.)?")


def _norm_dotdate(s: str) -> str:
    s = re.sub(r"[\s’'‘]", "", s)
    return re.sub(r"(?<!\d)20(\d\d)\.", r"\1.", s)   # 2026. → 26.


def _canon(d: Decimal) -> str:
    """같은 값은 같은 글자로: 2.50 → '2.5', 1E+3 → '1000'."""
    d = d.normalize()
    return format(d, "f")


def normalize_numbers(text: str) -> list[str]:
    """한국어 금액·수량 표기를 같은 값이면 같은 토큰이 되게 바꾼다.

    - 조·억·만 묶음(2조 5,600억 / 25,600억 / 2.56조)은 '원'으로 환산해 'M:<원>' (뒤에 '원'이 있든 없든 같은 금액)
    - '3.2만 명'처럼 큰 수 단위 뒤에 셈 단위가 오면 금액이 아니라 '32000명'
    - 그 밖의 숫자는 '숫자+바로 뒤 단위'. 단위가 다르면 다른 토큰이다(68개 ≠ 68% ≠ 68명 ≠ 68원)
    - 단위 없는 숫자는 숫자 글자만, 쉼표는 뗀다
    - 점 표기 날짜는 'D'+덩어리
    """
    text = CITE_RE.sub("", text)
    out = ["D" + _norm_dotdate(m.group()) for m in DOT_DATE_RE.finditer(text)]
    text = DOT_DATE_RE.sub(" ", text)
    pos = 0
    while (m := NUM_RE.search(text, pos)):
        raw = m.group().replace(",", "")
        end = m.end()
        unit = text[end:end + 1]
        if unit in SCALE:
            total, end = Decimal(raw) * SCALE[unit], end + 1
            while (n := NEXT_SCALE_RE.match(text, end)):
                total += Decimal(n.group(1).replace(",", "")) * SCALE[n.group(2)]
                end = n.end()
            t = AFTER_SCALE_RE.match(text, end)
            if t and t.group(1) != "원":
                out.append(_canon(total) + t.group(1))
                end = t.end()
            else:
                out.append("M:" + _canon(total))   # 뒤에 '원'이 있으면 함께 소비
                end = t.end() if t else end
        elif unit == "원":
            out.append("M:" + _canon(Decimal(raw)))
            end += 1
        elif unit and unit in UNITS:
            out.append(_canon(Decimal(raw)) + unit)
            end += 1
        else:
            out.append(raw)
        pos = end
    return out


def numbers_with_unit(text: str) -> list[str]:
    """답변 문장 속 대조 대상 숫자 토큰 (normalize_numbers와 같다. 호출하는 쪽 이름을 유지)."""
    return normalize_numbers(text)


def _compact(s: str) -> str:
    return re.sub(r"[\s,]", "", s)


def number_in_evidence(token: str, evidence: str) -> bool:
    if token.startswith("D"):
        return token[1:] in _norm_dotdate(re.sub(r"\s", "", evidence))
    if token.startswith("M:") or token[-1] in UNITS:
        # 금액·단위 있는 수: 근거에서 같은 방식으로 뽑은 토큰들 중에 같은 값이 있는지 (표기가 달라도 값이 같으면 통과)
        return token in normalize_numbers(evidence)
    # 단위 없는 숫자: 다른 숫자의 일부(예: 2 ⊂ 2026)로 통과하지 않게 앞뒤가 숫자가 아닌지만 본다.
    # '.'까지 막으면 '’26. 11. 25.' 같은 점 표기 날짜가 오탐으로 걸린다 (소수 '12.2'는 토큰 전체로 비교되므로 괜찮다)
    return re.search(rf"(?<!\d){re.escape(token)}(?!\d)", _compact(evidence)) is not None


def check_sentence(idx: int, sentence: str, evidence: dict[int, str]) -> list[Issue]:
    """한 문장: 근거 번호 있음 → 실제 검색된 번호 → 숫자·날짜·금액이 인용한 근거 안에 있음."""
    cites = citations(sentence)
    if not cites:
        return [Issue("no_cite", idx, "[근거n] 표시가 없음")]
    issues = [Issue("bad_cite", idx, f"[근거{n}]은 검색된 근거가 아님") for n in cites if n not in evidence]
    ok = [n for n in cites if n in evidence]
    if not ok:
        return issues
    joined = "\n".join(evidence[n] for n in ok)
    for tok in numbers_with_unit(sentence):
        if not number_in_evidence(tok, joined):
            issues.append(Issue("number", idx, f"'{_show(tok)}'이(가) 인용한 근거 원문에 없음"))
    return issues


def _show(tok: str) -> str:
    """오류 메시지용: 환산한 금액을 사람이 읽는 '87조 원' 형태로 되돌린다 (재작성 프롬프트에도 들어가므로 읽기 쉬워야 함)."""
    if not tok.startswith("M:"):
        return tok
    won, parts = Decimal(tok[2:]), []
    for unit, scale in SCALE.items():
        q, won = divmod(won, scale)
        if q:
            parts.append(f"{_canon(q)}{unit}")
    if won:
        parts.append(_canon(won))
    return " ".join(parts) + " 원"


def check_answer(sentences: list[str], evidence: dict[int, str]) -> list[Issue]:
    if not sentences:
        return [Issue("empty", -1, "답변 문장이 없음")]
    return [i for k, s in enumerate(sentences) for i in check_sentence(k, s, evidence)]


def evidence_insufficient(scores: list[float], min_score: float = MIN_SCORE) -> bool:
    """검색 결과가 없거나 가장 비슷한 청크도 기준 미만이면 '근거 부족'."""
    return not scores or max(scores) < min_score
