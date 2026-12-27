"""Persist order constraints with the cart shared by every client."""

import sqlalchemy as sa
from alembic import op

revision = "ca471100e001"
down_revision = "a84099ad6711"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("cart_rules", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("users", "cart_rules")
