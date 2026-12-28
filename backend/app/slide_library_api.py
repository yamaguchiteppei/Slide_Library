
from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import logging
import os
import shutil
import tempfile
import uuid
from collections.abc import Iterable
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import page_text
from app.google_drive import DriveClient
from app.importer import (
    ImportFailure,
    convert_to_pdf,
    extract_cover_heading,
    extract_creator_from_cover,
    extract_creator_from_filename,
    extract_full_texts,
    extract_pages,
    run_command,
)
from app.limits import MAX_FILE_SIZE
from app.metadata import DocumentCategory, PresentationYear
from app.metadata_inference import (
    creator_names,
    infer_category,
    infer_presentation_year,
)
from app.role_inference import SlideRole, infer_slide_role

router = APIRouter(prefix="/api", tags=["Slide Library"])
logger = logging.getLogger(__name__)

DATA_DIR = Path("/data")
UPLOAD_DIR = DATA_DIR / "uploads"
PREVIEW_DIR = DATA_DIR / "previews"
METADATA_FILE = DATA_DIR / "documents.json"
PAGE_METADATA_FILE = DATA_DIR / "pages.json"
DOCUMENTS_LOCK = Lock()
PAGES_LOCK = Lock()


@contextmanager
def metadata_file_lock():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with (DATA_DIR / ".metadata.lock").open("a+b") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


class DocumentSummary(BaseModel):
    id: str
    title: str
    authors: list[str]
    folderPath: list[str]
    category: DocumentCategory | None = None
    presentationYear: PresentationYear | None = None
    # Guesses, present only while the confirmed value above is missing.
    authorCandidates: list[str] = Field(default_factory=list)
    categoryCandidate: DocumentCategory | None = None
    presentationYearCandidate: PresentationYear | None = None


class DocumentOrigin(BaseModel):
    kind: Literal["upload", "google_drive"] = "upload"


class DocumentDetail(DocumentSummary):
    fileName: str
    format: str
    coverHeading: str | None = None
    creatorCandidate: str | None = None
    creatorCandidateSource: Literal["cover", "filename"] | None = None
    titleConfirmed: bool = False
    # Fields that a member saved, even as empty: they are not guessed again.
    reviewedFields: list[str] = Field(default_factory=list)
    origin: DocumentOrigin = Field(default_factory=DocumentOrigin)


class PageSummary(BaseModel):
    id: str
    documentId: str
    pageNumber: int
    heading: str
    summary: str
    slideRole: SlideRole | None = None
    slideRoleCandidate: SlideRole | None = None
    tags: list[str]
    revision: int = 0
    previewUrl: str | None
    document: DocumentSummary


class Page(PageSummary):
    document: DocumentDetail
    slideRoleReviewed: bool = False


class PageSummaryList(BaseModel):
    items: list[PageSummary]
    total: int
    limit: int
    offset: int


class DocumentMatch(BaseModel):
    document: DocumentSummary
    page: PageSummary  # The first matching page, shown as the cover image.
    matchedPages: int


class DocumentMatchList(BaseModel):
    items: list[DocumentMatch]
    total: int
    limit: int
    offset: int


class SearchFilters(BaseModel):
    tag: str | None = None
    folderPath: str | None = None
    author: str | None = None
    category: DocumentCategory | None = None
    presentationYear: int | None = None
    slideRole: SlideRole | None = None
    includeCandidates: bool = False


class SearchRequest(BaseModel):
    query: str = ""
    filters: SearchFilters = Field(default_factory=SearchFilters)
    limit: int = 20
    offset: int = 0


class TagsRequest(BaseModel):
    tags: list[str]
    revision: int  # The revision of the page that the editor was shown.


class DocumentAccepted(BaseModel):
    id: str
    status: Literal["pending"] = "pending"


class DocumentStatus(BaseModel):
    id: str
    status: Literal["pending", "ready", "failed"]
    pageCount: int | None = None
    error: str | None = None


# テストでは差し替え可能。通常のページは pages.json に保存する。
PAGES: dict[str, Page] = {}


def text_database() -> Path:
    return DATA_DIR / "page-text.sqlite3"


