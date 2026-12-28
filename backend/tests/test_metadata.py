import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app import slide_library_api as library
from app.importer import ExtractedPage
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key, value in {
        "DATA_DIR": tmp_path, "UPLOAD_DIR": tmp_path / "uploads",
        "PREVIEW_DIR": tmp_path / "previews",
        "METADATA_FILE": tmp_path / "documents.json",
        "PAGE_METADATA_FILE": tmp_path / "pages.json", "PAGES": {},
    }.items():
        monkeypatch.setattr(library, key, value)

    def extract(_source, _format, workspace):
        image = workspace / "page.png"
        image.write_bytes(b"\x89PNG-test")
        return [
            ExtractedPage(1, "研究背景", "概要", image),
            ExtractedPage(2, "図", "", image),
        ], "表紙の見出し", "候補の人"

    monkeypatch.setattr(library, "extract_pages", extract)
    return TestClient(app)


def upload(client, title="資料", **data) -> tuple[str, list[dict]]:
    response = client.post(
        "/api/documents", data={"title": title, **data},
        files={"file": ("a.pdf", b"%PDF-test")},
    )
    assert response.status_code == 202, response.text
    document_id = response.json()["id"]
    listing = client.get(f"/api/documents/{document_id}/pages").json()
    return document_id, listing["items"]


def found(client, query="", **filters) -> set[str]:
    response = client.post(
        "/api/pages/search", json={"query": query, "filters": filters}
    )
    assert response.status_code == 200, response.text
    return {page["id"] for page in response.json()["items"]}


def facets(client, field, **params) -> list[tuple]:
    response = client.get("/api/search/facets", params={"field": field, **params})
    assert response.status_code == 200, response.text
    return [(item["value"], item["count"]) for item in response.json()["items"]]


def test_register_and_combine_filters(client) -> None:
    _, reading = upload(
        client, "読み会", category="paper_reading", presentationYear="2025",
        folderPath=["論文読み会", "2025"], authors="研究者",
    )
    _, talk = upload(
        client, "発表", category="research_presentation", presentationYear="2025",
    )
    _, plain = upload(client, "未設定")
    ids = {page["id"] for page in reading}

    assert reading[0]["document"]["category"] == "paper_reading"
    assert reading[0]["document"]["presentationYear"] == 2025
    assert plain[0]["document"]["category"] is None
    assert found(client, category="paper_reading") == ids
    assert found(client, presentationYear=2025) == ids | {p["id"] for p in talk}
    assert found(
        client, "研究背景", presentationYear=2025, category="paper_reading",
        folderPath="論文読み会", author="研究者",
    ) == {reading[0]["id"]}
    assert found(client, category="other") == set()
    assert len(found(client)) == 6


@pytest.mark.parametrize("data", [
    {"category": "unknown"}, {"presentationYear": "1899"}, {"presentationYear": "x"},
])
def test_registration_rejects_bad_metadata(client, data) -> None:
    response = client.post(
        "/api/documents", data={"title": "資料", **data},
        files={"file": ("a.pdf", b"%PDF-test")},
    )
    assert response.status_code == 422
    assert library.read_documents() == {}


def test_role_filter_separates_confirmed_and_candidate(client) -> None:
    _, (background, figure) = upload(client)
    assert background["slideRoleCandidate"] == "background"
    assert found(client, slideRole="background") == set()
    with_candidates = {"slideRole": "background", "includeCandidates": True}
    assert found(client, **with_candidates) == {background["id"]}
    assert facets(client, "slideRoles", includeCandidates=True) == [
        ("background", 1)
    ]

    # Confirming another role replaces the candidate.
    updated = client.patch(
        f"/api/pages/{background['id']}/metadata", json={"slideRole": "overview"}
    ).json()
    assert updated["slideRole"] == "overview"
    assert updated["slideRoleCandidate"] is None
    assert found(client, **with_candidates) == set()
    assert found(client, slideRole="overview") == {background["id"]}
    assert facets(client, "slideRoles") == [("overview", 1)]

    # Clearing the role is also an answer, so it is not guessed again.
    client.patch(f"/api/pages/{background['id']}/metadata", json={"slideRole": None})
    assert found(client, **with_candidates) == set()
    assert facets(client, "slideRoles", includeCandidates=True) == []
    assert figure["slideRoleCandidate"] is None


