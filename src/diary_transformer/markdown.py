"""markdown.py — Reader for a folder of dated Markdown journal files.

Each file is one day (or one dated period) and each of its sections is one
diary entry. A file is dated by a ``YYYY-MM-DD`` at the start of its name, or
else by ``date:`` in its YAML frontmatter; a file with neither, such as a
README, is skipped and named.

Sections are the level 1 and 2 headings. Text under the file's first ``#``
title, before any other heading, is an entry of its own. Deeper headings stay
inside their section and become part of the heading its chunks repeat.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import yaml

from .models import DiaryEntry

#: ``DiaryEntry.original_type`` of an entry read from a Markdown journal.
MARKDOWN = "markdown"

_FILE_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?!\d)")
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_LIST_ITEM = re.compile(r"^([-*+]|\d+[.)])\s+")
_TABLE_RULE = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*$")


def _lines_outside_fences(text: str) -> list[tuple[str, bool]]:
    """Return each line with whether it is ordinary text, not fenced code.

    :param text: Markdown text.
    :return: ``(line, is_text)`` pairs; a fence's own lines are not text.
    """
    out: list[tuple[str, bool]] = []
    fence = ""
    for line in text.splitlines():
        mark = _FENCE.match(line)
        if mark and not fence:
            fence = mark.group(1)
            out.append((line, False))
        elif fence:
            if mark and mark.group(1) == fence:
                fence = ""
            out.append((line, False))
        else:
            out.append((line, True))
    return out


def _file_date(path: Path, frontmatter: str) -> datetime | None:
    """Return the date of a journal file, or ``None`` if it has none.

    :param path: The file.
    :param frontmatter: Its YAML frontmatter, possibly empty.
    """
    named = _FILE_DATE.match(path.name)
    try:
        value = named.group(1) if named else (yaml.safe_load(frontmatter) or {}).get("date")
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
    except (ValueError, AttributeError, yaml.YAMLError):
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return datetime(value.year, value.month, value.day) if isinstance(value, date) else None


def _sections(text: str, default_title: str) -> list[tuple[str, str]]:
    """Split a file at its level 1 and 2 headings.

    :param text: Markdown text without frontmatter.
    :param default_title: Heading for text that comes before any heading.
    :return: ``(heading, body)`` pairs, leaving out sections with no body.
    """
    found: list[tuple[str, list[str]]] = [(default_title, [])]
    for line, is_text in _lines_outside_fences(text):
        heading = _HEADING.match(line) if is_text else None
        if heading and len(heading.group(1)) <= 2:
            found.append((heading.group(2), []))
        else:
            found[-1][1].append(line)
    joined = [(title, "\n".join(body).strip("\n")) for title, body in found]
    return [(title, body) for title, body in joined if body.strip()]


def dated_files(folder: str | Path) -> tuple[list[tuple[datetime, Path, str]], list[str]]:
    """Find a journal folder's dated files, oldest first.

    Subfolders are read too; dot-folders are not.

    :param folder: The journal folder.
    :return: ``(date, path inside the folder, text without frontmatter)`` per
        dated file, and the paths of the Markdown files that have no date.
    """
    root = Path(folder)
    dated: list[tuple[datetime, Path, str]] = []
    undated: list[str] = []
    for path in sorted(root.rglob("*.md")):
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        text = path.read_text(encoding="utf-8")
        front = _FRONTMATTER.match(text)
        when = _file_date(path, front.group(1) if front else "")
        if when is None:
            undated.append(str(rel))
        else:
            dated.append((when, rel, text[front.end() :] if front else text))
    dated.sort(key=lambda d: d[:2])
    return dated, undated


def parse_markdown_journal(folder: str | Path, source_label: str = "") -> list[DiaryEntry]:
    """Read a folder of dated Markdown files into diary entries, oldest first.

    :param folder: The journal folder.
    :param source_label: The folder as written in provenance. Each entry's
        ``source_file`` is this plus the file's path inside the folder.
    :return: One entry per section. ``category`` holds the section's heading
        and ``content`` its Markdown, line breaks kept.
    """
    label = Path(source_label or Path(folder).name)
    dated, undated = dated_files(folder)
    if undated:
        print(f"Skipped {len(undated)} undated file(s): {', '.join(undated)}")
    return [
        DiaryEntry(
            timestamp=when,
            original_type=MARKDOWN,
            category=heading,
            content=body,
            source_file=(label / rel).as_posix(),
        )
        for when, rel, text in dated
        for heading, body in _sections(text, rel.stem)
    ]


def _blocks(body: str) -> list[tuple[str, str]]:
    """Split a section body into blocks, each with the subheading it is under.

    A block is a paragraph, a list item with its continuation lines, a table,
    or a fenced code block.

    :param body: Section Markdown.
    :return: ``(subheading, block)`` pairs; the subheading is ``""`` above the
        first one.
    """
    blocks: list[tuple[str, list[str]]] = []
    trail: list[tuple[int, str]] = []
    fresh = True
    was_text = True
    for line, is_text in _lines_outside_fences(body):
        heading = _HEADING.match(line) if is_text else None
        if heading:
            level = len(heading.group(1))
            trail = [t for t in trail if t[0] < level] + [(level, heading.group(2))]
            fresh = True
            continue
        if is_text and not line.strip():
            fresh = True
            was_text = True
            continue
        # An indented line after a blank still belongs to the list item above.
        in_item = bool(blocks) and _LIST_ITEM.match(blocks[-1][1][0]) and line[:1] in " \t"
        starts = (is_text and _LIST_ITEM.match(line)) or (is_text != was_text) or fresh
        if not blocks or (starts and not in_item) or blocks[-1][0] != _path(trail):
            blocks.append((_path(trail), [line]))
        else:
            blocks[-1][1].append(line)
        # A blank line inside fenced code does not end the block.
        fresh = False
        was_text = is_text
    return [(sub, "\n".join(lines)) for sub, lines in blocks]


def _path(trail: list[tuple[int, str]]) -> str:
    """Join nested subheadings into one line.

    :param trail: ``(level, text)`` pairs, outermost first.
    """
    return " > ".join(text for _, text in trail)


def _split_block(block: str, limit: int) -> list[str]:
    """Split a block longer than *limit* where it reads best.

    Tables split between rows and repeat their header; code splits between
    lines; prose splits between sentences. One row, line or sentence longer
    than *limit* is kept whole.

    :param block: The block's Markdown.
    :param limit: Target length in characters.
    """
    if len(block) <= limit:
        return [block]
    lines = block.split("\n")
    header = ""
    if len(lines) > 2 and "|" in lines[0] and _TABLE_RULE.match(lines[1]):
        header, parts, joint = "\n".join(lines[:2]) + "\n", lines[2:], "\n"
    elif _FENCE.match(lines[0]):
        parts, joint = lines, "\n"
    else:
        parts, joint = re.split(r"(?<=[.!?])\s+", block), " "
    pieces = [header + parts[0]]
    for part in parts[1:]:
        if len(pieces[-1]) + len(joint) + len(part) > limit:
            pieces.append(header + part)
        else:
            pieces[-1] += joint + part
    return pieces


def chunk_markdown(heading: str, body: str, limit: int) -> list[str]:
    """Split a section into chunks that each open with its heading.

    Blocks are packed together up to *limit* characters and never joined
    across a subheading.

    :param heading: The section heading.
    :param body: The section's Markdown.
    :param limit: Target chunk length in characters, the heading not counted.
    :return: The chunks, in reading order.
    """
    packed: list[tuple[str, str]] = []
    for sub, block in _blocks(body):
        for piece in _split_block(block, limit):
            if packed and packed[-1][0] == sub and len(packed[-1][1]) + len(piece) < limit:
                tight = _LIST_ITEM.match(piece) and _LIST_ITEM.match(packed[-1][1])
                packed[-1] = (sub, packed[-1][1] + ("\n" if tight else "\n\n") + piece)
            else:
                packed.append((sub, piece))
    return [f"{heading}{f' > {sub}' if sub else ''}\n\n{text}" for sub, text in packed]
