import time

import pytest
from fastapi.testclient import TestClient

from app import slide_library_api as library
from app.importer import ExtractedPage, extract_creator_from_cover
from app.main import app
from app.metadata_inference import (
    creator_names,
    infer_category,
    infer_presentation_year,
)


@pytest.mark.parametrize(("text", "names"), [
    ("前川 大輔", ["前川大輔"]),
    ("愛媛大学 山田太郎（M1）", ["山田太郎"]),
    ("山田太郎、鈴木 花子", ["山田太郎", "鈴木花子"]),
    ("山田太郎 鈴木花子", ["山田太郎", "鈴木花子"]),
    ("山田太郎        2025/04/18", ["山田太郎"]),
    ("佐藤さん", ["佐藤"]),
    ("ジョン・スミス", ["ジョン・スミス"]),
    ("Taro Yamada, Hanako Suzuki", ["Taro Yamada", "Hanako Suzuki"]),
    ("最終版", []), ("修正", []), ("発表用", []), ("前半", []), ("タイトル", []),
    ("2025/04/18", []), ("", []),
])
def test_creator_names(text, names) -> None:
    assert list(creator_names(text)) == names


@pytest.mark.parametrize(("text", "expected"), [
    ("題名\n発表者：山田太郎\n", "山田太郎"),
    ("題名\n発表者　山田太郎\n", "山田太郎"),
    ("題名\n担当: 山田太郎", "山田太郎"),
    ("Title\nPresenter: Taro Yamada\n", "Taro Yamada"),
    ("発表者の声を集める", None), ("担当の決め方", None), ("題名だけ", None),
])
def test_creator_on_cover(text, expected) -> None:
    assert extract_creator_from_cover(text) == expected


@pytest.mark.parametrize(("filename", "folders", "year"), [
    ("20251126（前川大輔）.pdf", (), 2025),
    ("2024-06-01_発表.pptx", ("2020",), 2024),
    ("2023年度報告.pdf", (), 2023),
    ("250418_発表.pdf", (), 2025),
    ("発表.pdf", ("研究室", "2022年度", "春"), 2022),
    ("発表.pdf", ("2021", "NLP2024"), 2024),
    ("発表.pdf", ("令和6年度",), 2024),
    ("発表 2021.pdf", (), 2021),
    # The year of the paper is not the year of the presentation.
    ("ACL2023_paper.pdf", (), None),
    ("2005.14165.pdf", (), None),
    ("ACL2019_paper.pdf", ("2025",), 2025),
    ("image_1920x1080.pdf", (), None), ("20991231.pdf", (), None),
    ("発表.pdf", ("研究室",), None),
])
def test_presentation_year(filename, folders, year) -> None:
    assert infer_presentation_year(filename, folders) == year


@pytest.mark.parametrize(("folders", "category"), [
    (("研究室", "論文読み会", "2025"), "paper_reading"),
    (("論文読会",), "paper_reading"), (("Paper Reading",), "paper_reading"),
    (("言語処理学会", "2025"), "research_presentation"),
    (("言語処理学会", "論文読み会"), "paper_reading"),
    (("論文読み会", "学会発表"), "research_presentation"),
    (("ＮＬＰ２０２５",), "research_presentation"),
    (("研究室", "2025"), None), ((), None),
])
def test_category(folders, category) -> None:
    assert infer_category(folders) == category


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
        creator = "愛媛大学 山田 太郎"
        cover = f"題名\n発表者：{creator}"
        return [ExtractedPage(1, "題名", "", image, cover)], "題名", creator

    monkeypatch.setattr(library, "extract_pages", extract)
    return TestClient(app)


def upload(client, filename="20250418.pdf", folders=("論文読み会",), **data) -> str:
    response = client.post(
        "/api/documents",
        data={"title": "資料", "folderPath": list(folders), **data},
        files={"file": (filename, b"%PDF-test")},
    )
    return response.json()["id"]


