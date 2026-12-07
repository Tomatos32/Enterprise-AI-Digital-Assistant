"""Qdrant Vector Database Connection Manager & RBAC Security Filter Engine."""

import asyncio
from contextlib import suppress
import gc
import hashlib
import logging
import math
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Dict, List, Optional, Sequence
import uuid
import weakref

from langchain_core.documents import Document
from pydantic import BaseModel, Field
from qdrant_client import AsyncQdrantClient, QdrantClient
from qdrant_client.http.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    MatchValue,
    PointIdsList,
    PointStruct,
    Range,
    VectorParams,
)

from backend.core.config import settings
from backend.rag.embeddings import (
    aget_embedding,
    get_active_embedding_dimension,
    get_embedding,
    get_embedding_engine,
    get_embedding_engine_info,
    get_embeddings_batch,
)
from backend.rag.splitter import CHUNKING_VERSION

logger = logging.getLogger(__name__)

_QDRANT_CLIENT_LOCK = threading.RLock()
_global_qdrant_client: Optional[QdrantClient] = None
_global_qdrant_mode: str = "uninitialized"
_global_async_local_qdrant_client: Optional[AsyncQdrantClient] = None
_global_async_local_path: Optional[str] = None
_ASYNC_REMOTE_QDRANT_CLIENTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, AsyncQdrantClient] = (
    weakref.WeakKeyDictionary()
)
_global_async_qdrant_mode: str = "uninitialized"
_ORIG_GET_EMBEDDING = get_embedding


class DocumentSecurity(BaseModel):
    """Document-level Security Metadata Model for RBAC and Multi-tenancy."""

    tenant_id: str = Field("default", description="Tenant Identifier")
    allowed_departments: List[str] = Field(
        default_factory=lambda: ["ALL"],
        description="List of departments permitted to access (e.g. ['研发部', 'ALL'])",
    )
    security_clearance_level: int = Field(
        1,
        description="Minimum security clearance level (1=Public, 2=Internal, 3=Confidential, 4=TopSecret)",
    )


def build_rbac_filter(
    tenant_id: str = "default",
    user_department: Optional[str] = None,
    clearance_level: int = 1,
) -> Filter:
    """Constructs a physical Qdrant Filter enforcing Multi-tenancy and RBAC isolation.

    Rules:
    1. tenant_id must match strictly.
    2. allowed_departments must contain either user_department or 'ALL'.
    3. security_clearance_level must be <= user clearance_level.
    """
    allowed_depts = ["ALL"]
    if user_department:
        allowed_depts.append(user_department)

    must_conditions = [
        FieldCondition(
            key="tenant_id",
            match=MatchValue(value=tenant_id),
        ),
        FieldCondition(
            key="allowed_departments",
            match=MatchAny(any=allowed_depts),
        ),
        FieldCondition(
            key="security_clearance_level",
            range=Range(lte=clearance_level),
        ),
    ]

    return Filter(must=must_conditions)


def _close_async_qdrant_client_sync(client: AsyncQdrantClient) -> None:
    """Synchronously closes an AsyncQdrantClient so local_storage .lock is cleanly released."""
    async def _do_close() -> None:
        with suppress(Exception):
            await client.close()

    try:
        asyncio.get_running_loop()
        err_box: List[BaseException] = []

        def _runner() -> None:
            try:
                asyncio.run(_do_close())
            except BaseException as exc:  # pragma: no cover
                err_box.append(exc)

        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        t.join(timeout=3.0)
    except RuntimeError:
        with suppress(Exception):
            asyncio.run(_do_close())

    underlying = getattr(client, "_client", None)
    flock = getattr(underlying, "_flock_file", None) if underlying is not None else None
    if flock is not None and not getattr(flock, "closed", True):
        with suppress(Exception):
            import portalocker

            portalocker.unlock(flock)
            flock.close()


def _close_sync_local_client_locked() -> None:
    global _global_qdrant_client, _global_qdrant_mode
    if _global_qdrant_client is not None and _global_qdrant_mode == "local_storage":
        with suppress(Exception):
            _global_qdrant_client.close()
        _global_qdrant_client = None
        _global_qdrant_mode = "uninitialized"


def _close_async_local_client_locked() -> None:
    global _global_async_local_qdrant_client, _global_async_local_path, _global_async_qdrant_mode
    if _global_async_local_qdrant_client is not None:
        _close_async_qdrant_client_sync(_global_async_local_qdrant_client)
        _global_async_local_qdrant_client = None
        _global_async_local_path = None
        if _global_async_qdrant_mode == "local_storage":
            _global_async_qdrant_mode = "uninitialized"


def reset_qdrant_client():
    """Resets global sync & async Qdrant client singletons (useful for testing)."""
    global _global_qdrant_client, _global_qdrant_mode
    global _global_async_local_qdrant_client, _global_async_local_path, _global_async_qdrant_mode
    with _QDRANT_CLIENT_LOCK:
        if _global_qdrant_client is not None:
            with suppress(Exception):
                _global_qdrant_client.close()
        _global_qdrant_client = None
        _global_qdrant_mode = "uninitialized"

        if _global_async_local_qdrant_client is not None:
            _close_async_qdrant_client_sync(_global_async_local_qdrant_client)
        _global_async_local_qdrant_client = None
        _global_async_local_path = None

        remote_clients = list(_ASYNC_REMOTE_QDRANT_CLIENTS.values())
        _ASYNC_REMOTE_QDRANT_CLIENTS.clear()
        for rc in remote_clients:
            _close_async_qdrant_client_sync(rc)
        _global_async_qdrant_mode = "uninitialized"


