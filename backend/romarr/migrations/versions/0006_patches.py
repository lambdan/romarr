"""patches

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-11 00:41:45.605738
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "patches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("format", sa.String(length=10), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha1", sa.String(length=40), nullable=False),
        sa.Column("source_crc32", sa.String(length=8), nullable=True),
        sa.Column("source_size", sa.BigInteger(), nullable=True),
        sa.Column("target_crc32", sa.String(length=8), nullable=True),
        sa.Column("base_game_id", sa.Integer(), nullable=True),
        sa.Column("result_game_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["base_game_id"], ["games.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["result_game_id"], ["games.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_patches_base_game_id"), "patches", ["base_game_id"], unique=False)
    op.create_index(op.f("ix_patches_result_game_id"), "patches", ["result_game_id"], unique=False)
    op.create_index(op.f("ix_patches_sha1"), "patches", ["sha1"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_patches_sha1"), table_name="patches")
    op.drop_index(op.f("ix_patches_result_game_id"), table_name="patches")
    op.drop_index(op.f("ix_patches_base_game_id"), table_name="patches")
    op.drop_table("patches")
