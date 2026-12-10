# Release Notes -- v0.103.0

> Released: 2026-12-10

DiaryKG 0.103.0 keeps the kg_utils contract, so kg-rag can serve a diary
through its generic adapter, and `DiaryKG` can share an embedding model the
caller already holds. The old result keys stay.

## What changed

**`query()` and `pack()` return a `NodeList`.** Both still return a list of
dicts; the list is now a `kg_utils.contract.NodeList`, whose `.nodes` is the
list itself. Each result gains `id`, `kind`, `name`, `module_path` and
`relevance` beside the old keys. `query()` results also gain `docstring`,
and `pack()` results a `snippet` with no line span. `relevance.semantic` is
`score`, the fused dense and lexical score. Both methods take `min_score`,
which drops results scoring below it.

**`DiaryKG` takes `embedder=`.** Given a `kg_utils.embedder.Embedder`, it
embeds queries with it and loads no model of its own. Without one, nothing
changes.

**Docs.** The README's Python API section describes the new keys and
parameters, and its dependency list gives the current floors.

**Dependencies.** DiaryKG requires kgmodule-utils 0.35.0 and caps
sentence-transformers below 6, as kgmodule-utils does. The lock moves
doc-kg from 0.30.0 to 0.31.0; its floor stays at 0.29.0.

## Upgrading

No rebuild is needed; diaries built by 0.102.0 are read as they are.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