async def aclose_qdrant_client() -> None:
    """Gracefully closes managed async and sync Qdrant clients on application shutdown."""
    global _global_qdrant_client, _global_qdrant_mode
    global _global_async_local_qdrant_client, _global_async_local_path, _global_async_qdrant_mode
    current_loop = asyncio.get_running_loop()
    with _QDRANT_CLIENT_LOCK:
        sync_client = _global_qdrant_client
        _global_qdrant_client = None
        _global_qdrant_mode = "uninitialized"

        async_local = _global_async_local_qdrant_client
        _global_async_local_qdrant_client = None
        _global_async_local_path = None

        remote_entries = list(_ASYNC_REMOTE_QDRANT_CLIENTS.items())
        _ASYNC_REMOTE_QDRANT_CLIENTS.clear()
        _global_async_qdrant_mode = "uninitialized"

    if async_local is not None:
        with suppress(Exception):
            await async_local.close()
    for lp, rc in remote_entries:
        if lp is current_loop or not lp.is_closed():
            with suppress(Exception):
                await rc.close()
    if sync_client is not None:
        await asyncio.to_thread(sync_client.close)


def get_qdrant_client(
    host: Optional[str] = None,
    port: Optional[int] = None,
    memory: bool = False,
    storage_path: Optional[str] = None,
) -> QdrantClient:
    """Returns a QdrantClient instance.

    Priority:
    1. If `memory=True` or `host == ':memory:'`: In-memory isolated client.
    2. If explicit host/port passed: Connect to specified remote server.
    3. Global singleton:
       a. Attempt remote connection to settings.QDRANT_HOST:settings.QDRANT_PORT.
       b. Fallback to local persistent disk storage (settings.QDRANT_STORAGE_PATH),
          cleanly releasing any AsyncQdrantLocal file lock first.
       c. Fallback to in-memory if local disk initialization fails.
    """
    global _global_qdrant_client, _global_qdrant_mode

    if memory or host == ":memory:":
        return QdrantClient(":memory:")

    if host or port:
        return QdrantClient(host=host or settings.QDRANT_HOST, port=port or settings.QDRANT_PORT, timeout=1.5)

    with _QDRANT_CLIENT_LOCK:
        if _global_qdrant_client is not None:
            underlying = getattr(_global_qdrant_client, "_client", None)
            if underlying is not None and getattr(underlying, "closed", False):
                _global_qdrant_client = None
                _global_qdrant_mode = "uninitialized"
            else:
                return _global_qdrant_client

        # 1. Try remote server
        try:
            client = QdrantClient(host=settings.QDRANT_HOST, port=settings.QDRANT_PORT, timeout=1.0)
            client.get_collections()
            _global_qdrant_client = client
            _global_qdrant_mode = "remote_server"
            logger.info("Connected to remote Qdrant server at %s:%s", settings.QDRANT_HOST, settings.QDRANT_PORT)
            return _global_qdrant_client
        except Exception:
            pass

        # 2. Try local disk persistence (hand off exclusive .lock from async local client if active)
        path_to_use = storage_path or settings.QDRANT_STORAGE_PATH
        try:
            _close_async_local_client_locked()
            storage_dir = Path(path_to_use)
            storage_dir.mkdir(parents=True, exist_ok=True)
            client = QdrantClient(path=str(storage_dir))
            _global_qdrant_client = client
            _global_qdrant_mode = "local_storage"
            logger.info("Initialized local persistent Qdrant storage at %s", storage_dir)
            return _global_qdrant_client
        except Exception as exc:
            logger.warning("Failed to initialize local persistent Qdrant at %s: %s. Falling back to :memory:", path_to_use, exc)

        # 3. Final fallback: in-memory
        _global_qdrant_client = QdrantClient(":memory:")
        _global_qdrant_mode = "in_memory"
        return _global_qdrant_client


_ORIG_GET_QDRANT_CLIENT = get_qdrant_client