@lru_cache(maxsize=1)
def parse_pages(path: Path, _inode: int, _modified: int, _size: int) -> dict[str, Page]:
    stored = json.loads(path.read_text(encoding="utf-8"))
    return {page_id: Page.model_validate(value) for page_id, value in stored.items()}


def read_pages() -> dict[str, Page]:
    """Return a new dict of shared pages: replace a page, never modify it."""
    pages = dict(PAGES)
    if PAGE_METADATA_FILE.exists():
        # write_json() replaces the file, so another process's change is noticed.
        stat = PAGE_METADATA_FILE.stat()
        pages.update(parse_pages(
            PAGE_METADATA_FILE, stat.st_ino, stat.st_mtime_ns, stat.st_size
        ))
    return pages


def with_role_candidate(page: Page, **changes: DocumentDetail) -> Page:
    candidate = (
        infer_slide_role(page.heading, page.pageNumber)
        if page.slideRole is None and not page.slideRoleReviewed else None
    )
    return page.model_copy(update={"slideRoleCandidate": candidate, **changes})


def effective_role(page: Page, include_candidate: bool) -> SlideRole | None:
    if page.slideRole is None and include_candidate:
        return page.slideRoleCandidate
    return page.slideRole


def effective_authors(document: DocumentSummary, include_candidates: bool) -> list[str]:
    if not document.authors and include_candidates:
        return document.authorCandidates
    return document.authors


def effective_category(document: DocumentSummary, include_candidate: bool):
    if document.category is None and include_candidate:
        return document.categoryCandidate
    return document.category


def effective_year(document: DocumentSummary, include_candidate: bool) -> int | None:
    if document.presentationYear is None and include_candidate:
        return document.presentationYearCandidate
    return document.presentationYear


def author_candidates(candidate: str | None, filename: str) -> list[str]:
    names = creator_names(candidate) if candidate else ()
    return list(names or creator_names(extract_creator_from_filename(filename) or ""))


def with_candidates(detail: DocumentDetail) -> DocumentDetail:
    folders = tuple(detail.folderPath)
    reviewed = detail.reviewedFields
    return detail.model_copy(update={
        "authorCandidates": (
            author_candidates(detail.creatorCandidate, detail.fileName)
            if not detail.authors and "authors" not in reviewed else []
        ),
        "categoryCandidate": (
            infer_category(folders)
            if detail.category is None and "category" not in reviewed else None
        ),
        "presentationYearCandidate": (
            infer_presentation_year(detail.fileName, folders)
            if detail.presentationYear is None and "presentationYear" not in reviewed
            else None
        ),
    })


def document_detail(
    document: dict, snapshot: DocumentDetail | None = None
) -> DocumentDetail:
    """Describe the current document; a page only keeps an old snapshot of it."""
    stored = snapshot.model_dump() if snapshot else {}
    stored |= {
        key: value for key, value in document.items()
        if key in DocumentDetail.model_fields
        # Cover candidates may only exist in the snapshot.
        and not (value is None and stored.get(key) is not None
                 and key in {"coverHeading", "creatorCandidate",
                             "creatorCandidateSource"})
    }
    stored["origin"] = {"kind": document.get("origin", {}).get("kind", "upload")}
    return with_candidates(DocumentDetail.model_validate(stored))


def visible_page(page_id: str) -> Page | None:
    page = read_pages().get(page_id)
    return visible_pages({page_id: page}).get(page_id) if page else None


def visible_pages(pages: dict[str, Page] | None = None) -> dict[str, Page]:
    documents = read_documents()
    details: dict[str, DocumentDetail] = {}
    ready = {}
    for page_id, page in (read_pages() if pages is None else pages).items():
        document = documents.get(page.documentId, {})
        if document.get("status") != "ready":
            continue
        if page.documentId not in details:
            details[page.documentId] = document_detail(document, page.document)
        ready[page_id] = with_role_candidate(
            page, document=details[page.documentId]
        )
    return ready


def validate_pagination(limit: int, offset: int) -> None:
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(
            status_code=400,
            detail="limit must be 1-100 and offset must be >= 0",
        )


def to_summary(page: Page) -> PageSummary:
    return PageSummary.model_validate(page.model_dump())


