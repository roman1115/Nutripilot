"""Add user_mcp_servers, user_subagents, chat_runs.run_options, and extension purge types."""

from collections.abc import Sequence

from alembic import op

from nutripilot.infrastructure.diet_schema import DIET_SCHEMA_V7
from nutripilot.infrastructure.extensions_schema import EXTENSIONS_PG_SCHEMA

revision: str = "0010_web_research_mcp_subagents"
down_revision: str | None = "0009_profile_memory_management"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for statement in (*EXTENSIONS_PG_SCHEMA, *DIET_SCHEMA_V7):
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError(
        "Do not remove user MCP servers, custom subagents, run options, or deletion evidence."
    )
