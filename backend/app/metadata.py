"""Metadata values shared by registration, search and correction APIs."""

from typing import Annotated, Literal, get_args

from pydantic import Field

from app.role_inference import SlideRole

DocumentCategory = Literal["paper_reading", "research_presentation", "other"]
PresentationYear = Annotated[int, Field(ge=1900, le=2100)]

CATEGORY_ORDER: tuple[str, ...] = get_args(DocumentCategory)
ROLE_ORDER: tuple[str, ...] = get_args(SlideRole)
