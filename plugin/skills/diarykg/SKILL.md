---
name: diarykg
description: Expert knowledge for installing, building, and querying DiaryKG (PyPI diary-kg, CLI diarykg) -- a knowledge graph over a diary or journal of dated entries, with date-aware search. Use this skill when the user asks what a diary or journal says, asks a date-range question such as "what happened in October", "what did I write last week" or "when did we decide X", wants every entry of a day, month or year listed, or wants a subject searched inside a period; when building or rebuilding the .diarykg index from a pipe-delimited text diary or a folder of dated Markdown files; when running the diarykg CLI (diarykg build, reindex, query, pack, entries, analyze, status, snapshot, install-hooks, mcp) or its --from and --to dates; when using the diarykg MCP tools (stats, query, pack, get_node, neighbors, entries); when registering a diary with KGRAG; or when troubleshooting DiaryKG errors such as a missing spaCy model, "not a date" or "DiaryKG is not built".
---

# DiaryKG Skill

DiaryKG builds a knowledge graph over a diary or journal: a corpus of dated
entries. It indexes the entries into SQLite and sqlite-vec under `.diarykg/`
and answers questions through the `diarykg` CLI, an MCP server, and the
`DiaryKG` Python class. Every chunk of text keeps the date of its entry, so
DiaryKG can list a period in full or search inside it.

Use DiaryKG when a question is about dated material:

- "What happened in October?" -> list the period with `entries`.
- "What did Pepys write about the fire in September 1666?" -> search inside
  the period with `pack` or `query` and two dates.
- "When was the garden bed built?" -> search the whole diary with `pack`.

> **Dates are ISO only:** `2026`, `2026-10` or `2026-10-06`. Before you call a
> tool, turn "October", "last month" or "yesterday" into explicit dates.

## What DiaryKG indexes

`diarykg build --source` takes one of two layouts.

**A text diary.** One `.txt` file with one entry per line:

```text
TIMESTAMP | TYPE | CATEGORY | CONTENT
1666-09-02T08:00 | raw | General | Jane called us up about three in the morning...
```

- `TIMESTAMP` is an ISO date or date and time. `TYPE` and `CATEGORY` can be
  any labels.
- Lines with fewer than four fields are skipped, so comment lines are safe.
  A line whose timestamp is not ISO is skipped with a warning. Content
  shorter than 10 characters is dropped.

**A Markdown journal.** A folder of `.md` files. Subfolders are read; folders
whose names start with a dot are not.

- A file is dated by a `YYYY-MM-DD` at the start of its name
  (`2026-10-06.md`), or else by `date:` in its YAML frontmatter. Files with
  neither, such as a README, are skipped and listed in the build output
  (`Skipped 1 undated file(s): README.md`).
- A file named `YYYY-MM-DD_week.md` covers the seven days from its date. Any
  other file covers one day.
- Each level 1 or 2 heading starts one entry. Text under the file's first
  `#` title, before any other heading, is an entry of its own. Deeper
  headings stay inside their section.
- Every chunk opens with its section heading, and results cite the Markdown
  file, such as `journal/2026-10-06.md`.

## Install

The DiaryKG plugin for Claude Code starts its MCP server from the globally
installed `diarykg` command, so install the package as a uv tool:

```bash
uv tool install diary-kg --with "en-core-web-sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
```

`diarykg build` loads the spaCy model `en_core_web_sm`. The model is not a
dependency of `diary-kg`, so `--with` adds its wheel to the tool's
environment. Searching, listing and serving do not load it. If the tool is
already installed without the model, run the same command again; uv adds the
model to the existing environment.

DiaryKG requires Python 3.12 or 3.13. The extras add packages only; no
`diarykg` command uses them today:

| Extra | Installs | Used by |
|---|---|---|
| `viz` | Plotly, PyVis, Streamlit | Nothing in the package yet |
| `viz3d` | PyVista, pyvistaqt, PyQt5, trame-vtk, param, markdown | `diary_kg.scene`, a Python module that composes a diary into a PyVista scene |

To request an extra, install `"diary-kg[viz3d]"` in place of `diary-kg`. For
library use in your own environment, install with pip:

```bash
pip install diary-kg
python -m spacy download en_core_web_sm
```

## Build and rebuild

```bash
# First build: --source is required and is relative to ROOT
diarykg build . --source pepys_diary.txt
diarykg build . --source journal --topics-file topics.yaml

# Later builds read the source and topics file from .diarykg/config.json
diarykg build .
```

The index lives in `.diarykg/` under ROOT. For a text diary, the build also
writes a chunk cache, `<source name>_chunks.pkl`, beside the source file.

