"""Schema gate revision logic (plan F6) against a throwaway two-revision migration history."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.db.schema import MIGRATIONS_DIR, SchemaGate

REVISION = """
revision = "{rev}"
down_revision = {down}
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass
"""


@pytest.fixture
def gate(tmp_path: Path) -> SchemaGate:
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "a_first.py").write_text(REVISION.format(rev="a", down="None"))
    (versions / "b_second.py").write_text(REVISION.format(rev="b", down='"a"'))
    return SchemaGate(database=None, migrations_dir=tmp_path)  # type: ignore[arg-type]


def test_expected_head_is_the_latest_revision(gate: SchemaGate) -> None:
    assert gate.expected_heads == {"b"}


def test_at_head_is_ready(gate: SchemaGate) -> None:
    assert gate.is_at_or_after_expected({"b"})


def test_behind_head_is_not_ready(gate: SchemaGate) -> None:
    assert not gate.is_at_or_after_expected({"a"})


def test_newer_unknown_revision_is_ready(gate: SchemaGate) -> None:
    assert gate.is_at_or_after_expected({"c-from-a-newer-release"})


def test_the_real_migrations_have_a_single_head() -> None:
    gate = SchemaGate(database=None, migrations_dir=MIGRATIONS_DIR)  # type: ignore[arg-type]
    assert len(gate.expected_heads) == 1
