"""Allow contributions to a single restaurant cart through expiring links."""

import sqlalchemy as sa
from alembic import op

revision = "16de31b91cb9"
down_revision = "7b84d5c61c11"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "group_invites",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("host_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("restaurant_id", sa.String(), sa.ForeignKey("restaurants.id"), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
    )
    op.create_index("ix_group_invites_host_id", "group_invites", ["host_id"])


def downgrade():
    op.drop_table("group_invites")
