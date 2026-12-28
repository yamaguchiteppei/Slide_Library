"""Full text of each page, kept apart from pages.json so listings stay small."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

MAX_TEXT_LENGTH = 100_000
_CJK = r"[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]"
_CJK_GAP = re.compile(rf"(?<={_CJK})\s+(?={_CJK})")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS page_texts (
    page_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    extracted_text TEXT NOT NULL,
    normalized_text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS page_texts_document ON page_texts (document_id);
"""


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def searchable(text: str) -> str:
    """Rejoin Japanese words that the slide wrapped onto the next line."""
    # SQLite string functions stop at a NUL character.
    return " ".join(_CJK_GAP.sub("", normalize(text.replace("\0", " "))).split())


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(path, timeout=30)
    try:
        with connection:
            connection.executescript(_SCHEMA)
            yield connection
    finally:
        connection.close()


def replace_document(path: Path, document_id: str, texts: dict[str, str]) -> None:
    """Store {page ID: text} as the only texts of the document."""
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM page_texts WHERE document_id = ?", (document_id,))
        db.executemany(
            "INSERT OR REPLACE INTO page_texts VALUES (?, ?, ?, ?)",
            [
                (page_id, document_id, text, searchable(text))
                for page_id, full_text in texts.items()
                for text in [full_text[:MAX_TEXT_LENGTH]]
            ],
        )


def stored_page_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    with connect(path) as db:
        return {row[0] for row in db.execute("SELECT page_id FROM page_texts")}


def texts_of(path: Path, page_ids: Iterable[str]) -> dict[str, str]:
    if not path.exists():
        return {}
    with connect(path) as db:
        rows = (
            db.execute(
                "SELECT page_id, extracted_text FROM page_texts WHERE page_id = ?",
                (page_id,),
            ).fetchone()
            for page_id in page_ids
        )
        return dict(row for row in rows if row)


def pages_containing(path: Path, term: str) -> set[str]:
    """IDs of the pages whose full text contains an already normalized term."""
    if not path.exists():
        return set()
    with connect(path) as db:
        return {row[0] for row in db.execute(
            "SELECT page_id FROM page_texts WHERE instr(normalized_text, ?) > 0",
            (term,),
        )}
