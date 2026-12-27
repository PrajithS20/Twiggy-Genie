"""Remember the participants behind each shared cart line."""

import sqlalchemy as sa
from alembic import op

revision = "ca471100e002"
down_revision = "ca471100e001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("cart_items", sa.Column("shares", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("cart_items", "shares")
