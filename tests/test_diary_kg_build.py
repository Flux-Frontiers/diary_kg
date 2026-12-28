"""
test_diary_kg_build.py

Building a text diary: a bad source must keep the old index, and --update must
follow the source (sweep item 142). Only the model loads are replaced.
"""

from __future__ import annotations

import os
import sqlite3

import pytest
import spacy
from click.testing import CliRunner

from diary_kg.cli import cli
from diary_kg.kg import DiaryKG
from diary_transformer import DiaryTransformer
from diary_transformer.topic_classifier import TopicClassifier

NEW_LINE = "\n1667-04-16T08:00 | raw | DiaryEntry | I bought a telescope and watched Jupiter.\n"


class _LengthEmbedder:
    """A model-free embedder: the build is under test, not the ranking."""

    dim = 2

    def embed_texts(self, texts, encode_batch_size: int = 128):
        return [[1.0, float(len(t))] for t in texts]

    def embed_query(self, query: str):
        return self.embed_texts([query])[0]


@pytest.fixture
def model_free(monkeypatch):
    def init_models(self):
        self.nlp, self.sentence_model = spacy.blank("en"), None
        self.nlp.add_pipe("sentencizer")
        self.topic_classifier = TopicClassifier(self.topics_file)

    monkeypatch.setattr(DiaryTransformer, "_init_models", init_models)
    monkeypatch.setattr("diary_kg.kg.wrap_embedder", lambda *_a: _LengthEmbedder())


@pytest.fixture
def built(sample_diary_txt, model_free):
    """A root holding a real index of the five-entry sample diary."""
    root = sample_diary_txt.parent
    with DiaryKG(root, source_file=sample_diary_txt.name) as kg:
        assert kg.build(wipe=True) == 5
    return root


def _texts(root) -> list[str]:
    con = sqlite3.connect(root / ".diarykg" / "graph.sqlite")
    rows = con.execute("SELECT text FROM nodes WHERE kind='chunk' ORDER BY id").fetchall()
    con.close()
    return [text for (text,) in rows]


def _rewrite(path, text):
    """Write *text* with a modification time later than the chunk cache's."""
    path.write_text(text, encoding="utf-8")
    later = path.with_name(f"{path.stem}_chunks.pkl").stat().st_mtime + 10
    os.utime(path, (later, later))


@pytest.mark.parametrize("flags", [[], ["--update"]])
@pytest.mark.parametrize("text", ["", "Plain prose.\nNo dates here.\n"])
def test_source_without_entries_fails_and_keeps_the_index(built, text, flags):
    (built / "prose.txt").write_text(text, encoding="utf-8")
    before = _texts(built)
    corpus = sorted((built / ".diarykg" / "corpus").iterdir())

    result = CliRunner().invoke(cli, ["build", str(built), "--source", "prose.txt", *flags])

    assert result.exit_code == 1
    assert "No diary entries" in result.output
    assert _texts(built) == before
    assert sorted((built / ".diarykg" / "corpus").iterdir()) == corpus


def test_update_reads_an_appended_entry(built):
    src = built / "pepys_diary.txt"
    _rewrite(src, src.read_text(encoding="utf-8") + NEW_LINE)
    with DiaryKG(built) as kg:
        assert kg.build() == 6
    assert sum("telescope" in t for t in _texts(built)) == 1


def test_update_drops_a_deleted_entry(built):
    src = built / "pepys_diary.txt"
    lines = src.read_text(encoding="utf-8").splitlines()
    _rewrite(src, "\n".join(lines[:1] + lines[2:]))
    with DiaryKG(built) as kg:
        assert kg.build() == 4
    texts = _texts(built)
    assert len(texts) == 4
    assert not any("did some business" in t for t in texts)


def test_update_with_an_unchanged_source_reuses_the_cache(built):
    cache = built / "pepys_diary_chunks.pkl"
    stamp = cache.stat().st_mtime_ns
    before = _texts(built)
    with DiaryKG(built) as kg:
        assert kg.build() == 5
    assert cache.stat().st_mtime_ns == stamp
    assert _texts(built) == before


def test_sampled_update_keeps_earlier_chunks(built):
    """A sample is not the whole diary, so what it leaves out is not stale."""
    with DiaryKG(built) as kg:
        assert kg.build(batch_size=2, seed=1) == 2
    assert len(_texts(built)) == 5


def test_build_embeds_chunks_only(built):
    """Search ranks chunks only, so no other kind is given a vector."""
    con = sqlite3.connect(built / ".diarykg" / "vectors.sqlite")
    kinds = dict(con.execute("SELECT kind, COUNT(*) FROM vec_meta GROUP BY kind").fetchall())
    con.close()
    assert kinds == {"chunk": len(_texts(built))}
