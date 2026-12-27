<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Flux-Frontiers/diary_kg/main/assets/logos/diarykg_banner.png">
    <img src="https://raw.githubusercontent.com/Flux-Frontiers/diary_kg/main/assets/logos/diarykg_banner_paper.png" alt="DiaryKG" width="720"/>
  </picture>
</p>

[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![License: Elastic-2.0](https://img.shields.io/badge/License-Elastic%202.0-blue.svg)](https://www.elastic.co/licensing/elastic-license)
[![Version](https://img.shields.io/badge/version-0.108.1-blue.svg)](https://github.com/Flux-Frontiers/diary_kg/releases)
[![CI](https://github.com/Flux-Frontiers/diary_kg/actions/workflows/ci.yml/badge.svg)](https://github.com/Flux-Frontiers/diary_kg/actions/workflows/ci.yml)
[![Poetry](https://img.shields.io/endpoint?url=https://python-poetry.org/badge/v0.json)](https://python-poetry.org/)
[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.19865197-blue.svg)](https://doi.org/10.5281/zenodo.19865197)

**DiaryKG** — A deterministic knowledge graph for diaries and journals with semantic indexing and source-grounded snippet packing.

*Author: Eric G. Suchanek, PhD — Flux-Frontiers, Liberty TWP, OH*

---

## Overview

DiaryKG ingests a plain-text diary, or a folder of dated Markdown files, and produces a hybrid SQLite + sqlite-vec knowledge graph that supports natural-language querying, source-grounded snippet packs for LLM context, temporal analysis, and topic/context classification.

It was built around the **Samuel Pepys diary** (1660–1669, 7,282 entries) but is general-purpose — any structured plain-text diary or dated Markdown journal is supported.

The system is organized as two cooperating Python packages:

- **`diary_transformer`** — spaCy NLP enrichment, topic classification, sentence-group chunking, diversity sampling. Turns a raw diary text file into one Markdown chunk-file per entry, with full provenance metadata.
- **`diary_kg`** — orchestrates the chunking pipeline, builds the DocKG-backed SQLite graph + sqlite-vec vector index over the chunked corpus, and exposes the query / pack / analyze / snapshot APIs and an MCP server.

### Architecture

```
Plain-text diary
       │
       ▼
DiaryTransformer          spaCy NLP enrichment, topic classification,
  (diary_transformer)     sentence-group chunking, diversity sampling
       │
       ▼
Corpus (.md files)        one file per chunk, full provenance metadata
  .diarykg/corpus/
       │
       ├──▶ DocKG build   SQLite graph + sqlite-vec vector index
       │     (doc-kg)     BAAI/bge-small-en-v1.5 (384-d, normalized)
       │
       └──▶ DiaryKG APIs  query(), pack(), analyze(), snapshot_save()
```

### Storage layout

```
.diarykg/
  config.json         build parameters
  corpus/             one .md chunk file per diary entry
  graph.sqlite        SQLite knowledge graph (DocKG)
  vectors.sqlite      sqlite-vec vector index (384-d, exact search)
  snapshots/          point-in-time metrics snapshots
```

---

## Quick Start

```bash
# Install the diarykg command, with the spaCy model that `diarykg build` loads
uv tool install diary-kg --with "en-core-web-sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"

# Build from a text diary of `TIMESTAMP | TYPE | CATEGORY | CONTENT` lines,
# or from a folder of dated Markdown files (creates .diarykg/ in the current dir)
diarykg build --source path/to/diary.txt

# Query the corpus
diarykg query "office work and the navy board"

# Pack snippets for an LLM context window
diarykg pack "Pepys at the theatre" --output context.md

# Start the MCP server (stdio transport for Claude Code / Cline / etc.)
diarykg mcp --repo .
```

`diarykg` is a tool: install it once and run it from any diary project. The
Claude Code plugin runs that copy. To import DiaryKG as a library instead,
use `pip install diary-kg`; see [Installation](#installation).

---

## Installation

### Global tool (recommended)

```bash
uv tool install diary-kg --with "en-core-web-sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
```

`diarykg build` loads the spaCy model `en_core_web_sm`. The model is not a
dependency of `diary-kg`, so `--with` adds its wheel to the tool's
environment. If the tool is already installed without the model, run the
command again. Queries, `diarykg entries` and the MCP server do not load the
model.

To add an extra, name it in the same command, for example
`"diary-kg[viz3d]"` in place of `diary-kg`:

| Extra | Installs |
|---|---|
| `viz` | Plotly, PyVis and Streamlit. No `diarykg` command uses them yet. |
| `viz3d` | PyVista, PyQt5 and the other packages that `diary_kg.scene` needs to compose a diary into a 3-D scene. These are large. |

### Library use

```bash
# Core runtime (CLI + MCP server + graph engine), then the spaCy model
pip install diary-kg
python -m spacy download en_core_web_sm

# Cross-KG siblings are installed manually — never imported by diary_kg,
# and declaring them here made every lock reconcile their transformers pins.
pip install pycode-kg

# Every user-facing feature (dev tooling is a Poetry group, not an extra)
pip install "diary-kg[viz,viz3d]"
```

### Poetry project

```bash
poetry add diary-kg
poetry add "diary-kg[viz]"
```

### Local development

```bash
git clone https://github.com/Flux-Frontiers/diary_kg.git
cd diary_kg
poetry install --with dev
poetry run pytest
```

---

## CLI Reference

The `diarykg` console script is the entry point; the MCP server is its `mcp` subcommand. The older `diarykg-mcp` script is the same command, kept for configs that name it.

| Command | Purpose |
|---|---|
| `diarykg build` | Full pipeline: ingest diary → chunk → index into SQLite + sqlite-vec |
| `diarykg reindex` | Rebuild the sqlite-vec + SQLite index from the existing corpus (skips ingest) |
| `diarykg query <QUERY>` | Hybrid semantic + graph search; returns ranked hits |
| `diarykg pack <QUERY>` | Source-grounded Markdown snippet pack for LLM context |
| `diarykg entries` | List every entry of a period in date order, with its headings |
| `diarykg analyze` | Generate a Markdown analysis report for the corpus |
| `diarykg status` | KG health check and build metadata, without loading the full DB |
| `diarykg snapshot save` | Capture point-in-time corpus metrics |
| `diarykg snapshot list / show / diff / prune` | Inspect and prune snapshots |
| `diarykg install-hooks` | Install the DiaryKG pre-commit git hook |
| `diarykg mcp` | Run the MCP server (stdio or streamable-HTTP transport); `--manifest` prints its tools |

Every command accepts a `ROOT` positional argument (default: current directory) pointing at the project that contains `.diarykg/`. Run `diarykg <command> --help` for the full option list.

### Build

```bash
# First build — --source is required
diarykg build --source pepys/pepys_enriched_full.txt

# Rebuild without the wipe: reuses the chunk cache unless the source is newer
diarykg build --source pepys/pepys_enriched_full.txt --update

# Configure chunking
diarykg build --source diary.txt --chunking semantic --chunk-size 800

# Sample instead of indexing everything: keep at most 5 chunks per entry.
# A cap drops the rest of each longer entry; the default, 0, keeps all of it.
diarykg build --source diary.txt --max-chunks 5

# Capture a snapshot immediately after the build
diarykg build --source diary.txt --snapshot
```

A source with no diary entries stops the build with an error and leaves the existing index in place.

Chunking strategies: `sentence_group` (default), `semantic`, `hybrid`. Custom topic catalogs can be supplied with `--topics-file path/to/topics.yaml`; the path is remembered in `.diarykg/config.json` for later builds.

#### Markdown journals

`--source` also takes a folder of Markdown files:

```bash
diarykg build --source journal --topics-file journal/topics.yaml
```

- **Dates.** A file is dated by a `YYYY-MM-DD` at the start of its name (`2026-12-11.md`, `2026-04-14_week.md`), or by `date:` in its YAML frontmatter. Files with neither, such as a README, are skipped and listed. A file named `YYYY-MM-DD_week.md` covers the seven days from its date; any other file covers one day.
- **Entries.** Each level 1 or 2 section is one entry, and results cite the file it came from.
- **Chunks.** Text breaks between paragraphs, list items, table rows and lines of code. Every chunk opens with its section heading, and every chunk is kept. `--chunking` and `--max-chunks` apply to plain-text diaries only.
- **Topics.** Only the topics file is used. A section that matches none of its keywords has no topics.

### Query and pack

```bash
# Top-k semantic hits as a rich-formatted table
diarykg query "Navy affairs" -k 12

# Same query as JSON for downstream tooling
diarykg query "Navy affairs" --json

# Markdown snippet pack ready to paste into an LLM
diarykg pack "Pepys wife Elizabeth" --output context.md

# Search only September 1666
diarykg query "the fire" --from 1666-09 --to 1666-09
```

### Dates

`diarykg entries` lists what the diary holds for a period. Nothing is ranked or left out, and no model is loaded:

```bash
diarykg entries --from 2026-10 --to 2026-10
```

A folder of Markdown files gives one item per file, with its title, opening lines and section headings. A text diary gives one item per day, with its opening lines.

To search for a subject inside a period, give `query` or `pack` the same two options. The dates apply before the results are ranked, so `-k 12` returns the 12 best matches from that period.

- Write dates as `2026`, `2026-10` or `2026-10-06`. Names such as "October" are refused.
- Both ends are included, and each is as wide as it is written: `--to 2026-10` runs to October 31.
- Leave out either option for an open-ended period.

### Snapshots

Version is an option (`-v` / `--version`), not a positional argument; bare positionals are treated as `ROOT`.

```bash
# Capture a snapshot at the current corpus state
diarykg snapshot save -v 0.92.2

# With a label
diarykg snapshot save -v 0.92.2 -l "after backfilling 1667 entries"

# List, inspect, compare
diarykg snapshot list
diarykg snapshot show <key>
diarykg snapshot diff <key_a> <key_b>

# Prune snapshots that carry no new metric information
diarykg snapshot prune --dry-run
```

Snapshots are keyed by git tree hash and capture chunk/entry/node/edge counts, temporal span, topic/context distributions, and deltas vs. the previous and baseline snapshots.

### Reindex

Use after changing the embedding model or fixing an index bug, when the corpus `.md` chunk files are already up-to-date. It skips the `SIMILAR_TO` pass, which is slow on a large single-author diary, so the graph has no `SIMILAR_TO` edges until the next `diarykg build`.

```bash
diarykg reindex
```

---

## MCP Server

DiaryKG's MCP server is built on the fleet's shared base, `kg_utils.mcp`, and
serves the fleet's five canonical tools, under the same names as every other KG
server, and `entries`.

| Tool | Returns | Description |
|---|---|---|
| `stats()` | JSON | Combined corpus metadata (`info()`) and KG stats (`stats()`): chunk/entry counts, temporal span, topic/context distributions, node/edge counts. |
| `query(q, k, hop, max_nodes, rels, date_from, date_to)` | JSON | Hybrid dense + keyword search over diary entries: `{"query", "hits"}`, each hit with `node_id`, `score`, `summary`, `source_file`, `timestamp`, `category`, `context`, `hop`, `via_seed`. `hop` defaults to 0 (the matching entries alone); `hop=1` brings each one's graph neighbourhood after them. `date_from` and `date_to` limit the search to a period. |
| `pack(q, k, hop, max_nodes, rels, date_from, date_to)` | Markdown | The matching entries' text as dated, sourced Markdown sections, ready for an LLM context window. |
| `get_node(node_id)` | JSON | One node of the diary graph. |
| `neighbors(node_id, rels, direction, limit)` | JSON | The edges touching one node and the nodes at their other ends: the chunks beside it in the same corpus file (`NEXT`), its topics, similar entries. |
| `entries(date_from, date_to, limit)` | JSON | Every entry of a period in date order: `{"total", "entries"}`, each with `timestamp`, `source_file`, `title`, `opening`, `sections`, `chunks` and `metadata`. At most `limit` are returned (default 100); `total` counts them all. |

`stats`, `get_node`, `neighbors` and `entries` read the graph only and never load the
embedding model. `diarykg mcp --manifest` prints the tool list as JSON without
opening the graph.

### Run the server

```bash
# Stdio transport (default — for Claude Code / Cline / Claude Desktop / Kilo Code)
diarykg mcp --repo /path/to/diary_project

# Streamable HTTP
diarykg mcp --repo /path/to/diary_project --transport streamable-http --port 8000
```

The standard flags are `--repo`, `--db`, `--vectors`, `--model`, `--transport`,
`--host`, `--port` and `--manifest`; `--db` and `--vectors` default to the
project's `.diarykg/` files. The diary's source file is read from
`.diarykg/config.json`, so serving takes no `--source`.

### Claude Code plugin

In Claude Code, install the `diarykg` plugin instead of editing `.mcp.json`.
It brings the server and the DiaryKG skill. It runs the globally installed
`diarykg` (see [Installation](#installation)) and never installs Python:

```
/plugin marketplace add Flux-Frontiers/KGRAG
/plugin install diarykg@flux-frontiers
```

Turn on auto-update for the `flux-frontiers` marketplace in `/plugin` to get
each release.

The plugin starts the server for the project that Claude Code has open, so
build the diary with that directory as `ROOT`. In a project with no built
diary (`.diarykg/graph.sqlite`), the server creates no files and each tool call
returns an error, unless `DIARYKG_REPO` names a project to use instead. Under the plugin, each tool is named
`mcp__plugin_diarykg_diarykg__<tool>`, for example
`mcp__plugin_diarykg_diarykg__entries`, and the skill is `diarykg:diarykg`.
Every tool and its parameters are listed in
[plugin/skills/diarykg/references/tools.md](plugin/skills/diarykg/references/tools.md),
which is generated from the server. Remove any `diarykg` entry from the
project's `.mcp.json`, or Claude Code starts the server twice.

The same plugin installs in Codex, where it forwards `DIARYKG_REPO`,
`KG_EMBED_DEVICE` and `KGRAG_MODEL_DIR` from your environment:

```bash
codex plugin marketplace add Flux-Frontiers/KGRAG
codex plugin add diarykg@flux-frontiers
```

To regenerate the plugin's files after changing a tool, run
`diarykg mcp --write-plugin plugin` from the repo root;
`tests/test_plugin.py` fails until you do.

### Other MCP clients

Other MCP clients use a JSON config file. Example `.mcp.json` for Kilo Code,
or for Claude Code without the plugin:

```json
{
  "mcpServers": {
    "diarykg": {
      "command": "diarykg",
      "args": ["mcp", "--repo", "/absolute/path/to/diary_project"]
    }
  }
}
```

---

## Python API

```python
from diary_kg import DiaryKG

# First build
kg = DiaryKG("/path/to/project", source_file="pepys_diary.txt")
kg.build()

# Subsequent runs only need the project root
kg = DiaryKG("/path/to/project")

# Hybrid semantic + graph search
hits = kg.query("what did Pepys think of the theatre?", k=12)

# Drop results scoring below 0.6
hits = kg.query("what did Pepys think of the theatre?", k=12, min_score=0.6)

# Source-grounded snippet pack (list of dicts with content, metadata)
snippets = kg.pack("Navy corruption", k=8)

# Search inside a period, or list everything in it
hits = kg.query("the fire", date_from="1666-09", date_to="1666-09")
september = kg.entries("1666-09", "1666-09")

# Corpus metadata + KG stats
info = kg.info()        # chunk_count, entry_count, temporal_span, topic/context distributions
stats = kg.stats()      # {"kind", "nodes": {"total", "by_kind"}, "edges": {"total", "by_rel"}}

# Markdown analysis report
report = kg.analyze()

# Snapshots
kg.snapshot_save(version="0.92.2", label="release")
kg.snapshot_list()
kg.snapshot_show(key)
kg.snapshot_diff(key_a, key_b)
```

The package exports the primary class and its default model:

```python
from diary_kg import DiaryKG, DEFAULT_MODEL
```

`query()` and `pack()` return a list of dicts. The list is a
`kg_utils.contract.NodeList`, so `hits.nodes` is the list itself. Beside
`score`, `source_file`, `timestamp` and `summary` (`content` in a pack),
each result carries the keys the kg_utils contract names:

| Key | Value |
|---|---|
| `id`, `kind` | The node id and its kind |
| `name` | The entry's timestamp, else the source file |
| `module_path` | The source file |
| `docstring` | The summary (`query()` only) |
| `relevance` | `semantic` is `score`, the fused dense and lexical score on the cosine scale; `score` is that divided by the best result's |
| `snippet` | `path`, `text`, `start` and `end` (`pack()` only) |

Both methods take `min_score`, which drops results scoring below it.
`pack()` also takes `context` and ignores it: a snippet names the diary's
source file, where the entry's lines are not recorded, so `start` and `end`
are `None`.

To share one loaded model between several KGs, pass `embedder=`. `DiaryKG`
then embeds queries with it and loads no model of its own:

```python
from kg_utils.embedder import get_embedder

embedder = get_embedder()               # BAAI/bge-small-en-v1.5
kg = DiaryKG("/path/to/project", embedder=embedder)
```

Pass an embedder for the model the diary was built with. Without
`embedder=`, `DiaryKG` loads its model on the first query.

---

## Embedding Model

| Use | Model | Dims | Notes |
|---|---|---|---|
| Knowledge graph build | `BAAI/bge-small-en-v1.5` | 384 | Fast, general-text, L2-normalized |
| Multipass pipeline | `BAAI/bge-small-en-v1.5` | 384 | Same model stack-wide; loaded via `kg_utils.embedder.load_sentence_transformer()` |

Model loading is handled by `kg_utils.embedder.load_sentence_transformer()`, which enforces `local_files_only=True` when a cached copy exists — preventing spurious HuggingFace HEAD requests in offline or air-gapped environments.

---

## Project Structure

```
diary_kg/
├── src/
│   ├── diary_kg/                 DiaryKG package
│   │   ├── kg.py                 DiaryKG class (build, query, pack, analyze, snapshots)
│   │   ├── cli.py                Click CLI — `diarykg` console script
│   │   ├── mcp_server.py         MCP server — `diarykg mcp`
│   │   └── snapshots.py          DiarySnapshotManager
│   └── diary_transformer/        Chunking + NLP pipeline
│       ├── transformer.py        DiaryTransformer orchestrator
│       ├── chunker.py            sentence_group / semantic / hybrid chunkers
│       ├── classifier.py         Topic + context classification
│       ├── parser.py             Diary file parser
│       ├── topic_classifier.py   Hybrid keyword / K-means classifier
│       └── topics.yaml           Default topic catalog
├── pepys/                        Sample Pepys diary corpus
├── docs/                         Technical articles and disclosures
├── benchmarks/                   Embedding model benchmarks
├── analysis/                     Versioned analysis reports
├── tests/                        Pytest suite
└── scripts/                      Wiki generator, embedder benchmarks
```

---

## Dependencies

- `doc-kg >= 0.31.1` -- hybrid semantic + structural document knowledge graph
- `kgmodule-utils[mcp] >= 0.37.0` -- shared embedding, model cache, and snapshot utilities
- `spacy ≥ 3.8` with `en_core_web_sm` model
- `sentence-transformers ≥ 5.4.1`, below 6
- `transformers ≥ 4.57`
- `mcp ≥ 1.0` — Model Context Protocol SDK
- `rich ≥ 14.3` — terminal output and progress bars

Optional extras (`viz`, `viz3d`) are documented in [pyproject.toml](pyproject.toml). Dev tooling is a Poetry group, not an extra: `poetry install --with dev`.

---

## Development

```bash
# Install with dev tools (a Poetry group, so pip cannot install it)
poetry install --with dev

# Run the test suite
pytest                          # uses pytest.ini (testpaths = tests/)
pytest -m "not slow"            # skip slow tests
pytest --cov=diary_kg           # with coverage

# Lint and format
ruff check src tests
ruff format src tests
mypy src/

# Pre-commit (runs ruff, mypy, pytest, detect-secrets, pylint)
pre-commit run --all-files
```

The repo ships an optional pre-commit git hook that rebuilds PyCodeKG and DocKG indices from staged content, captures metrics snapshots keyed by git tree hash, and stages `.pycodekg/snapshots/` and `.dockg/snapshots/` atomically before the standard pre-commit framework checks run. Install it with:

```bash
diarykg install-hooks --repo .
# Skip per-commit with: DIARYKG_SKIP_SNAPSHOT=1 git commit ...
```

---

## Example Corpus: corpus_pepys

[**corpus_pepys**](https://github.com/Flux-Frontiers/corpus_pepys) is the
reference implementation — the complete diary of Samuel Pepys (1660–1669)
packaged as a self-contained Docker image with a KGRAG query API and a
Pepys-specific Streamlit chat UI.

```bash
git clone https://github.com/Flux-Frontiers/corpus_pepys
cd corpus_pepys
make build-index   # build DiaryKG from the included corpus (~3 min)
make build-image   # bake index into Docker image
make run           # KGRAG API on http://localhost:8000
make chat          # Streamlit chat UI on http://localhost:8501
```

Query with curl:

```bash
curl -s -X POST http://localhost:8000/runsync \
  -H "Content-Type: application/json" \
  -d '{"input":{"query":"Great Fire of London","corpus":"pepys","k":5}}' | jq .
```

The repo includes 3,355 parsed diary entries, 7,282 NLP-enriched chunks,
topic configs, processing scripts, and the full technical write-ups from
[docs/](docs/). It is the canonical example of how to stand up a DiaryKG
corpus as a portable, air-gapped Docker service.

---

## Brand & Logo

The DiaryKG mark is the nib, an Art Techno drawing made by
`scripts/build_logo.py`. The Art Techno style rules and palette are in
[`docs/STYLE.md`](https://github.com/Flux-Frontiers/art_techno/blob/main/docs/STYLE.md)
in the Art Techno repository.

---

## License

Elastic License 2.0 — see [LICENSE](LICENSE) and the [Elastic License page](https://www.elastic.co/licensing/elastic-license).

## Citation

If you use DiaryKG in academic work, please cite via the metadata in [CITATION.cff](CITATION.cff).
