"""A diary graph that holds no nodes is not a built one."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner
from doc_kg.store import GraphStore

from diary_kg.cli import cli
from diary_kg.kg import DiaryKG


@pytest.mark.parametrize("empty", [False, True], ids=["missing", "empty"])
@pytest.mark.parametrize(
    "args", [["query", "x"], ["pack", "x"], ["entries"], ["analyze"], ["snapshot", "save"]]
)
def test_a_graph_without_nodes_is_refused(tmp_path: Path, args: list[str], empty: bool) -> None:
    """An interrupted build leaves a graph file that holds nothing."""
    if empty:
        (tmp_path / ".diarykg").mkdir()
        store = GraphStore(tmp_path / ".diarykg" / "graph.sqlite")
        store.write([], [], wipe=True)
        store.close()
    before = sorted(tmp_path.rglob("*"))

    result = CliRunner().invoke(cli, [*args, str(tmp_path)])
    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, SystemExit)
    assert "not built" in result.output
    assert sorted(tmp_path.rglob("*")) == before
    assert DiaryKG(tmp_path).is_built() is False