def in_reading_order(pages: Iterable[Page]) -> list[Page]:
    """Order by document title, then by page, with IDs to keep paging stable."""
    titles: dict[str, str] = {}
    for page in pages:
        if page.documentId not in titles:
            titles[page.documentId] = page_text.normalize(page.document.title)
    return sorted(pages, key=lambda page: (
        titles[page.documentId], page.documentId, page.pageNumber, page.id
    ))


def list_result(
    pages: list[Page], limit: int, offset: int
) -> PageSummaryList:
    return PageSummaryList(
        items=[to_summary(p) for p in pages[offset:offset + limit]],
        total=len(pages),
        limit=limit,
        offset=offset,
    )


@router.get("/pages", response_model=PageSummaryList)
def list_pages(
    limit: int = Query(20),
    offset: int = Query(0),
):
    validate_pagination(limit, offset)
    return list_result(in_reading_order(visible_pages().values()), limit, offset)


@router.post("/pages/search", response_model=PageSummaryList)
def search_pages(request: SearchRequest):
    validate_pagination(request.limit, request.offset)
    return list_result(matching_pages(request), request.limit, request.offset)


@router.post("/documents/search", response_model=DocumentMatchList)
def search_documents(request: SearchRequest):
    """Group the matching pages by document, so that paging counts documents."""
    validate_pagination(request.limit, request.offset)
    groups: dict[str, list[Page]] = {}
    for page in matching_pages(request):
        groups.setdefault(page.documentId, []).append(page)
    selected = list(groups.values())[request.offset:request.offset + request.limit]
    return DocumentMatchList(
        items=[
            DocumentMatch(
                document=to_summary(pages[0]).document,
                page=to_summary(pages[0]),
                matchedPages=len(pages),
            )
            for pages in selected
        ],
        total=len(groups), limit=request.limit, offset=request.offset,
    )


def matching_pages(request: SearchRequest) -> list[Page]:
    matched = []
    filters = request.filters
    include = filters.includeCandidates
    terms = page_text.normalize(request.query).split()
    text_hits = {
        term: page_text.pages_containing(text_database(), term) for term in terms
    }

    for page in visible_pages().values():
        doc = page.document
        searchable = " ".join(
            [doc.title, doc.fileName, *doc.authors, page.heading, page.summary]
        )

        normalized = page_text.normalize(searchable)
        if any(
            term not in normalized and page.id not in text_hits[term] for term in terms
        ):
            continue

        if request.filters.tag is not None:
            if request.filters.tag not in page.tags:
                continue

        if request.filters.author is not None:
            if request.filters.author not in effective_authors(doc, include):
                continue

        if filters.category is not None:
            if filters.category != effective_category(doc, include):
                continue

        if filters.presentationYear is not None:
            if filters.presentationYear != effective_year(doc, include):
                continue

        if filters.slideRole is not None:
            if filters.slideRole != effective_role(page, include):
                continue

        if request.filters.folderPath is not None:
            folder = "/".join(doc.folderPath)
            prefix = request.filters.folderPath.strip("/")
            if not (
                folder == prefix or folder.startswith(prefix + "/")
            ):
                continue

        matched.append(page)

    return in_reading_order(matched)


@router.get("/pages/{pageId}", response_model=Page)
def get_page(pageId: str):
    page = visible_page(pageId)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found")
    document = read_documents().get(page.documentId, {})
    cover_heading = page.document.coverHeading
    # A confirmed creator replaces the inferred one.
    confirmed = bool(
        page.document.authors or "authors" in page.document.reviewedFields
    )
    creator_candidate = None if confirmed else page.document.creatorCandidate
    creator_source = None if confirmed else page.document.creatorCandidateSource
    if not cover_heading or (not creator_candidate and not confirmed):
        source_path = Path(document.get("savedPath", "")).resolve()
        if (
            source_path.is_relative_to(UPLOAD_DIR.resolve())
            and source_path.is_file()
        ):
            try:
                extracted_heading, cover_creator = cached_cover_metadata(
                    str(source_path), document.get("format", ""),
                    document.get("contentSha256", ""),
                )
                cover_heading = cover_heading or extracted_heading
            except ImportFailure:
                cover_creator = None
        else:
            cover_creator = None
    else:
        cover_creator = None
    if not creator_candidate and not confirmed:
        creator_candidate = cover_creator or extract_creator_from_filename(
            document.get("fileName", "")
        )
        if creator_candidate:
            creator_source = "cover" if cover_creator else "filename"
    return page.model_copy(
        update={
            "document": page.document.model_copy(
                update={
                    "coverHeading": cover_heading or None,
                    "creatorCandidate": creator_candidate,
                    "creatorCandidateSource": creator_source,
                    "authorCandidates": [] if confirmed else author_candidates(
                        creator_candidate, page.document.fileName
                    ),
                }
            )
        }
    )


