"""python -m src.ingest : data/docs 전체를 변환해 data/processed 와 eval/outputs/parsing_check.xlsx 를 만든다."""
import json
import sys
import traceback
from collections import Counter
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from .chunk import make_chunks
from .common import DOCS_DIR, blocks_to_markdown, load_sources, normalize_for_compare
from .hwp import HwpError, convert_hwp, source_paragraphs as hwp_source_paragraphs
from .hwpx import convert_hwpx, source_paragraphs
from .pdf import convert_pdf, source_chars

OUT_DIR = Path("data/processed")
XLSX = Path("eval/outputs/parsing_check.xlsx")
SKIP = {"README.md", "SOURCES.md"}   # 설명 파일은 변환하지 않는다


def check_coverage(path: Path, conv, md: str) -> tuple[str, int, int, list[str]]:
    """원본에 있던 글이 결과 마크다운에 남았는지. HWPX는 문단 단위, PDF는 글자 단위로 센다."""
    out = normalize_for_compare(md)
    if path.suffix in {".hwpx", ".hwp"}:
        src = source_paragraphs(path) if path.suffix == ".hwpx" else hwp_source_paragraphs(path)
        missing = [p for p in src if p not in out]
        return "문단", len(src), len(src) - len(missing), [m[:30] for m in missing]
    src = source_chars(path)
    have = Counter(out)
    lost = src - have
    return "글자", sum(src.values()), sum(src.values()) - sum(lost.values()), ["".join(lost.elements())[:30]] if lost else []


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sources = load_sources()
    files = sorted(p for p in DOCS_DIR.iterdir() if p.name not in SKIP and p.suffix in {".hwpx", ".hwp", ".pdf"})
    all_chunks, rows, failures = [], [], []
    for path in files:
        doc_id = path.name[:2]
        try:
            conv = {".hwpx": convert_hwpx, ".hwp": convert_hwp, ".pdf": convert_pdf}[path.suffix](path)
            md = blocks_to_markdown(conv.blocks)
            (OUT_DIR / f"{doc_id}.md").write_text(md, encoding="utf-8")
            chunks = make_chunks(conv.blocks, sources[doc_id], path.name)
            unit, n_src, n_got, missing = check_coverage(path, conv, md)
        except HwpError as e:      # 배포용·암호·DRM·옛 3.0 HWP: 읽을 수 없는 이유를 그대로 알리고 건너뜀
            failures.append((path.name, f"건너뜀: {e}"))
            continue
        except Exception as e:     # 한 파일이 실패해도 나머지는 계속, 이유는 출력
            failures.append((path.name, f"{type(e).__name__}: {e}"))
            traceback.print_exc()
            continue
        all_chunks += chunks
        heads = Counter(b.level for b in conv.blocks if b.kind == "heading")
        n_tbl_ok = sum(1 for a, b in conv.table_dims if a == b)
        rows.append({
            "doc_id": doc_id, "file": path.name, "fmt": path.suffix[1:].upper(), "unit": unit,
            "paras": sum(1 for b in conv.blocks if b.kind in ("heading", "para")),
            "tables": conv.stats.get("표_데이터", 0), "layout": conv.stats.get("표_모양용(풀어씀)", 0),
            "empty": conv.stats.get("표_빈표(버림)", 0), "nested": conv.stats.get("표_중첩표(글로 풂)", 0),
            "chunks": len(chunks), "src": n_src, "got": n_got, "missing": missing,
            "tbl_check": f"{n_tbl_ok}/{len(conv.table_dims)}",
            "tbl_bad": [f"{a}→{b}" for a, b in conv.table_dims if a != b],
            "heads": " ".join(f"H{k}:{v}" for k, v in sorted(heads.items())) or "-",
            "warnings": conv.warnings,
        })
    with open(OUT_DIR / "chunks.jsonl", "w", encoding="utf-8") as f:
        for c in all_chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    write_xlsx(rows)
    print_summary(rows, failures, len(all_chunks))


def print_summary(rows, failures, n_chunks):
    print("\n| ID | 형식 | 문단 | 데이터표 | 모양표(풀어씀/빈표) | 중첩표 | 청크 | 경고 |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        warn = "; ".join(r["warnings"] + (["누락 " + str(len(r["missing"])) + "건"] if r["missing"] else [])) or "-"
        print(f"| {r['doc_id']} | {r['fmt']} | {r['paras']} | {r['tables']} | {r['layout']}/{r['empty']} | {r['nested']} | {r['chunks']} | {warn} |")
    print(f"\n성공 {len(rows)}개 / 실패 {len(failures)}개 / 청크 합계 {n_chunks}")
    for name, why in failures:
        print(f"  실패: {name} — {why}")


def write_xlsx(rows):
    """검증 틀: 자동으로 채운 칸(원본·추출·누락·표·제목)과 사람이 채울 칸(확인자 메모)을 나눈다."""
    XLSX.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "parsing_check"
    head = ["문서ID", "파일명", "형식", "단위", "원본 문단(글자) 수", "추출 문단(글자) 수", "누락", "누락 내용(앞부분)",
            "표 행·열 일치", "제목 단계 유지 (자동 집계)", "제목 단계 유지 (사람 확인 O/X)", "확인자 메모"]
    ws.append(head)
    for r in rows:
        ws.append([r["doc_id"], r["file"], r["fmt"], r["unit"], r["src"], r["got"], r["src"] - r["got"],
                   " | ".join(r["missing"]), r["tbl_check"] + (" 불일치: " + ", ".join(r["tbl_bad"]) if r["tbl_bad"] else ""),
                   r["heads"], "", ""])
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDDDDD")
    for c in ws[1][-2:]:
        c.fill = PatternFill("solid", fgColor="FFF2CC")   # 노란 칸 = 사람이 채움
    for col, w in zip("ABCDEFGHIJKL", (8, 50, 6, 6, 14, 14, 6, 30, 16, 22, 22, 30)):
        ws.column_dimensions[col].width = w
    ws.append([])
    ws.append(["※ 문단(글자) 수는 변환기와 별개 코드로 원본에서 센 값. HWPX=글자 있는 모든 문단(표 셀 안 포함), PDF=글자·숫자 개수(쪽번호·'보도자료' 머리말 제외)."])
    # 사람이 확인 결과를 적고 공식 PDF 대조 열까지 붙은 파일을 다시 변환할 때 덮어쓰지 않는다 (새 폴더 설치 확인에서 발견: 덮어쓰면 확인 내용이 사라짐)
    out = XLSX.with_name("parsing_check.new.xlsx") if XLSX.exists() else XLSX
    wb.save(out)
    if out != XLSX:
        print(f"※ 기존 {XLSX}에는 사람 확인·공식 PDF 대조가 들어 있을 수 있어 덮어쓰지 않고 {out}에 저장했습니다.")


if __name__ == "__main__":
    main()
