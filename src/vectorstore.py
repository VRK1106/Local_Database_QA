"""ChromaDB Vector Store: Persistent document indexing, retrieval, and analytics."""

from __future__ import annotations
import sys
import threading
from pathlib import Path

# Thread-safe SQLite patch
try:
    import pysqlite3
    sys.modules['sqlite3'] = sys.modules.pop('pysqlite3')
except (ImportError, KeyError):
    pass

import sqlite3
_original_connect = sqlite3.connect
def _patched_connect(*args, **kwargs):
    kwargs['check_same_thread'] = False
    return _original_connect(*args, **kwargs)
sqlite3.connect = _patched_connect

import chromadb
from chromadb.config import Settings
from chromadb.api import ClientAPI
from chromadb.api.models.Collection import Collection
from src.config import (
    CHROMA_COLLECTION,
    CHROMA_DB_PATH,
    DOCUMENTS_DIR,
    CHROMA_SERVER_HOST,
    CHROMA_SERVER_HTTP_PORT,
    CHROMA_SERVER_SSL,
    CHROMA_SERVER_AUTH_CREDENTIALS
)

# Offline app: never send usage telemetry, for every client we create
CHROMA_SETTINGS = Settings(anonymized_telemetry=False)

_chroma_lock = threading.RLock()
_client_instance = None
_stats_cache = None
_stats_cache_time = 0.0


def get_client() -> ClientAPI:
    """Return persistent or remote ChromaDB client instance."""
    global _client_instance
    with _chroma_lock:
        if _client_instance is None:
            if CHROMA_SERVER_HOST:
                print(f"[VECTORSTORE] Initializing ChromaDB HttpClient -> {CHROMA_SERVER_HOST}:{CHROMA_SERVER_HTTP_PORT} (SSL={CHROMA_SERVER_SSL})")
                headers = {"Authorization": f"Bearer {CHROMA_SERVER_AUTH_CREDENTIALS}"} if CHROMA_SERVER_AUTH_CREDENTIALS else None
                _client_instance = chromadb.HttpClient(
                    host=CHROMA_SERVER_HOST,
                    port=CHROMA_SERVER_HTTP_PORT,
                    ssl=CHROMA_SERVER_SSL,
                    headers=headers,
                    settings=CHROMA_SETTINGS,
                )
            else:
                _client_instance = chromadb.PersistentClient(path=CHROMA_DB_PATH, settings=CHROMA_SETTINGS)
    return _client_instance


def close_client() -> None:
    """Drop the client and stop its system, so the index files are no longer held open
    (a restore replaces them). The next call to get_client() opens a fresh one."""
    global _client_instance
    with _chroma_lock:
        client, _client_instance = _client_instance, None
        if client is not None:
            try:
                client._system.stop()
            except Exception:
                pass
            try:
                from chromadb.api.client import SharedSystemClient
                SharedSystemClient.clear_system_cache()
            except Exception:
                pass
        invalidate_stats_cache()


def get_collection() -> Collection | None:
    """Return cosine-space document collection."""
    try:
        client = get_client()
        return client.get_or_create_collection(
            name=CHROMA_COLLECTION,
            metadata={"hnsw:space": "cosine"}
        )
    except Exception as e:
        print(f"[ERROR] Failed to obtain vector collection: {e}")
        return None


_index_version = 0


def invalidate_stats_cache():
    """Clear statistics cache when document index changes (and bump the index version)."""
    global _stats_cache_time, _index_version
    _stats_cache_time = 0.0
    _index_version += 1


def index_version() -> tuple[int, int]:
    """Changes whenever chunks are added, removed or re-tagged here, or the chunk count changes
    (another process, such as `python -m src.ingest`, wrote to the index). Caches key on it."""
    with _chroma_lock:
        collection = get_collection()
        try:
            count = collection.count() if collection else 0
        except Exception:
            count = -1
    return _index_version, count


def all_chunks() -> list[dict]:
    """Every chunk's text and metadata (for keyword search over the same index)."""
    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return []
        try:
            res = collection.get(include=["documents", "metadatas"])
        except Exception as e:
            print(f"[ERROR] Could not read chunks: {e}")
            return []
    out = []
    for text, meta in zip(res.get("documents") or [], res.get("metadatas") or []):
        meta = meta or {}
        out.append({"text": text or "", "source": meta.get("source", "Unknown Document"),
                    "page": meta.get("page", 1), "chunk_index": meta.get("chunk_index", 0),
                    "visibility": meta.get("visibility", "internal"), "record_id": meta.get("record_id"),
                    "kind": meta.get("kind")})
    return out