@lru_cache(maxsize=256)
def cached_cover_metadata(
    source_path: str, source_format: str, content_hash: str
) -> tuple[str, str | None]:
    if source_format == "pdf":
        pdf_path = Path(source_path)
        return extract_cover_heading(pdf_path), extract_creator_from_cover(
            run_command(
                ["pdftotext", "-f", "1", "-l", "1", "-layout",
                 "-enc", "UTF-8", str(pdf_path), "-"],
                "表紙の作成者候補を取得できませんでした",
            )
        )
    if source_format != "pptx":
        return "", None
    with tempfile.TemporaryDirectory(prefix="slide-cover-", dir=DATA_DIR) as name:
        workspace = Path(name)
        profile = (workspace / "libreoffice-profile").as_uri()
        run_command(
            ["soffice", f"-env:UserInstallation={profile}", "--headless",
             "--convert-to", "pdf", "--outdir", str(workspace), source_path],
            "PPTXの表紙を取得できませんでした",
        )
        pdf_path = workspace / f"{Path(source_path).stem}.pdf"
        if not pdf_path.is_file():
            return "", None
        return cached_cover_metadata(str(pdf_path), "pdf", content_hash)


@router.get(
    "/pages/{pageId}/preview",
    response_class=FileResponse,
    responses={
        200: {
            "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}
        }
    },
)
def get_page_preview(pageId: str) -> FileResponse:
    page = visible_page(pageId)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found")

    preview_path = (PREVIEW_DIR / page.documentId / f"{page.pageNumber}.png").resolve()
    if (
        not preview_path.is_relative_to(PREVIEW_DIR.resolve())
        or not preview_path.is_file()
    ):
        raise HTTPException(status_code=404, detail="Preview not found")
    return FileResponse(preview_path, media_type="image/png")


@router.put("/pages/{pageId}/tags", response_model=Page)
def update_tags(pageId: str, request: TagsRequest):
    tags = [tag.strip() for tag in request.tags]
    if any(not tag for tag in tags) or len(tags) != len(set(tags)):
        raise HTTPException(
            status_code=400,
            detail="Tags must be nonempty and unique",
        )

    return update_page(pageId, {"tags": tags}, expected_revision=request.revision)


def update_page(
    page_id: str, changes: dict, expected_revision: int | None = None
) -> Page:
    """Save changes, refusing them if the page moved past the expected revision."""
    with PAGES_LOCK, metadata_file_lock():
        if visible_page(page_id) is None:
            raise HTTPException(status_code=404, detail="Page not found")
        pages = read_pages()
        current = pages[page_id]
        if expected_revision is not None and expected_revision != current.revision:
            raise HTTPException(
                status_code=409,
                detail="ほかの人がこのページを更新しました。最新の内容を確認してください。",
            )
        pages[page_id] = current.model_copy(
            update=changes | {"revision": current.revision + 1}
        )
        write_pages(pages)
        return visible_pages({page_id: pages[page_id]})[page_id]


def read_documents() -> dict:
    if not METADATA_FILE.exists():
        return {}
    return json.loads(METADATA_FILE.read_text(encoding="utf-8"))


def write_documents(documents: dict) -> None:
    write_json(METADATA_FILE, documents)


def write_pages(pages: dict[str, Page]) -> None:
    write_json(
        PAGE_METADATA_FILE,
        {page_id: page.model_dump() for page_id, page in pages.items()},
    )


