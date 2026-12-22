# Release Notes -- v0.107.0

> Released: 2026-12-21

### Changed

- **A text diary keeps all of its text by default.** `--max-chunks`
  (`max_chunks_per_entry`) now defaults to 0, no cap. It defaulted to 3: an
  entry that split into more chunks kept the first and the two longest, and
  the rest never reached the index. corpus_pepys, built with the default,
  held 90.1% of its source text. Pass a number to sample as before. Rebuild
  a text diary's corpus (`diarykg build --source ...`) to get the text
  back; `reindex` alone does not re-chunk.

### Fixed

- **`max_chunks_per_entry=0` no longer drops text.** 0 was taken as a cap:
  the chunker kept the first chunk, sorted the rest by length and dropped
  the shortest, so a two-chunk entry lost its second half and longer
  entries came out of text order. gutenberg_kg passes 0 to mean "no cap",
  and its four diaries held 87% of their text (Pepys 85%). 0 or less now
  keeps every chunk.
- **A capped entry keeps its chunks in text order.** The chunks kept after
  the first were emitted longest first.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
