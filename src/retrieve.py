"""임베딩(bge-m3, 로컬) → Chroma 저장 → search(query, k).

Claude API에는 임베딩이 없고, 폐쇄망에서도 돌아야 하므로 로컬 모델을 쓴다.
"""
import json
from pathlib import Path

CHUNKS = Path("data/processed/chunks.jsonl")
CHROMA_DIR = "chroma"           # .gitignore 대상
COLLECTION = "chunks"
MODEL_NAME = "BAAI/bge-m3"

_model = None


def load_chunks(path: Path = CHUNKS) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def embed_text(chunk: dict, with_section: bool) -> str:
    """임베딩에 넣을 글. section(절 제목)을 붙이면 '표 한 덩어리' 같은 짧은 청크도 주제를 갖는다 (실험으로 비교)."""
    return f"{chunk['section']}\n{chunk['text']}" if with_section else chunk["text"]


def _embedder():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer  # 무거워서 필요할 때만 불러옴
        _model = SentenceTransformer(MODEL_NAME)
    return _model


def _embed(texts: list[str]) -> list[list[float]]:
    # normalize: 코사인 유사도로 비교하기 위함
    return _embedder().encode(texts, normalize_embeddings=True, batch_size=8, show_progress_bar=False).tolist()


def _collection(name: str):
    import chromadb
    return chromadb.PersistentClient(path=CHROMA_DIR).get_or_create_collection(name, metadata={"hnsw:space": "cosine"})


def build_index(with_section: bool = False, name: str = COLLECTION) -> int:
    """청크 전체를 다시 넣는다 (청크 규칙이 바뀌면 옛 색인이 남지 않도록 컬렉션을 비우고 시작)."""
    import chromadb
    client = chromadb.PersistentClient(path=CHROMA_DIR)
    try:
        client.delete_collection(name)
    except Exception:
        pass  # 처음 만들 때는 지울 게 없다
    col = _collection(name)
    chunks = load_chunks()
    col.add(
        ids=[c["chunk_id"] for c in chunks],
        embeddings=_embed([embed_text(c, with_section) for c in chunks]),
        documents=[c["text"] for c in chunks],
        # page가 None(HWPX)이면 Chroma 메타데이터가 못 받으므로 -1로 저장
        metadatas=[{k: (-1 if v is None else v) for k, v in c.items() if k != "text"} for c in chunks],
    )
    return len(chunks)


def search(query: str, k: int = 5, name: str = COLLECTION) -> list[dict]:
    res = _collection(name).query(query_embeddings=_embed([query]), n_results=k)
    out = []
    for cid, doc, meta, dist in zip(res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]):
        out.append({**meta, "chunk_id": cid, "text": doc, "score": 1 - dist,
                    "page": None if meta.get("page") == -1 else meta.get("page")})
    return out
