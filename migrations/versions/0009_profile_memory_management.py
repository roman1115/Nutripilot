"""Add profile governance versions, user_memories table, chat memory epochs, and purge support."""

from collections.abc import Sequence

from alembic import op

from nutripilot.infrastructure.diet_schema import DIET_SCHEMA_V6
from nutripilot.infrastructure.memory_schema import (
    CHAT_MEMORY_PG_SCHEMA,
    PROFILE_MEMORY_PG_SCHEMA,
)

revision: str = "0009_profile_memory_management"
down_revision: str | None = "0008_personal_recipes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for statement in (*PROFILE_MEMORY_PG_SCHEMA, *CHAT_MEMORY_PG_SCHEMA, *DIET_SCHEMA_V6):
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Do not remove user profile versions, memories, or deletion evidence.")
