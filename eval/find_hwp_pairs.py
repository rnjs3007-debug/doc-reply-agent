"""홀드아웃용 HWP·HWPX 쌍 후보 찾기 (korea.kr 보도자료 목록 검색 → 상세 페이지 첨부 확인). LLM 호출 0회.

  python -m eval.find_hwp_pairs → eval/outputs/hwp_pair_candidates.json

선정은 HWP 파서 결과를 보지 않고 한다(결과에 맞춰 고르면 홀드아웃이 아니게 됨):
  1) 기존 개발용 13쌍과 겹치지 않는 뉴스만
  2) 첨부에 HWP와 HWPX가 같은 파일명(확장자만 다름)으로 함께 있는 것
  3) 그중 HWPX 변환 결과의 데이터 표 수가 많은 순으로 8개 (eval/select_holdout.py)
"""
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://www.korea.kr"
KEYWORDS = ["예산", "통계", "공고", "지원사업", "현황", "실적", "모집", "추진계획"]
WINDOWS = [("2025-12-06", "2026-01-31"), ("2026-02-01", "2026-03-31"), ("2026-04-01", "2026-05-31"), ("2026-06-01", "2026-08-31"),
           ("2026-09-01", "2026-10-31"), ("2026-11-01", "2026-12-06")]
OUT = Path("eval/outputs/hwp_pair_candidates.json")


def _get(url: str, data: dict | None = None) -> str:
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers={"User-Agent": "Mozilla/5.0 (research; hwp-parser-holdout)"})
    return urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "ignore")


def list_ids(keyword: str, start: str, end: str, page: int) -> list[str]:
    h = _get(f"{BASE}/briefing/pressReleaseList.do", {"pageIndex": page, "startDate": start, "endDate": end, "srchWord": keyword})
    return list(dict.fromkeys(re.findall(r"pressReleaseView\.do\?newsId=(\d+)", h)))


def attachments(news_id: str) -> tuple[str, list[tuple[str, str]]]:
    h = _get(f"{BASE}/briefing/pressReleaseView.do?newsId={news_id}")
    title = re.search(r"<title>(.*?)</title>", h, re.S)
    files = re.findall(r'download\.do\?fileId=(\d+)&amp;tblKey=GMN">\s*<img[^>]*>\s*([^<]+?)\s*</a>', h)
    return (title.group(1).split(" - ")[0].strip() if title else ""), [(fid, name.strip()) for fid, name in files]


def pair_of(files: list[tuple[str, str]]) -> tuple[str, str, str] | None:
    """같은 이름의 .hwp와 .hwpx가 있으면 (HWP fileId, HWPX fileId, 파일명)."""
    by = {}
    for fid, name in files:
        m = re.match(r"(.+)\.(hwpx?)$", name, re.I)
        if m:
            by.setdefault(m.group(1), {})[m.group(2).lower()] = fid
    for stem, d in by.items():
        if "hwp" in d and "hwpx" in d:
            return d["hwp"], d["hwpx"], stem
    return None


def main() -> None:
    known = {p.stem for p in Path("data/hwp_bench").glob("*.hwp")}      # 개발용 13쌍과 겹치지 않게
    ids: dict[str, str] = {}
    for kw in KEYWORDS:
        for s, e in WINDOWS:
            for page in (1, 2):
                try:
                    for i in list_ids(kw, s, e, page):
                        ids.setdefault(i, f"{kw} {s}~{e}")
                except Exception as ex:
                    print("목록 실패", kw, s, page, type(ex).__name__)
                time.sleep(0.4)
    print("후보 뉴스", len(ids), "개 (개발용과 겹침 제외 전)")
    found = []
    for n, (i, why) in enumerate(ids.items()):
        if i in known:
            continue
        try:
            title, files = attachments(i)
        except Exception as ex:
            print("상세 실패", i, type(ex).__name__)
            continue
        p = pair_of(files)
        if p:
            found.append({"newsId": i, "title": title, "hwp_fileId": p[0], "hwpx_fileId": p[1], "filename": p[2], "found_by": why})
        time.sleep(0.4)
        if n % 25 == 0:
            print(n, "/", len(ids), "쌍", len(found), flush=True)
    OUT.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    print("HWP+HWPX 쌍 후보", len(found), "→", OUT)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
