# Release Notes -- v0.108.0

> Released: 2026-12-26

This release stops `diarykg build` from replacing a good index with an empty
one, and makes `--update` pick up changes to a text diary. The `diarykg` plugin
now installs in Codex as well as Claude Code.

## What changed

**A bad source no longer costs you the index.** Pointing `diarykg build` at a
text file with no diary entries used to delete the existing index, write an
empty one and report success. The build now checks the source first, stops with
an error and leaves the index as it was. Source diaries were never affected.

**`--update` follows the source.** An update reused its chunk cache even after
the diary changed, so new and edited entries were missed without a warning, and
deleted entries stayed searchable. It now rereads a source that is newer than
the cache and removes chunks of deleted entries. An update that samples the
diary with `--batch-size` still adds to what is already there.

**Codex support.** The plugin carries the files Codex needs, with the same
server, tools and skill. The README has the install commands.

**Smaller changes.** Chunk files are numbered so that a long entry is indexed in
reading order. Date ranges use the check shared by the other knowledge graph
packages, which changes only the wording of one error. The documentation now
says that `NEXT` links chunks of one corpus file, that `reindex` adds no
similarity edges, and that the MCP server starts in a project with no index.

## Upgrading

No migration is needed, and existing indexes keep working. Rebuild a text diary
with `diarykg build` if you have relied on `--update`, or to get the new chunk
order. Chunk IDs contain the file name, so they change on a rebuild. A script
that expects success from a build with no entries will now see exit code 1.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
