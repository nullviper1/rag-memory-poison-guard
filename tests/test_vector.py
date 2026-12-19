"""Exercise Qdrant request and response contracts without network access."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest

from guard.vector import Index, VectorError

URL = "http://127.0.0.1:16333"
BASE = "/collections/memory_guard_v1"
REF = "a" * 64
POINT = "bcf20169-5f72-805e-b544-a1b9351aef10"
HIT = {"id": POINT, "payload": {"tenant": "acme", "ref": REF}, "score": 0.99}
CONFIG = {"config": {"params": {"vectors": {"size": 384, "distance": "Cosine"}}}}


def ok(result: object) -> httpx.Response:
    return httpx.Response(200, json={"status": "ok", "result": result})


class Backend:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.queue: list[httpx.Response | httpx.HTTPError] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.queue.pop(0)
        if isinstance(reply, httpx.HTTPError):
            raise reply
        return reply

    @contextmanager
    def stream(self, method: str, url: str, **kwargs: Any) -> Iterator[httpx.Response]:
        assert kwargs.pop("trust_env") is False
        assert kwargs["follow_redirects"] is False
        assert isinstance(kwargs["timeout"], httpx.Timeout)
        with httpx.Client(transport=httpx.MockTransport(self.handle), trust_env=False) as client:
            with client.stream(method, url, **kwargs) as response:
                yield response


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> Backend:
    server = Backend()
    monkeypatch.setattr(httpx, "stream", server.stream)
    return server


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:6333",
        "http://127.0.0.1:65536",
        "http://127.0.0.1:0",
        "http://127.0.0.1:6333/path",
        "http://127.0.0.1:6333?param=1",
        "https://127.0.0.1:6333",
        "http://qdrant:6334",
        "http://qdrant.example:6333",
    ],
)
def test_only_local_destinations(url: str) -> None:
    with pytest.raises(ValueError):
        Index(url)


@pytest.mark.parametrize("raced", [True, False])
def test_ensure_creates_once_and_checks_configuration(backend: Backend, raced: bool) -> None:
    backend.queue = [
        httpx.Response(404),
        httpx.Response(409) if raced else ok(True),
        ok(CONFIG),
        ok(CONFIG),
    ]
    index = Index("http://qdrant:6333/")
    index.ensure()
    index.ensure()
    assert [request.method for request in backend.requests] == ["GET", "PUT", "GET", "GET"]
    assert all(str(r.url) == "http://qdrant:6333" + BASE for r in backend.requests)
    assert json.loads(backend.requests[1].content) == CONFIG["config"]["params"]


def test_reject_wrong_collection_without_resetting_it(backend: Backend) -> None:
    backend.queue = [ok({"config": {"params": {"vectors": {"size": 16, "distance": "Dot"}}}})]
    with pytest.raises(VectorError):
        Index(URL).ensure()
    assert [request.method for request in backend.requests] == ["GET"]


def test_upsert_and_remove_are_repeatable_and_scoped(backend: Backend) -> None:
    backend.queue = [ok({"status": "completed"}) for _ in range(5)]
    index = Index(URL)
    index.put("acme", REF, "Shipment window")
    index.put("acme", REF, "WINDOW shipment")
    index.put("beta", REF, "Shipment window")
    index.remove("acme", REF)
    index.remove("acme", REF)
    first, retry, other, delete, repeat = backend.requests
    for request in backend.requests:
        assert request.url.params["wait"] == "true"
        assert request.url.params["ordering"] == "strong"
        assert b"shipment" not in request.content.lower()
    assert first.method == "PUT" and first.url.path == BASE + "/points"
    row = json.loads(first.content)["points"][0]
    assert row == json.loads(retry.content)["points"][0]
    assert row["id"] == POINT != json.loads(other.content)["points"][0]["id"]
    assert row["payload"] == {"tenant": "acme", "ref": REF}
    assert len(row["vector"]) == 384 and any(row["vector"])
    assert delete.method == "POST" and delete.url.path == BASE + "/points/delete"
    assert json.loads(delete.content) == json.loads(repeat.content) == {"points": [POINT]}


def test_search_preserves_order_and_projects_payload(backend: Backend) -> None:
    index = Index(URL)
    another = "b" * 64
    backend.queue = [ok({"status": "completed"})]
    index.put("acme", another, "dispatch")
    row = json.loads(backend.requests[0].content)["points"][0]
    best = {"id": row["id"], "payload": row["payload"], "score": 1}
    backend.queue = [ok({"points": [best, HIT]}), ok({"points": []})]
    assert index.search("acme", "Dispatch", 2) == [another, REF]
    assert index.search("acme", "Dispatch", 2) == []
    request = backend.requests[1]
    assert request.url.path == BASE + "/points/query"
    body = json.loads(request.content)
    assert body["query"] == row["vector"]
    assert body["limit"] == 2 and body["with_vector"] is False
    assert body["with_payload"] == ["tenant", "ref"]
    assert body["filter"] == {"must": [{"key": "tenant", "match": {"value": "acme"}}]}


@pytest.mark.parametrize(
    "result",
    [
        {"points": [dict(HIT, payload={"tenant": "beta", "ref": REF})]},
        {"points": [dict(HIT, payload={"tenant": "acme", "ref": "short"})]},
        {"points": [dict(HIT, id="wrong")]},
        {"points": [HIT, HIT]},
        {"points": [HIT, HIT, HIT]},
        {"points": [dict(HIT, score="unknown")]},
        {"points": None},
    ],
)
def test_reject_whole_batch_on_corrupt_match(backend: Backend, result: object) -> None:
    backend.queue = [ok(result)]
    with pytest.raises(VectorError):
        Index(URL).search("acme", "dispatch", 2)


def test_no_silent_success_on_outage_or_pending_write(backend: Backend) -> None:
    backend.queue = [
        httpx.ConnectTimeout("private backend details"),
        httpx.Response(307, headers={"location": "http://qdrant:6333/"}),
        httpx.Response(503),
        httpx.Response(200, content=b"private backend details"),
        httpx.Response(200, content=b" " * 525_000),
        ok({"status": "acknowledged"}),
    ]
    for _ in range(len(backend.queue)):
        with pytest.raises(VectorError) as failure:
            Index(URL).remove("acme", REF)
        assert "private backend details" not in str(failure.value)
    assert len(backend.requests) == 6


def test_reject_invalid_inputs_before_request(backend: Backend) -> None:
    index = Index(URL)
    with pytest.raises(ValueError):
        index.put("acme", "short", "dispatch")
    with pytest.raises(ValueError):
        index.remove("", REF)
    with pytest.raises(ValueError):
        index.search("acme", " ", 1)
    with pytest.raises(ValueError):
        index.search("acme", "x" * 16_385, 1)
    with pytest.raises(ValueError):
        index.search("acme", "dispatch", 0)
    assert backend.requests == []
