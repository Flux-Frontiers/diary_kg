"""kg.py — DiaryKG: knowledge graph for diary and journal sources.

``DiaryKG`` orchestrates the full diary-to-KG pipeline:

1. **Build**: ``DiaryTransformer.ingest_to_corpus()`` segments the source diary
   into ``.md`` chunk files under ``.diarykg/corpus/``, then ``DocKG`` indexes
   the corpus into SQLite + a sqlite-vec vector store.

2. **Query / Pack**: ``DocKG`` provides semantic search; provenance is surfaced
   as the original source ``.txt`` (not the generated chunk file).

3. **Snapshots**: Point-in-time captures of corpus metrics stored under
   ``.diarykg/snapshots/`` with manifest and per-snapshot JSON files.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
from collections import Counter
from datetime import UTC, datetime, timedelta
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kg_utils.embedder import Embedder

    from diary_kg.snapshots import DiarySnapshotManager

from kg_utils.contract import NodeList
from kg_utils.embed import DEFAULT_MODEL as DEFAULT_MODEL
from kg_utils.embed import KNOWN_MODELS
from kg_utils.embedder import wrap_embedder
from kg_utils.stats import kg_stats, stats_from_store
from kg_utils.temporal import OCCURRED_START, parse_temporal, read_span, temporal_metadata
from kg_utils.validation import MAX_HOP, MAX_MAX_NODES, bounded_int

_FM_RE = re.compile(r"^---\n(.*?)\n---", re.DOTALL)
# What precedes a chunk's own text: frontmatter (text diaries only) and topics.
_PREAMBLE_RE = re.compile(r"\A(?:---\n.*?\n---\s*)?(?:\[Topics: [^\]\n]*\]\s*)?", re.DOTALL)
_WEEK_FILE = re.compile(r"(?:^|/)\d{4}-\d{2}-\d{2}_week\.md$")


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Return frontmatter key-value dict from a Markdown chunk file."""
    m = _FM_RE.match(text)
    if not m:
        return {}
    result: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ": " in line:
            k, _, v = line.partition(": ")
            result[k.strip()] = v.strip()
    return result


def _contract_keys(
    node_id: str,
    kind: str | None,
    timestamp: str | None,
    source: str,
    score: float,
    best: float,
    hop: int,
) -> dict[str, Any]:
    """The kg_utils contract keys of one result, beside DiaryKG's own.

    :param node_id: The node's ID.
    :param kind: The node's kind in the graph.
    :param timestamp: The entry's timestamp, used as its name.
    :param source: The diary's source file.
    :param score: The result's fused score, on the cosine scale.
    :param best: The best score in this result set.
    :param hop: Hops from the seed (0 for a seed).
    :return: ``id``, ``kind``, ``name``, ``module_path`` and ``relevance``.
    """
    return {
        "id": node_id,
        "kind": kind or "chunk",
        "name": timestamp or source,
        "module_path": source,
        "relevance": {"semantic": score, "score": score / best if best > 0 else 0.0, "hop": hop},
    }


def _temporal_for(timestamp: str | None, source_file: str | None = None) -> dict[str, str]:
    """Map a diary ``timestamp`` onto the shared temporal contract.

    **This is the only way DiaryKG produces contract keys.** The ``timestamp``
    column is the authored value; the contract is a derived view of it, computed
    by this function at build time and again at query time. Nothing writes the
    two from separate sources, so they can render the same date differently —
    ``1660-01-01T00:00`` against ``1660-01-01T00:00:00+00:00`` — without being
    able to disagree about which date it is.

    Keeping the column's raw form is deliberate. The contract's canonical form
    adds an explicit UTC offset to time-precision values, and writing that back
    into ``timestamp`` would silently rewrite every such entry in an existing
    corpus, changing what snapshots and displays show. Day-precision values are
    unaffected either way.

    A diary entry's date is when it *occurred*; DiaryKG has no separate record
    of when it was written down, so only ``occurred_start`` is emitted. Leaving
    ``occurred_end`` unset is deliberate rather than lossy — the contract reads
    an absent end as "as wide as the precision implies", so an entry dated to a
    day covers that whole day and one dated only by year covers the year.

    The exception is a Markdown file named ``YYYY-MM-DD_week.md``: it covers
    the seven days from its date, so ``occurred_end`` is the last of them.

    An unparseable timestamp yields ``{}`` rather than raising: one malformed
    frontmatter date must not fail a corpus build.

    :param timestamp: Frontmatter timestamp text, possibly empty or absent.
    :param source_file: The entry's source file, whose name may mark a week.
    :return: The temporal contract keys, or ``{}`` if there is no usable date.
    """
    if not timestamp:
        return {}
    try:
        end = None
        if source_file and _WEEK_FILE.search(source_file):
            end = datetime.fromisoformat(timestamp).date() + timedelta(days=6)
        return temporal_metadata(occurred_start=timestamp, occurred_end=end)
    except (ValueError, TypeError):
        return {}


def _split_chunk(text: str) -> tuple[str, str]:
    """Split a Markdown chunk into its section heading and its body.

    :param text: Chunk text as indexed: an optional ``[Topics: ...]`` line,
        the heading with any subheadings after ``>``, then the body.
    """
    heading, _, body = _PREAMBLE_RE.sub("", text).partition("\n\n")
    return heading.partition(" > ")[0], body


# Reciprocal-rank-fusion constant for blending dense (vector) + lexical (BM25)
# retrieval.  Mirrors doc_kg's DocKG fusion so exact-phrase diary queries surface
# the right entry instead of being buried by the embedding model.
_RRF_K = 60
# Synthetic score basis for chunks that surface only via the lexical channel
# (no dense rank): an exact-phrase BM25 hit is high-confidence, hence a high base
# score, with a small per-rank decay to keep lexical-only hits ordered.
_LEXICAL_SEED_BASE_SCORE = 0.88
_LEXICAL_SEED_STEP = 0.01
#: The most neighbors sqlite-vec returns from one search.
_MAX_KNN = 4096
#: Length an entry's opening is cut to in a listing.
_OPENING_CHARS = 300