def ingested_hashes(min_chunker_version: int | None = None) -> set[str]:
    """Return set of document file hashes already indexed in the vector collection.

    Read from chunk metadata rather than hashing files on disk: a file sitting in the
    documents directory is not proof that its embeddings exist (e.g. after a Chroma volume
    reset), and treating it as indexed would make startup sync and re-uploads silently skip it.
    With min_chunker_version, hashes indexed by an older chunker are excluded so they get re-indexed.
    """
    hashes: set[str] = set()
    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return hashes
        try:
            result = collection.get(include=["metadatas"])
            for meta in result.get("metadatas") or []:
                meta = meta or {}
                digest = meta.get("file_hash")
                if not digest:
                    continue
                if min_chunker_version is not None and int(meta.get("chunker_version", 1)) < min_chunker_version:
                    continue
                hashes.add(digest)
        except Exception as ex:
            print(f"Error reading ingested hashes: {ex}")
    return hashes


def delete_source_chunks(source_name: str) -> str | None:
    """Remove a source's chunks from the collection (keeping the file); return its previous visibility."""
    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return None
        try:
            res = collection.get(where={"source": source_name}, include=["metadatas"])
            ids = res.get("ids") or []
            metas = res.get("metadatas") or []
            if ids:
                collection.delete(ids=ids)
                invalidate_stats_cache()
            return (metas[0] or {}).get("visibility") if metas else None
        except Exception as e:
            print(f"[ERROR] Failed to delete chunks for {source_name}: {e}")
            return None


def add_chunks(chunks: list[dict], embeddings: list[list[float]], file_hash: str) -> int:
    """Upsert document chunks and embeddings into collection."""
    if not chunks:
        return 0

    ids = [chunk["id"] for chunk in chunks]
    documents = [chunk["text"] for chunk in chunks]
    metadatas = []
    for chunk in chunks:
        meta = dict(chunk["metadata"])
        meta["file_hash"] = file_hash
        metadatas.append(meta)

    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return 0
        try:
            collection.upsert(
                ids=ids,
                documents=documents,
                metadatas=metadatas,
                embeddings=embeddings,
            )
            invalidate_stats_cache()
            from src.memory_utils import trim_memory
            trim_memory()
            return len(ids)
        except Exception as e:
            print(f"[ERROR] Failed to upsert chunks: {e}")
            return 0


def search(
    query_embedding: list[float],
    top_k: int = 4,
    source_filters: list[str] | None = None,
    threshold: float = 0.0,
    visibility: str | None = None,
) -> list[dict]:
    """Query similarity search in ChromaDB and return ranked result objects with strict visibility isolation."""
    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return []
        
        total_count = collection.count()
        if total_count == 0:
            return []

        where_conditions = []
        if source_filters:
            if len(source_filters) == 1:
                where_conditions.append({"source": source_filters[0]})
            elif len(source_filters) > 1:
                where_conditions.append({"source": {"$in": source_filters}})

        if visibility:
            clean_vis = "public" if str(visibility).lower() == "public" else "internal"
            where_conditions.append({"visibility": clean_vis})

        if len(where_conditions) == 1:
            where_clause = where_conditions[0]
        elif len(where_conditions) > 1:
            where_clause = {"$and": where_conditions}
        else:
            where_clause = None

        query_k = min(max(top_k * 2, 10), total_count)

        try:
            result = collection.query(
                query_embeddings=[query_embedding],
                n_results=query_k,
                where=where_clause,
                include=["documents", "metadatas", "distances"],
            )

            documents = (result.get("documents") or [[]])[0]
            metadatas = (result.get("metadatas") or [[]])[0]
            distances = (result.get("distances") or [[]])[0]

            hits = []
            for text, meta, distance in zip(documents, metadatas, distances):
                meta = meta or {}
                source_name = meta.get("source", "Unknown Document")
                chunk_visibility = meta.get("visibility", "internal")
                
                # Strict post-filter check on source
                if source_filters and source_name not in source_filters:
                    continue

                # Strict post-filter check on visibility (default deny for public requirements)
                if visibility:
                    clean_vis = "public" if str(visibility).lower() == "public" else "internal"
                    if chunk_visibility != clean_vis:
                        continue

                score = max(0.0, 1.0 - float(distance))
                if score >= threshold:
                    hits.append({
                        "text": text,
                        "source": source_name,
                        "page": meta.get("page", 1),
                        "chunk_index": meta.get("chunk_index", 0),
                        "visibility": chunk_visibility,
                        "score": round(score, 4),
                        "record_id": meta.get("record_id"),  # set on record cards and FAQ entries
                    })

            hits.sort(key=lambda x: x["score"], reverse=True)
            return hits[:top_k]
        except Exception as e:
            print(f"[ERROR] Vector search query failed: {e}")
            return []


