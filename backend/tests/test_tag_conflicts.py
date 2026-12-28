import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import slide_library_api as library
from app.main import app

URL = "/api/pages/page"


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key, value in {
        "DATA_DIR": tmp_path, "METADATA_FILE": tmp_path / "documents.json",
        "PAGE_METADATA_FILE": tmp_path / "pages.json", "PAGES": {},
    }.items():
        monkeypatch.setattr(library, key, value)
    document = {
        "id": "doc", "status": "ready", "title": "資料", "authors": [],
        "folderPath": [], "fileName": "a.pdf", "format": "pdf",
    }
    library.write_documents({"doc": document})
    library.write_pages({"page": library.Page(
        id="page", documentId="doc", pageNumber=1, heading="", summary="", tags=[],
        previewUrl=None, document=library.document_detail(document),
    )})
    return TestClient(app)


def save(client, revision, *tags):
    return client.put(f"{URL}/tags", json={"tags": tags, "revision": revision})


def test_a_stale_edit_does_not_overwrite_a_newer_one(client) -> None:
    opened = client.get(URL).json()["revision"]
    assert save(client, opened, "先の変更").json()["revision"] == opened + 1

    stale = save(client, opened, "古い画面")
    assert stale.status_code == 409
    latest = client.get(URL).json()
    assert latest["tags"] == ["先の変更"]

    merged = save(client, latest["revision"], *latest["tags"], "古い画面")
    assert merged.status_code == 200
    assert merged.json()["tags"] == ["先の変更", "古い画面"]
    for kind in ("pages", "documents"):
        item = client.post(f"/api/{kind}/search", json={}).json()["items"][0]
        assert item.get("page", item)["revision"] == merged.json()["revision"]


def test_only_one_of_many_simultaneous_edits_succeeds(client) -> None:
    with ThreadPoolExecutor(8) as pool:
        responses = list(pool.map(lambda n: save(client, 0, f"tag-{n}"), range(8)))
    assert sorted(r.status_code for r in responses) == [200] + [409] * 7
    winner = next(r for r in responses if r.status_code == 200)
    assert client.get(URL).json()["tags"] == winner.json()["tags"]


def test_role_changes_also_advance_the_revision(client) -> None:
    role = client.patch(f"{URL}/metadata", json={"slideRole": "method"}).json()
    assert role["revision"] == 1
    assert save(client, 0, "x").status_code == 409
    assert save(client, 1, "x").json()["slideRole"] == "method"


def test_revision_is_required_and_old_data_starts_at_zero(client) -> None:
    assert client.put(f"{URL}/tags", json={"tags": []}).status_code == 422
    stored = json.loads(library.PAGE_METADATA_FILE.read_text())
    del stored["page"]["revision"]
    library.write_json(library.PAGE_METADATA_FILE, stored)
    assert client.get(URL).json()["revision"] == 0
    assert save(client, 0, "x").status_code == 200
