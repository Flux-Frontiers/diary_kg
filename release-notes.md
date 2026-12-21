# Release Notes -- v0.106.1

> Released: 2026-12-21

### Fixed

- **A text diary's entry openings are searchable again.** The first chunk of
  each entry file was embedded with the file's YAML frontmatter and its
  `[Topics: ...]` line, which outweighed the prose: in Pepys, the stored vector
  for 2 September 1666 matched its frontmatter at 0.88 and its own text at
  0.61, and a near-verbatim quote could not find it. Text diaries now take
  both out before embedding, as Markdown journals already took out the
  frontmatter. Rebuild existing text-diary indices (`rebuild_index`) to pick
  this up.
- **No more header-only chunks.** DocKG could split a chunk file's preamble
  into a chunk of its own; stripped, it was empty and was embedded as a bare
  `KIND/NAME/FILE` header (187 in the Knowledge Press diaries). Such chunks
  are now deleted before indexing, and their `NEXT` neighbors are joined.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
