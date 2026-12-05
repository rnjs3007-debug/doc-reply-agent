"""LLM 생성은 이 파일 한 곳에서만 한다.

모델 이름을 코드 곳곳에 쓰면 모델을 바꿀 때 여러 파일을 고쳐야 하고,
평가 결과에 "어떤 모델로 돌렸는지"가 흐려진다. 그래서 role → .env 변수 하나로만 연결한다.
"""
import os
import sys

from dotenv import load_dotenv, find_dotenv

load_dotenv(find_dotenv(usecwd=True))  # 프로젝트 루트의 .env를 찾음 (수업 실습 노트북과 같은 방식)

def setup_tracing() -> bool:
    """LangSmith 추적: LANGSMITH_API_KEY가 .env에 있을 때만 켠다. 키가 없으면 끄고 건너뛴다(실행은 그대로 계속)."""
    on = bool(os.getenv("LANGSMITH_API_KEY", "").strip())
    os.environ["LANGSMITH_TRACING"] = "true" if on else "false"
    return on


TRACING = setup_tracing()

# role → 모델 이름이 들어 있는 .env 변수. 채점관(judge)은 에이전트보다 강한 모델을 쓴다.
ROLE_ENV = {"agent": "AGENT_MODEL", "judge": "JUDGE_MODEL"}

# 출력 한도. 모델의 추론(thinking) 토큰이 이 한도를 같이 쓴다 → 2048이면 길고 어려운 질의에서 답을 쓰기 전에 한도에 걸려
# 빈 답변이 된다(4단계 Q16·17·18). 추론을 끄거나 제한하면 답변 품질이 달라질 수 있어, 한도만 올리는 쪽을 택했다 (DECISIONS.md).
MAX_TOKENS = 8192


def model_name(role: str) -> str:
    """role에 해당하는 모델 이름을 .env에서 읽는다. 코드 안 기본값은 두지 않는다."""
    if role not in ROLE_ENV:
        raise ValueError(f"role은 {list(ROLE_ENV)} 중 하나여야 합니다: {role!r}")
    name = os.getenv(ROLE_ENV[role], "").strip()
    if not name:
        # 기본값으로 조용히 넘어가면 다른 모델로 평가한 줄 모르고 지나칠 수 있어 바로 멈춘다
        raise RuntimeError(f".env에 {ROLE_ENV[role]}가 없습니다. .env.example을 참고해 채워 주세요.")
    return name


def make_llm(role: str, provider: str = "claude"):
    """role("agent" | "judge")에 맞는 채팅 모델을 만든다."""
    if provider == "claude":
        from langchain_anthropic import ChatAnthropic

        if not os.getenv("ANTHROPIC_API_KEY"):
            raise RuntimeError(".env에 ANTHROPIC_API_KEY가 비어 있습니다.")
        # max_retries: 평가처럼 여러 번 부를 때 일시적인 과부하(529)·속도 제한에 버티도록
        return ChatAnthropic(model=model_name(role), max_tokens=MAX_TOKENS, max_retries=3)

    if provider == "qwen":
        # 8단계(선택)에서 OpenAI 호환 base_url(Runpod vLLM)로 구현한다. 지금 만들면 확인할 수 없는 코드가 된다.
        raise NotImplementedError("provider='qwen'은 PLAN.md 8단계에서 구현합니다.")

    raise ValueError(f"알 수 없는 provider: {provider!r}")


if __name__ == "__main__":
    # 0단계 완료 기준: agent·judge 모델이 각각 한 줄로 응답하는지 확인
    sys.stdout.reconfigure(encoding="utf-8")  # Windows 콘솔(cp949)에서 이모지 출력 오류 방지
    failed = False
    for role in ROLE_ENV:
        try:
            llm = make_llm(role)
            reply = llm.invoke("자기소개를 한국어 한 문장으로 해 줘.")
            print(f"✅ {role:<5} | {model_name(role)} | {reply.content.strip()}")
        except Exception as e:  # 한 role이 실패해도 나머지는 확인한다
            failed = True
            print(f"❌ {role:<5} | {type(e).__name__}: {e}")
    sys.exit(1 if failed else 0)
