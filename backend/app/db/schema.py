"""Schema-version readiness gate (plan F6).

Each image ships its migrations, so it knows the Alembic head its code expects. ``/health/ready`` reports "not
ready" until the database is at that revision **or newer**, so a new task never takes traffic on an old schema
(for example if the migrate step failed or hasn't finished).

"Newer" matters for rollbacks: after a later release has migrated, the previous image sees a revision it doesn't
know. Migrations are expand-only, so the old code still works on the newer schema, and the gate lets it through.

Schemas never move backwards (no down-migrations), so once the check passes it is cached for the life of the
process and costs nothing on later probes.
"""

from __future__ import annotations

from pathlib import Path

import structlog
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import text

from app.db.session import Database

log = structlog.get_logger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


class SchemaBehindError(RuntimeError):
    """The database hasn't been migrated to the revision this code needs."""


class SchemaGate:
    def __init__(self, database: Database, migrations_dir: Path = MIGRATIONS_DIR) -> None:
        self._database = database
        self._scripts = ScriptDirectory(str(migrations_dir))
        self.expected_heads: frozenset[str] = frozenset(self._scripts.get_heads())
        self._passed = False

    async def check(self) -> None:
        if self._passed:
            return
        async with self._database.engine.connect() as connection:
            result = await connection.execute(text("SELECT version_num FROM alembic_version"))
            current = {row[0] for row in result}
        if not current:
            raise SchemaBehindError("database has no schema version")
        if not self.is_at_or_after_expected(current):
            raise SchemaBehindError("database schema is older than this release expects")
        self._passed = True

    def is_at_or_after_expected(self, current: set[str]) -> bool:
        """True when every expected head is one of ``current`` or an ancestor of one."""
        reached: set[str] = set()
        for revision in current:
            if not self._known(revision):
                # Unknown to this image: written by a newer release. Expand-only migrations keep us compatible.
                log.info("schema_newer_than_release", db_revision=revision)
                return True
            reached.update(rev.revision for rev in self._scripts.iterate_revisions(revision, "base"))
        return self.expected_heads <= reached

    def _known(self, revision: str) -> bool:
        try:
            return self._scripts.get_revision(revision) is not None
        except CommandError:
            return False
