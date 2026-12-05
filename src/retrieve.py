"""임베딩(bge-m3, 로컬) → Chroma 저장 → search(query, k).

Claude API에는 임베딩이 없고, 폐쇄망에서도 돌아야 하므로 로컬 모델을 쓴다.
LangChain 버전: HuggingFaceEmbeddings(bge-m3) + langchain_chroma.Chroma. 색인·검색 결과(Recall@5)가 직접 구현과 같은지는 회귀 테스트로 확인했다.
(원래 직접 구현은 git 이력의 이 파일 이전 버전에 있다.)
"""
import json
from pathlib import Path

CHUNKS = Path("data/processed/chunks.jsonl")
CHROMA_DIR = "chroma"           # .gitignore 대상
COLLECTION = "chunks"
MODEL_NAME = "BAAI/bge-m3"

def load_chunks(path: Path = CHUNKS) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def embed_text(chunk: dict, with_section: bool) -> str:
    """임베딩에 넣을 글. section(절 제목)을 붙이면 '표 한 덩어리' 같은 짧은 청크도 주제를 갖는다 (실험으로 비교)."""
    return f"{chunk['section']}\n{chunk['text']}" if with_section else chunk["text"]


_emb = None


def _embedder():
    """LangChain의 HuggingFaceEmbeddings (내부는 sentence-transformers). 코사인 비교를 위해 정규화한다."""
    global _emb
    if _emb is None:
        from langchain_huggingface import HuggingFaceEmbeddings  # 무거워서 필요할 때만 불러옴
        _emb = HuggingFaceEmbeddings(model_name=MODEL_NAME, encode_kwargs={"normalize_embeddings": True, "batch_size": 8})
    return _emb


def _embed(texts: list[str]) -> list[list[float]]:
    return _embedder().embed_documents(texts)


def _store(name: str):
    """같은 컬렉션을 LangChain Chroma로 연다 (거리 = 코사인)."""
    from langchain_chroma import Chroma
    return Chroma(collection_name=name, embedding_function=_embedder(), persist_directory=CHROMA_DIR,
                  collection_metadata={"hnsw:space": "cosine"})


def _collection(name: str):
    return _store(name)._collection


def build_index(with_section: bool = False, name: str = COLLECTION) -> int:
    """청크 전체를 다시 넣는다 (청크 규칙이 바뀌면 옛 색인이 남지 않도록 컬렉션을 비우고 시작)."""
    import chromadb
    try:
        chromadb.PersistentClient(path=CHROMA_DIR).delete_collection(name)
    except Exception:
        pass  # 처음 만들 때는 지울 게 없다
    chunks = load_chunks()
    # 임베딩할 글(embed_text)과 저장할 글(text)이 다를 수 있어(section 포함 실험) 임베딩을 직접 만들어 컬렉션에 넣는다.
    # 임베딩 모델은 LangChain의 HuggingFaceEmbeddings 하나로 색인·검색이 같게 유지된다.
    _collection(name).add(
        ids=[c["chunk_id"] for c in chunks],
        embeddings=_embed([embed_text(c, with_section) for c in chunks]),
        documents=[c["text"] for c in chunks],
        # page가 None(HWPX)이면 Chroma 메타데이터가 못 받으므로 -1로 저장
        metadatas=[{k: (-1 if v is None else v) for k, v in c.items() if k != "text"} for c in chunks],
    )
    return len(chunks)


def search(query: str, k: int = 5, name: str = COLLECTION) -> list[dict]:
    # 리트리터(as_retriever)는 점수를 돌려주지 않아, 근거 부족 판정(점수 문턱)에 필요한 similarity_search_with_score를 쓴다
    out = []
    for doc, dist in _store(name).similarity_search_with_score(query, k=k):
        meta = doc.metadata
        out.append({**meta, "chunk_id": meta["chunk_id"], "text": doc.page_content, "score": 1 - dist,
                    "page": None if meta.get("page") == -1 else meta.get("page")})
    return out
