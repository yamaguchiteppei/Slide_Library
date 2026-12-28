import json
import os

import pytest
from fastapi.testclient import TestClient

from app import slide_library_api as library
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    """30 documents of 4 pages; page 2 of each is about the background."""
    for key, value in {
        "DATA_DIR": tmp_path, "METADATA_FILE": tmp_path / "documents.json",
        "PAGE_METADATA_FILE": tmp_path / "pages.json", "PAGES": {},
    }.items():
        monkeypatch.setattr(library, key, value)
    documents, pages = {}, {}
    for number in range(30):
        # IDs run against the titles, so ordering by ID would be noticed.
        document_id = f"doc-{99 - number}"
        documents[document_id] = {
            "id": document_id, "status": "ready", "title": f"資料{number:02d}",
            "authors": ["偶数" if number % 2 == 0 else "奇数"], "folderPath": [],
            "fileName": "a.pdf", "format": "pdf",
        }
        for page_number in range(1, 5):
            page_id = f"page-{99 - number}-{9 - page_number}"
            pages[page_id] = library.Page(
                id=page_id, documentId=document_id, pageNumber=page_number,
                heading="研究背景" if page_number == 2 else f"見出し{page_number}",
                summary="", tags=[], previewUrl=None,
                document=library.document_detail(documents[document_id]),
            )
    library.write_documents(documents)
    library.write_pages(pages)
    return TestClient(app)


def search(client, kind, **body) -> dict:
    response = client.post(f"/api/{kind}/search", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_pages_follow_title_and_page_number_across_requests(client) -> None:
    seen = []
    while True:
        result = search(client, "pages", limit=50, offset=len(seen))
        seen += [(p["document"]["title"], p["pageNumber"]) for p in result["items"]]
        if len(seen) >= result["total"]:
            break
    assert result["total"] == 120
    assert seen == [(f"資料{n:02d}", p) for n in range(30) for p in range(1, 5)]
    listed = client.get("/api/pages?limit=5").json()["items"]
    assert [(p["document"]["title"], p["pageNumber"]) for p in listed] == seen[:5]


def test_documents_are_counted_and_paged_as_documents(client) -> None:
    every = search(client, "documents", limit=12)
    assert every["total"] == 30 and len(every["items"]) == 12
    assert every["items"][0]["matchedPages"] == 4
    assert every["items"][0]["page"]["pageNumber"] == 1

    body = {"query": "研究背景", "filters": {"author": "偶数"}, "limit": 10}
    first = search(client, "documents", **body)
    second = search(client, "documents", **body, offset=10)
    assert first["total"] == second["total"] == 15
    assert len(second["items"]) == 5
    titles = [item["document"]["title"] for item in first["items"] + second["items"]]
    assert titles == [f"資料{n:02d}" for n in range(0, 30, 2)]
    match = first["items"][0]
    assert match["matchedPages"] == 1
    assert match["page"]["heading"] == "研究背景"  # Not simply the first page.
    assert search(client, "pages", **body)["total"] == 15

    empty = search(client, "documents", query="存在しない")
    assert empty["items"] == [] and empty["total"] == 0
    assert client.post("/api/documents/search", json={"limit": 101}).status_code == 400


def test_cached_pages_notice_changes_from_another_process(client) -> None:
    page_id = "page-99-8"
    assert client.get(f"/api/pages/{page_id}").json()["heading"] == "見出し1"
    path = library.PAGE_METADATA_FILE
    stored = json.loads(path.read_text())
    stored[page_id]["heading"] = "変更後1"
    replacement = path.with_suffix(".new")
    replacement.write_text(json.dumps(stored))
    os.replace(replacement, path)
    assert client.get(f"/api/pages/{page_id}").json()["heading"] == "変更後1"


def test_reads_do_not_change_the_cached_pages(client) -> None:
    library.read_pages().clear()
    assert client.get("/api/pages").json()["total"] == 120
    client.put("/api/pages/page-99-8/tags", json={
        "tags": ["LLM"], "revision": 0,
    })
    client.patch("/api/documents/doc-99/metadata", json={"title": "改題"})
    detail = client.get("/api/pages/page-99-8").json()
    assert detail["tags"] == ["LLM"] and detail["document"]["title"] == "改題"
