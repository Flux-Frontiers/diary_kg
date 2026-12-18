# Release Notes -- v0.105.1

> Released: 2026-12-18

DiaryKG 0.105.1 ranks the neighbors of a search by the best match that
reached them. With `hop` > 0, an entry next to two matching passages is now
scored from the better of the two. Results at `hop=0` are unchanged.

## What changed

**Neighbors are scored from the better match.** `query` and `pack` with
`hop` > 0 gave DocKG's `expand` the matching passages as a set, so an entry
reached from two of them at the same hop was credited to whichever had the
lower ID and scored from it. DiaryKG now passes the matches best first, and
doc-kg 0.31.1 credits a shared neighbor to the first match it is given. On
the fleet journal, ten questions at `hop` 1 and 2: the matching passages
are unchanged in all 20 result lists, 42 neighbor scores rise and none
fall, and the top 10 changes in 12 of the 20 lists.

**DiaryKG requires doc-kg 0.31.1.** That is the release with the new
`expand`. The lock also tracks kgmodule-utils 0.37.0 and current releases
of the other dependencies.

**Skill copies removed.** The copies of the `kgrag`, `kgrag-usage`,
`new-kg-module` and `dockg` Claude Code skills in `.claude/skills` are
gone. Those skills live in their own repositories' `plugin/skills/`.

## Upgrading

Upgrade with doc-kg 0.31.1; pip and Poetry pick it up from the new floor.
No rebuild is needed: the index format is unchanged. Results with `hop` > 0
can change in order and, under `max_nodes`, in membership.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
