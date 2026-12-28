import json
import time

import pytest
from fastapi.testclient import TestClient

from app import page_text
from app import slide_library_api as library
from app.main import app

FILLER = "It fills the visible heading and summary. " * 20
PAGE_1 = ["Heading", FILLER, "Finally we mention Backpropagation."]


def make_pdf(pages: list[list[str]]) -> bytes:
    """Build a small PDF with real text; an empty page stands for a scan."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    kids = []
    for lines in pages:
        words = [w for line in lines for w in [*line.split(), None]]
        rows, row = [], []
        for word in words:
            if word is None or len(row) == 10:
                rows.append(" ".join(row))
                row = []
            if word is not None:
                row.append(word)
        shown = " ".join(f"({text}) Tj T*" for text in rows)
        stream = f"BT /F1 9 Tf 12 TL 40 780 Td {shown} ET".encode()
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream"
                       % (len(stream), stream))
        kids.append(len(objects) + 1)
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                       b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>"
                       % len(objects))
    objects[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (
        len(kids), b" ".join(b"%d 0 R" % kid for kid in kids))
    body, offsets = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, content)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return body + (
        b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\n"
        b"startxref\n%d\n%%%%EOF"
        % (len(objects) + 1, table, len(objects) + 1, len(body)))


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key, value in {
        "DATA_DIR": tmp_path, "UPLOAD_DIR": tmp_path / "uploads",
        "PREVIEW_DIR": tmp_path / "previews",
        "METADATA_FILE": tmp_path / "documents.json",
        "PAGE_METADATA_FILE": tmp_path / "pages.json", "PAGES": {},
    }.items():
        monkeypatch.setattr(library, key, value)
    return TestClient(app)


def upload(client, content=None, **data) -> list[dict]:
    response = client.post(
        "/api/documents", data={"title": "資料", **data},
        files={"file": ("a.pdf", content or make_pdf([PAGE_1, []]))},
    )
    document_id = response.json()["id"]
    assert client.get(f"/api/documents/{document_id}").json()["status"] == "ready"
    return client.get(f"/api/documents/{document_id}/pages").json()["items"]


def search(client, query, **filters) -> list[str]:
    result = client.post(
        "/api/pages/search", json={"query": query, "filters": filters}
    ).json()
    return [page["id"] for page in result["items"]]


def test_words_after_the_summary_are_searchable(client) -> None:
    first, blank = upload(client, authors="研究者")
    assert "Backpropagation" not in first["heading"] + first["summary"]
    assert search(client, "backpropagation") == [first["id"]]
    # Terms may match in different places: the title and the full text.
    assert search(client, "資料 ＢＡＣＫpropagation") == [first["id"]]
    assert search(client, "backpropagation", author="研究者") == [first["id"]]
    assert search(client, "backpropagation", author="別人") == []
    assert search(client, "backpropagation missing") == []
    assert blank["heading"] == blank["summary"] == ""
    assert blank["id"] in search(client, "資料")


def test_responses_do_not_contain_the_full_text(client) -> None:
    page_id = upload(client)[0]["id"]
    for response in (
        client.get("/api/pages"), client.get(f"/api/pages/{page_id}"),
        client.post("/api/pages/search", json={"query": "backpropagation"}),
    ):
        assert response.status_code == 200
        assert "Backpropagation" not in response.text
        assert "extractedText" not in response.text
    assert "Backpropagation" not in library.PAGE_METADATA_FILE.read_text()


def test_existing_documents_are_backfilled_on_startup(client) -> None:
    pages = upload(client)
    client.put(f"/api/pages/{pages[0]['id']}/tags", json={
        "tags": ["学習"], "revision": 0,
    })
    library.text_database().unlink()  # Registered before this feature existed.
    before = json.loads(library.PAGE_METADATA_FILE.read_text())
    assert search(client, "backpropagation") == []

    with TestClient(app) as restarted:
        for _ in range(50):
            if library.documents_without_text() == []:
                break
            time.sleep(0.1)
        assert search(restarted, "backpropagation", tag="学習") == [pages[0]["id"]]
    assert json.loads(library.PAGE_METADATA_FILE.read_text()) == before
    # A second restart reads the stored text and has nothing left to extract.
    assert library.documents_without_text() == []
    assert search(TestClient(app), "backpropagation") == [pages[0]["id"]]


def test_backfill_failure_keeps_the_document(client) -> None:
    page_id = upload(client)[0]["id"]
    library.text_database().unlink()
    document_id, document = next(iter(library.read_documents().items()))
    library.Path(document["savedPath"]).unlink()
    library.backfill_document_text(document_id)
    assert client.get(f"/api/pages/{page_id}").status_code == 200


def test_import_survives_a_page_missing_from_the_text(client, monkeypatch) -> None:
    from app import importer

    monkeypatch.setattr(importer, "extract_full_texts", lambda _path: ["only one"])
    first, second = upload(client)
    assert search(client, "only") == [first["id"]]
    assert second["id"] in search(client, "資料")


def test_reprocessing_replaces_the_old_text(tmp_path) -> None:
    database = tmp_path / "text.sqlite3"
    page_text.replace_document(database, "doc", {"old": "古い本文"})
    page_text.replace_document(database, "other", {"kept": "古い本文"})
    page_text.replace_document(database, "doc", {"new": "新しい本文"})
    assert page_text.pages_containing(database, "古い") == {"kept"}
    assert page_text.pages_containing(database, "新しい") == {"new"}


def test_japanese_wrapped_lines_are_joined() -> None:
    assert page_text.searchable("大規模言\n語モデル を\n用いた  Large\nLanguage") == (
        "大規模言語モデルを用いた large language"
    )
    assert page_text.searchable("前\0後 word") == "前後 word"
    assert page_text.searchable("ＢＥＲＴ\nﾓﾃﾞﾙ") == "bert モデル"
