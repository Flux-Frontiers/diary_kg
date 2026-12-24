"""
test_diary_transformer_markdown.py

Unit tests for diary_transformer.markdown — reading a folder of dated Markdown
files and splitting its sections into chunks.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

import pytest
import spacy
from doc_kg.kg import DocKG

from diary_kg.kg import DiaryKG, _parse_frontmatter
from diary_transformer import DiaryTransformer
from diary_transformer.markdown import MARKDOWN, chunk_markdown, parse_markdown_journal
from diary_transformer.topic_classifier import TopicClassifier

DAY = """# 2026-12-11 -- the forest runs on iPad

**A summary of the day.**

## app: the forest on iPad

- **Touch.** The left thumb drives.
  A pinch zooms.
- **The hang.** An empty list froze the GPU.

### Measured

| Device | Frames |
| --- | --- |
| iPad | 74 |

## Commands

```bash
## not a heading
make forest
```

## Nothing here
"""


@pytest.fixture
def journal(tmp_path):
    folder = tmp_path / "journal"
    (folder / ".hidden").mkdir(parents=True)
    (folder / "2026-12-11.md").write_text(DAY, encoding="utf-8")
    (folder / "2026-04-14_week.md").write_text("# A week\n\nOnly a summary.\n", encoding="utf-8")
    (folder / "trip.md").write_text("---\ndate: 2026-05-02\n---\n# Trip\n\nBy train.\n", "utf-8")
    (folder / "README.md").write_text("# Read me\n\nNot an entry.\n", encoding="utf-8")
    (folder / ".hidden" / "2026-01-01.md").write_text("# No\n\nHidden.\n", encoding="utf-8")
    return folder


class TestParseMarkdownJournal:
    def test_one_entry_per_section_oldest_first(self, journal):
        entries = parse_markdown_journal(journal)
        assert [(e.timestamp, e.category) for e in entries] == [
            (datetime(2026, 4, 14), "A week"),
            (datetime(2026, 5, 2), "Trip"),
            (datetime(2026, 12, 11), "2026-12-11 -- the forest runs on iPad"),
            (datetime(2026, 12, 11), "app: the forest on iPad"),
            (datetime(2026, 12, 11), "Commands"),
        ]
        assert {e.original_type for e in entries} == {MARKDOWN}

    def test_each_entry_cites_its_own_file(self, journal):
        entries = parse_markdown_journal(journal, "notes/journal/")
        assert entries[0].source_file == "notes/journal/2026-04-14_week.md"
        assert entries[-1].source_file == "notes/journal/2026-12-11.md"

    def test_undated_files_are_named_not_dropped_silently(self, journal, capsys):
        parse_markdown_journal(journal)
        assert "Skipped 1 undated file(s): README.md" in capsys.readouterr().out

    def test_heading_marks_inside_code_are_code(self, journal):
        commands = parse_markdown_journal(journal)[-1]
        assert "## not a heading\nmake forest" in commands.content

    def test_impossible_date_is_undated(self, tmp_path):
        (tmp_path / "2026-13-45.md").write_text("# Bad\n\nText.\n", encoding="utf-8")
        assert parse_markdown_journal(tmp_path) == []


class TestChunkMarkdown:
    def _section(self, journal, heading):
        return next(e for e in parse_markdown_journal(journal) if e.category == heading).content

    def test_every_chunk_opens_with_its_heading_path(self, journal):
        body = self._section(journal, "app: the forest on iPad")
        chunks = chunk_markdown("app", body, 512)
        assert [c.split("\n")[0] for c in chunks] == ["app", "app > Measured"]

    def test_list_items_keep_their_continuation_lines(self, journal):
        body = self._section(journal, "app: the forest on iPad")
        chunks = chunk_markdown("app", body, 60)
        assert chunks[0] == "app\n\n- **Touch.** The left thumb drives.\n  A pinch zooms."
        assert chunks[1] == "app\n\n- **The hang.** An empty list froze the GPU."

    def test_indented_paragraph_after_a_blank_stays_in_its_item(self):
        chunks = chunk_markdown("H", "- first\n\n  more of it\n- second", 24)
        assert len(chunks) == 2
        assert "more of it" in chunks[0]

    def test_long_table_repeats_its_header(self):
        rows = [f"| row {i} | {i} |" for i in range(6)]
        chunks = chunk_markdown("H", "\n".join(["| a | b |", "| --- | --- |", *rows]), 60)
        assert len(chunks) > 1
        assert all("| a | b |\n| --- | --- |" in c for c in chunks)
        assert [r for r in rows if not any(r in c for c in chunks)] == []

    def test_long_prose_splits_between_sentences(self):
        chunks = chunk_markdown("H", "One is here. Two is here. Three is here.", 26)
        assert chunks == ["H\n\nOne is here. Two is here.", "H\n\nThree is here."]

    def test_blank_line_in_code_does_not_split_it(self):
        code = "```python\na = 1\n\nb = 2\n```"
        assert chunk_markdown("H", f"Before.\n{code}\nAfter.", 30) == [
            "H\n\nBefore.",
            f"H\n\n{code}",
            "H\n\nAfter.",
        ]

    def test_no_text_is_lost(self, journal):
        for entry in parse_markdown_journal(journal):
            joined = " ".join(chunk_markdown("H", entry.content, 40)).split()
            kept = [w for w in entry.content.replace("### ", "").split() if w not in joined]
            assert kept == []


def test_ingest_writes_every_chunk_with_its_own_file(journal, tmp_path, monkeypatch):
    """Only the model load is replaced; parsing, topics and files are real."""
    topics = tmp_path / "topics.yaml"
    topics.write_text("categories:\n  app: [ipad]\n", encoding="utf-8")

    def without_models(self):
        self.nlp, self.sentence_model = spacy.blank("en"), None
        self.topic_classifier = TopicClassifier(str(topics))

    monkeypatch.setattr(DiaryTransformer, "_init_models", without_models)
    items = "\n".join(f"- Item {i} on its own line." for i in range(12))
    (journal / "2026-12-12.md").write_text(f"# Day\n\n## Long\n\n{items}\n", encoding="utf-8")
    (journal / "2026-12-13.md").write_text("# Day\n\n```\n# a comment\n```\n", encoding="utf-8")
    corpus = tmp_path / "corpus"
    transformer = DiaryTransformer(max_chunk_length=40)
    written = transformer.ingest_to_corpus(
        str(journal), str(corpus), batch_size=0, max_chunks_per_entry=3, source_file="journal"
    )

    texts = [p.read_text(encoding="utf-8") for p in sorted(corpus.glob("*.md"))]
    assert len(texts) == written
    # In name order, a day's parts are in reading order: part 10 after part 9.
    long_day = [f for f in map(_parse_frontmatter, texts) if f["source_file"].endswith("12-12.md")]
    assert len(long_day) > 10
    assert [int(f["chunk_index"]) for f in long_day] == list(range(len(long_day)))
    assert {_parse_frontmatter(t)["source_file"] for t in texts} == {
        f"journal/{name}"
        for name in (
            "2026-04-14_week.md",
            "2026-12-11.md",
            "2026-12-12.md",
            "2026-12-13.md",
            "trip.md",
        )
    }
    assert sum("\nLong\n" in t for t in texts) == 12  # past the cap of 3
    assert {_parse_frontmatter(t)["category"] for t in texts} == {"app", "general"}
    assert "\n # a comment\n" in texts[-1]  # DocKG would read it as a heading
    assert not list(tmp_path.glob("*_chunks.*"))


def test_folder_without_dated_files_keeps_the_index(tmp_path):
    """A mistyped --source must fail before the wipe, not after it."""
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "README.md").write_text("# Undated\n", encoding="utf-8")
    kg = DiaryKG(tmp_path, source_file="notes")
    kg.db_path.parent.mkdir()
    kg.db_path.write_text("the old index", encoding="utf-8")
    with pytest.raises(ValueError, match="No dated Markdown files"):
        kg.build(wipe=True)
    assert kg.db_path.read_text(encoding="utf-8") == "the old index"


class _LengthEmbedder:
    """A model-free embedder: the index step is under test, not the ranking."""

    dim = 2

    def embed_texts(self, texts, encode_batch_size: int = 128):
        return [[1.0, float(len(t))] for t in texts]

    def embed_query(self, query: str):
        return self.embed_texts([query])[0]


def test_index_holds_whole_chunks_without_frontmatter(tmp_path):
    """DocKG must not re-split a Markdown chunk or index its frontmatter."""
    (tmp_path / "journal").mkdir()
    kg_dir = tmp_path / ".diarykg"
    corpus = kg_dir / "corpus"
    corpus.mkdir(parents=True)
    (kg_dir / "config.json").write_text(json.dumps({"source_file": "journal"}), encoding="utf-8")
    body = "app\n\n" + "\n".join(f"- Item {i} says something. And more." for i in range(40))
    (corpus / "entry_0000_chunk_0.md").write_text(
        "---\nsource_file: journal/2026-12-11.md\ntimestamp: 2026-12-11T00:00\n---\n\n"
        + body
        + "\n",
        encoding="utf-8",
    )
    kg = DiaryKG(tmp_path)
    dockg = DocKG(
        str(corpus),
        str(kg.db_path),
        embedder=_LengthEmbedder(),
        **kg._dockg_vector_kwargs(),
        **kg._dockg_chunk_kwargs(),
    )
    kg._build_dockg(dockg, discover_similar=False)
    assert dockg.store.search_lexical("timestamp", limit=5) == []
    assert len(dockg.store.search_lexical("something", limit=5)) == 1
    dockg.close()
    con = sqlite3.connect(kg.db_path)
    assert con.execute("SELECT text FROM nodes WHERE kind='chunk'").fetchall() == [(body,)]
    con.close()


class _RecordingEmbedder(_LengthEmbedder):
    """Keeps every text it is asked to embed."""

    def __init__(self):
        self.seen: list[str] = []

    def embed_texts(self, texts, encode_batch_size: int = 128):
        self.seen.extend(texts)
        return super().embed_texts(texts, encode_batch_size)


def test_text_diary_embeds_no_frontmatter_or_topics(tmp_path):
    """A text diary's chunk files carry frontmatter and a topics line; neither is embedded.

    Before the fix the first chunk of every entry was embedded from the YAML
    header, so a near-verbatim quote of Pepys's opening line could not find it.
    """
    kg_dir = tmp_path / ".diarykg"
    corpus = kg_dir / "corpus"
    corpus.mkdir(parents=True)
    (kg_dir / "config.json").write_text(json.dumps({"source_file": "diary.txt"}), encoding="utf-8")
    prose = (
        "Jane called us up about three in the morning, to tell us of a great fire they saw"
        " in the City. So I rose and slipped on my nightgowne, and went to her window."
    )
    (corpus / "entry_0000_chunk_0.md").write_text(
        "---\nsource_file: diary.txt\nentry_index: 0\ntimestamp: 1666-09-02T00:00\n"
        "category: pepys_domestic\ntopics: pepys_domestic:0.8330\n---\n\n"
        "[Topics: pepys_domestic, pepys_social]\n\n" + prose + "\n",
        encoding="utf-8",
    )
    kg = DiaryKG(tmp_path)
    assert not kg._is_markdown()
    embedder = _RecordingEmbedder()
    dockg = DocKG(
        str(corpus),
        str(kg.db_path),
        embedder=embedder,
        **kg._dockg_vector_kwargs(),
        **kg._dockg_chunk_kwargs(),
    )
    kg._build_dockg(dockg, discover_similar=False)
    dockg.close()
    indexed = [t for t in embedder.seen if t.startswith("KIND:")]
    assert indexed, "nothing was indexed"
    for text in indexed:
        assert "timestamp:" not in text
        assert "[Topics:" not in text
    assert any("Jane called us up" in t for t in indexed)
    # A chunk that held only the preamble is gone, not embedded as a bare header.
    assert all(t.split("TEXT:", 1)[-1].strip() for t in indexed if t.startswith("KIND: chunk"))


def test_text_diary_drops_preamble_only_chunk_and_keeps_reading_order(tmp_path):
    """DocKG can split the preamble into a chunk of its own; it must not survive empty."""
    kg_dir = tmp_path / ".diarykg"
    corpus = kg_dir / "corpus"
    corpus.mkdir(parents=True)
    (kg_dir / "config.json").write_text(json.dumps({"source_file": "diary.txt"}), encoding="utf-8")
    kg = DiaryKG(tmp_path)
    dockg = DocKG(str(corpus), str(kg.db_path), embedder=_RecordingEmbedder())
    dockg.build_graph(wipe=True)
    con = sqlite3.connect(kg.db_path)
    con.executemany(
        "INSERT INTO nodes (id, kind, name, text) VALUES (?, 'chunk', ?, ?)",
        [
            ("chunk:a.md:0000", "a0", "Last words of the day before."),
            ("chunk:b.md:0000", "b0", "---\ntimestamp: 1666-09-02T00:00\n---\n\n[Topics: x]"),
            ("chunk:b.md:0001", "b1", "Jane called us up about three in the morning."),
        ],
    )
    con.executemany(
        "INSERT INTO edges (src, rel, dst) VALUES (?, 'NEXT', ?)",
        [("chunk:a.md:0000", "chunk:b.md:0000"), ("chunk:b.md:0000", "chunk:b.md:0001")],
    )
    con.commit()
    con.close()
    kg._drop_empty_chunks()
    con = sqlite3.connect(kg.db_path)
    ids = {r[0] for r in con.execute("SELECT id FROM nodes WHERE kind='chunk'")}
    nxt = con.execute("SELECT src, dst FROM edges WHERE rel='NEXT'").fetchall()
    con.close()
    dockg.close()
    assert "chunk:b.md:0000" not in ids
    assert nxt == [("chunk:a.md:0000", "chunk:b.md:0001")]


@pytest.fixture
def model_free(monkeypatch):
    """Replace only the two model loads; the rest of the build is real."""

    def init_models(self):
        self.nlp, self.sentence_model = spacy.blank("en"), None
        self.topic_classifier = TopicClassifier(self.topics_file)

    monkeypatch.setattr(DiaryTransformer, "_init_models", init_models)
    monkeypatch.setattr("diary_kg.kg.wrap_embedder", lambda *_a: _LengthEmbedder())
    monkeypatch.setattr("doc_kg.kg.make_embedder", lambda *_a, **_k: _LengthEmbedder())


def _hang(root):
    """Return the stored row of the one chunk that explains the hang."""
    con = sqlite3.connect(root / ".diarykg" / "graph.sqlite")
    rows = con.execute(
        "SELECT text, diary_source_file, category, metadata FROM nodes"
        " WHERE kind='chunk' AND text LIKE '%froze the GPU%'"
    ).fetchall()
    con.close()
    assert len(rows) == 1
    return rows[0]


def test_build_then_plain_rebuild_then_reindex(journal, model_free):
    """The topics file is remembered, and reindex keeps chunks whole and clean."""
    topics = journal / "topics.yaml"
    topics.write_text("categories:\n  hardware: [gpu]\n", encoding="utf-8")
    root = journal.parent
    with DiaryKG(root, source_file="journal") as kg:
        kg.build(topics_file=str(topics), wipe=True)
    first = _hang(root)
    text, source, category, metadata = first
    assert text.startswith("[Topics: hardware]\n\napp: the forest on iPad\n\n- **Touch.**")
    assert (source, category) == ("journal/2026-12-11.md", "hardware")
    assert json.loads(metadata)["occurred_start"].startswith("2026-12-11")

    with DiaryKG(root) as kg:
        kg.build(wipe=True)
    assert _hang(root) == first

    with DiaryKG(root) as kg:
        kg.rebuild_index()
    assert _hang(root) == first


def test_missing_topics_file_keeps_the_index(journal):
    """Falling back to the bundled topics would relabel the whole journal."""
    kg = DiaryKG(journal.parent, source_file="journal")
    kg.db_path.parent.mkdir()
    kg.db_path.write_text("the old index", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="Topics file not found"):
        kg.build(topics_file="gone.yaml", wipe=True)
    assert kg.db_path.read_text(encoding="utf-8") == "the old index"


def test_topic_keywords_with_punctuation_match(tmp_path):
    """clean_text strips "_" and "-" from the text, so the keyword must lose them too."""
    topics = tmp_path / "topics.yaml"
    topics.write_text("categories:\n  doc_kg: [doc_kg]\n  apps: [on-device]\n", encoding="utf-8")
    classifier = TopicClassifier(str(topics))
    assert classifier.classify("doc_kg: a fix") == {"doc_kg": 1.0}
    assert classifier.classify("an on-device model") == {"apps": 1.0}
