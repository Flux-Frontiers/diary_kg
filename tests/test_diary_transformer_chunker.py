"""
test_diary_transformer_chunker.py

Unit tests for diary_transformer.chunker.segment_content -- the per-entry
chunk cap.
"""

from __future__ import annotations

import pytest
import spacy

from diary_transformer.chunker import segment_content

ENTRY = (
    "Up betimes and to the office, where I sat all the morning upon business. "
    "At noon I dined at home with my wife, who was very merry. "
    "After dinner I went by water to White Hall to speak with my Lord. "
    "There I heard much news of the fleet, and of the Dutch being at sea again. "
    "Thence I walked to Westminster Hall and met with Mr. Creed. "
    "We drank a pint of wine together at the Swan and talked of the times. "
    "So home by coach, it being dark. "
    "And after supper and prayers, to bed."
)


@pytest.fixture(scope="module")
def nlp():
    """A rule-based sentence splitter: no model download needed."""
    pipeline = spacy.blank("en")
    pipeline.add_pipe("sentencizer")
    return pipeline


def _segment(nlp, cap: int, sentences_per_chunk: int = 2) -> list[str]:
    return segment_content(
        content=ENTRY,
        nlp=nlp,
        sentence_model=None,
        max_chunk_length=512,
        chunking_strategy="sentence_group",
        sentences_per_chunk=sentences_per_chunk,
        max_chunks_per_entry=cap,
    )


def test_zero_means_no_cap(nlp):
    """``max_chunks_per_entry=0`` keeps every chunk, in text order.

    Regression: 0 was taken as a cap. The chunker kept the first chunk, sorted
    the rest by length and dropped the shortest, so a two-chunk entry lost its
    second half and longer entries came out of order.
    """
    chunks = _segment(nlp, 0)
    assert len(chunks) == 4
    assert " ".join(chunks) == ENTRY


def test_zero_keeps_the_second_of_two_chunks(nlp):
    chunks = _segment(nlp, 0, sentences_per_chunk=4)
    assert len(chunks) == 2
    assert chunks[1].endswith("to bed.")


def test_cap_keeps_the_first_and_the_longest_in_text_order(nlp):
    """A real cap keeps the first chunk and the longest others, as they occur."""
    every = _segment(nlp, 0)
    capped = _segment(nlp, 3)
    assert len(capped) == 3
    assert capped[0] == every[0]
    assert capped == [c for c in every if c in capped]
    dropped = [c for c in every if c not in capped]
    assert all(len(d) <= len(c) for d in dropped for c in capped[1:])


def test_cap_larger_than_the_entry_changes_nothing(nlp):
    assert _segment(nlp, 99) == _segment(nlp, 0)


def test_default_keeps_every_chunk(nlp):
    """With no cap given, nothing is dropped."""
    chunks = segment_content(
        content=ENTRY,
        nlp=nlp,
        sentence_model=None,
        max_chunk_length=512,
        chunking_strategy="sentence_group",
        sentences_per_chunk=2,
    )
    assert " ".join(chunks) == ENTRY
