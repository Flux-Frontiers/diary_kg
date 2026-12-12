# Release Notes -- v0.104.0

> Released: 2026-12-12

DiaryKG 0.104.0 builds from a folder of dated Markdown files, so a journal
kept one file per day can be searched by question and by date without first
converting it to the one-line-per-entry text format.

## What changed

**Markdown journals.** `diarykg build --source` takes a folder. A file is
dated by a `YYYY-MM-DD` at the start of its name, or by `date:` in its
frontmatter; undated files are skipped and named. Each level 1 or 2 section
is one entry. Every chunk opens with its section heading, and every search
result cites the file it came from. Text diaries build exactly as before.

**The topics file is remembered.** The path given to `--topics-file` is
stored in `.diarykg/config.json`, and later builds use it without being told
again.

**Topic keywords with punctuation match.** A keyword such as
`self-reflection` or `doc_kg` in a topics file could never match. It does
now.

**Dependencies.** The floors are unchanged: kgmodule-utils 0.35.0 and doc-kg
0.29.0. The full test suite passes on those exact versions. The lock moves
kgmodule-utils to 0.36.0.

## Upgrading

Existing diaries are read as they are. Rebuild one only if its topics file
has keywords with punctuation in them.

Do not point an older version at a folder of Markdown files: 0.103.0 deletes
the existing index and then fails.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