def delete_source(source_name: str) -> bool:
    """Delete all chunks for a specific document source."""
    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return False
        try:
            res = collection.get(where={"source": source_name})
            ids = res.get("ids") or []
            if ids:
                collection.delete(ids=ids)
            
            from src import records
            records.drop_source(source_name)

            # Remove file from documents directory if it exists
            doc_file = Path(DOCUMENTS_DIR) / source_name
            if doc_file.exists():
                doc_file.unlink()
                
            invalidate_stats_cache()
            return True
        except Exception as e:
            print(f"[ERROR] Failed to delete source {source_name}: {e}")
            return False


def update_source_visibility(source_name: str, new_visibility: str) -> bool:
    """Update visibility metadata ('public' or 'internal') across all chunks of a source document."""
    clean_vis = "public" if str(new_visibility).lower() == "public" else "internal"
    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return False
        try:
            res = collection.get(where={"source": source_name}, include=["metadatas"])
            ids = res.get("ids") or []
            metadatas = res.get("metadatas") or []
            if not ids:
                return False

            updated_metas = []
            for meta in metadatas:
                m = dict(meta or {})
                m["visibility"] = clean_vis
                updated_metas.append(m)

            collection.update(ids=ids, metadatas=updated_metas)
            invalidate_stats_cache()
            return True
        except Exception as e:
            print(f"[ERROR] Failed to update visibility for {source_name}: {e}")
            return False


def get_source_chunks(source_name: str) -> list[dict]:
    """Retrieve all chunks of a specific document for inspection."""
    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return []
        try:
            result = collection.get(
                where={"source": source_name},
                include=["documents", "metadatas"],
            )
            documents = result.get("documents") or []
            metadatas = result.get("metadatas") or []
            ids = result.get("ids") or []

            chunks = []
            for doc_id, text, meta in zip(ids, documents, metadatas):
                meta = meta or {}
                chunks.append({
                    "id": doc_id,
                    "text": text,
                    "page": meta.get("page", 1),
                    "chunk_index": meta.get("chunk_index", 0),
                    "visibility": meta.get("visibility", "internal")
                })
            chunks.sort(key=lambda x: (x["page"], x["chunk_index"]))
            return chunks
        except Exception:
            return []


def stats() -> dict:
    """Return cached or freshly retrieved vector collection statistics."""
    global _stats_cache, _stats_cache_time
    import time
    now = time.time()
    if _stats_cache is not None and (now - _stats_cache_time) < 15.0:
        return _stats_cache

    fallback = {
        "total_chunks": 0,
        "sources": 0,
        "source_names": [],
        "source_details": [],
    }

    with _chroma_lock:
        collection = get_collection()
        if not collection:
            return fallback

        try:
            total = collection.count()
            if not total:
                _stats_cache = fallback
                _stats_cache_time = now
                return fallback

            sources_dict: dict[str, int] = {}
            source_pages: dict[str, set[int]] = {}
            source_visibility: dict[str, str] = {}

            result = collection.get(include=["metadatas"])
            for meta in result.get("metadatas") or []:
                meta = meta or {}
                src = meta.get("source")
                if src:
                    sources_dict[src] = sources_dict.get(src, 0) + 1
                    vis = meta.get("visibility", "internal")
                    source_visibility[src] = vis
                    page = meta.get("page")
                    if page is not None:
                        if src not in source_pages:
                            source_pages[src] = set()
                        source_pages[src].add(page)

            source_details = []
            for src in sorted(sources_dict.keys()):
                pages_set = source_pages.get(src, set())
                source_details.append({
                    "name": src,
                    "chunks": sources_dict[src],
                    "pages": len(pages_set) if len(pages_set) > 0 else 1,
                    "visibility": source_visibility.get(src, "internal"),
                })

            res = {
                "total_chunks": total,
                "sources": len(sources_dict),
                "source_names": sorted(sources_dict.keys()),
                "source_details": source_details,
            }
            _stats_cache = res
            _stats_cache_time = now
            return res
        except Exception as e:
            print(f"[WARN] Error fetching vectorstore stats: {e}")
            return _stats_cache if _stats_cache is not None else fallback


def reset_collection() -> None:
    """Completely wipe the vector database collection and documents."""
    with _chroma_lock:
        client = get_client()
        try:
            client.delete_collection(CHROMA_COLLECTION)
        except Exception:
            pass
        client.get_or_create_collection(
            name=CHROMA_COLLECTION,
            metadata={"hnsw:space": "cosine"}
        )
        
        from src import records
        records.drop_all()

        # Remove documents from directory
        doc_dir = Path(DOCUMENTS_DIR)
        if doc_dir.exists():
            for f in doc_dir.iterdir():
                if f.is_file() and not f.name.startswith('.'):
                    try:
                        f.unlink()
                    except Exception:
                        pass
        invalidate_stats_cache()