```text
.diarykg/
  config.json      build recipe: source, chunking, topics file
  corpus/          generated chunk files, one .md per chunk
  graph.sqlite     the knowledge graph
  vectors.sqlite   the sqlite-vec index (BAAI/bge-small-en-v1.5, 384-d)
  snapshots/       metric snapshots
```

**A plain `diarykg build` is a full rebuild.** It deletes `corpus/`,
`graph.sqlite`, `vectors.sqlite` and the chunk cache, then builds them again.
`config.json`, `snapshots/` and your source are kept. The source, the topics
file and the NLP models are checked before anything is deleted, so a build
that stops on one of them, or on a source with no entries, leaves the old
index in place.

**`--update` skips the wipe.** It still reads the whole source and rebuilds
the index:

- For a text diary, it reuses the chunk cache unless the source file is newer.
- Chunk files of entries you deleted are removed. With `--batch-size` above 0
  they are kept, because a sample adds to what is already in `corpus/`.

`diarykg reindex` rebuilds `graph.sqlite` and `vectors.sqlite` from the
existing `corpus/` without reading the source. It skips the SIMILAR_TO pass,
so the graph has no SIMILAR_TO edges until the next full build.

### Topics

Topics come from a YAML file of keyword lists:

```yaml
categories:
  garden:
    - garden
    - compost
  reading:
    - diary
    - volume
```

- `--topics-file` is resolved against the current directory, stored in
  `config.json` as an absolute path, and reused by later builds.
- Without a topics file, DiaryKG uses its bundled catalog, which mixes
  general topics with topics written for Pepys's diary (`pepys_naval`,
  `pepys_court`). For your own journal, pass your own file.
- In a Markdown journal, a section that matches no keyword gets the category
  `general`.

### Other build options

| Option | Default | Effect |
|---|---|---|
| `--chunk-size` | `512` | Max characters per chunk |
| `--chunking` | `sentence_group` | Text diaries only: `sentence_group`, `semantic` or `hybrid` |
| `-m`, `--max-chunks` | `3` | Text diaries only: most chunks kept per entry. Markdown keeps every chunk |
| `-b`, `--batch-size` | `0` | Sample this many entries; `0` indexes all. `--seed` fixes the sample |
| `-w`, `--workers` | `1` | Parallel workers for feature extraction |
| `--snapshot` | off | Save a snapshot after a successful build |

### Version notes

- Markdown journals need diary-kg 0.104.0 or later. `entries`, `--from` and
  `--to` need 0.105.0 or later; an index built earlier works without a
  rebuild.
- `entries` shows titles and headings only for an index built with doc-kg
  0.30.0 or later. Rebuild an older index.
- Since 0.101.0 the MCP tools are named `stats`, `query` and `pack`. The old
  names `diary_stats`, `query_diary` and `pack_diary` are gone.

## CLI reference

`ROOT` is the project directory that holds `.diarykg/`. It is a positional
argument, it comes after `QUERY`, and it defaults to the current directory.
Only `mcp` and `install-hooks` take `--repo`.

| Command | Purpose | Flags that matter |
|---|---|---|
| `diarykg build [ROOT]` | Ingest the source and build the index | `-s`/`--source`, `--topics-file`, `--update`, and the build options above |
| `diarykg reindex [ROOT]` | Rebuild the graph and vectors from the existing corpus | none |
| `diarykg entries [ROOT]` | List every entry of a period in date order; nothing is ranked or left out | `--from`, `--to`, `--json` |
| `diarykg query QUERY [ROOT]` | Ranked matches as a table: score, date, category, context, summary, source | `-k` (default 8), `--from`, `--to`, `--json` |
| `diarykg pack QUERY [ROOT]` | The matching entries' text as dated, sourced Markdown | `-k` (default 8), `--from`, `--to`, `-o`/`--output`, `--json` |
| `diarykg analyze [ROOT]` | Markdown report: counts, time span, topic and context distributions | `-o`/`--output` |
| `diarykg status [ROOT]` | Built or not, source, build time, file sizes, snapshot count | none |
| `diarykg snapshot save [ROOT]` | Save the corpus metrics | `-v`/`--version`, `-l`/`--label`, `--subject` |
| `diarykg snapshot list [ROOT]`, `show KEY [ROOT]`, `diff KEY_A KEY_B [ROOT]` | List snapshots newest first, show one, or compare two | `--json` |
| `diarykg snapshot prune [ROOT]` | Remove snapshots that add no information | `--dry-run` |
| `diarykg install-hooks` | Install a Git pre-commit hook that rebuilds the PyCodeKG and DocKG indexes of a code repository. It does not rebuild a diary | `--repo`, `--force` |
| `diarykg mcp` | Start the MCP server | `--repo`, `--db`, `--vectors`, `--model`, `--transport`, `--host`, `--port`, `--manifest` |

