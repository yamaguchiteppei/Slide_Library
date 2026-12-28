"""Filter choices and corrections of confirmed metadata."""

from __future__ import annotations

from collections import Counter
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app import slide_library_api as library
from app.metadata import (
    CATEGORY_ORDER,
    ROLE_ORDER,
    DocumentCategory,
    PresentationYear,
)
from app.page_text import normalize
from app.role_inference import SlideRole

router = APIRouter(prefix="/api", tags=["Metadata"])

FacetField = Literal[
    "authors", "tags", "folders", "categories", "presentationYears", "slideRoles",
]


class Facet(BaseModel):
    value: str | int
    count: int
    inferred: int  # How many of the counted pages only have a guessed value.


class FacetList(BaseModel):
    items: list[Facet]
    total: int
    limit: int
    offset: int


class DocumentMetadataUpdate(BaseModel):
    """Only the fields that are sent change; null clears a nullable field."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=500)
    authors: list[str] = Field(default_factory=list, max_length=50)
    category: DocumentCategory | None = None
    presentationYear: PresentationYear | None = None


class PageMetadataUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slideRole: SlideRole | None = None


def facet_values(
    page: library.Page, field: FacetField, include_candidates: bool
) -> set[str | int]:
    document = page.document
    if field == "authors":
        return set(library.effective_authors(document, include_candidates))
    if field == "tags":
        return set(page.tags)
    if field == "folders":
        path = document.folderPath
        return {"/".join(path[:depth]) for depth in range(1, len(path) + 1)}
    value = {
        "categories": library.effective_category(document, include_candidates),
        "presentationYears": library.effective_year(document, include_candidates),
        "slideRoles": library.effective_role(page, include_candidates),
    }[field]
    return set() if value is None else {value}


@router.get("/search/facets", response_model=FacetList)
def list_facets(
    field: FacetField,
    q: str = "",
    includeCandidates: bool = False,
    limit: int = Query(50),
    offset: int = Query(0),
):
    library.validate_pagination(limit, offset)
    counts: Counter[str | int] = Counter()
    confirmed: Counter[str | int] = Counter()
    for page in library.visible_pages().values():
        counts.update(facet_values(page, field, includeCandidates))
        confirmed.update(facet_values(page, field, False))

    needle = normalize(q.strip())
    values = [value for value in counts if needle in normalize(str(value))]
    if field == "presentationYears":
        values.sort(reverse=True)
    elif field in {"categories", "slideRoles"}:
        values.sort(key=(CATEGORY_ORDER + ROLE_ORDER).index)
    else:
        values.sort(key=lambda value: (normalize(str(value)), value))
    return FacetList(
        items=[
            Facet(value=v, count=counts[v], inferred=counts[v] - confirmed[v])
            for v in values[offset:offset + limit]
        ],
        total=len(values), limit=limit, offset=offset,
    )


@router.patch(
    "/documents/{documentId}/metadata", response_model=library.DocumentDetail
)
def update_document_metadata(documentId: str, request: DocumentMetadataUpdate):
    changes = request.model_dump(exclude_unset=True)
    reviewed = {"authors", "category", "presentationYear"} & changes.keys()
    if "title" in changes:
        changes["title"] = changes["title"].strip()
        if not changes["title"]:
            raise HTTPException(400, "資料タイトルを入力してください。")
        changes["titleConfirmed"] = True
    if "authors" in changes:
        authors = [author.strip() for author in changes["authors"]]
        if not all(authors) or len(authors) != len(set(authors)):
            raise HTTPException(400, "作成者は空欄や重複なしで入力してください。")
        changes["authors"] = authors

    with library.DOCUMENTS_LOCK, library.metadata_file_lock():
        documents = library.read_documents()
        document = documents.get(documentId)
        if document is None or document.get("status") != "ready":
            raise HTTPException(404, "Document not found")
        # A retried upload is recognized by what was originally registered.
        registered = document.setdefault("registered", {})
        for key in changes:
            registered.setdefault(key, document.get(key))
        document.update(changes)
        document["reviewedFields"] = sorted(
            reviewed.union(document.get("reviewedFields", []))
        )
        library.write_documents(documents)
        return library.document_detail(document)


@router.patch("/pages/{pageId}/metadata", response_model=library.Page)
def update_page_metadata(pageId: str, request: PageMetadataUpdate):
    changes = request.model_dump(exclude_unset=True)
    if "slideRole" in changes:
        changes["slideRoleReviewed"] = True
    return library.update_page(pageId, changes)
