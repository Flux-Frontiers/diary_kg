"""Dates as part of the question: listing a period, and searching inside one.

Every diary here is built by the real pipeline from real files; only the two
model loads are replaced. The keyword embedder makes "whale" the best match
for exactly the entries that say it, so a date filter applied after ranking
would come back empty where these tests expect results.
"""

from __future__ import annotations

import json

import anyio
import pytest
import spacy
from click.testing import CliRunner
from kg_utils.temporal import read_span
from mcp.shared.memory import create_connected_server_and_client_session

from diary_kg.cli import cli
from diary_kg.kg import DiaryKG, _temporal_for
from diary_kg.mcp_server import build_server
from diary_transformer.topic_classifier import TopicClassifier
from diary_transformer.transformer import DiaryTransformer

_WEEK = "journal/2026-09-29_week.md"


class _KeywordEmbedder:
    """One dimension per keyword, plus a constant so no vector is zero."""

    _words = ("whale", "office")
    dim = len(_words) + 1
    model_name = "keyword-test"

    def embed_texts(self, texts, encode_batch_size: int = 128):
        return [[float(w in t.lower()) for w in self._words] + [0.01] for t in texts]

    def embed_query(self, query: str):
        return self.embed_texts([query])[0]


@pytest.fixture
def journal(tmp_path, monkeypatch):
    """Thirty whale days in September, then a week, and three October days."""

    def init_models(self):
        self.nlp, self.sentence_model = spacy.blank("en"), None
        self.topic_classifier = TopicClassifier(self.topics_file)

    monkeypatch.setattr(DiaryTransformer, "_init_models", init_models)
    monkeypatch.setattr("diary_kg.kg.wrap_embedder", lambda *_a: _KeywordEmbedder())
    monkeypatch.setattr("doc_kg.kg.make_embedder", lambda *_a, **_k: _KeywordEmbedder())

    folder = tmp_path / "journal"
    folder.mkdir()
    for day in range(1, 29):
        folder.joinpath(f"2026-09-{day:02d}.md").write_text(
            f"# Day {day}\n\nA whale, and another whale, seen on day {day}.\n", encoding="utf-8"
        )
    (tmp_path / _WEEK).write_text("# A week\n\nOnly a summary.\n", encoding="utf-8")
    folder.joinpath("2026-10-06.md").write_text(
        "# 2026-10-06 -- Releases\n\n**Two packages shipped.** More.\n\n"
        "## What moved\n\n### A part\n\nThe office.\n\n## Left\n\n"
        "- From the office window somebody said they saw a whale far out at sea.\n",
        encoding="utf-8",
    )
    many = "\n".join(f"- Point {i} about the office." * 12 for i in range(12))
    folder.joinpath("2026-10-07.md").write_text(
        f"# Long day\n\nOpening words.\n\n## Points\n\n{many}\n\n## Last\n\nDone.\n",
        encoding="utf-8",
    )
    folder.joinpath("2026-10-31.md").write_text("# Halloween\n\nNothing.\n", encoding="utf-8")
    with DiaryKG(tmp_path, source_file="journal") as kg:
        kg.build()
    return tmp_path


def _files(results):
    return {r["source_file"] for r in results}


# ---------------------------------------------------------------------------
# Searching inside a period
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["query", "pack"])
def test_dates_apply_before_ranking(journal, method):
    """28 better-matching September entries must not crowd out October's."""
    with DiaryKG(journal) as kg:
        search = getattr(kg, method)
        assert all("2026-09" in f for f in _files(search("whale", k=2)))
        found = search("whale", k=2, date_from="2026-10", date_to="2026-10")
    assert "journal/2026-10-06.md" == found[0]["source_file"]
    assert _files(found) <= {
        _WEEK,
        "journal/2026-10-06.md",
        "journal/2026-10-07.md",
        "journal/2026-10-31.md",
    }


