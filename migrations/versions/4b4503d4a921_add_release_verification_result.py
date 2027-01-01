"""Persist the worker's exact-commit verification result."""

import sqlalchemy as sa
from alembic import op

revision = "4b4503d4a921"
down_revision = "3f42c12493a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("release_jobs", sa.Column("result", sa.JSON()))


def downgrade() -> None:
    op.drop_column("release_jobs", "result")
