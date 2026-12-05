"""LLM 출력 형식 (Pydantic). with_structured_output에 넣으면 모델이 이 형식으로만 답하고, 형식이 틀리면 바로 오류가 난다.

직접 JSON을 잘라 읽던 방식(parse_json)은 모델이 앞뒤에 말을 붙이면 깨지기 쉬웠다.
"""
from pydantic import BaseModel, Field


class DraftOut(BaseModel):
    """초안 단계 출력."""
    summary: str = Field("", description="질의 요지 1~2문장")
    sufficient: bool = Field(True, description="근거만으로 답할 수 있으면 true")
    sentences: list[str] = Field(default_factory=list, description="답변 문장들. 문장마다 끝에 [근거n]")
    needs_check: list[str] = Field(default_factory=list, description="근거가 부족해 담당자 확인이 필요한 내용")


class Verdict(BaseModel):
    i: int = Field(description="문장 번호")
    supported: bool = Field(description="근거가 문장을 뒷받침하면 true")
    reason: str = ""


class VerdictList(BaseModel):
    """LLM 의미 판정 출력 (문장별)."""
    results: list[Verdict] = Field(default_factory=list)