class DiaryKG:
    """Knowledge graph for a diary or journal corpus.

    :param root: Project root directory.  The ``.diarykg/`` storage directory
        is created here.
    :param source_file: Relative path inside *root* to the diary ``.txt``
        source, or to a folder of dated Markdown files.  Required for the
        first ``build()``; subsequent calls read it from ``config.json`` when
        omitted.
    :param model: Sentence-transformer model name or alias.
    :param db_path: SQLite graph; ``None`` for ``<root>/.diarykg/graph.sqlite``.
    :param vectors_path: sqlite-vec store; ``None`` for
        ``<root>/.diarykg/vectors.sqlite``.
    :param embedder: An embedder the caller already holds, used to embed
        queries; ``None`` loads *model* on the first query.
    """

    KG_DIR = ".diarykg"

    def __init__(
        self,
        root: str | Path,
        source_file: str | None = None,
        model: str = DEFAULT_MODEL,
        *,
        db_path: str | Path | None = None,
        vectors_path: str | Path | None = None,
        embedder: Embedder | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self._source_file_override = source_file
        self._model = KNOWN_MODELS.get(model, model)
        self._embedder = embedder

        self._kg_dir = self.root / self.KG_DIR
        self._corpus_dir = self._kg_dir / "corpus"
        self._db_path = Path(db_path) if db_path else self._kg_dir / "graph.sqlite"
        self._vectors_path = Path(vectors_path) if vectors_path else self._kg_dir / "vectors.sqlite"
        self._config_path = self._kg_dir / "config.json"
        self._snapshot_dir = self._kg_dir / "snapshots"

        self._dockg: Any = None  # lazy-loaded

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def repo_root(self) -> Path:
        """Project root the ``.diarykg/`` directory lives in."""
        return self.root

    @property
    def db_path(self) -> Path:
        """SQLite graph database."""
        return self._db_path

    @property
    def vectors_path(self) -> Path:
        """sqlite-vec vector store."""
        return self._vectors_path

    @property
    def model_name(self) -> str:
        """Resolved sentence-transformer model name."""
        return self._model

    @property
    def source_path(self) -> Path | None:
        """Absolute path to the source diary file (if set / resolvable)."""
        sf = self._source_file_override or self._read_config().get("source_file")
        if sf:
            p = self.root / sf
            return p if p.exists() else Path(sf).resolve()
        return None

    @property
    def source_file(self) -> str | None:
        """Relative source file label (used in frontmatter + provenance)."""
        return self._source_file_override or self._read_config().get("source_file")

    def is_built(self) -> bool:
        """True if at least one database exists."""
        return self._db_path.exists() or self._vectors_path.exists()

    # ------------------------------------------------------------------
    # Config helpers
    # ------------------------------------------------------------------

    def _read_config(self) -> dict[str, Any]:
        if self._config_path.exists():
            try:
                return json.loads(self._config_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
        return {}

    def _write_config(self, data: dict[str, Any]) -> None:
        self._kg_dir.mkdir(parents=True, exist_ok=True)
        existing = self._read_config()
        existing.update(data)
        self._config_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------
    # Vector store wiring
    # ------------------------------------------------------------------

    def _dockg_vector_kwargs(self) -> dict[str, Any]:
        """Return the ``DocKG`` kwargs that pin this KG's vector store.

        The backend is pinned rather than left on DocKG's ``"auto"`` default:
        ``auto`` resolves per-store from what happens to be on disk, so a
        directory left over from a pre-0.94.0 build would silently pull an
        existing corpus back onto the retired backend.

        ``vectors_path`` is passed explicitly even though DocKG would derive the
        same sidecar, so the location this class reports (to ``diarykg status``
        and to the KGRAG registry's ``KGEntry.vectors_path``) is the location
        DocKG actually writes.

        DocKG's own retired-backend parameter is deliberately **not** passed.
        It is only forwarded to ``SemanticIndex`` for metadata and for a lazy
        fallback that an explicitly pinned backend never reaches, so leaving it
        at DocKG's default is inert here — nothing reads it, and nothing creates
        the directory it names.

        :return: Keyword arguments for :class:`~doc_kg.kg.DocKG`.
        """
        return {
            "vector_backend": "sqlite-vec",
            "vectors_path": str(self._vectors_path),
        }

    def _dockg_cli_vector_args(self) -> list[str]:
        """Return the ``dockg`` CLI flags matching :meth:`_dockg_vector_kwargs`.

        Used by the subprocess fallback taken when ``doc_kg`` is installed as a
        CLI but not importable in this interpreter. Only the store path: doc-kg
        0.29.0 removed ``--vector-backend`` with LanceDB, sqlite-vec being the
        only backend, and rejects the flag.

        :return: Argument list to splice into a ``dockg build`` invocation.
        """
        return ["--vectors-path", str(self._vectors_path)]

    # ------------------------------------------------------------------
    # Lazy DocKG loader
    # ------------------------------------------------------------------

    def _load_dockg(self) -> Any:
        if self._dockg is not None:
            return self._dockg
        try:
            from doc_kg.kg import DocKG  # pylint: disable=import-outside-toplevel
        except ImportError as exc:
            raise ImportError(
                "doc-kg is not installed. Install it with: pip install doc-kg"
            ) from exc
        if not self.is_built():
            raise RuntimeError("DiaryKG is not built yet. Run DiaryKG.build() first.")
        self._dockg = DocKG(
            corpus_root=str(self._corpus_dir),
            db_path=str(self._db_path),
            model=self._model,
            embedder=self._embedder,
            **self._dockg_vector_kwargs(),
        )
        return self._dockg

    @staticmethod
    def _source_from_node(node: dict[str, Any], fallback_sf: str | None) -> str:
        """Extract original source file label from a DocKG result node."""
        meta = node.get("metadata") or {}
        return meta.get("source_file") or fallback_sf or node.get("file_path") or ""

    @staticmethod
    def _timestamp_from_node(node: dict[str, Any]) -> str | None:
        meta = node.get("metadata") or {}
        return meta.get("timestamp")

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(
        self,
        batch_size: int = 0,
        seed: int | None = None,
        max_chunks_per_entry: int = 0,
        chunking_strategy: str = "sentence_group",
        chunk_size: int = 512,
        sentences_per_chunk: int = 4,
        workers: int = 1,
        topics_file: str | None = None,
        wipe: bool = False,
        embed_cache: str | None = None,
        embed_model: str = DEFAULT_MODEL,
        embed_workers: int = 0,
    ) -> int:
        """Run the full build pipeline: ingest → index.

        1. ``DiaryTransformer.ingest_to_corpus()`` → ``.diarykg/corpus/*.md``
        2. ``dockg build`` → ``.diarykg/graph.sqlite`` + ``.diarykg/vectors.sqlite``
        3. (optional) ``diary_embedder`` → JSON embedding cache

        :param batch_size: Entries to sample (``0`` = all).
        :param seed: RNG seed for reproducible sampling.
        :param max_chunks_per_entry: Max chunks emitted per entry of a text
            diary; a cap drops the rest of the entry, 0 keeps every chunk.
            Markdown entries keep every chunk.
        :param chunking_strategy: ``sentence_group`` | ``semantic`` | ``hybrid``.
        :param chunk_size: Max characters per chunk.
        :param sentences_per_chunk: Sentences per chunk for sentence_group/hybrid.
        :param workers: Parallel workers for feature extraction.
        :param topics_file: Path to YAML topics override. Remembered in
            ``config.json``, so a later build without it uses the same topics.
        :param wipe: Delete existing corpus, DBs and chunk cache before
            rebuilding. Without it, a text diary's chunk cache is reused while
            it is newer than the source, and a sample (``batch_size`` > 0) is
            added to the chunks already in the corpus.
        :param embed_cache: Path for the JSON embedding cache written by
            ``diary_embedder``.  Pass ``None`` (default) to skip.
        :param embed_model: HuggingFace model id for embedding
            (default: ``BAAI/bge-small-en-v1.5``).
        :param embed_workers: Parallel workers for embedding (0 = cpu_count).
        :return: Number of ``.md`` chunk files written.
        :raises ValueError: If no source file is configured, or the source is
            a folder with no dated Markdown files or a text file with no
            diary entries. The existing index is left in place.
        """
        sf = self.source_file
        if not sf:
            raise ValueError(
                "source_file is required for build(). Pass it to DiaryKG() or --source."
            )

        src_path = self.root / sf
        if not src_path.exists():
            src_path = Path(sf)
        if not src_path.exists():
            raise FileNotFoundError(f"Source file not found: {sf}")

        if topics_file:
            topics_file = str(Path(topics_file).resolve())
        else:
            topics_file = self._read_config().get("topics_file")
        if topics_file and not Path(topics_file).exists():
            raise FileNotFoundError(f"Topics file not found: {topics_file}")

        # Load the NLP models before wiping: DiaryTransformer exits when the
        # spaCy model is missing, and a wipe ahead of that leaves no index.
        from diary_transformer import DiaryTransformer  # pylint: disable=import-outside-toplevel
        from diary_transformer.markdown import (  # pylint: disable=import-outside-toplevel
            dated_files,
        )
        from diary_transformer.parser import (  # pylint: disable=import-outside-toplevel
            parse_diary_file,
        )

        # Also before wiping: a source with no entries would leave an empty index.
        if src_path.is_dir():
            if not dated_files(src_path)[0]:
                raise ValueError(f"No dated Markdown files in {src_path}")
        elif not parse_diary_file(str(src_path)):
            raise ValueError(
                f"No diary entries in {src_path}. Each line must read: "
                "TIMESTAMP | TYPE | CATEGORY | CONTENT"
            )

        dt = DiaryTransformer(
            max_chunk_length=chunk_size,
            num_workers=workers,
            topics_file=topics_file,
            chunking_strategy=chunking_strategy,
            sentences_per_chunk=sentences_per_chunk,
        )

        if wipe:
            import shutil  # pylint: disable=import-outside-toplevel

            # Close before unlinking: an open connection to a deleted file keeps
            # the old database alive behind the new one.
            self.close()
            if self._corpus_dir.exists():
                shutil.rmtree(self._corpus_dir)
            for db_file in (self._db_path, self._vectors_path):
                if db_file.exists():
                    db_file.unlink()
            # Also wipe the DiaryTransformer chunk cache adjacent to the source file
            stem = src_path.stem
            for ext in ("_chunks.json", "_chunks.pkl"):
                cache_file = src_path.parent / f"{stem}{ext}"
                if cache_file.exists():
                    cache_file.unlink()
                    print(f"Wiped chunk cache: {cache_file}")
            print("Wiped existing corpus + databases.")
        elif not batch_size:
            # Every entry is written again below, so a chunk file left from an
            # earlier build would only bring back deleted or renumbered text.
            for chunk_file in self._corpus_dir.glob("entry_*_chunk_*.md"):
                chunk_file.unlink()

        self._corpus_dir.mkdir(parents=True, exist_ok=True)

        # Step 1 — ingest via DiaryTransformer
        n = dt.ingest_to_corpus(
            str(src_path),
            str(self._corpus_dir),
            batch_size=batch_size,
            seed=seed,
            max_chunks_per_entry=max_chunks_per_entry,
            source_file=sf,
            embed_cache=embed_cache,
            embed_model=embed_model,
            embed_workers=embed_workers,
        )

        # Reuse DiaryTransformer's already-loaded SentenceTransformer for DocKG.
        # Both now use the same model (DEFAULT_MODEL); loading a second instance
        # on MPS while the first is still live triggers SIGBUS on the first batch.
        shared_embedder = wrap_embedder(dt.sentence_model, self._model)
        del dt

        # Step 2 — build DocKG index
        print(f"Building DocKG index for {self._corpus_dir}...")
        try:
            from doc_kg.kg import DocKG  # pylint: disable=import-outside-toplevel

            dockg = DocKG(
                corpus_root=str(self._corpus_dir),
                db_path=str(self._db_path),
                model=self._model,
                embedder=shared_embedder,
                **self._dockg_vector_kwargs(),
                **self._dockg_chunk_kwargs(),
            )
            self._build_dockg(dockg)
            self._dockg = dockg
        except ImportError:
            # Fallback: invoke dockg CLI
            subprocess.run(
                [
                    "dockg",
                    "build",
                    "--repo",
                    str(self._corpus_dir),
                    "--sqlite",
                    str(self._db_path),
                    *self._dockg_cli_vector_args(),
                    "--no-similar",
                ],
                check=True,
            )

        # Step 3 — inject classifier topic edges into the DocKG graph
        n_edges = self._inject_topic_edges()
        print(f"Injected {n_edges} classifier HAS_TOPIC edges.")

        # Step 4 — enrich SQLite nodes with diary frontmatter metadata
        n_enriched = self._enrich_metadata()
        print(f"Enriched {n_enriched} chunk nodes with diary metadata.")

        # Persist config
        self._write_config(
            {
                "source_file": sf,
                "built_at": datetime.now(UTC).isoformat(),
                "chunk_count": n,
                "batch_size": batch_size,
                "chunking_strategy": chunking_strategy,
                "chunk_size": chunk_size,
                "topics_file": topics_file,
            }
        )

        print(f"DiaryKG build complete: {n} chunks indexed.")
        return n

    def rebuild_index(self) -> None:
        """Re-run DocKG indexing on the existing corpus, skipping ingest.

        Use this when the corpus ``.md`` files are already up-to-date but the
        vector / SQLite index needs to be rebuilt — e.g. after changing the
        embedding model or fixing an index-build bug.

        :raises FileNotFoundError: If the corpus directory doesn't exist.
        """
        if not self._corpus_dir.exists():
            raise FileNotFoundError(
                f"Corpus not found: {self._corpus_dir}. Run 'diarykg build' first."
            )

        # Wipe only the index, keep corpus files.  Close first: an open
        # connection to a deleted file keeps the old index alive behind the new.
        self.close()
        for db_file in (self._db_path, self._vectors_path):
            if db_file.exists():
                db_file.unlink()

        print(f"Building DocKG index for {self._corpus_dir}...")
        try:
            from doc_kg.kg import DocKG  # pylint: disable=import-outside-toplevel

            dockg = DocKG(
                corpus_root=str(self._corpus_dir),
                db_path=str(self._db_path),
                model=self._model,
                **self._dockg_vector_kwargs(),
                **self._dockg_chunk_kwargs(),
            )
            self._build_dockg(dockg, discover_similar=False)
            self._dockg = dockg
        except ImportError:
            import subprocess  # pylint: disable=import-outside-toplevel

            subprocess.run(
                [
                    "dockg",
                    "build",
                    "--repo",
                    str(self._corpus_dir),
                    "--sqlite",
                    str(self._db_path),
                    *self._dockg_cli_vector_args(),
                    "--no-similar",
                ],
                check=True,
            )

        n_edges = self._inject_topic_edges()
        print(f"Injected {n_edges} classifier HAS_TOPIC edges.")
        n_enriched = self._enrich_metadata()
        print(f"Enriched {n_enriched} chunk nodes with diary metadata.")

    def _is_markdown(self) -> bool:
        """True if the source is a folder of Markdown files, not a text diary."""
        return self.source_path is not None and self.source_path.is_dir()

    def _dockg_chunk_kwargs(self) -> dict[str, Any]:
        """Return the ``DocKG`` kwargs that keep a Markdown chunk file whole.

        Those files are already chunks, split where the Markdown allows it.
        DocKG's default chunker would split them again, by sentence.

        :return: Keyword arguments for :class:`~doc_kg.kg.DocKG`.
        """
        if not self._is_markdown():
            return {}
        return {"chunk_strategy": "fixed", "chunk_size": sys.maxsize}

    def _build_dockg(self, dockg: Any, *, discover_similar: bool = True) -> None:
        """Build the DocKG graph, then its vectors.

        DocKG reads a chunk file's frontmatter as text. It is taken back out
        before anything is embedded, so results and vectors hold only what the
        author wrote. A text diary's ``[Topics: ...]`` line goes too. Left in,
        the two made up most of the first chunk of every text-diary entry, and
        that chunk could not be found by its own words.

        :param dockg: The DocKG to build.
        :param discover_similar: Link similar chunks after indexing.
        """
        import sqlite3  # pylint: disable=import-outside-toplevel

        # A Markdown journal keeps its topics line in the stored text.
        preamble = _FM_RE if self._is_markdown() else _PREAMBLE_RE
        dockg.build_graph(wipe=True)
        with sqlite3.connect(str(self._db_path)) as con:
            rows = con.execute(
                "SELECT id, text FROM nodes WHERE (text LIKE '---%' OR text LIKE '[Topics:%')"
                " AND kind IN ('chunk', 'document')"
            ).fetchall()
            con.executemany(
                "UPDATE nodes SET text=? WHERE id=?",
                [(preamble.sub("", text).strip(), node_id) for node_id, text in rows],
            )
        con.close()
        self._drop_empty_chunks()
        dockg.store.rebuild_fts()
        dockg.build_index(wipe=True, discover_similar=discover_similar)

    def _drop_empty_chunks(self) -> int:
        """Delete chunks that hold nothing but a preamble, keeping reading order.

        DocKG can split a chunk file's frontmatter and topics line into a chunk
        of its own. Stripped, it is empty, and embedded it would be a bare
        ``KIND/NAME/FILE`` header that matches every query a little. Each one's
        ``NEXT`` neighbors are joined so reading order skips it.

        :return: Number of chunks deleted.
        """
        import sqlite3  # pylint: disable=import-outside-toplevel

        with sqlite3.connect(str(self._db_path)) as con:
            empty = [
                node_id
                for node_id, text in con.execute("SELECT id, text FROM nodes WHERE kind='chunk'")
                if not _PREAMBLE_RE.sub("", text or "").strip()
            ]
            for node_id in empty:
                before = [
                    r[0]
                    for r in con.execute(
                        "SELECT src FROM edges WHERE rel='NEXT' AND dst=?", (node_id,)
                    )
                ]
                after = [
                    r[0]
                    for r in con.execute(
                        "SELECT dst FROM edges WHERE rel='NEXT' AND src=?", (node_id,)
                    )
                ]
                con.executemany(
                    "INSERT OR IGNORE INTO edges (src, rel, dst) VALUES (?, 'NEXT', ?)",
                    [(b, a) for b in before for a in after],
                )
                con.execute("DELETE FROM edges WHERE src=? OR dst=?", (node_id, node_id))
                con.execute("DELETE FROM nodes WHERE id=?", (node_id,))
        con.close()
        return len(empty)

    def _inject_topic_edges(self) -> int:
        """Inject classifier-derived topic nodes and HAS_TOPIC edges into the graph.

        Reads ``topics:`` frontmatter from every corpus ``.md`` file, looks up
        all DocKG chunk nodes that originate from that file, then upserts a
        ``topic`` node and a ``HAS_TOPIC`` edge (with classifier confidence) for
        each topic.  Uses ``INSERT OR REPLACE`` so repeated builds stay idempotent.

        :return: Number of HAS_TOPIC edges written.
        """
        import json as _json  # pylint: disable=import-outside-toplevel
        import sqlite3  # pylint: disable=import-outside-toplevel

        if not self._db_path.exists() or not self._corpus_dir.exists():
            return 0

        md_files = sorted(self._corpus_dir.glob("*.md"))
        if not md_files:
            return 0

        edges_written = 0

        with sqlite3.connect(str(self._db_path)) as con:
            cur = con.cursor()

            for md_path in md_files:
                text = md_path.read_text(encoding="utf-8")
                fm = _parse_frontmatter(text)
                topics_raw = fm.get("topics", "").strip()
                if not topics_raw:
                    continue

                # Parse "name:score,name:score" pairs
                topic_scores: dict[str, float] = {}
                for pair in topics_raw.split(","):
                    pair = pair.strip()
                    if ":" in pair:
                        name, _, score_str = pair.rpartition(":")
                        try:
                            topic_scores[name.strip()] = float(score_str)
                        except ValueError:
                            pass
                    elif pair:
                        topic_scores[pair] = 1.0

                if not topic_scores:
                    continue

                # Find all DocKG chunk nodes for this file
                filename = md_path.name
                cur.execute(
                    "SELECT id FROM nodes WHERE kind='chunk' AND file_path=?",
                    (filename,),
                )
                chunk_ids = [row[0] for row in cur.fetchall()]
                if not chunk_ids:
                    continue

                for topic_name, score in topic_scores.items():
                    # Derive stable topic node ID matching DocKG's convention
                    slug = re.sub(r"[^a-z0-9]+", "-", topic_name.lower()).strip("-")
                    topic_id = f"topic:{slug}"
                    topic_label = topic_name.replace("_", " ")

                    # Upsert topic node
                    cur.execute(
                        "INSERT OR REPLACE INTO nodes"
                        " (id, kind, name, title, text)"
                        " VALUES (?, 'topic', ?, ?, ?)",
                        (topic_id, f"topic:{topic_name}", topic_id, topic_label),
                    )

                    for chunk_id in chunk_ids:
                        evidence = _json.dumps(
                            {"confidence": round(score, 4), "source": "classifier"},
                            separators=(",", ":"),
                        )
                        cur.execute(
                            "INSERT OR REPLACE INTO edges (src, rel, dst, evidence)"
                            " VALUES (?, 'HAS_TOPIC', ?, ?)",
                            (chunk_id, topic_id, evidence),
                        )
                        edges_written += 1

            con.commit()

        return edges_written

    def _enrich_metadata(self) -> int:
        """Enrichment pass: store diary frontmatter fields into the SQLite nodes table.

        Adds columns ``timestamp``, ``category``, ``context``, and
        ``diary_source_file`` to the DocKG ``nodes`` table (idempotent), then
        populates them from each corpus chunk's ``.md`` frontmatter.

        Also writes ``metadata`` — the shared :mod:`kg_utils.temporal` contract,
        derived from the same frontmatter timestamp. The bespoke ``timestamp``
        column stays exactly as it was, because DiaryKG's own layouts and
        queries read it; the contract is written alongside so that a *federated*
        query can scope this KG by time without knowing DiaryKG's private column
        names.

        :return: Number of chunk rows updated.
        """
        import sqlite3  # pylint: disable=import-outside-toplevel

        if not self._db_path.exists() or not self._corpus_dir.exists():
            return 0

        md_files = sorted(self._corpus_dir.glob("*.md"))
        if not md_files:
            return 0

        n_updated = 0
        with sqlite3.connect(str(self._db_path)) as con:
            for col in ("timestamp", "category", "context", "diary_source_file", "metadata"):
                try:
                    con.execute(f"ALTER TABLE nodes ADD COLUMN {col} TEXT")
                except sqlite3.OperationalError:
                    pass  # column already exists
            con.commit()

            for md_path in md_files:
                fm = _parse_frontmatter(md_path.read_text(encoding="utf-8"))
                if not fm:
                    continue
                # `timestamp` is the authored value; `metadata` is a derived view
                # of it, never written from a separate source. Query time derives
                # it the same way, from the same column, via the same function —
                # so the two can express the same date differently but cannot
                # disagree about it. `test_metadata_is_a_derived_view_of_timestamp`
                # pins that.
                raw_timestamp = fm.get("timestamp")
                temporal = _temporal_for(raw_timestamp, fm.get("source_file"))
                con.execute(
                    """
                    UPDATE nodes
                       SET timestamp=?, category=?, context=?, diary_source_file=?,
                           metadata=?
                     WHERE kind='chunk' AND file_path=?
                    """,
                    (
                        raw_timestamp,
                        fm.get("category"),
                        fm.get("context"),
                        fm.get("source_file"),
                        (json.dumps(temporal, ensure_ascii=False) if temporal else None),
                        md_path.name,
                    ),
                )
                n_updated += con.execute("SELECT changes()").fetchone()[0]
            con.commit()

        return n_updated

    # ------------------------------------------------------------------
    # Query / Pack
    # ------------------------------------------------------------------

    def _window(self, date_from: str | None, date_to: str | None) -> set[str] | None:
        """Return the chunks dated inside a period.

        :param date_from: First date, ISO at any precision; empty or ``None``
            for no lower bound.
        :param date_to: Last date, inclusive and as wide as it is written
            (``2026-10`` is all of October); empty or ``None`` for no upper bound.
        :return: Chunk IDs, or ``None`` if neither bound is given.
        :raises ValueError: If a bound is not an ISO date, or *date_from* is
            after *date_to*.
        """
        for bound in (date_from, date_to):
            try:
                parse_temporal(bound)
            except ValueError as exc:
                raise ValueError(
                    f"not a date: {bound!r} (use 2026, 2026-10 or 2026-10-06)"
                ) from exc
        if not (date_from or date_to):
            return None
        if date_from and date_to:
            last = read_span({OCCURRED_START: date_to})
            if last and not last.overlaps(date_from):
                raise ValueError(f"date_from {date_from!r} is after date_to {date_to!r}")
        inside: dict[tuple[str, str], bool] = {}
        ids = set()
        for node_id, timestamp, source in self._chunk_rows("id, timestamp, diary_source_file"):
            key = (timestamp, source)
            if key not in inside:
                span = read_span(_temporal_for(timestamp, source))
                inside[key] = bool(span and span.overlaps(date_from, date_to))
            if inside[key]:
                ids.add(node_id)
        return ids

    def _chunk_rows(self, columns: str) -> list[tuple]:
        """Read *columns* of every chunk, in ID order.

        :param columns: Comma-separated column names of the ``nodes`` table.
        :raises RuntimeError: If the diary has not been built.
        """
        import sqlite3  # pylint: disable=import-outside-toplevel

        if not self._db_path.exists():
            raise RuntimeError("DiaryKG is not built. Run `diarykg build` first.")
        with sqlite3.connect(str(self._db_path)) as con:
            return con.execute(
                f"SELECT {columns} FROM nodes WHERE kind='chunk' ORDER BY id"
            ).fetchall()

    def entries(self, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
        """List what the diary holds for a period, in date order.

        Nothing is ranked or left out, and no model is loaded: this answers
        "what happened in October", where :meth:`query` answers "what happened
        in October about X". A folder of Markdown files gives one item per
        file; a text diary, one per day.

        :param date_from: First date, ISO at any precision; ``None`` for the start.
        :param date_to: Last date, inclusive and as wide as it is written
            (``2026-10`` is all of October); ``None`` for the end.
        :return: Dicts with ``timestamp``, ``source_file``, ``title`` (the
            first heading), ``opening`` (the first lines, shortened),
            ``sections`` (the headings after the first), ``chunks`` (how many)
            and ``metadata`` (the shared temporal contract). A text diary has
            no headings, so its ``title`` and ``sections`` are empty.
        :raises ValueError: If a bound is not an ISO date, or the two are reversed.
        :raises RuntimeError: If the diary has not been built.
        """
        window = self._window(date_from, date_to)
        rows = [
            (timestamp or "", source or "", text or "")
            for node_id, timestamp, source, text in self._chunk_rows(
                "id, timestamp, diary_source_file, text"
            )
            if window is None or node_id in window
        ]
        rows.sort(key=lambda r: r[:2])  # rows of one file stay in ID order
        found = []
        for (_day, source), group in groupby(rows, lambda r: (r[0][:10], r[1])):
            chunks = list(group)
            headings: list[str] = []
            opening = _PREAMBLE_RE.sub("", chunks[0][2])
            if source.endswith(".md"):
                headings = list(dict.fromkeys(_split_chunk(c[2])[0] for c in chunks))
                opening = _split_chunk(chunks[0][2])[1]
            found.append(
                {
                    "timestamp": chunks[0][0],
                    "source_file": source,
                    "title": headings[0] if headings else "",
                    "opening": textwrap.shorten(opening, _OPENING_CHARS, placeholder=" ..."),
                    "sections": headings[1:],
                    "chunks": len(chunks),
                    "metadata": _temporal_for(chunks[0][0], source),
                }
            )
        return found

    def _fused_chunk_seeds(
        self, dockg: Any, q: str, k: int, window: set[str] | None = None
    ) -> list[tuple[str, float]]:
        """Rank chunk seeds by fusing dense (vector) + lexical (BM25) retrieval.

        Blends the dense vector search with the FTS5/BM25 lexical channel via
        reciprocal rank fusion so exact-phrase queries surface the right diary
        entry instead of being buried by the embedding model.  Degrades to pure
        dense ranking when the corpus has no lexical index (``nodes_fts`` absent
        on diaries built before doc-kg 0.15.6).

        :param dockg: The backing :class:`~doc_kg.kg.DocKG` instance.
        :param q: Natural-language query string.
        :param k: Number of fused chunk seeds to keep.
        :param window: Chunk IDs to rank among, from :meth:`_window`; ``None``
            for the whole diary. Both channels are cut to it before they rank.
        :return: ``(chunk_node_id, score)`` pairs ordered best-first.
        """
        # Topic, keyword and entity nodes are short and would outrank most chunks.
        where = "kind = 'chunk'"
        if window is not None:
            quoted = ("'" + i.replace("'", "''") + "'" for i in window)
            where = f"id IN ({', '.join(quoted)})"
        dense = dockg.index.search(q, k=min(k * 15, _MAX_KNN), where=where)
        # k*3 oversampling (not k*15) prevents OR-fallback floods from evicting dense hits.
        if window is None:
            lex_ids = dockg.store.search_lexical(q, limit=k * 3)
        else:
            matches = dockg.store.search_lexical(q, limit=sys.maxsize)
            lex_ids = [i for i in matches if i in window][: k * 3]

        dense_dist = {h.id: h.distance for h in dense}
        lex_rank = {i: r for r, i in enumerate(lex_ids)}

        scores: dict[str, float] = {}
        for r, h in enumerate(dense):
            scores[h.id] = scores.get(h.id, 0.0) + 1.0 / (_RRF_K + r)
        for i, r in lex_rank.items():
            scores[i] = scores.get(i, 0.0) + 1.0 / (_RRF_K + r)

        # RRF selects the seed set; the displayed score is the stronger of the
        # two channels (a high-confidence lexical hit must outrank a so-so dense
        # one) so the returned order and the scores stay consistent.
        order = sorted(scores, key=lambda i: -scores[i])[:k]
        # Anchor lexical scores just behind the best dense hit so OR-fallback
        # noise can't outrank genuine semantic matches on this corpus.
        best_dense = max((1.0 - d for d in dense_dist.values()), default=_LEXICAL_SEED_BASE_SCORE)
        fused: list[tuple[str, float]] = []
        for nid in order:
            dense_score = max(0.0, 1.0 - dense_dist[nid]) if nid in dense_dist else 0.0
            lex_score = (
                best_dense - _LEXICAL_SEED_STEP * (lex_rank[nid] + 1) if nid in lex_rank else 0.0
            )
            fused.append((nid, max(dense_score, lex_score)))
        fused.sort(key=lambda t: -t[1])
        return fused

    def _ranked(
        self,
        dockg: Any,
        q: str,
        *,
        k: int,
        hop: int,
        rels: tuple[str, ...] | list[str] | None,
        max_nodes: int | None,
        min_score: float = 0.0,
        window: set[str] | None = None,
    ) -> list[tuple[str, float, int, str]]:
        """Rank the fused chunk seeds, then the nodes *hop* graph hops from them.

        With ``hop=0`` this is exactly the fused seed list. Each expanded node
        is ranked after every seed, by hop distance and then by the score of
        the seed it was reached from, and scored ``seed_score / (1 + hops)``.

        :param dockg: The backing :class:`~doc_kg.kg.DocKG` instance.
        :param q: Natural-language query string.
        :param k: Number of fused chunk seeds.
        :param hop: Graph hops to expand from the seeds (0-5).
        :param rels: Relations to expand along; ``None`` for DocKG's defaults.
        :param max_nodes: Most results, seeds included; ``None`` for no cap.
        :param min_score: Drop results scoring below this, before the cap.
        :param window: Chunk IDs results must come from; ``None`` for any node.
        :return: ``(node_id, score, hop, via_seed)`` tuples, best first.
        :raises ValueError: If *hop* or *max_nodes* is out of range.
        """
        bounded_int("hop", hop, 0, MAX_HOP)
        if max_nodes is not None:
            bounded_int("max_nodes", max_nodes, 1, MAX_MAX_NODES)
        if window is not None and not window:
            return []
        fused = self._fused_chunk_seeds(dockg, q, k, window)
        ranked = [(nid, score, 0, nid) for nid, score in fused]
        if hop and fused:
            seed_score = dict(fused)
            expand_kw: dict[str, Any] = {"hop": hop}
            if rels:
                expand_kw["rels"] = tuple(rels)
            # Best seed first: DocKG credits a node reached from two seeds at
            # the same hop to the first of them (fleet item 138).
            seeds = [nid for nid, _ in fused]
            reached = [
                (nid, m)
                for nid, m in dockg.store.expand(seeds, **expand_kw).items()
                if nid not in seed_score and (window is None or nid in window)
            ]
            reached.sort(key=lambda t: (t[1].best_hop, -seed_score[t[1].via_seed], t[0]))
            ranked += [
                (nid, seed_score[m.via_seed] / (1 + m.best_hop), m.best_hop, m.via_seed)
                for nid, m in reached
            ]
        ranked = [r for r in ranked if r[1] >= min_score]
        return ranked if max_nodes is None else ranked[:max_nodes]

    def query(
        self,
        q: str,
        k: int = 8,
        min_score: float = 0.0,
        *,
        hop: int = 0,
        max_nodes: int | None = None,
        rels: tuple[str, ...] | list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> NodeList:
        """Semantic search over the diary corpus.

        Hybrid dense + lexical (BM25) search over chunk nodes, with scores and
        diary metadata sourced from the enriched SQLite ``nodes`` table. With
        ``hop`` > 0 the graph neighbourhood of those chunks follows them
        (adjacent entries, shared topics), ranked after every seed.

        :param q: Natural-language query string.
        :param k: Number of chunk seeds.
        :param min_score: Drop results scoring below this.
        :param hop: Graph hops to expand from the seeds (0-5, default 0: seeds only).
        :param max_nodes: Most results, seeds included; ``None`` for no cap.
        :param rels: Relations to expand along; ``None`` for DocKG's defaults.
        :param date_from: Search only entries from this date on, ISO at any
            precision. Dates apply before ranking, to the expanded nodes too,
            so undated ones (topics, documents) are left out.
        :param date_to: Last date, inclusive and as wide as it is written
            (``2026-10`` is all of October).
        :return: A list (whose ``.nodes`` is itself) of result dicts with keys:
            ``score``, ``summary``, ``source_file``, ``timestamp``,
            ``category``, ``context``, ``metadata`` (the shared temporal
            contract, for federated time-scoped queries), ``node_id``, ``hop``
            (0 for a seed) and ``via_seed``; and the kg_utils contract keys
            ``id``, ``kind``, ``name`` (the timestamp, else the source file),
            ``docstring`` (the summary), ``module_path`` (the source file) and
            ``relevance``. ``relevance.semantic`` is ``score``, the fused
            dense and lexical score on the cosine scale; ``relevance.score``
            is that over the best result's.
        """
        import sqlite3  # pylint: disable=import-outside-toplevel

        dockg = self._load_dockg()
        sf = self.source_file

        ranked = self._ranked(
            dockg,
            q,
            k=k,
            hop=hop,
            rels=rels,
            max_nodes=max_nodes,
            min_score=min_score,
            window=self._window(date_from, date_to),
        )
        if not ranked:
            return NodeList()

        best = max(score for _, score, _, _ in ranked)
        hits = NodeList()
        with sqlite3.connect(str(self._db_path)) as con:
            for node_id, score, hops, via_seed in ranked:
                row = con.execute(
                    """
                    SELECT text, timestamp, category, context, diary_source_file, file_path, kind
                      FROM nodes WHERE id=?
                    """,
                    (node_id,),
                ).fetchone()
                if not row:
                    continue
                text, timestamp, category, context, diary_sf, file_path, kind = row
                source = diary_sf or sf or file_path or ""
                hits.append(
                    {
                        **_contract_keys(node_id, kind, timestamp, source, score, best, hops),
                        "docstring": (text or "")[:120],
                        "node_id": node_id,
                        "score": score,
                        "summary": (text or "")[:120],
                        "source_file": source,
                        "timestamp": timestamp or "",
                        "category": category or "",
                        "context": context or "",
                        "metadata": _temporal_for(timestamp, source),
                        "hop": hops,
                        "via_seed": via_seed,
                    }
                )
        return hits

    def pack(
        self,
        q: str,
        k: int = 8,
        context: int = 5,
        min_score: float = 0.0,
        *,
        hop: int = 0,
        max_nodes: int | None = None,
        rels: tuple[str, ...] | list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> NodeList:
        """Return source snippets for LLM ingestion.

        :param q: Natural-language query string.
        :param k: Number of chunk seeds.
        :param context: Accepted for the kg_utils contract. A snippet names the
            diary's source file, where the entry's line span is not recorded,
            so there are no lines to widen and this has no effect.
        :param min_score: Drop results scoring below this.
        :param hop: Graph hops to expand from the seeds (0-5, default 0: seeds only).
        :param max_nodes: Most snippets, seeds included; ``None`` for no cap.
        :param rels: Relations to expand along; ``None`` for DocKG's defaults.
        :param date_from: Search only entries from this date on, ISO at any
            precision. Dates apply before ranking, to the expanded nodes too,
            so undated ones (topics, documents) are left out.
        :param date_to: Last date, inclusive and as wide as it is written
            (``2026-10`` is all of October).
        :return: A list (whose ``.nodes`` is itself) of snippet dicts with
            keys: ``content``, ``source_file``, ``timestamp``, ``score``,
            ``node_id``, ``hop``, ``via_seed``, and ``metadata`` carrying the
            shared temporal contract; and the kg_utils contract keys ``id``,
            ``kind``, ``name``, ``module_path``, ``relevance`` and
            ``snippet`` (``path`` the source file, ``text`` the content,
            ``start`` and ``end`` None).
        """
        del context  # no line span to widen
        import sqlite3  # pylint: disable=import-outside-toplevel

        dockg = self._load_dockg()
        sf = self.source_file

        ranked = self._ranked(
            dockg,
            q,
            k=k,
            hop=hop,
            rels=rels,
            max_nodes=max_nodes,
            min_score=min_score,
            window=self._window(date_from, date_to),
        )
        if not ranked:
            return NodeList()

        best = max(score for _, score, _, _ in ranked)
        snippets = NodeList()
        with sqlite3.connect(str(self._db_path)) as con:
            for node_id, score, hops, via_seed in ranked:
                row = con.execute(
                    """
                    SELECT text, timestamp, diary_source_file, file_path, kind
                      FROM nodes WHERE id=?
                    """,
                    (node_id,),
                ).fetchone()
                if not row:
                    continue
                text, timestamp, diary_sf, file_path, kind = row
                source = diary_sf or sf or file_path or ""
                snippets.append(
                    {
                        **_contract_keys(node_id, kind, timestamp, source, score, best, hops),
                        "snippet": {"path": source, "text": text or "", "start": None, "end": None},
                        "node_id": node_id,
                        "score": score,
                        "content": text or "",
                        "source_file": source,
                        "timestamp": timestamp or "",
                        "metadata": _temporal_for(timestamp, source),
                        "hop": hops,
                        "via_seed": via_seed,
                    }
                )
        return snippets

    def node(self, node_id: str) -> dict[str, Any] | None:
        """Fetch one node of the diary graph by its ID.

        Reads the graph only; never loads the embedding model.

        :param node_id: Node ID, e.g. a ``chunk:`` ID from :meth:`query`.
        :return: The node dict, or ``None`` if there is no such node.
        """
        return self._load_dockg().node(node_id)

    def neighbors(
        self,
        node_id: str,
        *,
        rels: tuple[str, ...] | list[str] | None = None,
        direction: str = "both",
        limit: int = 50,
    ) -> dict[str, Any] | None:
        """Return a node's one-hop neighbourhood: its edges and the nodes at their far ends.

        The same contract as :meth:`kg_utils.pipeline.KGModule.neighbors`,
        answered by the backing DocKG: an entry's adjacent chunks (NEXT), its
        topics (HAS_TOPIC), similar entries (SIMILAR_TO). Graph only.

        :param node_id: The node whose neighbours to return.
        :param rels: Relation types to follow, or ``None`` for all of them.
        :param direction: ``"out"``, ``"in"`` or ``"both"``.
        :param limit: Maximum number of edges, between 1 and 500.
        :return: ``{"node": ..., "edges": [...], "nodes": [...]}``, or ``None``
            if *node_id* is not in the graph.
        :raises ValueError: On an empty *node_id*, an unknown *direction* or an
            out-of-range *limit*.
        """
        return self._load_dockg().neighbors(node_id, rels=rels, direction=direction, limit=limit)

    # ------------------------------------------------------------------
    # Info / Stats / Analyze
    # ------------------------------------------------------------------

    def info(self) -> dict[str, Any]:
        """Return diary-specific corpus information.

        Reads config + corpus frontmatter without loading the full DocKG.
        Use this for rich corpus introspection (temporal span, topic
        distribution, context breakdown).

        :return: Dict with chunk_count, entry_count, source_file, built_at,
            temporal_span, topic_counts, context_counts.
        """
        config = self._read_config()
        md_files = list(self._corpus_dir.rglob("*.md")) if self._corpus_dir.exists() else []

        timestamps: list[str] = []
        categories: Counter = Counter()
        contexts: Counter = Counter()
        entry_indices: set = set()

        for md in md_files:
            try:
                fm = _parse_frontmatter(md.read_text(encoding="utf-8"))
                if fm.get("timestamp"):
                    timestamps.append(fm["timestamp"])
                if fm.get("category"):
                    categories[fm["category"]] += 1
                if fm.get("context"):
                    contexts[fm["context"]] += 1
                if fm.get("entry_index"):
                    entry_indices.add(fm["entry_index"])
            except OSError:
                continue

        timestamps.sort()
        span: dict[str, str] | None = None
        if len(timestamps) >= 2:
            span = {"start": timestamps[0], "end": timestamps[-1]}
        elif timestamps:
            span = {"start": timestamps[0], "end": timestamps[0]}

        return {
            "source_file": config.get("source_file", self._source_file_override),
            "built_at": config.get("built_at"),
            "chunk_count": len(md_files),
            "entry_count": len(entry_indices),
            "temporal_span": span,
            "topic_counts": dict(categories.most_common()),
            "context_counts": dict(contexts.most_common()),
        }

    def stats(self) -> dict[str, Any]:
        """Return the DocKG graph's statistics in the fleet shape.

        ``{"kind": "diary", "nodes": {"total", "by_kind"}, "edges": {"total",
        "by_rel"}}`` (FLEET_STANDARDS, "KG stats shape"), read from the
        underlying DocKG store. Corpus measures -- entry count, temporal span,
        topic counts -- are :meth:`info`'s. On failure the counts are empty and
        ``error`` says why.

        :return: The statistics dict.
        """
        try:
            self._load_dockg()
            return stats_from_store("diary", self._dockg.store.stats())
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return kg_stats("diary", {}, {}, error=str(exc))

    def analyze(self) -> str:
        """Return a Markdown analysis report.

        :return: Markdown string covering corpus overview, topic distribution,
            context distribution, temporal span, and DocKG baseline stats.
        """
        info = self.info()
        db_stats = self.stats()
        span = info.get("temporal_span") or {}
        span_str = f"{span.get('start', '?')} → {span.get('end', '?')}" if span else "n/a"

        lines: list[str] = [
            "# DiaryKG Analysis Report",
            "",
            f"**Root:** `{self.root}`  |  **Source:** `{info.get('source_file', 'unknown')}`",
            "",
            "## Corpus Overview",
            "",
            f"- Chunk files   : **{info['chunk_count']}**",
            f"- Diary entries : **{info['entry_count']}**",
            f"- Temporal span : **{span_str}**",
            f"- Built at      : {info.get('built_at', 'n/a')}",
            f"- DocKG nodes   : {db_stats['nodes']['total']}",
            f"- DocKG edges   : {db_stats['edges']['total']}",
            "",
            "## Topic Distribution",
            "",
            "| Category | Chunks |",
            "|---|---:|",
        ]
        for cat, cnt in (info.get("topic_counts") or {}).items():
            lines.append(f"| {cat} | {cnt} |")

        lines += [
            "",
            "## Context Distribution",
            "",
            "| Context | Chunks |",
            "|---|---:|",
        ]
        for ctx, cnt in (info.get("context_counts") or {}).items():
            lines.append(f"| {ctx} | {cnt} |")
        lines.append("")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Snapshots  (delegated to DiarySnapshotManager)
    # ------------------------------------------------------------------

    def _snapshot_mgr(self) -> DiarySnapshotManager:  # type: ignore[name-defined]
        from .snapshots import DiarySnapshotManager  # pylint: disable=import-outside-toplevel

        return DiarySnapshotManager(self._snapshot_dir)

    def snapshot_save(
        self,
        version: str = "0.1.0",
        label: str | None = None,
        *,
        key: str = "",
        subject: str = "",
    ) -> dict[str, Any]:
        """Capture a point-in-time snapshot of corpus metrics.

        Metrics include chunk/entry/node/edge counts, temporal span, and
        topic/context distributions. Deltas vs previous and baseline are
        computed automatically.

        The key is *not* the git tree hash. That hash is read before ``git
        add`` stages the snapshot, so it names a tree that is never committed
        and cannot be resolved afterwards; it is recorded as provenance only.
        Pass ``key`` to file the snapshot under a release tag, or omit it and
        get a UTC timestamp, which is the right answer for a corpus that has
        no tag. ``capture_diary`` has accepted a key since 0.98.0, but nothing
        passed one, so every snapshot this package wrote was timestamp-keyed
        regardless of the version supplied.

        :param version: Version label recorded on the snapshot. Names the
            measuring tool, not the corpus, so it is not used as the key.
        :param label: Optional human-readable description.
        :param key: Snapshot identifier; a release tag, or empty for a
            timestamp.
        :param subject: What was measured, e.g. ``corpus:pepys``.
        :return: Saved snapshot as a dict.
        :raises RuntimeError: If the KG is not built.
        :raises ValueError: If chunk_count is 0.
        """
        if not self.is_built():
            raise RuntimeError("DiaryKG is not built. Run build() first.")
        config = self._read_config()
        info = self.info()
        info["chunking_strategy"] = config.get("chunking_strategy", "")
        info["chunk_size"] = config.get("chunk_size", 512)
        db_stats = self.stats()
        mgr = self._snapshot_mgr()
        snap = mgr.capture_diary(
            version=version,
            info=info,
            db_stats=db_stats,
            label=label,
            key=key,
            subject=subject,
        )
        mgr.save_snapshot(snap)
        return snap.to_dict()

    def snapshot_list(self, branch: str | None = None) -> list[dict[str, Any]]:
        """Return all snapshots in reverse-chronological order.

        :param branch: Filter by branch name if provided.
        :return: List of manifest entry dicts.
        """
        return self._snapshot_mgr().list_snapshots(branch=branch)

    def snapshot_show(self, key: str) -> dict[str, Any]:
        """Load a full snapshot by tree-hash key.

        :param key: Git tree hash (from ``snapshot_list()``).
        :return: Full snapshot dict.
        :raises FileNotFoundError: If the snapshot does not exist.
        """
        snap = self._snapshot_mgr().load_snapshot(key)
        if snap is None:
            raise FileNotFoundError(f"Snapshot not found: {key}")
        return snap.to_dict()

    def snapshot_diff(self, key_a: str, key_b: str) -> dict[str, Any]:
        """Compare two snapshots and return a delta report.

        :param key_a: Earlier snapshot tree-hash key.
        :param key_b: Later snapshot tree-hash key.
        :return: Dict with ``a``, ``b``, ``delta``, ``topic_counts_delta``.
        """
        return self._snapshot_mgr().diff_snapshots(key_a, key_b)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Release the lazily constructed :class:`DocKG` and its SQLite connection.

        Safe to call when no ``DocKG`` was ever constructed, and safe to call
        twice: the reference is dropped before the close, so a second call is a
        no-op.  A later :meth:`query`, :meth:`pack` or :meth:`stats` rebuilds
        the ``DocKG`` on demand, so closing does not end the object's life.
        """
        dockg, self._dockg = self._dockg, None
        if dockg is not None:
            dockg.close()

    def __enter__(self) -> DiaryKG:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