def write_json(path: Path, value: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temporary_path = DATA_DIR / f".{path.stem}-{uuid.uuid4().hex}.tmp"
    try:
        temporary_path.write_text(
            json.dumps(value, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def safe_filename(filename: str) -> str:
    return filename.replace("\\", "/").rsplit("/", 1)[-1]


@router.post(
    "/documents",
    status_code=202,
    response_model=DocumentAccepted,
)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form()],
    authors: Annotated[list[str] | None, Form()] = None,
    folderPath: Annotated[list[str] | None, Form()] = None,
    requestId: Annotated[str | None, Form()] = None,
    category: Annotated[DocumentCategory | None, Form()] = None,
    presentationYear: Annotated[PresentationYear | None, Form()] = None,
):
    content = await file.read(MAX_FILE_SIZE + 1)
    await file.close()
    return store_document(
        background_tasks, content, file.filename or "", title,
        authors, folderPath, requestId,
        category=category, presentation_year=presentationYear,
    )


def store_document(
    background_tasks: BackgroundTasks, content: bytes, filename: str, title: str,
    authors: list[str] | None, folderPath: list[str] | None,
    requestId: str | None, origin: dict | None = None,
    category: str | None = None, presentation_year: int | None = None,
):
    filename = safe_filename(filename)
    suffix = Path(filename).suffix.lower()

    if suffix not in {".pdf", ".pptx"} or not title.strip():
        raise HTTPException(
            status_code=400,
            detail="A title and PDF/PPTX file are required",
        )

    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=400,
            detail=(
                f"1ファイルの上限（{MAX_FILE_SIZE // (1024 * 1024)} MiB）"
                "を超えています。"
            ),
        )

    # 簡易的なファイル署名検証
    if suffix == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF")

    if suffix == ".pptx" and not content.startswith(b"PK"):
        raise HTTPException(status_code=400, detail="Invalid PPTX")

    if requestId is not None:
        try:
            requestId = str(uuid.UUID(requestId))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid requestId") from exc

    checksum = hashlib.sha256(content).hexdigest()
    metadata = {
        "title": title.strip(),
        "authors": authors or [],
        "folderPath": folderPath or [],
        "category": category,
        "presentationYear": presentation_year,
        "fileName": filename,
        "format": suffix.lstrip("."),
        "contentSha256": checksum,
        **({"origin": origin} if origin else {}),
    }
    document_id = str(uuid.uuid4())
    saved_path = UPLOAD_DIR / f"{document_id}{suffix}"

    with DOCUMENTS_LOCK, metadata_file_lock():
        documents = read_documents()
        if requestId:
            existing = next(
                (document for document in documents.values()
                 if document.get("requestId") == requestId), None
            )
            if existing:
                original = existing | existing.get("registered", {})
                if any(original.get(key) != value for key, value in metadata.items()):
                    raise HTTPException(
                        status_code=409, detail="requestId already used"
                    )
                return DocumentAccepted(id=existing["id"])

        if origin and origin.get("kind") == "google_drive":
            existing = next((doc for doc in documents.values() if
                             doc.get("origin", {}).get("driveFileId")
                             == origin["driveFileId"]), None)
            if existing:
                if existing["status"] in {"pending", "ready"}:
                    return DocumentAccepted(id=existing["id"])
                document_id = existing["id"]
                saved_path = UPLOAD_DIR / f"{document_id}{suffix}"

        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        saved_path.write_bytes(content)
        documents[document_id] = {
            "id": document_id,
            "status": "pending",
            "pageCount": None,
            "error": None,
            **metadata,
            "requestId": requestId,
            "savedPath": str(saved_path),
        }

        write_documents(documents)

    background_tasks.add_task(process_document, document_id)
    return DocumentAccepted(id=document_id)


class DriveImportRequest(BaseModel):
    fileId: str
    requestId: uuid.UUID
    title: str = Field(min_length=1, max_length=200)
    authors: list[str] = Field(default_factory=list)


@router.get("/drive/files")
def list_drive_files(folderId: str | None = None, pageToken: str | None = None):
    return DriveClient().list_files(folderId, pageToken)


