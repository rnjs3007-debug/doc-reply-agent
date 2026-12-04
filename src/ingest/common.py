"""HWPX·PDF 변환기가 함께 쓰는 부품: Block 자료형, 글자 정리, 제목 판별, 마크다운 표, 출처 메타데이터."""
import re
from dataclasses import dataclass
from pathlib import Path

DOCS_DIR = Path("data/docs")


@dataclass
class Block:
    kind: str                      # "heading" | "para" | "table" | "scope"(상자 시작/끝 표시, text="begin"|"end")
    text: str                      # table이면 마크다운 표 문자열
    level: int = 0                 # heading일 때 1~3
    page: int | None = None        # PDF만 값이 있음 (HWPX는 쪽 정보가 파일에 없음)
    rows: list | None = None       # table일 때 셀 문자열 2차원 목록 (중첩표를 글로 풀 때 사용)


@dataclass
class Converted:
    blocks: list
    stats: dict
    warnings: list
    table_dims: list               # 표마다 ((원본 행, 열), (결과 행, 열))


# ---------- 글자 정리 ----------
_PUA = re.compile("[-\U000f0000-\U000ffffd]")  # 한컴 글머리 기호 등 사용자 정의 영역 글자


def clean(text: str) -> str:
    text = _PUA.sub("·", text)               # 폰트 없으면 □로 깨지는 글머리 기호 → 가운뎃점
    return re.sub(r"[ \t 　]+", " ", text).strip()


def has_content(text: str) -> bool:
    """글자·숫자가 하나라도 있는가 (▸ 같은 장식 기호만 있는 문단 걸러내기)."""
    return re.search(r"\w", text) is not None


def normalize_for_compare(text: str) -> str:
    """원본-결과 대조용: 글자·숫자만 남긴다. 마크다운 기호·공백 차이를 무시하려는 것."""
    return "".join(re.findall(r"\w", text))


# ---------- 제목 판별 ----------
# 보도자료 서식에는 스타일 제목이 없어(전부 '바탕글') 기호로만 구분된다.
TOP_RE = re.compile(r"^\s*(?:<\s*붙\s*임|붙\s*임|<\s*참\s*고\s*>|참\s*고(?!\w)|《)")   # 큰 덩어리 (붙임·참고·《 》)
DROPPED_TEXT = {"보도자료"}   # 모든 보도자료 머리에 붙는 라벨: 내용이 아니라서 변환에서 뺀다 (HWPX·PDF 공통)
SUB_RE = re.compile(r"^\s*(?:□|>>)\s*")                                 # 소제목


def _is_contact(rows) -> bool:
    return bool(rows) and rows[0][0].replace(" ", "") == "담당부서"


def classify(blocks: list[Block]) -> list[Block]:
    """문단 기호로 제목 단계를 매기고, 장식 문단을 버리고, 글머리 기호를 마크다운 목록으로 바꾼다."""
    out, top_open, saved = [], False, []
    for b in blocks:
        if b.kind == "scope":    # 상자 안의 제목이 상자 밖 본문에 새지 않도록, 상자가 끝나면 제목 상태를 되돌린다
            if b.text == "begin":
                saved.append(top_open)
            elif saved:
                top_open = saved.pop()
            out.append(b)
            continue
        if b.kind == "table":
            if _is_contact(b.rows):  # 연락처 표 앞에 제목이 없어 직전 절의 내용으로 오인되는 것을 막는다
                out.append(Block("heading", "담당 부서", 2, b.page))
                top_open = False
            out.append(b)
            continue
        if b.kind == "heading" or not has_content(b.text):
            if b.kind == "heading":
                out.append(b)
            continue
        t = b.text
        if len(t) <= 80 and TOP_RE.match(t):
            out.append(Block("heading", t, 2, b.page))
            top_open = True
        elif len(t) <= 80 and SUB_RE.match(t):
            out.append(Block("heading", SUB_RE.sub("", t), 3 if top_open else 2, b.page))
        else:
            if re.match(r"^[○ㅇ]\s*", t):                # ○ → 목록, 그 아래 '-' → 들여쓴 목록
                t = re.sub(r"^[○ㅇ]\s*", "- ", t)
            elif re.match(r"^-\s+", t):
                t = "  " + t
            out.append(Block("para", t, 0, b.page))
    return out


# ---------- 표 ----------
def md_table(rows: list[list[str]]) -> str:
    """첫 행을 머리글로 삼는 마크다운 표. (마크다운 표는 머리글 행이 반드시 있어야 해서)"""
    w = max(len(r) for r in rows)
    rows = [[c.replace("|", "\\|") for c in r] + [""] * (w - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * w]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def flatten_table(rows: list[list[str]]) -> str:
    """셀 안에 든 표(중첩표)는 마크다운으로 못 담으므로 한 줄 글로 푼다."""
    return "[표: " + " ; ".join(" / ".join(c for c in r if c) for r in rows) + "]"


def md_dims(md: str) -> tuple[int, int]:
    """렌더링된 마크다운 표의 (행, 열). 원본 표 크기와 맞는지 대조하려고 결과에서 다시 센다."""
    lines = md.split("\n")
    cols = len(re.split(r"(?<!\\)\|", lines[0])) - 2
    return len(lines) - 1, cols    # 구분선 행 제외


# ---------- 마크다운 문서 ----------
def blocks_to_markdown(blocks: list[Block]) -> str:
    parts = ["#" * b.level + " " + b.text if b.kind == "heading" else b.text for b in blocks if b.kind != "scope"]
    return "\n\n".join(parts) + "\n"


# ---------- 출처 메타데이터 (data/docs/SOURCES.md) ----------
@dataclass
class Source:
    doc_id: str
    agency: str
    date: str          # YYYY-MM-DD
    title: str = ""


def load_sources(path: Path = DOCS_DIR / "SOURCES.md") -> dict[str, Source]:
    """| 01 제목 | 기관 | 2025.11.03 | URL | 형태의 표 행을 읽는다."""
    sources = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*(\d{2})\s+(.+?)\s*\|\s*(.+?)\s*\|\s*(\d{4})\.(\d{2})\.(\d{2})\s*\|", line)
        if m:
            sources[m[1]] = Source(m[1], m[3], f"{m[4]}-{m[5]}-{m[6]}", m[2])
    return sources
