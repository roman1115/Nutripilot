"""Add owner-scoped personal_recipes table, recipe_image media kind, and purge tombstones."""

from collections.abc import Sequence

from alembic import op

from nutripilot.infrastructure.diet_schema import DIET_SCHEMA_V5

revision: str = "0008_personal_recipes"
down_revision: str | None = "0007_diet_resource_purge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for statement in DIET_SCHEMA_V5:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Do not remove personal recipe records or deletion evidence.")
