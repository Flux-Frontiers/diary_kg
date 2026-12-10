# Release Notes -- v0.102.0

> Released: 2026-12-09

DiaryKG 0.102.0 removes its own copy of the KGRAG adapter, `diary_kg.module`,
along with `diary_kg.primitives`, its private copy of kg-rag's result and
registry types. kg-rag federates DiaryKG through its own adapter and never
used either.

## What changed

**`diary_kg.module` and `diary_kg.primitives` are gone.** This removes
`DiaryKGAdapter`, `DiaryQueryResult` and `DiarySnippetPack`, and the
top-level re-exports `CrossHit`, `CrossSnippet`, `KGEntry` and `KGKind`.
`from diary_kg import ...` now offers `DiaryKG` and `DEFAULT_MODEL`.

**Dependencies.** The lock carries filelock 4.4.2, which clears 30 Dependabot
alerts, and kgmodule-utils 0.34.0, which keeps sentence-transformers below 6.

## Upgrading

Code that imported the KGRAG types from `diary_kg` should import them from
`kg_rag.primitives`. DiaryKG itself, the CLI, the MCP server and KGRAG
federation are unchanged; no rebuild is needed.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
