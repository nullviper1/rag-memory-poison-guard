"""Local Qdrant candidate retrieval. The SQLite gate decides whether to return text."""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections import Counter
from collections.abc import Mapping
from typing import Literal
from uuid import UUID

import httpx
from pydantic import AliasPath, BaseModel, ConfigDict, Field, ValidationError

from .screen import MAX_CHARS

_COLLECTION = "/collections/memory_guard_v1"
_SIZE = 384
_ENDPOINT = re.compile(r"http://(?:127\.0\.0\.1:([1-9][0-9]{0,4})|qdrant:6333)/?")
_TENANT = re.compile(r"[a-z0-9][a-z0-9_.-]{0,95}")
_REF = re.compile(r"[0-9a-f]{64}")


class VectorError(RuntimeError):
    """The index could not confirm a write or return a trustworthy candidate list."""


class _Envelope(BaseModel):
    status: Literal["ok"]
    result: object


class _Collection(BaseModel):
    size: int = Field(validation_alias=AliasPath("config", "params", "vectors", "size"))
    distance: str = Field(validation_alias=AliasPath("config", "params", "vectors", "distance"))


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant: str
    ref: str = Field(pattern=r"^[0-9a-f]{64}$")


class _Hit(BaseModel):
    id: str
    payload: _Payload
    score: float = Field(allow_inf_nan=False)


class _Matches(BaseModel):
    points: list[_Hit]


def _tenant(value: str) -> str:
    if not _TENANT.fullmatch(value):
        raise ValueError("Invalid tenant")
    return value


def _point(tenant: str, ref: str) -> str:
    """Opaque UUIDv8 with a domain-separated, deterministic SHA-256 payload."""
    if not _REF.fullmatch(ref):
        raise ValueError("Invalid reference")
    key = f"{_COLLECTION}\0{_tenant(tenant)}\0{ref}".encode()
    raw = bytearray(hashlib.sha256(key).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x80
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


def _vector(text: str) -> list[float]:
    """Signed word hashing with sublinear term frequency. Qdrant normalizes for cosine."""
    if not 1 <= len(text) <= MAX_CHARS or not text.strip() or re.search(r"[\0\ud800-\udfff]", text):
        raise ValueError("Invalid index text")
    terms = Counter(re.findall(r"[^\W_]+", text.casefold()))
    vector = [0.0] * _SIZE
    for token, count in terms.items():
        value = hashlib.sha256(token.encode()).digest()
        slot = int.from_bytes(value[:4]) % _SIZE
        weight = math.sqrt(count)
        vector[slot] += weight if value[4] & 1 else -weight
    if not any(vector):
        # Punctuation-only text or perfect cancellation has no word direction.
        slot = int.from_bytes(hashlib.sha256(text.encode()).digest()[:4]) % _SIZE
        vector[slot] = 1.0
    return vector


class Index:
    def __init__(self, url: str) -> None:
        endpoint = _ENDPOINT.fullmatch(url)
        if endpoint is None or int(endpoint[1] or 6333) > 65_535:
            raise ValueError("Expected a loopback HTTP port or http://qdrant:6333")
        self._collection = url.removesuffix("/") + _COLLECTION

    def _request(
        self,
        method: str,
        suffix: str = "",
        body: Mapping[str, object] | None = None,
        *,
        ignore: int | None = None,
    ) -> object:
        try:
            deadline = time.monotonic() + 8
            with httpx.stream(
                method,
                self._collection + suffix,
                json=body,
                headers={"Accept-Encoding": "identity"},
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(5, connect=1),
            ) as response:
                if response.status_code == ignore:
                    return None
                if response.status_code != 200:
                    raise VectorError(f"Index returned HTTP {response.status_code}")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise VectorError("Unexpected index encoding")
                raw = bytearray()
                for chunk in response.iter_bytes():
                    if len(raw) + len(chunk) > 524_288 or time.monotonic() > deadline:
                        raise VectorError("Index response exceeded bounds")
                    raw.extend(chunk)
                result = _Envelope.model_validate_json(raw, strict=True).result
                if result is None:
                    raise VectorError("Empty index result")
                return result
        except (httpx.HTTPError, ValidationError) as exc:
            # Avoid logging response bodies, document identifiers or server diagnostics.
            raise VectorError(f"Index request failed ({type(exc).__name__})") from None

    def ensure(self) -> None:
        info = self._request("GET", ignore=404)
        if info is None:
            body = {"vectors": {"size": _SIZE, "distance": "Cosine"}}
            created = self._request("PUT", body=body, ignore=409)
            if created is not None and created is not True:
                raise VectorError("Index creation was not confirmed")
            # Also validate the winner's schema if two workers raced to create it.
            info = self._request("GET")
        try:
            store = _Collection.model_validate(info, strict=True)
        except ValidationError:
            raise VectorError("Unexpected index configuration") from None
        if store.size != _SIZE or store.distance != "Cosine":
            raise VectorError("Incompatible vector dimensions or distance")

    def _write(self, method: str, suffix: str, points: list[object]) -> None:
        result = self._request(
            method, f"/points{suffix}?wait=true&ordering=strong", {"points": points}
        )
        if not isinstance(result, dict) or result.get("status") != "completed":
            raise VectorError("Index operation did not complete")

    def put(self, tenant: str, ref: str, text: str) -> None:
        point = {
            "id": _point(tenant, ref),
            "vector": _vector(text),
            "payload": {"tenant": tenant, "ref": ref},
        }
        self._write("PUT", "", [point])

    def remove(self, tenant: str, ref: str) -> None:
        self._write("POST", "/delete", [_point(tenant, ref)])

    def search(self, tenant: str, text: str, limit: int) -> list[str]:
        if type(limit) is not int or not 1 <= limit <= 512:
            raise ValueError("Invalid search limit")
        query = {
            "query": _vector(text),
            "filter": {"must": [{"key": "tenant", "match": {"value": _tenant(tenant)}}]},
            "with_payload": ["tenant", "ref"],
            "with_vector": False,
            "limit": limit,
        }
        result = self._request("POST", "/points/query", query)
        try:
            hits = _Matches.model_validate(result, strict=True).points
        except ValidationError:
            raise VectorError("Invalid index matches") from None
        if len(hits) > limit:
            raise VectorError("Index exceeded the requested limit")
        refs: list[str] = []
        for hit in hits:
            ref = hit.payload.ref
            if hit.payload.tenant != tenant or hit.id != _point(tenant, ref) or ref in refs:
                raise VectorError("Unexpected index identity")
            refs.append(ref)
        return refs
