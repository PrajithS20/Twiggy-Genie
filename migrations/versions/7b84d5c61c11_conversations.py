"""Remember the checkout shown to each authenticated chat session."""

import sqlalchemy as sa
from alembic import op

revision = "7b84d5c61c11"
down_revision = "f0ce7febaa45"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "conversations",
        sa.Column(
            "token_digest", sa.String(64), sa.ForeignKey("access_tokens.digest"), primary_key=True
        ),
        sa.Column("state", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("conversations")
