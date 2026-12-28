"""Unconfirmed creators, year and category guessed from names and the cover.

The results are only ever offered as candidates. Add folder names used by the
laboratory to the two patterns below when a category is not recognized.
"""

import re
import unicodedata
from datetime import date
from functools import lru_cache

_READING_FOLDER = re.compile(
    r"読み?会|輪読|論文紹介|文献紹介|paper.?reading|journal.?club|reading.?group"
)
_PRESENTATION_FOLDER = re.compile(
    r"学会|大会|研究会|研究発表|発表会|中間発表|卒業?論|修士?論|博士?論|卒業研究"
    r"|シンポジウム|ワークショップ|国際会議|conference|workshop|symposium"
    r"|(?<![a-z])nlp\s?20\d\d|(?<![a-z])yans"
)

_CJK_NAME = re.compile(r"[\u3040-\u30ff\u3400-\u9fff々・]{2,12}")
_LATIN_NAME = re.compile(r"[A-Za-z][A-Za-z.'\-]*(?: [A-Za-z][A-Za-z.'\-]*){1,3}")
_NOT_A_NAME = re.compile(
    r"最終|修正|改訂|改定|訂正|確認|提出|配布|共有|公開|資料|発表|論文|読み?会|輪読|学会"
    r"|研究|大学|前半|後半|完成|旧版|新版|第.|テスト|スライド|サンプル|ポスター|コピー"
    r"|タイトル|日付|所属|日本語|英語|概要|付録|予稿|本番|練習|進捗|まとめ|未定|なし"
    r"|[版稿案用編]$"
)
_AFFILIATION = re.compile(
    r"\S*(?:大学|研究科|研究室|研究所|学部|学科|専攻|会社|高専|university|laborator)\S*",
    re.IGNORECASE,
)
_BETWEEN_NAMES = re.compile(
    r"[,、;/|&\t\n]|\s{2,}|\sand\s|(?<![\u30a0-\u30ff])・|・(?![\u30a0-\u30ff])"
)

_MONTH, _DAY = r"(?:0[1-9]|1[0-2])", r"(?:0[1-9]|[12]\d|3[01])"
_YEAR = r"((?:19|20)\d{2})"
_FULL_DATES = (
    re.compile(rf"(?<!\d){_YEAR}{_MONTH}{_DAY}(?!\d)"),
    re.compile(rf"(?<!\d){_YEAR}([-_./ ])\d{{1,2}}\2\d{{1,2}}(?!\d)"),
    re.compile(rf"(?<!\d){_YEAR}年"),
)
_SHORT_DATE = re.compile(rf"^(\d{{2}}){_MONTH}{_DAY}(?!\d)")
_REIWA = re.compile(r"令和(\d{1,2}|元)|(?<![A-Za-z])R(\d{1,2})年")
_FOLDER_YEAR = re.compile(rf"(?<!\d){_YEAR}(?!\d)")
# "ACL2023" names the paper's venue and "2005.14165" is an arXiv number.
_LOOSE_YEAR = re.compile(rf"(?<![\dA-Za-z.]){_YEAR}(?!\d|\.\d)")


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _name(words: str) -> str | None:
    words = re.sub(r"(?:氏|さん|くん)$", "", words.strip(" :.-"))
    compact = words.replace(" ", "")
    if _NOT_A_NAME.search(compact):
        return None
    if _CJK_NAME.fullmatch(compact):
        return compact
    return words if _LATIN_NAME.fullmatch(words) else None


@lru_cache(maxsize=4096)
def creator_names(candidate: str) -> tuple[str, ...]:
    """Split "愛媛大学 山田 太郎 (M1)、鈴木花子" into names without extras."""
    text = re.sub(r"\([^()]*\)", " ", _normalize(candidate))
    names: list[str] = []
    for part in _BETWEEN_NAMES.split(text):
        part = " ".join(re.sub(r"\S*\d\S*", " ", _AFFILIATION.sub(" ", part)).split())
        words = part.split()
        # Several full names in a row, not one family name and one given name.
        separate = len(words) > 1 and all(
            len(word) >= 3 and _CJK_NAME.fullmatch(word) for word in words
        )
        for value in words if separate else [part]:
            name = _name(value)
            if name and name not in names:
                names.append(name)
    return tuple(names[:10])


def _plausible(year: int) -> int | None:
    return year if 1990 <= year <= date.today().year + 1 else None


@lru_cache(maxsize=4096)
def infer_presentation_year(filename: str, folders: tuple[str, ...]) -> int | None:
    """Prefer a date in the file name, then a folder such as "2025年度"."""
    stem = _normalize(re.sub(r"\.(?:pdf|pptx)$", "", filename, flags=re.IGNORECASE))
    for pattern in _FULL_DATES:
        if match := pattern.search(stem):
            if year := _plausible(int(match.group(1))):
                return year
    if match := _SHORT_DATE.match(stem):
        if year := _plausible(2000 + int(match.group(1))):
            return year
    for folder in reversed(folders):
        name = _normalize(folder)
        for pattern in (*_FULL_DATES, _FOLDER_YEAR):
            if match := pattern.search(name):
                if year := _plausible(int(match.group(1))):
                    return year
        if match := _REIWA.search(name):
            number = match.group(1) or match.group(2)
            if year := _plausible(2018 + (1 if number == "元" else int(number))):
                return year
    if match := _LOOSE_YEAR.search(stem):
        return _plausible(int(match.group(1)))
    return None


@lru_cache(maxsize=4096)
def infer_category(folders: tuple[str, ...]) -> str | None:
    """Use the closest folder that says what kind of presentation it holds."""
    for folder in reversed(folders):
        name = _normalize(folder).casefold()
        if _READING_FOLDER.search(name):
            return "paper_reading"
        if _PRESENTATION_FOLDER.search(name):
            return "research_presentation"
    return None
