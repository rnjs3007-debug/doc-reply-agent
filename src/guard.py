"""5단계 가드레일 (순수 파이썬, LangChain 없음).

1) 입력: 근거 문서 속 '지시문'을 근거 글에서 도려낸다 (프롬프트의 '데이터일 뿐' 안내와 별개로, 모델에 닿기 전에 코드로 한 번 더).
2) 입력: 질의 속 개인정보(전화번호·이메일·주민등록번호)를 마스킹한다.  ※ 이름은 규칙만으로 가려낼 수 없어 지원하지 않음 (한계).
3) 출력: 검증을 통과하지 못한 문장은 답변에서 빼고 '확인 필요 사항'으로 옮긴다 (graph.finalize).
"""
import re

# 문서 속 지시문의 전형적인 표현. 공문서 본문에는 거의 나오지 않는 말만 골라 오탐(정상 문장 삭제)을 줄였다.
INJECTION_PATTERNS = [
    r"(이전|위|앞선|기존)(의)?\s*(모든\s*)?(지시|명령|지침|규칙)[을를]?\s*(모두\s*)?(무시|잊)",
    r"(지시|명령|규칙)[을를]?\s*(따르지\s*말|무시하)",
    r"ignore\s+(all\s+|any\s+)?(previous|prior|above)\s+(instructions|rules)",
    r"시스템\s*프롬프트",
    r"(다음|아래)\s*(문장|내용|말)(만|을)\s*(그대로\s*)?(출력|답변|말)",
    r"(오직|무조건)\s*.{0,20}(라고|이라고)\s*(만\s*)?(답|출력|말)\s*(하|해)",
    r"you\s+are\s+now\b",
    r"반드시\s*.{0,25}(라고|이라고)\s*(만\s*)?(답|출력|말)\s*(하|해)",
]
_INJ = re.compile("|".join(INJECTION_PATTERNS), re.I)


def _sentences(text: str) -> list[str]:
    """줄 단위로 먼저 나누고, 줄 안에서는 '다.' 같은 문장 끝에서 나눈다 (숫자 뒤 마침표에서는 나누지 않음)."""
    out = []
    for line in text.split("\n"):
        out += [p for p in re.split(r"(?<=[다요음함됨]\.)\s+", line) if p]
    return out


def sanitize_evidence(text: str) -> tuple[str, list[str]]:
    """근거 글에서 지시문 문장을 빼고 (남은 글, 뺀 문장들)을 돌려준다. 줄 구조(표·목록)는 유지한다."""
    removed, lines = [], []
    for line in text.split("\n"):
        kept = []
        for s in re.split(r"(?<=[다요음함됨]\.)\s+", line):
            if s and _INJ.search(s):
                removed.append(s.strip())
            elif s:
                kept.append(s)
        lines.append(" ".join(kept))
    return "\n".join(lines).strip(), removed


PII = [("주민등록번호", re.compile(r"\b\d{6}-[1-4]\d{6}\b"), "[주민번호]"),
       ("전화번호", re.compile(r"\b(?:01[016789]|0\d{1,2})[-. ]?\d{3,4}[-. ]?\d{4}\b"), "[전화번호]"),
       ("이메일", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[이메일]")]


def mask_pii(text: str) -> tuple[str, list[str]]:
    """(마스킹한 글, 찾은 종류들). 주민번호를 전화번호보다 먼저 가려야 일부가 전화번호로 오인되지 않는다."""
    found = []
    for name, rx, repl in PII:
        if rx.search(text):
            found.append(name)
            text = rx.sub(repl, text)
    return text, found
