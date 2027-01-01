"""Track GitHub pull request lifecycle for a release revision."""

import sqlalchemy as sa
from alembic import op

revision = "3f42c12493a0"
down_revision = "72de49f1b0c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("release_review_snapshots", sa.Column("lifecycle", sa.String(12)))


def downgrade() -> None:
    op.drop_column("release_review_snapshots", "lifecycle")
