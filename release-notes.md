# Release Notes -- v0.109.0

> Released: 2026-12-28

A diary index is now smaller and builds faster. A build writes vectors for
the diary's passages only, which are the only vectors DiaryKG's search has
ever read.

## What changed

**A build embeds chunks only.** A build used to write a vector for every
document, topic, entity and keyword as well as every passage. DiaryKG's
search ranks passages only, so the other vectors were stored and never read.
On the Pepys diary the vector store went from 100 MB to 41 MB and the build
from 60 s to 45 s. `diarykg query` and `diarykg pack`, and the same tools on
the MCP server, return the same results as before: 47 test questions gave an
identical top ten from the old store and the new one.

Code that opens a `.diarykg` store with `DocKG.query` and no kind filter is
affected. It can no longer start from a topic, entity or keyword, so it
starts from passages only and returns different results.

## Upgrading

Upgrade with `uv tool upgrade diary-kg` or `pip install -U diary-kg`. It
installs `doc-kg` 0.34.0 or later. An existing index keeps working as it is.
Rebuild it to get the smaller store.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