def total(client, **filters) -> int:
    return client.post("/api/pages/search", json={"filters": filters}).json()["total"]


def facet(client, field, **params) -> list[dict]:
    return client.get(
        "/api/search/facets", params={"field": field, **params}
    ).json()["items"]


def test_candidates_are_filterable_only_on_request(client) -> None:
    upload(client)
    conditions = (
        {"author": "山田太郎"}, {"presentationYear": 2025},
        {"category": "paper_reading"},
    )
    for condition in conditions:
        assert total(client, **condition) == 0
        assert total(client, **condition, includeCandidates=True) == 1
    for field, value in (
        ("authors", "山田太郎"), ("presentationYears", 2025),
        ("categories", "paper_reading"),
    ):
        assert facet(client, field) == []
        assert facet(client, field, includeCandidates=True) == [
            {"value": value, "count": 1, "inferred": 1}
        ]
    # Guesses are never written to the confirmed fields.
    stored = next(iter(library.read_documents().values()))
    assert stored["authors"] == [] and stored["category"] is None
    assert stored["presentationYear"] is None


def test_a_confirmed_value_replaces_only_its_own_candidate(client) -> None:
    document_id = upload(client)
    path = f"/api/documents/{document_id}/metadata"
    detail = client.patch(path, json={"presentationYear": 2024}).json()
    assert detail["presentationYear"] == 2024
    assert detail["presentationYearCandidate"] is None
    assert detail["authorCandidates"] == ["山田太郎"]
    assert detail["categoryCandidate"] == "paper_reading"
    assert total(client, presentationYear=2025, includeCandidates=True) == 0
    assert total(client, presentationYear=2024) == 1

    upload(client, category="paper_reading")
    assert facet(client, "categories", includeCandidates=True) == [
        {"value": "paper_reading", "count": 2, "inferred": 1}
    ]
    page = client.get(f"/api/documents/{document_id}/pages").json()["items"][0]
    assert page["document"]["authorCandidates"] == ["山田太郎"]
    client.patch(path, json={"authors": ["本人"]})
    opened = client.get(f"/api/pages/{page['id']}").json()["document"]
    assert opened["authorCandidates"] == [] and opened["creatorCandidate"] is None


def test_existing_documents_get_a_creator_from_the_stored_cover(client) -> None:
    document_id = upload(client)
    confirmed_id = upload(client, authors="登録済み")
    documents = library.read_documents()
    del documents[document_id]["creatorCandidate"]
    library.write_documents(documents)
    stored_pages = library.read_pages()
    library.write_pages({
        page_id: page.model_copy(update={"document": page.document.model_copy(
            update={"creatorCandidate": None, "creatorCandidateSource": None}
        )}) for page_id, page in stored_pages.items()
    })
    assert total(client, author="山田太郎", includeCandidates=True) == 0

    with TestClient(app) as restarted:
        for _ in range(50):
            if library.read_documents()[document_id].get("creatorCandidate"):
                break
            time.sleep(0.1)
        assert total(restarted, author="山田太郎", includeCandidates=True) == 1
    assert library.read_documents()[confirmed_id]["authors"] == ["登録済み"]


def test_a_wrong_guess_can_be_cleared(client) -> None:
    document_id = upload(client)
    path = f"/api/documents/{document_id}/metadata"
    detail = client.patch(path, json={"authors": [], "category": None}).json()
    assert detail["authorCandidates"] == [] and detail["categoryCandidate"] is None
    assert detail["presentationYearCandidate"] == 2025  # Not reviewed yet.
    assert client.patch(path, json={"title": "改題"}).json()["authorCandidates"] == []
    assert total(client, author="山田太郎", includeCandidates=True) == 0
    page = client.get(f"/api/documents/{document_id}/pages").json()["items"][0]
    opened = client.get(f"/api/pages/{page['id']}").json()["document"]
    assert opened["authorCandidates"] == [] and opened["creatorCandidate"] is None
