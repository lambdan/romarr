"""systems, romsets, dat versions, games, roms

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10 21:47:49.093117
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Trigram index for fast substring search on game names. pg_trgm is a trusted extension,
    # so the database owner may create it.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "systems",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "romsets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("dat_name", sa.String(length=300), nullable=True),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("system_id", sa.Integer(), nullable=False),
        sa.Column("library_id", sa.Integer(), nullable=False),
        sa.Column("folder_name", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["library_id"],
            ["libraries.id"],
        ),
        sa.ForeignKeyConstraint(
            ["system_id"],
            ["systems.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dat_name"),
        sa.UniqueConstraint("library_id", "folder_name"),
    )
    op.create_table(
        "dat_versions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("romset_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(length=100), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("author", sa.Text(), nullable=True),
        sa.Column("homepage", sa.Text(), nullable=True),
        sa.Column("stored_path", sa.Text(), nullable=True),
        sa.Column("game_count", sa.Integer(), nullable=False),
        sa.Column("stats", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["romset_id"], ["romsets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_dat_versions_romset_id"), "dat_versions", ["romset_id"], unique=False)
    op.create_table(
        "games",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("romset_id", sa.Integer(), nullable=False),
        sa.Column("system_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("clone_of", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column("is_bios", sa.Boolean(), nullable=False),
        sa.Column("countable", sa.Boolean(), nullable=False),
        sa.Column("wanted", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("owned", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "dat_status", sa.String(length=20), server_default=sa.text("'present'"), nullable=False
        ),
        sa.ForeignKeyConstraint(["romset_id"], ["romsets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["system_id"],
            ["systems.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("romset_id", "name"),
    )
    op.create_index(
        "ix_games_name_trgm",
        "games",
        ["name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    op.create_index(op.f("ix_games_romset_id"), "games", ["romset_id"], unique=False)
    op.create_table(
        "roms",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("crc32", sa.String(length=8), nullable=True),
        sa.Column("md5", sa.String(length=32), nullable=True),
        sa.Column("sha1", sa.String(length=40), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_roms_crc32"), "roms", ["crc32"], unique=False)
    op.create_index(op.f("ix_roms_game_id"), "roms", ["game_id"], unique=False)
    op.create_index(op.f("ix_roms_md5"), "roms", ["md5"], unique=False)
    op.create_index(op.f("ix_roms_sha1"), "roms", ["sha1"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_roms_sha1"), table_name="roms")
    op.drop_index(op.f("ix_roms_md5"), table_name="roms")
    op.drop_index(op.f("ix_roms_game_id"), table_name="roms")
    op.drop_index(op.f("ix_roms_crc32"), table_name="roms")
    op.drop_table("roms")
    op.drop_index(op.f("ix_games_romset_id"), table_name="games")
    op.drop_index(
        "ix_games_name_trgm",
        table_name="games",
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    op.drop_table("games")
    op.drop_index(op.f("ix_dat_versions_romset_id"), table_name="dat_versions")
    op.drop_table("dat_versions")
    op.drop_table("romsets")
    op.drop_table("systems")