def test_keyword_matches_outside_the_period_do_not_hide_those_inside(journal):
    """The lexical channel is cut to k*3 after the dates, not before."""
    with DiaryKG(journal) as kg:
        dockg = kg._load_dockg()
        window = kg._window("2026-10", "2026-10")
        dockg.index.search = lambda *_a, **_k: []  # leaves only the keyword channel
        seeds = kg._fused_chunk_seeds(dockg, "whale", 1, window)
    assert [nid in window for nid, _ in seeds] == [True]


@pytest.mark.parametrize(
    ("date_from", "date_to", "count"),
    [
        ("2026-10-06", "2026-10-06", 1),
        ("2026-10", None, 4),
        (None, "2026-09-02", 2),
        ("2026", "2026", 32),
        ("2027", None, 0),
        ("", "", 32),
    ],
)
def test_bounds_are_inclusive_open_ended_and_as_wide_as_written(journal, date_from, date_to, count):
    with DiaryKG(journal) as kg:
        assert len(kg.entries(date_from, date_to)) == count


def test_expansion_stays_inside_the_period(journal):
    """NEXT reaches the neighboring day, which is outside this one-day window."""
    with DiaryKG(journal) as kg:
        assert len(_files(kg.query("whale", k=1, hop=2))) > 1
        found = kg.query("whale", k=1, hop=2, date_from="2026-09-10", date_to="2026-09-10")
    assert _files(found) == {"journal/2026-09-10.md"}


@pytest.mark.parametrize(
    ("bounds", "message"),
    [
        (("October", None), "October"),
        ((None, "2026-13"), "2026-13"),
        (("2026-11", "2026-10"), "after"),
    ],
)
def test_bad_dates_are_refused(journal, bounds, message):
    with DiaryKG(journal) as kg, pytest.raises(ValueError, match=message):
        kg.query("whale", date_from=bounds[0], date_to=bounds[1])


def test_a_phrase_outside_the_period_does_not_hide_word_matches_inside(journal):
    """September says "another whale"; October says only "whale"."""
    with DiaryKG(journal) as kg:
        dockg = kg._load_dockg()
        window = kg._window("2026-10", "2026-10")
        assert not window & set(dockg.store.search_lexical("another whale", limit=100))
        dockg.index.search = lambda *_a, **_k: []  # leaves only the keyword channel
        seeds = kg._fused_chunk_seeds(dockg, "another whale", 5, window)
    assert [nid in window for nid, _ in seeds] == [True]


def test_large_k_does_not_exceed_the_vector_store_limit(journal):
    with DiaryKG(journal) as kg:
        assert len(kg.query("whale", k=1000)) == kg.info()["chunk_count"]


def test_every_vector_candidate_is_a_chunk(journal, monkeypatch):
    """Topic and keyword nodes must not use up the candidates of an undated search."""
    with DiaryKG(journal) as kg:
        dockg = kg._load_dockg()
        dockg.store.search_lexical = lambda *_a, **_k: []  # leaves only the vector channel
        chunks = kg.info()["chunk_count"]
        assert kg.stats()["nodes"]["total"] > 2 * chunks
        monkeypatch.setattr("diary_kg.kg._MAX_KNN", chunks)
        assert len(kg.query("whale", k=1000)) == chunks


def test_a_period_may_be_thousands_of_scattered_chunks(journal):
    """SQLite allows a long list of IDs but not a long chain of conditions."""
    with DiaryKG(journal) as kg:
        dockg = kg._load_dockg()
        wanted = "chunk:entry_0003_chunk_0000.md:0000"
        window = {wanted, "chunk:o'clock"} | {f"chunk:x{i}" for i in range(0, 40000, 2)}
        assert [nid for nid, _ in kg._fused_chunk_seeds(dockg, "whale", 5, window)] == [wanted]


# ---------------------------------------------------------------------------
# Week files
# ---------------------------------------------------------------------------


def test_a_week_file_covers_seven_days():
    span = read_span(_temporal_for("2026-09-29T00:00", _WEEK))
    assert span.overlaps("2026-10", "2026-10")
    assert span.overlaps("2026-10-05", "2026-10-05")
    assert not span.overlaps("2026-10-06", "2026-10-06")


# ---------------------------------------------------------------------------
# Listing a period
# ---------------------------------------------------------------------------