@router.post("/drive/documents", status_code=202, response_model=DocumentAccepted)
async def import_drive_document(
    request: DriveImportRequest, background_tasks: BackgroundTasks,
):
    # Network I/O stays off the event loop; files never pass through the browser.
    def download():
        return DriveClient().download(request.fileId)

    item, folders, content = await asyncio.to_thread(download)
    return store_document(
        background_tasks, content, item["name"], request.title, request.authors,
        [folder["name"] for folder in folders], str(request.requestId),
        origin={
            "kind": "google_drive", "driveFileId": item["id"],
            "driveVersion": item.get("version"), "driveFolders": folders,
        },
    )


def set_document_result(
    document_id: str, status: Literal["ready", "failed"],
    page_count: int | None = None, error: str | None = None,
    cover_heading: str | None = None,
    creator_candidate: str | None = None,
    creator_candidate_source: Literal["cover", "filename"] | None = None,
) -> None:
    with DOCUMENTS_LOCK, metadata_file_lock():
        documents = read_documents()
        document = documents.get(document_id)
        if document is None:
            return
        document.update(status=status, pageCount=page_count, error=error)
        if cover_heading:
            document["coverHeading"] = cover_heading
        if creator_candidate:
            document["creatorCandidate"] = creator_candidate
            document["creatorCandidateSource"] = creator_candidate_source
        write_documents(documents)


def process_document(document_id: str) -> None:
    # Recovery, individual imports and batch jobs may encounter the same file.
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with (DATA_DIR / f".document-{document_id}.lock").open("a+b") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if read_documents().get(document_id, {}).get("status") == "ready":
            return
        _process_document(document_id)


def _process_document(document_id: str) -> None:
    preview_dir = PREVIEW_DIR / document_id
    try:
        document = read_documents().get(document_id)
        if document is None:
            return
        source_path = Path(document["savedPath"]).resolve()
        if (
            not source_path.is_relative_to(UPLOAD_DIR.resolve())
            or not source_path.is_file()
        ):
            raise ImportFailure("元ファイルが見つかりません")

        with tempfile.TemporaryDirectory(prefix="slide-import-", dir=DATA_DIR) as name:
            workspace = Path(name)
            extracted, cover_heading, cover_creator = extract_pages(
                source_path, document["format"], workspace
            )
            creator_candidate = None
            creator_source = None
            if not document["authors"]:
                creator_candidate = cover_creator or extract_creator_from_filename(
                    document["fileName"]
                )
                if creator_candidate:
                    creator_source = "cover" if cover_creator else "filename"
            staged_previews = workspace / "previews"
            staged_previews.mkdir()

            detail = document_detail(document | {
                "coverHeading": cover_heading or None,
                "creatorCandidate": creator_candidate,
                "creatorCandidateSource": creator_source,
            })
            new_pages = {}
            new_texts = {}
            for extracted_page in extracted:
                page_id = str(uuid.uuid4())
                shutil.copy2(
                    extracted_page.image_path,
                    staged_previews / f"{extracted_page.page_number}.png",
                )
                new_texts[page_id] = extracted_page.text
                new_pages[page_id] = Page(
                    id=page_id,
                    documentId=document_id,
                    pageNumber=extracted_page.page_number,
                    heading=extracted_page.heading,
                    summary=extracted_page.summary,
                    tags=[],
                    previewUrl=f"/api/pages/{page_id}/preview",
                    document=detail,
                )

            PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            if preview_dir.exists():
                shutil.rmtree(preview_dir)
            staged_previews.rename(preview_dir)
            with PAGES_LOCK, metadata_file_lock():
                page_text.replace_document(text_database(), document_id, new_texts)
                pages = read_pages()
                pages = {
                    page_id: page for page_id, page in pages.items()
                    if page.documentId != document_id
                }
                pages.update(new_pages)
                write_pages(pages)

        set_document_result(
            document_id, "ready", page_count=len(new_pages),
            cover_heading=cover_heading,
            creator_candidate=creator_candidate,
            creator_candidate_source=creator_source,
        )
    except ImportFailure as exc:
        error = str(exc)
    except Exception:
        logger.exception("Failed to import document %s", document_id)
        error = "資料を解析できませんでした"
    else:
        return

    try:
        set_document_result(document_id, "failed", error=error)
    except Exception:
        logger.exception("Failed to update import status for %s", document_id)


