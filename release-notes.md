# Release Notes -- v0.108.1

> Released: 2026-12-27

A search limited to a period no longer loses its keyword matches when the
exact phrase you typed occurs only outside that period.

## What changed

**The dates now apply before the keyword search.** Keyword search looks for
your exact phrase first, and tries its words one by one only if the phrase is
not found. It used to run over the whole diary, and the results were cut to
the dates afterward. If the phrase occurred only outside the dates, the words
were never tried, and no entry in the period matched by keyword. Now only
entries in the period count. On a journal of 3,803 passages, a phrase searched
in a window of 380 went from no keyword matches to 36.

This affects `diarykg query` and `diarykg pack` with `--from` or `--to`, and
the same two tools on the MCP server. A search without dates is unchanged.

## Upgrading

Upgrade with `uv tool upgrade diary-kg` or `pip install -U diary-kg`. It
installs `doc-kg` 0.33.0 or later. No index needs a rebuild.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