def test_entries_lists_every_file_in_date_order(journal):
    with DiaryKG(journal) as kg:
        week, sixth, seventh, last = kg.entries("2026-10", "2026-10")
    assert week["source_file"] == _WEEK
    assert week["metadata"]["occurred_end"] == "2026-10-05"
    assert sixth["title"] == "2026-10-06 -- Releases"
    assert sixth["opening"] == "**Two packages shipped.** More."
    assert sixth["sections"] == ["What moved", "Left"]
    assert seventh["sections"] == ["Points", "Last"]
    assert seventh["chunks"] > 10
    assert last["title"] == "Halloween"


def test_listing_needs_no_model(journal, monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("listing loaded a model")

    monkeypatch.setattr("doc_kg.kg.make_embedder", refuse)
    with DiaryKG(journal) as kg:
        assert len(kg.entries("2026-10")) == 4


def test_listing_an_unbuilt_diary_says_so(tmp_path):
    with pytest.raises(RuntimeError, match="build"):
        DiaryKG(tmp_path).entries()
    assert not (tmp_path / ".diarykg").exists()


# ---------------------------------------------------------------------------
# MCP
# ---------------------------------------------------------------------------


def test_mcp_tools_take_dates(journal):
    october = {"date_from": "2026-10", "date_to": "2026-10"}

    async def main():
        async with create_connected_server_and_client_session(build_server(journal)) as client:
            return (
                await client.call_tool("entries", october),
                await client.call_tool("entries", {"limit": 3}),
                await client.call_tool("query", {"q": "whale", "k": 1, **october}),
                await client.call_tool("pack", {"q": "whale", "k": 1, **october}),
                await client.call_tool("query", {"q": "whale", "date_from": "October"}),
            )

    listed, cut, found, packed, bad = anyio.run(main)
    assert listed.structuredContent["total"] == len(listed.structuredContent["entries"]) == 4
    assert cut.structuredContent["total"] == 32 and len(cut.structuredContent["entries"]) == 3
    hits = found.structuredContent["hits"]
    assert [h["source_file"] for h in hits] == ["journal/2026-10-06.md"]
    assert "## journal/2026-10-06.md @ 2026-10-06" in packed.content[0].text
    assert bad.isError and "October" in bad.content[0].text


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def test_cli_entries(journal):
    out = CliRunner().invoke(cli, ["entries", str(journal), "--from", "2026-10", "--to", "2026-10"])
    assert out.exit_code == 0, out.output
    assert "2026-09-29 to 2026-10-05  A week" in out.output
    assert "2026-10-06  Releases" in out.output  # the date is not repeated
    assert "  - What moved" in out.output
    assert "4 entries" in out.output

    out = CliRunner().invoke(cli, ["entries", str(journal), "--from", "2026-10-31", "--json"])
    assert [e["title"] for e in json.loads(out.output)] == ["Halloween"]


@pytest.mark.parametrize("command", ["query", "pack"])
def test_cli_search_takes_dates(journal, command):
    args = [command, "whale", str(journal), "-k", "1", "--json"]
    out = CliRunner().invoke(cli, [*args, "--from", "2026-10", "--to", "2026-10"])
    assert out.exit_code == 0, out.output
    assert [r["source_file"] for r in json.loads(out.output)] == ["journal/2026-10-06.md"]

    out = CliRunner().invoke(cli, [*args, "--from", "October"])
    assert out.exit_code == 1 and "October" in out.output


def test_expansion_passes_the_seeds_best_first(journal, monkeypatch):
    """DocKG credits a node reached from two seeds to the first one (fleet item 138)."""
    from doc_kg.store import GraphStore  # noqa: PLC0415

    real, seen = GraphStore.expand, []

    def record(self, seed_ids, **kw):
        seen.append(seed_ids)
        return real(self, seed_ids, **kw)

    monkeypatch.setattr(GraphStore, "expand", record)
    with DiaryKG(journal) as kg:
        fused = kg._fused_chunk_seeds(kg._load_dockg(), "whale office", 5, None)
        kg.query("whale office", k=5, hop=1)
    assert seen == [[nid for nid, _ in fused]]