- The CLI `query` and `pack` return the matching chunks only. Graph expansion
  (`hop`, `rels`, `max_nodes`) is available in MCP and Python.
- A snapshot's key is the `-v` value when you pass one, else a UTC timestamp.
  A bare argument to `snapshot save` is read as `ROOT`.
- `diarykg-mcp` is `diarykg mcp` under its older name. `diary-transformer`
  is the lower-level chunking pipeline that `diarykg build` drives, and
  `diary-embedder` writes an embedding cache for analysis outside DiaryKG.
  You need neither to build or query a diary.

### Dates: `--from` and `--to`

```bash
diarykg entries --from 2026-10 --to 2026-10            # all of October 2026
diarykg query "the fire" --from 1666-09 --to 1666-10   # ranked, two months
diarykg pack "the fire" --from 1666-09-02 --to 1666-09-06 -o fire.md
diarykg pack "navy office" --from 1665                 # 1665 to the end
```

- Write a date as a year, a month or a day: `2026`, `2026-10`, `2026-10-06`.
- Both ends are included, and each is as wide as it is written: `--to 2026-10`
  runs to October 31, and `--to 1665` runs to December 31, 1665.
- To leave a period open-ended, omit `--from` or `--to`.
- The dates apply before ranking, so `-k 12` returns the 12 best matches from
  inside the period.
- In MCP and Python the same options are `date_from` and `date_to`.

## MCP server

```bash
diarykg mcp --repo /absolute/path/to/project    # stdio
diarykg mcp --manifest                          # tool list as JSON, no graph needed
```

To configure a client by hand, add the server to `.mcp.json`:

```json
{"mcpServers": {"diarykg": {
  "command": "diarykg",
  "args": ["mcp", "--repo", "/absolute/path/to/project"]}}}
```

`--db` and `--vectors` default to the files in `.diarykg/` under `--repo`.
The server takes no `--source`; it reads the source from `config.json`. The
plugin starts the server with `--repo ${CLAUDE_PROJECT_DIR}`, so it serves
the `.diarykg/` of the project that Claude Code has open. In a project with
no built diary, the server creates no files and each tool call returns an
error. Under the plugin, the tools are named
`mcp__plugin_diarykg_diarykg__<tool>`.

| Tool | Use it to |
|---|---|
| `stats()` | Orient: entry and chunk counts, `temporal_span` (first and last timestamp), topic and context counts, nodes by kind, edges by relation |
| `entries(date_from, date_to, limit)` | List every entry of a period in date order. Returns `total` and `entries`, each with `timestamp`, `source_file`, `title`, `opening`, `sections` and `chunks` |
| `query(q, ..., date_from, date_to)` | Rank matching chunks: `node_id`, `score`, `summary`, `timestamp`, `category`, `context`, `source_file` |
| `pack(q, ..., date_from, date_to)` | Read the matching entries' text as dated, sourced Markdown |
| `get_node(node_id)` | Fetch one node; for a chunk, its full text and date |
| `neighbors(node_id, rels, direction, limit)` | Walk one hop: a chunk's topics, entities, keywords and similar chunks |

See `references/tools.md` for every MCP tool and its parameters, generated from the server.

`stats`, `entries`, `get_node` and `neighbors` read the graph only and never
load the embedding model. Defaults: `k=8`, `hop=0` (the matches alone; range
0 to 5), `max_nodes=25` for `query` and `15` for `pack`, and `limit=100` for
`entries` (range 1 to 500).

### Node IDs and edges

| Kind | ID form | Example |
|---|---|---|
| `chunk` | `chunk:<corpus file>:<NNNN>` | `chunk:entry_5302_chunk_0.md:0001` |
| `document` | `doc:<corpus file>` | `doc:entry_5302_chunk_0.md` |
| `topic` | `topic:<slug>` | `topic:domestic` |
| `entity` | `entity:<slug>` | `entity:dolphin-tavern` |
| `keyword` | `keyword:<slug>` | `keyword:fire` |

The corpus file is a generated file in `.diarykg/corpus/`, not your source
file, so take IDs from the `node_id` of a `query`, `pack` or `neighbors`
result. Only chunks carry dates.

Edges: `CONTAINS` (document -> chunk), `NEXT`, `SIMILAR_TO` (chunk -> chunk),
`HAS_TOPIC`, `MENTIONS_ENTITY` and `HAS_KEYWORD`. `NEXT` links a chunk to the
next chunk of the same corpus file. It does not reach the next entry or the
next day, and a Markdown journal has no `NEXT` edges.

