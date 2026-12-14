"""Deterministic embedding cache for Only-Rubric v3.2 prototypes and queries.

Cache key strictly binds:
  - `rubric_sha256`
  - `anchor_bank_sha256`
  - `embedding_model` + `embedding_model_revision`
  - `prototype_schema_version` + `composition` + `filter_fingerprint`
  - `preprocessing_version`

Changing the Rubric file SHA-256 (or any component above) automatically invalidates
and recomputes the prototype embeddings, preventing stale v3.1/legacy cache reuse.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from src.classification.only_rubric.prototype_builder import PrototypeBank
from src.embedder import BaseEmbedder, create_embedder

PREPROCESSING_VERSION = "e5_nfc_ws_v1"


def resolve_local_e5_revision(model_id: str = "intfloat/multilingual-e5-small") -> str:
    """Resolve local HuggingFace cached snapshot commit hash without network access."""
    try:
        from huggingface_hub import snapshot_download  # type: ignore

        snap = snapshot_download(model_id, local_files_only=True)
        return Path(snap).name
    except Exception:
        return "local_or_mock"


def _l2_normalize_matrix(mat: np.ndarray) -> np.ndarray:
    arr = np.asarray(mat, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    if arr.shape[0] == 0:
        return arr
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms > 1e-12, norms, 1.0)
    return (arr / norms).astype(np.float32)


@dataclass
class EmbeddedPrototypeIndex:
    """In-memory L2-normalized embedding index for a `PrototypeBank`."""

    cache_key: str
    bank: PrototypeBank
    embeddings: np.ndarray  # shape (N_proto, D), float32, L2-normalized
    model_name: str
    model_revision: str
    dimension: int
    reused_from_cache: bool


class RubricEmbeddingCache:
    """Manages deterministic prototype & query embeddings with SHA-keyed invalidation."""

    def __init__(
        self,
        *,
        embedder: Optional[BaseEmbedder] = None,
        model_id: str = "intfloat/multilingual-e5-small",
        device: str = "cpu",
        cache_dir: Optional[Path | str] = None,
        preprocessing_version: str = PREPROCESSING_VERSION,
    ) -> None:
        self._embedder = embedder
        self.model_id = model_id
        self.device = device
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.preprocessing_version = preprocessing_version
        self._model_revision: Optional[str] = None

        self._memory_proto_cache: Dict[str, EmbeddedPrototypeIndex] = {}
        self._memory_query_cache: Dict[str, np.ndarray] = {}
        self.proto_cache_hits: int = 0
        self.proto_cache_misses: int = 0
        self.query_cache_hits: int = 0
        self.query_cache_misses: int = 0

    def _get_embedder(self) -> BaseEmbedder:
        if self._embedder is None:
            emb, _ = create_embedder(model_id=self.model_id, device=self.device)
            self._embedder = emb
        return self._embedder

    @property
    def model_name(self) -> str:
        if self._embedder is not None:
            return str(getattr(self._embedder, "model_version", self.model_id))
        return self.model_id

    @property
    def model_revision(self) -> str:
        if self._model_revision is None:
            if self._embedder is not None and hasattr(self._embedder, "model_revision"):
                self._model_revision = str(getattr(self._embedder, "model_revision"))
            elif self._embedder is not None and not hasattr(self._embedder, "_load_model"):
                self._model_revision = "injected_embedder"
            else:
                self._model_revision = resolve_local_e5_revision(self.model_id)
        return self._model_revision

    def compute_prototype_cache_key(self, bank: PrototypeBank) -> str:
        payload = {
            "rubric_sha256": bank.rubric_sha256,
            "anchor_bank_sha256": bank.anchor_bank_sha256 or "",
            "model_name": self.model_name,
            "model_revision": self.model_revision,
            "prototype_schema_version": bank.schema_version,
            "composition": bank.composition,
            "filter_fingerprint": bank.filter_fingerprint,
            "preprocessing_version": self.preprocessing_version,
            "prototype_count": len(bank.prototypes),
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get_or_build_prototype_index(self, bank: PrototypeBank) -> EmbeddedPrototypeIndex:
        key = self.compute_prototype_cache_key(bank)
        if key in self._memory_proto_cache:
            self.proto_cache_hits += 1
            cached = self._memory_proto_cache[key]
            return EmbeddedPrototypeIndex(
                cache_key=cached.cache_key,
                bank=bank,
                embeddings=cached.embeddings,
                model_name=cached.model_name,
                model_revision=cached.model_revision,
                dimension=cached.dimension,
                reused_from_cache=True,
            )

        # Optional disk cache lookup (strictly keyed by SHA-256 cache_key)
        if self.cache_dir is not None:
            npy_path = self.cache_dir / f"proto_{key[:24]}.npy"
            meta_path = self.cache_dir / f"proto_{key[:24]}.json"
            if npy_path.exists() and meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    if meta.get("cache_key") == key and meta.get("rubric_sha256") == bank.rubric_sha256:
                        vecs = np.load(npy_path).astype(np.float32)
                        if vecs.shape[0] == len(bank.prototypes):
                            self.proto_cache_hits += 1
                            idx = EmbeddedPrototypeIndex(
                                cache_key=key,
                                bank=bank,
                                embeddings=vecs,
                                model_name=self.model_name,
                                model_revision=self.model_revision,
                                dimension=int(vecs.shape[1]) if vecs.ndim == 2 and vecs.shape[0] > 0 else 0,
                                reused_from_cache=True,
                            )
                            self._memory_proto_cache[key] = idx
                            return idx
                except Exception:
                    pass

        self.proto_cache_misses += 1
        emb = self._get_embedder()
        texts = [p.text for p in bank.prototypes]
        if texts:
            raw_vecs = emb.encode_passages(texts)
            matrix = _l2_normalize_matrix(np.asarray(raw_vecs, dtype=np.float32))
            dim = int(matrix.shape[1])
        else:
            dim = int(getattr(emb, "dimension", 384))
            matrix = np.zeros((0, dim), dtype=np.float32)

        idx = EmbeddedPrototypeIndex(
            cache_key=key,
            bank=bank,
            embeddings=matrix,
            model_name=self.model_name,
            model_revision=self.model_revision,
            dimension=dim,
            reused_from_cache=False,
        )
        self._memory_proto_cache[key] = idx

        if self.cache_dir is not None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            npy_path = self.cache_dir / f"proto_{key[:24]}.npy"
            meta_path = self.cache_dir / f"proto_{key[:24]}.json"
            np.save(npy_path, matrix)
            meta_path.write_text(
                json.dumps(
                    {
                        "cache_key": key,
                        "rubric_version": bank.rubric_version,
                        "rubric_sha256": bank.rubric_sha256,
                        "anchor_bank_sha256": bank.anchor_bank_sha256,
                        "model_name": self.model_name,
                        "model_revision": self.model_revision,
                        "prototype_schema_version": bank.schema_version,
                        "composition": bank.composition,
                        "preprocessing_version": self.preprocessing_version,
                        "prototype_count": len(bank.prototypes),
                        "dimension": dim,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        return idx

    def encode_queries_cached(self, query_bodies: Sequence[str]) -> np.ndarray:
        """Encode query bodies (without `query: ` prefix; embedder adds prefix) with caching."""
        if not query_bodies:
            return np.zeros((0, int(getattr(self._get_embedder(), "dimension", 384))), dtype=np.float32)

        results: List[Optional[np.ndarray]] = [None] * len(query_bodies)
        missing_indices: List[int] = []
        missing_texts: List[str] = []

        for i, body in enumerate(query_bodies):
            qkey = hashlib.sha256(
                f"{self.model_name}|{self.model_revision}|{self.preprocessing_version}|{body}".encode("utf-8")
            ).hexdigest()
            cached = self._memory_query_cache.get(qkey)
            if cached is not None:
                results[i] = cached
                self.query_cache_hits += 1
            else:
                missing_indices.append(i)
                missing_texts.append(body)
                self.query_cache_misses += 1

        if missing_texts:
            emb = self._get_embedder()
            encoded = _l2_normalize_matrix(np.asarray(emb.encode_queries(missing_texts), dtype=np.float32))
            for idx_pos, vec in zip(missing_indices, encoded):
                body = query_bodies[idx_pos]
                qkey = hashlib.sha256(
                    f"{self.model_name}|{self.model_revision}|{self.preprocessing_version}|{body}".encode("utf-8")
                ).hexdigest()
                self._memory_query_cache[qkey] = vec
                results[idx_pos] = vec

        return np.vstack([v for v in results if v is not None]).astype(np.float32)

    def stats(self) -> Dict[str, Any]:
        return {
            "model_name": self.model_name,
            "model_revision": self.model_revision,
            "proto_cache_hits": self.proto_cache_hits,
            "proto_cache_misses": self.proto_cache_misses,
            "query_cache_hits": self.query_cache_hits,
            "query_cache_misses": self.query_cache_misses,
            "memory_proto_entries": len(self._memory_proto_cache),
            "memory_query_entries": len(self._memory_query_cache),
        }