async def get_async_qdrant_client(
    host: Optional[str] = None,
    port: Optional[int] = None,
    memory: bool = False,
    storage_path: Optional[str] = None,
) -> AsyncQdrantClient:
    """Returns a non-blocking AsyncQdrantClient with exclusive local_storage .lock coordination."""
    global _global_async_local_qdrant_client, _global_async_local_path, _global_async_qdrant_mode

    if memory or host == ":memory:":
        return AsyncQdrantClient(":memory:")

    if host or port:
        return AsyncQdrantClient(
            host=host or settings.QDRANT_HOST,
            port=int(port or settings.QDRANT_PORT),
            timeout=2,
        )

    loop = asyncio.get_running_loop()
    target_path = str(Path(storage_path or settings.QDRANT_STORAGE_PATH))

    with _QDRANT_CLIENT_LOCK:
        for lp in [k for k in list(_ASYNC_REMOTE_QDRANT_CLIENTS.keys()) if k.is_closed()]:
            _ASYNC_REMOTE_QDRANT_CLIENTS.pop(lp, None)
        existing_remote = _ASYNC_REMOTE_QDRANT_CLIENTS.get(loop)
        if existing_remote is not None:
            return existing_remote
        if _global_async_local_qdrant_client is not None:
            underlying = getattr(_global_async_local_qdrant_client, "_client", None)
            is_closed = bool(underlying is not None and getattr(underlying, "_closed", False))
            if not is_closed and _global_async_local_path == target_path:
                return _global_async_local_qdrant_client
            _close_async_local_client_locked()

    # 1. Try remote server without holding threading lock across await
    probe_remote: Optional[AsyncQdrantClient] = None
    try:
        probe_remote = AsyncQdrantClient(
            host=settings.QDRANT_HOST,
            port=int(settings.QDRANT_PORT),
            timeout=1,
        )
        await probe_remote.get_collections()
        with _QDRANT_CLIENT_LOCK:
            _ASYNC_REMOTE_QDRANT_CLIENTS[loop] = probe_remote
            _global_async_qdrant_mode = "remote_server"
        logger.info("Connected to remote AsyncQdrant server at %s:%s", settings.QDRANT_HOST, settings.QDRANT_PORT)
        return probe_remote
    except Exception:
        if probe_remote is not None:
            with suppress(Exception):
                await probe_remote.close()

    # 2. Local disk persistence (safely take over .lock from sync local QdrantClient if held)
    with _QDRANT_CLIENT_LOCK:
        if _global_async_local_qdrant_client is not None:
            underlying = getattr(_global_async_local_qdrant_client, "_client", None)
            if not (underlying is not None and getattr(underlying, "_closed", False)):
                return _global_async_local_qdrant_client
            _close_async_local_client_locked()

        try:
            _close_sync_local_client_locked()
            storage_dir = Path(target_path)
            storage_dir.mkdir(parents=True, exist_ok=True)
            local_async = AsyncQdrantClient(
                path=str(storage_dir),
                force_disable_check_same_thread=True,
            )
            _global_async_local_qdrant_client = local_async
            _global_async_local_path = target_path
            _global_async_qdrant_mode = "local_storage"
            logger.info("Initialized local persistent AsyncQdrant storage at %s", storage_dir)
            return local_async
        except Exception as exc:
            logger.warning(
                "Failed to initialize local persistent AsyncQdrant at %s: %s. Falling back to :memory:",
                target_path,
                exc,
            )

        mem_async = AsyncQdrantClient(":memory:")
        _global_async_local_qdrant_client = mem_async
        _global_async_local_path = ":memory:"
        _global_async_qdrant_mode = "in_memory"
        return mem_async


def _safe_embedding_engine_info() -> Dict[str, Any]:
    """Fetches embedding engine diagnostics without crashing monitoring endpoints if unconfigured."""
    try:
        return get_embedding_engine_info()
    except Exception as exc:
        return {
            "provider": settings.EMBEDDING_PROVIDER,
            "model": settings.EMBEDDING_MODEL,
            "dimension": settings.EMBEDDING_DIMENSION,
            "fingerprint": None,
            "status": "unavailable",
            "error": str(exc),
        }


def _extract_collection_vector_size(client: QdrantClient, collection_name: str) -> Optional[int]:
    """Reads vector dimension from an existing Qdrant collection configuration."""
    try:
        col_info = client.get_collection(collection_name=collection_name)
        vectors_cfg = getattr(getattr(getattr(col_info, "config", None), "params", None), "vectors", None)
        if vectors_cfg is None:
            return None
        if hasattr(vectors_cfg, "size") and getattr(vectors_cfg, "size") is not None:
            return int(vectors_cfg.size)
        if isinstance(vectors_cfg, dict) and vectors_cfg:
            first_cfg = next(iter(vectors_cfg.values()))
            if hasattr(first_cfg, "size") and getattr(first_cfg, "size") is not None:
                return int(first_cfg.size)
            if isinstance(first_cfg, dict) and first_cfg.get("size") is not None:
                return int(first_cfg["size"])
    except Exception:
        return None
    return None


def _close_and_delete_collection(client: QdrantClient, collection_name: str) -> None:
    """Deletes a Qdrant collection and ensures Windows SQLite locks in QdrantLocal are released."""
    local_impl = getattr(client, "_client", None)
    col_path_str: Optional[str] = None
    if local_impl is not None and hasattr(local_impl, "collections"):
        col_obj = local_impl.collections.get(collection_name)
        if col_obj is not None and hasattr(col_obj, "close"):
            try:
                col_obj.close()
            except Exception:
                pass
        if hasattr(local_impl, "_collection_path"):
            try:
                raw_path = local_impl._collection_path(collection_name)
                if raw_path is not None:
                    col_path_str = str(raw_path)
            except Exception:
                col_path_str = None

    client.delete_collection(collection_name=collection_name)
    gc.collect()

    if col_path_str:
        col_dir = Path(col_path_str)
        if col_dir.exists():
            for attempt in range(5):
                try:
                    shutil.rmtree(col_dir)
                    break
                except PermissionError:
                    gc.collect()
                    time.sleep(0.05 * (attempt + 1))
            if col_dir.exists():
                shutil.rmtree(col_dir, ignore_errors=True)


def _scroll_sample_payload(client: QdrantClient, collection_name: str) -> Dict[str, Any]:
    """Inspects 1 stored point payload from Qdrant without fetching vectors."""
    try:
        res = client.scroll(
            collection_name=collection_name,
            limit=1,
            with_payload=True,
            with_vectors=False,
        )
        points = res[0] if isinstance(res, tuple) else getattr(res, "points", res)
        if not points:
            return {}
        payload = getattr(points[0], "payload", None) or {}
        return dict(payload) if isinstance(payload, dict) else {}
    except Exception:
        return {}


def _extract_collection_fingerprint(client: QdrantClient, collection_name: str) -> Optional[str]:
    """Inspects 1 stored point payload to determine the embedding fingerprint of indexed vectors."""
    fp = _scroll_sample_payload(client, collection_name).get("embedding_fingerprint")
    return str(fp) if fp else None


