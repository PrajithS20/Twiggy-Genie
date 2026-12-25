"""Keep the names of friends who contributed to an invitation."""

import sqlalchemy as sa
from alembic import op

revision = "a84099ad6711"
down_revision = "16de31b91cb9"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("group_invites", sa.Column("contributors", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("group_invites", "contributors")
