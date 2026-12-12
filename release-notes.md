# Release Notes -- v0.105.0

> Released: 2026-12-12

DiaryKG 0.105.0 makes dates part of a question. It can list everything a diary
holds for a period, and search inside one.

## What changed

**List a period.** `diarykg entries --from 2026-10 --to 2026-10` lists every
entry in October in date order, with its title, opening lines and section
headings. Nothing is ranked or left out, and no model is loaded. The same
listing is `DiaryKG.entries()` in Python and an `entries` tool on the MCP
server.

**Search a period.** `query` and `pack` take `--from` and `--to`, or
`date_from` and `date_to` in Python and MCP. The dates apply before the
results are ranked, so `-k 12` returns the 12 best matches from that period.
Write dates as `2026`, `2026-10` or `2026-10-06`. Both ends are included.

**Better results without dates.** The vector search used to spend most of its
candidates on topic, keyword and entity nodes, which were then dropped. It now
compares the question with the diary's passages only. Results and scores may
change for any search without dates.

**Week files cover the week.** A Markdown file named `YYYY-MM-DD_week.md`
covers the seven days from its date. It counted as its first day only.

**Large result counts work.** `query` and `pack` failed when `k` was above
273.

**Dependencies.** The doc-kg floor moves from 0.29.0 to 0.30.0, the first
version that keeps a passage's heading apart from its text. The
kgmodule-utils floor stays at 0.35.0. The full test suite passes on those
exact versions and on the lock, which has doc-kg 0.31.0 and kgmodule-utils
0.36.0.

## Upgrading

Existing indexes work as they are. Rebuild one if it was built with doc-kg
older than 0.30.0, so that `entries` can show its headings, or if it has week
files and you read their dates with `get_node`.

If a script relies on a fixed score threshold, check it again: scores of
searches without dates have changed.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