def documents_without_text() -> list[str]:
    """Ready documents registered before full text was stored."""
    stored = page_text.stored_page_ids(text_database())
    return sorted({
        page.documentId for page_id, page in visible_pages().items()
        if page_id not in stored
    })


def infer_missing_creators() -> None:
    """Look for creators on the covers of documents registered without one."""
    def is_missing(document: dict) -> bool:
        return (
            document.get("status") == "ready"
            and not document.get("authors") and not document.get("creatorCandidate")
        )

    missing = {key for key, value in read_documents().items() if is_missing(value)}
    covers = {
        page.id: page.documentId for page in read_pages().values()
        if page.documentId in missing and page.pageNumber == 1
    }
    found = {}
    for page_id, text in page_text.texts_of(text_database(), covers).items():
        candidate = extract_creator_from_cover(text)
        if candidate and creator_names(candidate):
            found[covers[page_id]] = candidate
    if not found:
        return
    with DOCUMENTS_LOCK, metadata_file_lock():
        documents = read_documents()
        for document_id, candidate in found.items():
            if is_missing(documents.get(document_id, {})):
                documents[document_id]["creatorCandidate"] = candidate
                documents[document_id]["creatorCandidateSource"] = "cover"
        write_documents(documents)


def backfill_document_text(document_id: str) -> None:
    """Extract text again without touching page IDs, tags or previews."""
    document = read_documents().get(document_id, {})
    source_path = Path(document.get("savedPath", "")).resolve()
    if (
        not source_path.is_relative_to(UPLOAD_DIR.resolve())
        or not source_path.is_file()
    ):
        logger.warning("No source file to extract text from: %s", document_id)
        return
    try:
        with tempfile.TemporaryDirectory(prefix="slide-text-", dir=DATA_DIR) as name:
            texts = extract_full_texts(
                convert_to_pdf(source_path, document["format"], Path(name))
            )
    except ImportFailure as exc:
        logger.warning("Failed to extract text of %s: %s", document_id, exc)
        return
    with PAGES_LOCK, metadata_file_lock():
        pages = [p for p in read_pages().values() if p.documentId == document_id]
        page_text.replace_document(text_database(), document_id, {
            page.id: texts[page.pageNumber - 1] if page.pageNumber <= len(texts) else ""
            for page in pages
        })


@router.get(
    "/documents/{documentId}",
    response_model=DocumentStatus,
)
def get_document_status(documentId: str):
    document = read_documents().get(documentId)

    if document is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found",
        )

    return DocumentStatus.model_validate(document)


@router.get(
    "/documents/{documentId}/source",
    response_class=FileResponse,
    responses={
        200: {
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                }
            }
        },
        404: {"description": "Document or source file not found"},
    },
)
def download_document_source(documentId: str) -> FileResponse:
    document = read_documents().get(documentId)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    source_format = document.get("format")
    media_types = {
        "pdf": "application/pdf",
        "pptx": (
            "application/vnd.openxmlformats-officedocument."
            "presentationml.presentation"
        ),
    }
    saved_path = document.get("savedPath")
    if source_format not in media_types or not saved_path:
        raise HTTPException(status_code=404, detail="Source file not found")

    source_path = Path(saved_path).resolve()
    if (
        not source_path.is_relative_to(UPLOAD_DIR.resolve())
        or not source_path.is_file()
    ):
        raise HTTPException(status_code=404, detail="Source file not found")

    return FileResponse(
        source_path,
        media_type=media_types[source_format],
        filename=safe_filename(document["fileName"]),
        content_disposition_type="attachment",
    )


@router.get("/documents/{documentId}/pages", response_model=PageSummaryList)
def list_document_pages(
    documentId: str,
    limit: int = Query(20),
    offset: int = Query(0),
):
    validate_pagination(limit, offset)
    if documentId not in read_documents():
        raise HTTPException(status_code=404, detail="Document not found")

    pages = [page for page in visible_pages().values() if page.documentId == documentId]
    pages.sort(key=lambda page: (page.pageNumber, page.id))
    return PageSummaryList(
        items=[to_summary(page) for page in pages[offset:offset + limit]],
        total=len(pages),
        limit=limit,
        offset=offset,
    )
