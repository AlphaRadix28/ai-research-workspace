"""Phase 2 verification tests: Bearer auth, locator_key, DB indexes, notebook CRUD & cascade."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.auth import verify_app_token  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.db import (  # noqa: E402
    atlas_search_index_models,
    ensure_atlas_search_indexes,
    ensure_standard_indexes,
    get_db,
)
from app.main import create_app  # noqa: E402
from app.routes.notebooks import get_r2_delete_hook  # noqa: E402
from app.schemas import Locator, normalize_locator  # noqa: E402


class _FakeDeleteResult:
    def __init__(self, deleted_count: int) -> None:
        self.deleted_count = deleted_count


class _FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, field: str, direction: int) -> _FakeCursor:
        self._docs = sorted(
            self._docs,
            key=lambda d: d.get(field),
            reverse=(direction < 0),
        )
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        if length is None:
            return [deepcopy(d) for d in self._docs]
        return [deepcopy(d) for d in self._docs[:length]]


class _FakeCommandCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        if length is None:
            return [deepcopy(d) for d in self._docs]
        return [deepcopy(d) for d in self._docs[:length]]


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []
        self.indexes: list[dict[str, Any]] = []
        self.search_indexes: list[dict[str, Any]] = []

    @staticmethod
    def _matches(doc: dict[str, Any], filt: dict[str, Any]) -> bool:
        for key, cond in filt.items():
            if isinstance(cond, dict) and "$in" in cond:
                if doc.get(key) not in cond["$in"]:
                    return False
            elif doc.get(key) != cond:
                return False
        return True

    def find(
        self, filt: dict[str, Any], projection: dict[str, int] | None = None
    ) -> _FakeCursor:
        matched = [d for d in self.docs if self._matches(d, filt)]
        if projection:
            projected = []
            for d in matched:
                item = {k: v for k, v in d.items() if projection.get(k) or k == "_id"}
                projected.append(item)
            matched = projected
        return _FakeCursor(matched)

    async def find_one(self, filt: dict[str, Any]) -> dict[str, Any] | None:
        for d in self.docs:
            if self._matches(d, filt):
                return deepcopy(d)
        return None

    async def insert_one(self, doc: dict[str, Any]) -> None:
        self.docs.append(deepcopy(doc))

    async def delete_one(self, filt: dict[str, Any]) -> _FakeDeleteResult:
        for idx, d in enumerate(self.docs):
            if self._matches(d, filt):
                self.docs.pop(idx)
                return _FakeDeleteResult(1)
        return _FakeDeleteResult(0)

    async def delete_many(self, filt: dict[str, Any]) -> _FakeDeleteResult:
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._matches(d, filt)]
        return _FakeDeleteResult(before - len(self.docs))

    async def create_index(self, keys: list[tuple[str, int]], **kwargs: Any) -> str:
        self.indexes.append({"keys": keys, **kwargs})
        return str(kwargs.get("name", "idx"))

    async def list_search_indexes(self) -> _FakeCommandCursor:
        return _FakeCommandCursor(self.search_indexes)

    async def create_search_index(self, model: Any) -> str:
        name = str(model.document["name"])
        self.search_indexes.append({"name": name, "status": "READY"})
        return name


class _FakeDatabase:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self._cols:
            self._cols[name] = _FakeCollection()
        return self._cols[name]

    async def list_collection_names(self) -> list[str]:
        return list(self._cols.keys())

    async def create_collection(self, name: str) -> _FakeCollection:
        return self[name]


def _make_settings(tmp_path: Path, token: str = "secret-app-token") -> Any:
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"APP_TOKEN={token}\nFRONTEND_URL=http://localhost:5173\n",
        encoding="utf-8",
    )
    return load_settings(env_file=env_file, environ={})


def test_bearer_auth_rejects_missing_and_wrong_tokens(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path, token="correct-token-123"))
    fake_db = _FakeDatabase()
    app.dependency_overrides[get_db] = lambda: fake_db

    client = TestClient(app)

    # /health stays unauthenticated
    assert client.get("/health").status_code == 200

    # Missing token -> 401
    r_missing = client.get("/notebooks")
    assert r_missing.status_code == 401
    assert r_missing.json()["code"] == "unauthorized"

    # Wrong token -> 401
    r_wrong = client.get("/notebooks", headers={"Authorization": "Bearer wrong"})
    assert r_wrong.status_code == 401
    assert r_wrong.json()["code"] == "unauthorized"

    # Valid token -> 200
    r_ok = client.get(
        "/notebooks", headers={"Authorization": "Bearer correct-token-123"}
    )
    assert r_ok.status_code == 200
    assert r_ok.json() == {"notebooks": []}


def test_missing_mongo_returns_503_lazily_on_notebooks(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path, token="correct-token-123"))
    client = TestClient(app)

    assert client.get("/health").json()["mongo"] == "unconfigured"
    resp = client.get(
        "/notebooks", headers={"Authorization": "Bearer correct-token-123"}
    )
    assert resp.status_code == 503
    assert "MONGODB_URI" in resp.json()["message"]


def test_canonical_locator_strips_none_and_sorts_keys() -> None:
    c1, k1 = normalize_locator(Locator(page=4, slide=None, path=None))
    c2, k2 = normalize_locator({"page": 4})
    assert c1 == {"page": 4}
    assert c2 == {"page": 4}
    assert k1 == k2 == '{"page":4}'

    _, k3 = normalize_locator({"lines": "10-20", "path": "src/main.py"})
    _, k4 = normalize_locator({"path": "src/main.py", "lines": "10-20"})
    assert k3 == k4 == '{"lines":"10-20","path":"src/main.py"}'


def test_notebook_crud_and_cascade_delete_with_auth_override(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    fake_db = _FakeDatabase()
    cleaned_r2_keys: list[str] = []

    async def capture_r2_delete(keys: list[str]) -> None:
        cleaned_r2_keys.extend(keys)

    app.dependency_overrides[verify_app_token] = lambda: "test-user"
    app.dependency_overrides[get_db] = lambda: fake_db
    app.dependency_overrides[get_r2_delete_hook] = lambda: capture_r2_delete

    client = TestClient(app)

    # Blank title rejected
    assert client.post("/notebooks", json={"title": "   "}).status_code == 422

    # Create two notebooks
    nb1 = client.post("/notebooks", json={"title": "OS Research"}).json()
    nb2 = client.post("/notebooks", json={"title": "Distributed Systems"}).json()
    assert nb1["title"] == "OS Research"
    assert nb2["title"] == "Distributed Systems"

    listed = client.get("/notebooks").json()["notebooks"]
    assert [n["id"] for n in listed] == [nb2["id"], nb1["id"]]

    # Seed related collections across nb1 and nb2
    async def seed() -> None:
        await fake_db["sources"].insert_one(
            {"_id": "src-1", "notebook_id": nb1["id"], "r2_key": "uploads/nb1/doc.pdf"}
        )
        await fake_db["sources"].insert_one(
            {"_id": "src-2", "notebook_id": nb2["id"], "r2_key": "uploads/nb2/keep.pdf"}
        )
        await fake_db["uploads"].insert_one(
            {"_id": "up-1", "notebook_id": nb1["id"], "r2_key": "uploads/nb1/pending.pdf"}
        )
        await fake_db["jobs"].insert_one({"_id": "job-1", "source_id": "src-1"})
        await fake_db["jobs"].insert_one({"_id": "job-2", "source_id": "src-2"})
        await fake_db["chunks"].insert_one({"_id": "c-1", "notebook_id": nb1["id"]})
        await fake_db["chunks"].insert_one({"_id": "c-2", "notebook_id": nb2["id"]})
        await fake_db["messages"].insert_one({"_id": "m-1", "notebook_id": nb1["id"]})
        await fake_db["artifacts"].insert_one({"_id": "a-1", "notebook_id": nb1["id"]})

    asyncio.run(seed())

    # Delete missing notebook -> 404
    missing = client.delete("/notebooks/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"

    # Delete nb1 -> cascades cleanly without touching nb2
    deleted = client.delete(f"/notebooks/{nb1['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {
        "deleted": True,
        "id": nb1["id"],
        "deleted_sources": 1,
        "r2_keys_cleaned": 2,
    }
    assert cleaned_r2_keys == ["uploads/nb1/doc.pdf", "uploads/nb1/pending.pdf"]
    assert [d["_id"] for d in fake_db["notebooks"].docs] == [nb2["id"]]
    assert [d["_id"] for d in fake_db["sources"].docs] == ["src-2"]
    assert [d["_id"] for d in fake_db["jobs"].docs] == ["job-2"]
    assert [d["_id"] for d in fake_db["chunks"].docs] == ["c-2"]
    assert fake_db["messages"].docs == []
    assert fake_db["artifacts"].docs == []
    assert fake_db["uploads"].docs == []


def test_standard_and_atlas_index_definitions() -> None:
    fake_db = _FakeDatabase()

    async def run() -> dict[str, str]:
        await ensure_standard_indexes(fake_db)
        first = await ensure_atlas_search_indexes(fake_db)
        second = await ensure_atlas_search_indexes(fake_db)
        assert first == {"chunks_vector": "CREATED", "chunks_text": "CREATED"}
        assert second == {"chunks_vector": "READY", "chunks_text": "READY"}
        return first

    asyncio.run(run())

    chunk_indexes = {idx["name"]: idx for idx in fake_db["chunks"].indexes}
    assert chunk_indexes["uniq_chunks_source_locator_hash"]["unique"] is True
    assert chunk_indexes["uniq_chunks_source_locator_hash"]["keys"] == [
        ("source_id", 1),
        ("locator_key", 1),
        ("text_hash", 1),
    ]
    assert chunk_indexes["ttl_chunks_expires_at"]["expireAfterSeconds"] == 0

    models = {m.document["name"]: m.document for m in atlas_search_index_models()}
    assert models["chunks_vector"]["type"] == "vectorSearch"
    assert models["chunks_vector"]["definition"]["fields"][0]["numDimensions"] == 384
    assert models["chunks_text"]["type"] == "search"
    assert models["chunks_text"]["definition"]["mappings"]["fields"]["is_ephemeral"] == {
        "type": "boolean"
    }

    # Verify CLI --print-json outputs valid JSON definitions
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "setup_indexes.py"), "--print-json"],
        check=True,
        capture_output=True,
        text=True,
    )
    printed = json.loads(proc.stdout)
    assert [entry["name"] for entry in printed] == ["chunks_vector", "chunks_text"]
