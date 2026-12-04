"""2-1단계: 검색 개선 실험. 한 번에 하나씩 바꾸고 같은 시험지(대체 근거 반영된 questions.xlsx)로 Recall@5를 잰다. LLM 호출 0회.

  python -m eval.run_retrieval_exp           # 전부 → eval/outputs/retrieval_experiments.xlsx

실험(기준선 = 벡터만, 임베딩 글에 section 없음):
  E1 section을 임베딩 글에 붙임 / E2 BM25(글자 2-gram)만 / E3 벡터+BM25 하이브리드(RRF) / E4 벡터 상위 20 → 리랭커 / E5 하이브리드 상위 20 → 리랭커
Chroma 대신 메모리에서 직접 계산한다: 청크가 94개뿐이라 충분하고, 실험마다 색인을 다시 만들 필요가 없다. (운영 검색은 그대로 Chroma)
"""
import math
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import openpyxl

from .run_eval import load_questions, parse_gold, recall_at_k, summarize

OUT = Path("eval/outputs")
RRF_K = 60


def bigrams(text: str) -> list[str]:
    """한국어는 조사가 붙어 단어 단위 일치가 잘 안 되므로 글자 2-gram으로 쪼갠다 (형태소 분석기 없이 쓰는 가장 단순한 방법)."""
    out = []
    for w in re.findall(r"[0-9A-Za-z가-힣]+", text):
        out += [w] if len(w) == 1 else [w[i:i + 2] for i in range(len(w) - 1)]
    return out


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.tf = [Counter(d) for d in docs]
        self.avg = sum(map(len, docs)) / len(docs)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: list[str]) -> np.ndarray:
        out = np.zeros(len(self.docs))
        for i, (tf, d) in enumerate(zip(self.tf, self.docs)):
            for t in set(query):
                if t in tf:
                    out[i] += self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + self.k1 * (1 - self.b + self.b * len(d) / self.avg))
        return out


def rrf(rankings: list[list[int]], k: int = RRF_K) -> list[int]:
    """순위만 합치는 방식(Reciprocal Rank Fusion): 점수 척도가 다른 벡터 유사도와 BM25를 섞을 때 가중치를 따로 정하지 않아도 된다."""
    s = Counter()
    for r in rankings:
        for pos, i in enumerate(r):
            s[i] += 1 / (k + pos + 1)
    return [i for i, _ in s.most_common()]


def order(scores: np.ndarray) -> list[int]:
    return list(np.argsort(-scores, kind="stable"))


def evaluate(name: str, ranker, chunks: list[dict], qs: list[dict], k: int = 5) -> dict:
    rows = []
    for q in qs:
        ids = [chunks[i]["chunk_id"] for i in ranker(q["question"])[:k]]
        rows.append({"id": q["id"], "type": q["type"], "recall": recall_at_k(ids, parse_gold(q["gold_chunk_ids"]), k), "got": ids, "gold": q["gold_chunk_ids"]})
    return {"name": name, "summary": summarize(rows), "rows": rows}


def main() -> None:
    from sentence_transformers import CrossEncoder
    from src.retrieve import _embed, embed_text, load_chunks
    chunks, qs = load_chunks(), load_questions()
    emb = {ws: np.array(_embed([embed_text(c, ws) for c in chunks])) for ws in (False, True)}
    qv = {q["id"]: np.array(_embed([q["question"]])[0]) for q in qs}
    qtext = {q["question"]: q["id"] for q in qs}
    bm = BM25([bigrams(c["text"]) for c in chunks])
    dense = lambda text, ws=False: order(emb[ws] @ qv[qtext[text]])
    sparse = lambda text: order(bm.scores(bigrams(text)))
    hybrid = lambda text: rrf([dense(text)[:20], sparse(text)[:20]])
    rr_model = CrossEncoder("BAAI/bge-reranker-v2-m3", max_length=512)

    def rerank(base):
        def f(text):
            cand = base(text)[:20]
            sc = rr_model.predict([(text, chunks[i]["text"]) for i in cand])
            return [cand[j] for j in np.argsort(-sc, kind="stable")]
        return f

    exps = [("E0 기준선: 벡터만", dense), ("E1 벡터 + section을 임베딩 글에 붙임", lambda t: dense(t, True)), ("E2 BM25(2-gram)만", sparse),
            ("E3 벡터+BM25 하이브리드(RRF)", hybrid), ("E4 벡터 상위20 → 리랭커", rerank(dense)), ("E5 하이브리드 상위20 → 리랭커", rerank(hybrid))]
    res = [evaluate(n, f, chunks, qs) for n, f in exps]
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "요약"
    ws.append(["실험", "Recall@5 전체", "단일", "복합", "정답 전부 찾은 문항 비율", "Q14", "Q16", "Q17", "놓친 문항"])
    for r in res:
        s, by = r["summary"], {x["id"]: x["recall"] for x in r["rows"]}
        ws.append([r["name"], round(s["전체"]["recall"], 3), round(s["단일"]["recall"], 3), round(s["복합"]["recall"], 3),
                   round(s["전체"]["all_found"], 3), *[round(by[i], 2) for i in (14, 16, 17)],
                   ", ".join(f"Q{x['id']}" for x in r["rows"] if x["recall"] < 1)])
    ws.append([]); ws.append(["※ LLM 호출 0회. 청크 94개·질문 20개라 한 문항의 차이가 Recall 0.05~0.06이다 — 작은 차이는 우연일 수 있음"])
    ws2 = wb.create_sheet("문항별")
    ws2.append(["id", "유형", "정답", *[r["name"] for r in res]])
    for i, q in enumerate(qs):
        ws2.append([q["id"], q["type"], q["gold_chunk_ids"], *[f"{r['rows'][i]['recall']:.2f} | " + ",".join(r["rows"][i]["got"]) for r in res]])
    wb.save(OUT / "retrieval_experiments.xlsx")
    for r in res:
        s = r["summary"]
        print(f"{r['name']:<32} 전체 {s['전체']['recall']:.3f} 단일 {s['단일']['recall']:.3f} 복합 {s['복합']['recall']:.3f} "
              f"| 놓침 {[x['id'] for x in r['rows'] if x['recall'] < 1]}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