## Workflows

### What happened in a period

1. Turn the period into ISO dates.
2. Call `entries(date_from="2026-10", date_to="2026-10")`, or run
   `diarykg entries --from 2026-10 --to 2026-10`. The list has every entry of
   the period, in date order. A Markdown journal gives one item per file; a
   text diary gives one item per day.
3. If `total` is larger than the number of entries returned, the MCP list was
   cut at `limit`. Raise `limit` (500 at most) or split the period by month
   or week. The CLI prints every entry.
4. Read the days that matter. No command reads a day by date alone, so call
   `pack` with a one-day window and the day's title or subject as the query:
   `pack("garden bed", date_from="2026-10-06", date_to="2026-10-06")`. For a
   long day, raise `k` and `max_nodes`. For a Markdown journal, you can
   instead open the file that `source_file` names.
5. Answer from the entries, and cite their dates.

### A subject inside a period

Call `pack("the fire", date_from="1666-09", date_to="1666-09")`, or `query`
with the same dates for a ranked list without the text. Every result comes
from inside the period. If the period has no entries, the result is empty.

### A question with no period

Call `pack("when the garden bed was built")` and read the dates on the
results. To read what surrounds a result, take its `timestamp` and call
`entries` or `pack` with a window of a few days on each side. For passages
like it from other dates, call `neighbors(node_id, rels=["SIMILAR_TO"])`.

### Relative dates

DiaryKG refuses "October", "last month" and "yesterday". Work out the dates
from today's date first. For example, on 2026-12-19:

| The user says | Pass |
|---|---|
| "last month" | `date_from="2026-11", date_to="2026-11"` |
| "since October" | `date_from="2026-10"` |
| "last week" (Monday to Sunday) | `date_from="2026-12-07", date_to="2026-12-13"` |

For a historical diary, call `stats` first; `temporal_span` gives its years.

### Register a diary with KGRAG

KGRAG federates a diary with other knowledge graphs under the kind `diary`.
Install KGRAG with its `diary` extra (`kg-rag[diary]`), then register the
project that holds `.diarykg/`:

```bash
kgrag register my-diary diary /absolute/path/to/project
kgrag timeline "the fire" --from 1666-09 --to 1666-10
```

kg-rag 0.26.0 requires diary-kg 0.105.0 or later.

## Troubleshooting

| Message or symptom | Cause | Fix |
|---|---|---|
| `Error: spaCy model not found. Run: python -m spacy download en_core_web_sm` | `diarykg build` cannot load the model | In a pip environment, run that command. For the uv tool, whose environment has no pip, run the `uv tool install` command in Install again |
| `Error: source_file is required for build(). Pass it to DiaryKG() or --source.` | First build without a source | Pass `--source` |
| `Error: Source file not found: <path>` | `--source` is relative to `ROOT` | Correct the path or `ROOT` |
| `Error: No dated Markdown files in <folder>` | No file in the folder has a date | Date the files by name or by `date:` frontmatter |
| `Error: Topics file not found: <path>` | The remembered topics file moved | Pass `--topics-file` with the new path |
| `Error: No diary entries in <file>` | The `.txt` file has no lines in the four-field form shown in "What DiaryKG indexes". The old index is kept | Convert the file to that form, or to dated Markdown files, and rebuild |
| `Error: DiaryKG is not built yet. Run DiaryKG.build() first.` or `Error: DiaryKG is not built. Run diarykg build first.` | No index under `ROOT`, or an interrupted build left an empty one | Check `ROOT`, then run `diarykg build` |
| `diarykg: no graph at <path>/.diarykg/graph.sqlite. Build it before serving it, or point --repo/--db at the built one.` | The MCP server is running on a project with no index | Build the diary, then call the tool again |
| `diarykg-mcp: diarykg is not installed.` or `diarykg-mcp: refusing project virtualenv copy at <path>` | The plugin found no globally installed `diarykg` | Run the `uv tool install` command in Install |
| `Error: not a date: 'October' (use 2026, 2026-10 or 2026-10-06)` | A date is not ISO | Pass a year, month or day |
| `Error: start '1666-10' is after end '1666-09'` | The dates are reversed | Swap them |
| `Error: No such option '--repo'.` | `ROOT` is positional on every command except `mcp` and `install-hooks` | Pass the directory as a positional argument |
| New or edited entries are missing after `build --update` | The source has an older modification time than the chunk cache, as after restoring a backup | Run `diarykg build` without `--update` |
| `entries` shows no titles or headings | A text diary has no headings, or the index was built with doc-kg before 0.30.0 | For a Markdown journal, rebuild |
