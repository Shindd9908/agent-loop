"""Unit tests cho DecisionLog (P6-002) — dùng tmp_path.

Phủ (frozen decisions 1-13):
- propose: PROPOSED, id bắt đầu 1, max+1; append 1 dòng.
- accept/reject: PROPOSED→ACCEPTED/REJECTED, decided_at set, append snapshot mới
  (giữ dòng cũ — append-only).
- lifecycle bất hợp lệ → DomainError (double-accept, accept sau reject, v.v.).
- supersede: cấp id mới, supersedes set, old→SUPERSEDED, new→ACCEPTED; không tin
  id/status caller; old không ACCEPTED → DomainError.
- accepted()/all(): fold latest-per-id, sort theo id; loại superseded/rejected.
- as_prompt_context: chỉ accepted, id order; rỗng → "".
- persistence round-trip: log mới trên cùng path dựng lại state.
- unknown id → DomainError; snapshot trùng khớp hệt → DomainError.
- proposed_by = "user" | AgentName.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop.core.decision_log import DecisionLog
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import AgentName, DecisionStatus
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import Decision


def _log(tmp_path: Path) -> DecisionLog:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    return DecisionLog(ws, "sess1")


def _decisions_file(tmp_path: Path) -> Path:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    return ws.decisions_path("sess1")


def _incoming(**overrides: object) -> Decision:
    """A caller-supplied Decision for supersede(); created_at is mandatory (frozen model)."""
    fields: dict[str, object] = {
        "id": 0,
        "title": "n",
        "detail": "",
        "proposed_by": "user",
        "created_at": datetime.now(UTC),
    }
    fields.update(overrides)
    return Decision.model_validate(fields)


# ── propose ──────────────────────────────────────────────────────────


def test_propose_creates_proposed_decision(tmp_path: Path) -> None:
    log = _log(tmp_path)
    d = log.propose("Use ref.listen", "navigation detail", "user")
    assert d.id == 1
    assert d.status is DecisionStatus.PROPOSED
    assert d.title == "Use ref.listen"
    assert d.detail == "navigation detail"
    assert d.proposed_by == "user"
    assert d.decided_at is None


def test_propose_allocates_incrementing_ids(tmp_path: Path) -> None:
    log = _log(tmp_path)
    assert log.propose("a", "", "user").id == 1
    assert log.propose("b", "", AgentName.CODEX).id == 2
    assert log.propose("c", "", AgentName.CLAUDE).id == 3


def test_propose_by_agent(tmp_path: Path) -> None:
    log = _log(tmp_path)
    d = log.propose("agent idea", "", AgentName.CODEX)
    assert d.proposed_by == AgentName.CODEX


# ── accept / reject ──────────────────────────────────────────────────


def test_accept_transitions_and_sets_decided_at(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    accepted = log.accept(1)
    assert accepted.status is DecisionStatus.ACCEPTED
    assert accepted.decided_at is not None


def test_reject_transitions(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    rejected = log.reject(1)
    assert rejected.status is DecisionStatus.REJECTED
    assert rejected.decided_at is not None


def test_accept_is_append_only(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    log.accept(1)
    # PROPOSED line + ACCEPTED line = 2 lines; old line intact.
    lines = [
        ln for ln in _decisions_file(tmp_path).read_text().splitlines() if ln.strip()
    ]
    assert len(lines) == 2
    assert Decision.model_validate_json(lines[0]).status is DecisionStatus.PROPOSED
    assert Decision.model_validate_json(lines[1]).status is DecisionStatus.ACCEPTED


# ── illegal lifecycle (Decision 4) ───────────────────────────────────


def test_double_accept_raises(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    log.accept(1)
    with pytest.raises(DomainError, match="Illegal decision transition"):
        log.accept(1)


def test_accept_after_reject_raises(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    log.reject(1)
    with pytest.raises(DomainError, match="Illegal decision transition"):
        log.accept(1)


def test_reject_after_accept_raises(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    log.accept(1)
    with pytest.raises(DomainError, match="Illegal decision transition"):
        log.reject(1)


def test_accept_unknown_id_raises(tmp_path: Path) -> None:
    log = _log(tmp_path)
    with pytest.raises(DomainError, match="Decision not found: #7"):
        log.accept(7)


# ── supersede (Decision 5) ───────────────────────────────────────────


def test_supersede_marks_old_and_creates_new(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("old", "", "user")
    log.accept(1)
    new = log.supersede(1, _incoming(id=999, title="new", detail="d"))
    # Log allocates id, ignores caller id/status.
    assert new.id == 2
    assert new.status is DecisionStatus.ACCEPTED
    assert new.supersedes == 1
    assert new.title == "new"
    # Old is now SUPERSEDED in the folded view.
    folded = {d.id: d for d in log.all()}
    assert folded[1].status is DecisionStatus.SUPERSEDED


def test_supersede_ignores_caller_status(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("old", "", "user")
    log.accept(1)
    # Caller passes REJECTED + bogus supersedes; log overrides both.
    new = log.supersede(
        1,
        _incoming(id=42, status=DecisionStatus.REJECTED, supersedes=888),
    )
    assert new.status is DecisionStatus.ACCEPTED
    assert new.supersedes == 1
    assert new.id == 2


def test_supersede_non_accepted_raises(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")  # still PROPOSED
    with pytest.raises(DomainError, match="Illegal decision transition"):
        log.supersede(1, _incoming())


def test_supersede_unknown_id_raises(tmp_path: Path) -> None:
    log = _log(tmp_path)
    with pytest.raises(DomainError, match="Decision not found"):
        log.supersede(5, _incoming())


# ── accepted() / all() fold ──────────────────────────────────────────


def test_accepted_returns_only_accepted_sorted(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")  # 1
    log.propose("b", "", "user")  # 2
    log.propose("c", "", "user")  # 3
    log.accept(1)
    log.reject(2)
    log.accept(3)
    ids = [d.id for d in log.accepted()]
    assert ids == [1, 3]


def test_accepted_excludes_superseded(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("old", "", "user")
    log.accept(1)
    log.supersede(1, _incoming(title="new"))
    ids = [d.id for d in log.accepted()]
    assert ids == [2]  # old (#1) superseded, new (#2) accepted


def test_all_folds_latest_per_id(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    log.accept(1)
    all_decisions = log.all()
    assert len(all_decisions) == 1
    assert all_decisions[0].status is DecisionStatus.ACCEPTED


# ── as_prompt_context (Decision 10) ──────────────────────────────────


def test_as_prompt_context_only_accepted_in_id_order(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("first", "detail one", "user")
    log.propose("second", "detail two", "user")
    log.accept(2)
    log.accept(1)
    ctx = log.as_prompt_context()
    assert "#1: first" in ctx
    assert "#2: second" in ctx
    assert ctx.index("#1") < ctx.index("#2")
    assert "SPEC_CHANGE_REQUIRED" not in ctx


def test_as_prompt_context_empty(tmp_path: Path) -> None:
    assert _log(tmp_path).as_prompt_context() == ""


def test_as_prompt_context_excludes_non_accepted(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("proposed only", "", "user")
    log.propose("rejected one", "", "user")
    log.reject(2)
    assert log.as_prompt_context() == ""


# ── persistence round-trip ───────────────────────────────────────────


def test_reload_reconstructs_state(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    log.accept(1)
    log.propose("b", "", "user")
    # Fresh instance over the same path folds the same state.
    reloaded = _log(tmp_path)
    assert [d.id for d in reloaded.accepted()] == [1]
    assert reloaded.propose("c", "", "user").id == 3  # max+1 survives reload


# ── corruption (Decision 12) ─────────────────────────────────────────


def test_duplicate_identical_snapshot_raises(tmp_path: Path) -> None:
    log = _log(tmp_path)
    d = log.propose("a", "", "user")
    # Append a byte-identical snapshot for the same id → corrupt log.
    path = _decisions_file(tmp_path)
    with path.open("a", encoding="utf-8") as f:
        f.write(d.model_dump_json() + "\n")
    with pytest.raises(DomainError, match="Duplicate identical snapshot"):
        log.all()


def test_malformed_line_raises(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    path = _decisions_file(tmp_path)
    with path.open("a", encoding="utf-8") as f:
        f.write("{not valid json}\n")
    with pytest.raises(Exception):  # noqa: B017 - pydantic/json error surfaces
        log.all()


def test_blank_lines_skipped(tmp_path: Path) -> None:
    log = _log(tmp_path)
    log.propose("a", "", "user")
    path = _decisions_file(tmp_path)
    with path.open("a", encoding="utf-8") as f:
        f.write("\n   \n")
    assert len(log.all()) == 1
