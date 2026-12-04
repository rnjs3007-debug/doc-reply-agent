"""단순 글자 추출 vs 구조 변환 비교 (같은 문서). python -m eval.compare_naive → eval/outputs/naive_vs_structured.md

'단순 추출' = HWPX는 모든 <hp:t>의 .text 를 XML 순서대로 한 줄씩, PDF는 page.get_text() 그대로.
(흔히 쓰는 가장 짧은 방법. 표·제목 구조와 요소 뒤 글(tail)을 모른다.)
"""
import re
import sys
import zipfile
from pathlib import Path

import pymupdf
from lxml import etree

from src.ingest.common import DOCS_DIR

OUT = Path("eval/outputs/naive_vs_structured.md")


def find(prefix: str) -> Path:
    return next(p for p in DOCS_DIR.iterdir() if p.name.startswith(prefix) and p.suffix in {".hwpx", ".pdf"})


def naive_hwpx(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as z:
        out = []
        for n in sorted(x for x in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", x)):
            out += [t.text or "" for t in etree.fromstring(z.read(n)).iter() if isinstance(t.tag, str) and etree.QName(t).localname == "t"]
        return out


def lost_chars(path: Path) -> tuple[int, int]:
    """(단순 추출 글자수, 전체 글자수) — 요소 뒤에 오는 글(tail)을 놓친 만큼 차이가 난다."""
    with zipfile.ZipFile(path) as z:
        got = full = 0
        for n in sorted(x for x in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", x)):
            for t in etree.fromstring(z.read(n)).iter():
                if isinstance(t.tag, str) and etree.QName(t).localname == "t":
                    got += len("".join((t.text or "").split()))
                    full += len("".join("".join(t.itertext()).split()))
        return got, full


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    md13 = Path("data/processed/13.md").read_text(encoding="utf-8")
    md10 = Path("data/processed/10.md").read_text(encoding="utf-8")
    md06 = Path("data/processed/06.md").read_text(encoding="utf-8")

    n13 = naive_hwpx(find("13_"))
    i = next(k for k, t in enumerate(n13) if t == "2026순위" or t.startswith("2026순위") or t == "순위")
    n10 = naive_hwpx(find("10_"))
    j = next(k for k, t in enumerate(n10) if "지역사랑상품권 발행 지원" in t)
    pdf = pymupdf.open(find("06_"))
    naive_pdf = pdf[0].get_text().split("\n")

    rows = []
    for p in sorted(DOCS_DIR.glob("*.hwpx")):
        got, full = lost_chars(p)
        rows.append(f"| {p.name[:2]} | {full} | {got} | {full - got} |")

    lines = [
        "# 단순 글자 추출 vs 구조 변환 (같은 문서)", "",
        "## 1. 13번 문서 '상위 10개국' 표 — 단순 추출은 칸 경계가 사라진다", "",
        "**단순 추출** (셀 글자가 한 줄씩 나열됨, 어느 칸인지 알 수 없음):", "```", *n13[i:i + 18], "...", "```", "",
        "**구조 변환** (행·열이 살아 있음):", "", *md13.split("\n")[74:80], "",
        "## 2. 10번 문서 예산 목록 — 단순 추출은 요소 뒤 글자를 잃는다", "",
        "**단순 추출**:", "```", *n10[j:j + 7], "```", "",
        "**구조 변환**:", "```", *md10.split("\n")[8:20], "```", "",
        "## 3. 06번 PDF — 줄이 문장 중간에서 끊긴다", "",
        "**단순 추출** (page.get_text()):", "```", *naive_pdf[18:30], "```", "",
        "**구조 변환**:", "```", *md06.split("\n")[14:20], "```", "",
        "## 4. HWPX 10개 문서에서 단순 추출이 놓친 글자 수 (공백 제외)", "",
        "| 문서 | 전체 글자 | 단순 추출 글자 | 놓친 글자 |", "|---|---|---|---|", *rows, "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