def _extract_collection_chunking_version(client: QdrantClient, collection_name: str) -> Optional[str]:
    """Inspects 1 stored point payload to determine the chunking_version of indexed vectors."""
    ver = _scroll_sample_payload(client, collection_name).get("chunking_version")
    return str(ver) if ver else None


def ensure_collection_aligned(
    collection_name: str = settings.QDRANT_COLLECTION,
    client: Optional[QdrantClient] = None,
    expected_dim: Optional[int] = None,
    expected_fingerprint: Optional[str] = None,
    expected_chunking_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Ensures Qdrant collection exists and aligns with embedding dimension, fingerprint & chunking_version.

    Rebuilds (delete + recreate) the collection whenever:
    1. Existing `vector_size` differs from target embedding dimension.
    2. Indexed points carry a different `embedding_fingerprint` (or lack it when neural engine is active).
    3. `expected_chunking_version` is specified and indexed points have a different or missing `chunking_version`.
    """
    if client is None:
        client = get_qdrant_client()

    engine = None
    if expected_dim is None or expected_fingerprint is None:
        try:
            engine = get_embedding_engine()
        except Exception:
            if expected_dim is None:
                raise

    target_dim = int(expected_dim if expected_dim is not None else engine.dimension)  # type: ignore[union-attr]
    target_fp: Optional[str] = expected_fingerprint
    if target_fp is None and engine is not None and int(engine.dimension) == target_dim:
        target_fp = engine.fingerprint
    active_provider = (
        engine.provider_name
        if engine is not None
        else (target_fp.split(":", 1)[0] if target_fp and ":" in target_fp else "custom")
    )

    col_names = [c.name for c in client.get_collections().collections]
    if collection_name not in col_names:
        client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(size=target_dim, distance=Distance.COSINE),
        )
        return {
            "collection_name": collection_name,
            "aligned": True,
            "rebuilt": False,
            "created": True,
            "reason": "created",
            "vector_size": target_dim,
            "embedding_fingerprint": target_fp,
            "chunking_version": expected_chunking_version,
            "points_count": 0,
        }

    try:
        points_count = int(client.count(collection_name=collection_name).count or 0)
    except Exception:
        points_count = 0

    existing_size = _extract_collection_vector_size(client, collection_name)
    existing_fp = _extract_collection_fingerprint(client, collection_name) if points_count > 0 else None
    existing_chunk_ver = (
        _extract_collection_chunking_version(client, collection_name) if points_count > 0 else None
    )

    mismatch_reason: Optional[str] = None
    if existing_size is not None and int(existing_size) != target_dim:
        mismatch_reason = f"dimension_mismatch:{existing_size}->{target_dim}"
    elif points_count > 0 and target_fp is not None:
        if existing_fp is None and active_provider != "local_semantic":
            mismatch_reason = f"legacy_pseudo_vectors->{target_fp}"
        elif existing_fp is not None and existing_fp != target_fp:
            mismatch_reason = f"fingerprint_mismatch:{existing_fp}->{target_fp}"

    if mismatch_reason is None and points_count > 0 and expected_chunking_version is not None:
        if existing_chunk_ver != expected_chunking_version:
            mismatch_reason = (
                f"chunking_version_mismatch:{existing_chunk_ver or 'legacy'}->{expected_chunking_version}"
            )

    if mismatch_reason:
        logger.warning(
            "[Qdrant] Rebuilding collection '%s' due to %s",
            collection_name,
            mismatch_reason,
        )
        _close_and_delete_collection(client, collection_name)
        client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(size=target_dim, distance=Distance.COSINE),
        )
        return {
            "collection_name": collection_name,
            "aligned": True,
            "rebuilt": True,
            "created": False,
            "reason": mismatch_reason,
            "previous_vector_size": existing_size,
            "previous_fingerprint": existing_fp,
            "previous_chunking_version": existing_chunk_ver,
            "vector_size": target_dim,
            "embedding_fingerprint": target_fp,
            "chunking_version": expected_chunking_version,
            "points_count": 0,
        }

    return {
        "collection_name": collection_name,
        "aligned": True,
        "rebuilt": False,
        "created": False,
        "reason": "aligned",
        "vector_size": existing_size or target_dim,
        "embedding_fingerprint": existing_fp or target_fp,
        "chunking_version": existing_chunk_ver or expected_chunking_version,
        "points_count": points_count,
    }


def get_qdrant_info(client: Optional[QdrantClient] = None) -> Dict[str, Any]:
    """Returns comprehensive diagnostic telemetry for the Qdrant vector database."""
    global _global_qdrant_mode

    if client is None:
        client = get_qdrant_client()

    mode = _global_qdrant_mode if client == _global_qdrant_client else "custom_instance"
    storage_loc = settings.QDRANT_STORAGE_PATH if mode == "local_storage" else f"{settings.QDRANT_HOST}:{settings.QDRANT_PORT}"
    emb_info = _safe_embedding_engine_info()
    fallback_dim = emb_info.get("dimension") or settings.EMBEDDING_DIMENSION or 512

    try:
        col_res = client.get_collections()
        col_names = [c.name for c in col_res.collections]
        target_col = settings.QDRANT_COLLECTION

        points_count = 0
        vector_size = fallback_dim
        collection_fp: Optional[str] = None
        collection_chunking_ver: Optional[str] = None

        if target_col in col_names:
            try:
                cnt_res = client.count(collection_name=target_col)
                points_count = cnt_res.count
            except Exception:
                points_count = 0

            detected_size = _extract_collection_vector_size(client, target_col)
            if detected_size is not None:
                vector_size = detected_size
            if points_count > 0:
                collection_fp = _extract_collection_fingerprint(client, target_col)
                collection_chunking_ver = _extract_collection_chunking_version(client, target_col)

        active_dim = emb_info.get("dimension")
        active_fp = emb_info.get("fingerprint")
        aligned = (
            target_col in col_names
            and (active_dim is None or int(vector_size) == int(active_dim))
            and (points_count == 0 or active_fp is None or collection_fp == active_fp)
        )

        return {
            "status": "healthy",
            "client_mode": mode,
            "storage_location": storage_loc,
            "all_collections": col_names,
            "collection_name": target_col,
            "collection_exists": target_col in col_names,
            "points_count": points_count,
            "vector_size": vector_size,
            "embedding_fingerprint": collection_fp,
            "chunking_version": collection_chunking_ver,
            "expected_chunking_version": CHUNKING_VERSION,
            "dimension_aligned": aligned,
            "embedding_engine": emb_info,
        }
    except Exception as exc:
        return {
            "status": "degraded",
            "client_mode": mode,
            "storage_location": storage_loc,
            "error": str(exc),
            "collection_name": settings.QDRANT_COLLECTION,
            "collection_exists": False,
            "points_count": 0,
            "vector_size": fallback_dim,
            "embedding_fingerprint": None,
            "chunking_version": None,
            "expected_chunking_version": CHUNKING_VERSION,
            "dimension_aligned": False,
            "embedding_engine": emb_info,
        }


_ORIG_GET_QDRANT_INFO = get_qdrant_info


def _parse_vector_size_from_col_info(col_info: Any) -> Optional[int]:
    vectors_cfg = getattr(getattr(getattr(col_info, "config", None), "params", None), "vectors", None)
    if vectors_cfg is None:
        return None
    if hasattr(vectors_cfg, "size") and getattr(vectors_cfg, "size") is not None:
        return int(vectors_cfg.size)
    if isinstance(vectors_cfg, dict) and vectors_cfg:
        first_cfg = next(iter(vectors_cfg.values()))
        if hasattr(first_cfg, "size") and getattr(first_cfg, "size") is not None:
            return int(first_cfg.size)
        if isinstance(first_cfg, dict) and first_cfg.get("size") is not None:
            return int(first_cfg["size"])
    return None


async def aget_qdrant_info(client: Optional[AsyncQdrantClient] = None) -> Dict[str, Any]:
    """Asynchronously returns comprehensive diagnostic telemetry for Qdrant."""
    if client is None and (
        get_qdrant_client is not _ORIG_GET_QDRANT_CLIENT
        or get_qdrant_info is not _ORIG_GET_QDRANT_INFO
    ):
        return await asyncio.to_thread(get_qdrant_info)

    if client is None:
        client = await get_async_qdrant_client()

    mode = (
        _global_async_qdrant_mode
        if client is _global_async_local_qdrant_client or client in set(_ASYNC_REMOTE_QDRANT_CLIENTS.values())
        else "custom_instance"
    )
    storage_loc = (
        settings.QDRANT_STORAGE_PATH
        if mode == "local_storage"
        else f"{settings.QDRANT_HOST}:{settings.QDRANT_PORT}"
    )
    emb_info = await asyncio.to_thread(_safe_embedding_engine_info)
    fallback_dim = emb_info.get("dimension") or settings.EMBEDDING_DIMENSION or 512

    try:
        col_res = await client.get_collections()
        col_names = [c.name for c in col_res.collections]
        target_col = settings.QDRANT_COLLECTION

        points_count = 0
        vector_size = fallback_dim
        collection_fp: Optional[str] = None
        collection_chunking_ver: Optional[str] = None

        if target_col in col_names:
            try:
                cnt_res = await client.count(collection_name=target_col)
                points_count = cnt_res.count
            except Exception:
                points_count = 0

            try:
                col_info = await client.get_collection(collection_name=target_col)
                detected_size = _parse_vector_size_from_col_info(col_info)
                if detected_size is not None:
                    vector_size = detected_size
            except Exception:
                pass

            if points_count > 0:
                try:
                    res = await client.scroll(
                        collection_name=target_col,
                        limit=1,
                        with_payload=True,
                        with_vectors=False,
                    )
                    points = res[0] if isinstance(res, tuple) else getattr(res, "points", res)
                    if points:
                        payload = getattr(points[0], "payload", None) or {}
                        if isinstance(payload, dict):
                            fp = payload.get("embedding_fingerprint")
                            ver = payload.get("chunking_version")
                            collection_fp = str(fp) if fp else None
                            collection_chunking_ver = str(ver) if ver else None
                except Exception:
                    pass

        active_dim = emb_info.get("dimension")
        active_fp = emb_info.get("fingerprint")
        aligned = (
            target_col in col_names
            and (active_dim is None or int(vector_size) == int(active_dim))
            and (points_count == 0 or active_fp is None or collection_fp == active_fp)
        )

        return {
            "status": "healthy",
            "client_mode": mode,
            "storage_location": storage_loc,
            "all_collections": col_names,
            "collection_name": target_col,
            "collection_exists": target_col in col_names,
            "points_count": points_count,
            "vector_size": vector_size,
            "embedding_fingerprint": collection_fp,
            "chunking_version": collection_chunking_ver,
            "expected_chunking_version": CHUNKING_VERSION,
            "dimension_aligned": aligned,
            "embedding_engine": emb_info,
        }
    except Exception as exc:
        return {
            "status": "degraded",
            "client_mode": mode,
            "storage_location": storage_loc,
            "error": str(exc),
            "collection_name": settings.QDRANT_COLLECTION,
            "collection_exists": False,
            "points_count": 0,
            "vector_size": fallback_dim,
            "embedding_fingerprint": None,
            "chunking_version": None,
            "expected_chunking_version": CHUNKING_VERSION,
            "dimension_aligned": False,
            "embedding_engine": emb_info,
        }


def init_qdrant_collection(
    collection_name: str = settings.QDRANT_COLLECTION,
    vector_size: Optional[int] = None,
    client: Optional[QdrantClient] = None,
) -> bool:
    """Ensures Qdrant collection exists and matches vector_size (rebuilding on mismatch)."""
    if client is None:
        client = get_qdrant_client()

    try:
        ensure_collection_aligned(
            collection_name=collection_name,
            client=client,
            expected_dim=vector_size,
        )
        return True
    except Exception:
        return False


def _derive_source_file(meta: Dict[str, Any]) -> str:
    raw = meta.get("source_file") or meta.get("filename") or meta.get("source") or ""
    text = str(raw).strip()
    if not text:
        return "unknown_doc"
    return Path(text).name or text


def _compute_point_id(doc: Document) -> str:
    """Computes a deterministic UUID5 point_id for a Document chunk."""
    meta = getattr(doc, "metadata", None) or {}
    source_file = _derive_source_file(meta)
    source_key = meta.get("source") or meta.get("filename") or source_file
    chunk_idx = meta.get("chunk_index", 0)
    content_hash = hashlib.md5((doc.page_content or "").encode("utf-8")).hexdigest()
    parent_id = meta.get("parent_id")
    if parent_id:
        unique_seed = f"{source_key}__{parent_id}__chunk_{chunk_idx}__{content_hash}"
    else:
        unique_seed = f"{source_key}__chunk_{chunk_idx}__{content_hash}"
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, unique_seed))


def delete_documents_by_filename(
    filename: str,
    collection_name: str = settings.QDRANT_COLLECTION,
    client: Optional[QdrantClient] = None,
) -> int:
    """Deletes all Qdrant points belonging to a given source filename to prevent ghost chunks."""
    clean_name = Path(str(filename or "")).name.strip()
    if not clean_name:
        return 0
    if client is None:
        client = get_qdrant_client()

    try:
        col_names = [c.name for c in client.get_collections().collections]
    except Exception:
        return 0
    if collection_name not in col_names:
        return 0

    flt = Filter(
        should=[
            FieldCondition(key="source_file", match=MatchValue(value=clean_name)),
            FieldCondition(key="filename", match=MatchValue(value=clean_name)),
        ]
    )
    ids_to_delete: List[Any] = []
    offset: Any = None
    while True:
        res = client.scroll(
            collection_name=collection_name,
            scroll_filter=flt,
            limit=500,
            offset=offset,
            with_payload=False,
            with_vectors=False,
        )
        points = res[0] if isinstance(res, tuple) else getattr(res, "points", res)
        next_offset = res[1] if isinstance(res, tuple) and len(res) > 1 else getattr(res, "next_page_offset", None)
        if not points:
            break
        ids_to_delete.extend(p.id for p in points if getattr(p, "id", None) is not None)
        if next_offset is None:
            break
        offset = next_offset

    if not ids_to_delete:
        return 0

    for start in range(0, len(ids_to_delete), 500):
        batch = ids_to_delete[start : start + 500]
        client.delete(
            collection_name=collection_name,
            points_selector=PointIdsList(points=batch),
        )
    return len(ids_to_delete)


def reconcile_collection_with_docs(
    docs: List[Document],
    collection_name: str = settings.QDRANT_COLLECTION,
    client: Optional[QdrantClient] = None,
) -> Dict[str, Any]:
    """Reconciles Qdrant point IDs with an authoritative chunk list (1:1 Qdrant <-> BM25 parity)."""
    if client is None:
        client = get_qdrant_client()

    expected_map: Dict[str, Document] = {_compute_point_id(doc): doc for doc in docs}

    col_names = [c.name for c in client.get_collections().collections]
    if collection_name not in col_names:
        upserted = upsert_documents(list(expected_map.values()), collection_name=collection_name, client=client)
        return {"deleted": 0, "upserted": upserted, "expected": len(expected_map)}

    existing_id_objs: Dict[str, Any] = {}
    offset: Any = None
    while True:
        res = client.scroll(
            collection_name=collection_name,
            limit=1000,
            offset=offset,
            with_payload=False,
            with_vectors=False,
        )
        points = res[0] if isinstance(res, tuple) else getattr(res, "points", res)
        next_offset = res[1] if isinstance(res, tuple) and len(res) > 1 else getattr(res, "next_page_offset", None)
        if not points:
            break
        for p in points:
            pid = getattr(p, "id", None)
            if pid is not None:
                existing_id_objs[str(pid)] = pid
        if next_offset is None:
            break
        offset = next_offset

    stale_ids = [raw_id for pid_str, raw_id in existing_id_objs.items() if pid_str not in expected_map]
    missing_docs = [doc for pid, doc in expected_map.items() if pid not in existing_id_objs]

    if stale_ids:
        for start in range(0, len(stale_ids), 500):
            client.delete(
                collection_name=collection_name,
                points_selector=PointIdsList(points=stale_ids[start : start + 500]),
            )

    upserted = 0
    if missing_docs:
        upserted = upsert_documents(missing_docs, collection_name=collection_name, client=client)

    return {"deleted": len(stale_ids), "upserted": upserted, "expected": len(expected_map)}


def upsert_documents(
    docs: List[Document],
    collection_name: str = settings.QDRANT_COLLECTION,
    client: Optional[QdrantClient] = None,
    default_security: Optional[DocumentSecurity] = None,
) -> int:
    """Upserts a batch of Document objects into Qdrant collection with real embeddings

    and enforces RBAC + citation + Parent-Child tracking metadata.
    """
    if not docs:
        return 0

    if client is None:
        client = get_qdrant_client()

    engine = get_embedding_engine()
    dim = engine.dimension
    fp = engine.fingerprint
    ensure_collection_aligned(
        collection_name=collection_name,
        client=client,
        expected_dim=dim,
        expected_fingerprint=fp,
    )

    sec = default_security or DocumentSecurity()
    texts = [d.page_content for d in docs]
    vectors = get_embeddings_batch(texts, dim=dim)

    points: List[PointStruct] = []
    for doc, vec in zip(docs, vectors):
        meta = dict(doc.metadata) if doc.metadata else {}

        # Ensure security fields are present
        if "tenant_id" not in meta:
            meta["tenant_id"] = sec.tenant_id
        if "allowed_departments" not in meta:
            meta["allowed_departments"] = sec.allowed_departments
        if "security_clearance_level" not in meta:
            meta["security_clearance_level"] = sec.security_clearance_level

        # Deterministic UUID5 & traceable citation metadata
        source_file = _derive_source_file(meta)
        section_path = str(meta.get("section_path") or meta.get("section_header") or "").strip()
        chunk_idx = meta.get("chunk_index", 0)
        content_hash = hashlib.md5(doc.page_content.encode("utf-8")).hexdigest()
        point_id = _compute_point_id(doc)
        chunk_id = str(meta.get("chunk_id") or f"{source_file}#chunk_{chunk_idx}_{content_hash[:8]}")

        meta["source_file"] = source_file
        if section_path:
            meta["section_path"] = section_path
        meta["chunk_id"] = chunk_id
        meta["point_id"] = point_id
        meta["embedding_fingerprint"] = fp

        payload: Dict[str, Any] = {
            "page_content": doc.page_content,
            **meta,
        }

        points.append(PointStruct(id=point_id, vector=vec, payload=payload))

    client.upsert(collection_name=collection_name, points=points)
    return len(points)


def blend_embeddings(
    query_vector: Sequence[float],
    hyde_vector: Sequence[float],
    alpha: float = 0.55,
) -> List[float]:
    """Computes L2(alpha * v_q + (1 - alpha) * v_hyde) with zero-norm fallback to v_q."""
    vq = [float(x) for x in query_vector]
    vh = [float(x) for x in hyde_vector]
    if not vq:
        return vh
    if not vh or len(vq) != len(vh):
        norm_q = math.sqrt(sum(x * x for x in vq))
        return [x / norm_q for x in vq] if norm_q > 1e-12 else vq

    clamped_alpha = max(0.0, min(1.0, float(alpha)))
    norm_q = math.sqrt(sum(x * x for x in vq))
    norm_h = math.sqrt(sum(x * x for x in vh))
    if norm_q <= 1e-12:
        return [x / norm_h for x in vh] if norm_h > 1e-12 else vq
    vq_unit = [x / norm_q for x in vq]
    if norm_h <= 1e-12:
        return vq_unit
    vh_unit = [x / norm_h for x in vh]

    blended = [
        clamped_alpha * qv + (1.0 - clamped_alpha) * hv
        for qv, hv in zip(vq_unit, vh_unit)
    ]
    norm_b = math.sqrt(sum(x * x for x in blended))
    if norm_b <= 1e-12:
        return vq_unit
    return [x / norm_b for x in blended]


def _hits_to_documents(hits: Sequence[Any]) -> List[Document]:
    results: List[Document] = []
    for hit in hits:
        payload = hit.payload or {}
        content = payload.get("page_content", "")
        meta = {k: v for k, v in payload.items() if k != "page_content"}
        meta["score"] = float(getattr(hit, "score", 0.0) or 0.0)
        hit_id = getattr(hit, "id", None)
        if hit_id is not None and not meta.get("point_id"):
            meta["point_id"] = str(hit_id)
        if not meta.get("source_file"):
            meta["source_file"] = _derive_source_file(meta)
        if not meta.get("section_path") and meta.get("section_header"):
            meta["section_path"] = str(meta["section_header"])
        if not meta.get("chunk_id"):
            c_idx = meta.get("chunk_index", 0)
            c_hash = hashlib.md5(content.encode("utf-8")).hexdigest()[:8]
            meta["chunk_id"] = f"{meta['source_file']}#chunk_{c_idx}_{c_hash}"
        results.append(Document(page_content=content, metadata=meta))
    return results


def search_similar_documents(
    query: str,
    top_k: int = 5,
    collection_name: str = settings.QDRANT_COLLECTION,
    client: Optional[QdrantClient] = None,
    query_filter: Optional[Filter] = None,
    tenant_id: Optional[str] = None,
    user_department: Optional[str] = None,
    clearance_level: Optional[int] = None,
    hyde_query: Optional[str] = None,
    hyde_alpha: float = 0.55,
    query_vector_override: Optional[List[float]] = None,
) -> List[Document]:
    """Performs similarity search in Qdrant with optional HyDE blending and RBAC filtering."""
    if client is None:
        client = get_qdrant_client()

    if query_vector_override is not None:
        query_vector = list(query_vector_override)
    else:
        dim = get_active_embedding_dimension()
        query_vector = get_embedding(query, dim=dim)
        if hyde_query and hyde_query.strip():
            hyde_vector = get_embedding(hyde_query.strip(), dim=dim)
            query_vector = blend_embeddings(query_vector, hyde_vector, alpha=hyde_alpha)

    # Resolve filter
    effective_filter = query_filter
    if effective_filter is None and (tenant_id or user_department or clearance_level is not None):
        effective_filter = build_rbac_filter(
            tenant_id=tenant_id or "default",
            user_department=user_department,
            clearance_level=clearance_level if clearance_level is not None else 1,
        )

    if hasattr(client, "query_points"):
        res = client.query_points(
            collection_name=collection_name,
            query=query_vector,
            query_filter=effective_filter,
            limit=top_k,
        )
        hits = getattr(res, "points", res)
    else:
        hits = client.search(
            collection_name=collection_name,
            query_vector=query_vector,
            query_filter=effective_filter,
            limit=top_k,
        )

    return _hits_to_documents(hits)


_ORIG_SEARCH_SIMILAR_DOCUMENTS = search_similar_documents


async def asearch_similar_documents(
    query: str,
    top_k: int = 5,
    collection_name: str = settings.QDRANT_COLLECTION,
    client: Optional[AsyncQdrantClient] = None,
    query_filter: Optional[Filter] = None,
    tenant_id: Optional[str] = None,
    user_department: Optional[str] = None,
    clearance_level: Optional[int] = None,
    hyde_query: Optional[str] = None,
    hyde_alpha: float = 0.55,
    query_vector_override: Optional[List[float]] = None,
) -> List[Document]:
    """Asynchronously performs similarity search in Qdrant with optional HyDE blending and RBAC filtering."""
    if client is None and (
        get_qdrant_client is not _ORIG_GET_QDRANT_CLIENT
        or search_similar_documents is not _ORIG_SEARCH_SIMILAR_DOCUMENTS
    ):
        return await asyncio.to_thread(
            search_similar_documents,
            query=query,
            top_k=top_k,
            collection_name=collection_name,
            client=None,
            query_filter=query_filter,
            tenant_id=tenant_id,
            user_department=user_department,
            clearance_level=clearance_level,
            hyde_query=hyde_query,
            hyde_alpha=hyde_alpha,
            query_vector_override=query_vector_override,
        )

    if isinstance(client, QdrantClient):
        return await asyncio.to_thread(
            search_similar_documents,
            query=query,
            top_k=top_k,
            collection_name=collection_name,
            client=client,
            query_filter=query_filter,
            tenant_id=tenant_id,
            user_department=user_department,
            clearance_level=clearance_level,
            hyde_query=hyde_query,
            hyde_alpha=hyde_alpha,
            query_vector_override=query_vector_override,
        )

    if client is None:
        client = await get_async_qdrant_client()

    if query_vector_override is not None:
        query_vector = list(query_vector_override)
    else:
        dim = get_active_embedding_dimension()
        use_patched_sync_embed = get_embedding is not _ORIG_GET_EMBEDDING
        if hyde_query and hyde_query.strip():
            if use_patched_sync_embed:
                query_vector, hyde_vector = await asyncio.gather(
                    asyncio.to_thread(get_embedding, query, dim=dim),
                    asyncio.to_thread(get_embedding, hyde_query.strip(), dim=dim),
                )
            else:
                query_vector, hyde_vector = await asyncio.gather(
                    aget_embedding(query, dim=dim),
                    aget_embedding(hyde_query.strip(), dim=dim),
                )
            query_vector = blend_embeddings(query_vector, hyde_vector, alpha=hyde_alpha)
        else:
            query_vector = (
                await asyncio.to_thread(get_embedding, query, dim=dim)
                if use_patched_sync_embed
                else await aget_embedding(query, dim=dim)
            )

    effective_filter = query_filter
    if effective_filter is None and (tenant_id or user_department or clearance_level is not None):
        effective_filter = build_rbac_filter(
            tenant_id=tenant_id or "default",
            user_department=user_department,
            clearance_level=clearance_level if clearance_level is not None else 1,
        )

    if hasattr(client, "query_points"):
        res = await client.query_points(
            collection_name=collection_name,
            query=query_vector,
            query_filter=effective_filter,
            limit=top_k,
        )
        hits = getattr(res, "points", res)
    else:
        hits = await client.search(
            collection_name=collection_name,
            query_vector=query_vector,
            query_filter=effective_filter,
            limit=top_k,
        )

    return _hits_to_documents(hits)


def check_qdrant_health(client: Optional[QdrantClient] = None) -> bool:
    """Checks Qdrant connectivity."""
    try:
        if client is None:
            client = get_qdrant_client()
        client.get_collections()
        return True
    except Exception:
        return False


_ORIG_CHECK_QDRANT_HEALTH = check_qdrant_health


async def acheck_qdrant_health(client: Optional[AsyncQdrantClient] = None) -> bool:
    """Asynchronously checks Qdrant connectivity without blocking the event loop."""
    if client is None and (
        get_qdrant_client is not _ORIG_GET_QDRANT_CLIENT
        or check_qdrant_health is not _ORIG_CHECK_QDRANT_HEALTH
    ):
        return await asyncio.to_thread(check_qdrant_health)
    try:
        if client is None:
            client = await get_async_qdrant_client()
        await client.get_collections()
        return True
    except Exception:
        return False