def test_corrections_apply_to_search_and_every_response(client) -> None:
    document_id, pages = upload(client, "仮の題名", category="other")
    page_id = pages[0]["id"]
    detail = client.get(f"/api/pages/{page_id}").json()["document"]
    assert detail["creatorCandidate"] == "候補の人"
    assert detail["titleConfirmed"] is False
    assert detail["origin"] == {"kind": "upload"}

    path = f"/api/documents/{document_id}/metadata"
    response = client.patch(path, json={
        "title": " 正しい題名 ", "authors": ["前川", "山口"], "presentationYear": 2024,
    })
    assert response.status_code == 200
    assert response.json()["title"] == "正しい題名"
    assert response.json()["category"] == "other"  # Omitted fields stay.

    detail = client.get(f"/api/pages/{page_id}").json()["document"]
    assert detail["title"] == "正しい題名" and detail["titleConfirmed"] is True
    assert detail["authors"] == ["前川", "山口"]
    assert detail["creatorCandidate"] is None
    assert len(found(client, "正しい題名")) == 2
    assert found(client, "仮の題名") == set()
    assert len(found(client, author="山口", presentationYear=2024)) == 2
    tagged = client.put(
        f"/api/pages/{page_id}/tags", json={"tags": ["LLM"], "revision": 0}
    ).json()
    assert tagged["document"]["title"] == "正しい題名"

    cleared = client.patch(path, json={"category": None, "authors": []}).json()
    assert cleared["category"] is None and cleared["authors"] == []
    assert cleared["presentationYear"] == 2024


def test_correction_errors(client) -> None:
    document_id, pages = upload(client)
    path = f"/api/documents/{document_id}/metadata"
    for body, status in (
        ({"title": "  "}, 400), ({"authors": [""]}, 400),
        ({"authors": ["a", "a "]}, 400), ({"title": None}, 422),
        ({"category": "x"}, 422), ({"presentationYear": 3000}, 422),
        ({"origin": {"kind": "google_drive"}}, 422), ({"folderPath": ["x"]}, 422),
    ):
        assert client.patch(path, json=body).status_code == status, body
    role = f"/api/pages/{pages[0]['id']}/metadata"
    assert client.patch(role, json={"slideRole": "x"}).status_code == 422
    missing = client.patch("/api/pages/none/metadata", json={"slideRole": "title"})
    assert missing.status_code == 404
    library.set_document_result(document_id, "failed", error="x")
    assert client.patch(path, json={"title": "x"}).status_code == 404


def test_retried_upload_is_recognized_after_a_correction(client) -> None:
    request_id = str(uuid.uuid4())
    document_id, _ = upload(client, "元の題名", requestId=request_id)
    path = f"/api/documents/{document_id}/metadata"
    client.patch(path, json={"title": "訂正1", "category": "other"})
    client.patch(path, json={"title": "訂正2"})
    again, pages = upload(client, "元の題名", requestId=request_id)
    assert again == document_id
    assert pages[0]["document"]["title"] == "訂正2"


def test_facets_are_searchable_paginated_and_hide_unset(client) -> None:
    upload(client, folderPath=["研究室", "2025"], authors="Bob",
           presentationYear="2025")
    upload(client, folderPath=["学会", "2025"], authors="alice",
           presentationYear="2026", category="paper_reading")
    upload(client)
    assert facets(client, "folders") == [
        ("学会", 2), ("学会/2025", 2), ("研究室", 2), ("研究室/2025", 2),
    ]
    assert facets(client, "folders", q="学会") == [("学会", 2), ("学会/2025", 2)]
    assert facets(client, "authors") == [("alice", 2), ("Bob", 2)]
    assert facets(client, "presentationYears") == [(2026, 2), (2025, 2)]
    assert facets(client, "categories") == [("paper_reading", 2)]
    assert facets(client, "tags") == []
    page = client.get(
        "/api/search/facets", params={"field": "folders", "limit": 1, "offset": 1}
    ).json()
    assert page["total"] == 4 and page["items"][0]["value"] == "学会/2025"
    assert client.get("/api/search/facets?field=x").status_code == 422
    assert client.get("/api/search/facets?field=tags&limit=0").status_code == 400


def test_data_saved_before_these_fields_can_be_read(client) -> None:
    document_id, pages = upload(client)
    documents = library.read_documents()
    for key in ("category", "presentationYear"):
        del documents[document_id][key]
    library.write_documents(documents)
    stored = json.loads(library.PAGE_METADATA_FILE.read_text())
    for page in stored.values():
        for key in ("category", "presentationYear", "titleConfirmed", "origin"):
            del page["document"][key]
        del page["slideRole"]
    library.PAGE_METADATA_FILE.write_text(json.dumps(stored))

    detail = client.get(f"/api/pages/{pages[0]['id']}").json()
    assert detail["document"]["category"] is None
    assert detail["document"]["presentationYear"] is None
    assert detail["slideRole"] is None
    assert len(found(client)) == 2


def test_drive_ids_are_not_exposed(client) -> None:
    document_id, pages = upload(client)
    documents = library.read_documents()
    documents[document_id]["origin"] = {
        "kind": "google_drive", "driveFileId": "secret-id", "driveFolders": [],
    }
    library.write_documents(documents)
    response = client.get(f"/api/pages/{pages[0]['id']}")
    assert response.json()["document"]["origin"] == {"kind": "google_drive"}
    assert "secret-id" not in response.text
