"""F19.4-F19.6: filtros salvos e acertos, append-only (ADR-107)

Revision ID: 0004_f19_filters
Revises: 0003_f7_prediction_parent
Create Date: 2026-12-04

Migration **aditiva**: nenhuma tabela do F7 é alterada e a função
`b3o_reject_journal_mutation()` (dona: 0001) é reutilizada, não recriada.
`archived_at` existe porque o contrato `docs/contratos/f19.md` §3.2 o nomeia,
mas fica **sempre NULL** neste pacote: o trigger proíbe `UPDATE` e a ADR-107
proíbe `UPDATE`/`DELETE`. "Ativo" = última versão do nome, derivado na leitura.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_f19_filters"
down_revision: str | None = "0003_f7_prediction_parent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "saved_filter",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("version > 0", name="ck_saved_filter_version_positive"),
        sa.CheckConstraint(
            "jsonb_typeof(definition) = 'array'",
            name="ck_saved_filter_definition_array",
        ),
        sa.UniqueConstraint("name", "version", name="uq_saved_filter_name_version"),
    )
    op.create_index(
        "saved_filter_name_version_idx",
        "saved_filter",
        ["name", sa.text("version DESC")],
    )

    op.create_table(
        "filter_hit",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("filter_id", sa.String(length=36), nullable=False),
        sa.Column("filter_version", sa.Integer(), nullable=False),
        sa.Column("session", sa.Date(), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("underlying", sa.String(length=32), nullable=False),
        sa.Column("series_ticker", sa.String(length=32), nullable=True),
        sa.Column("maturity", sa.Date(), nullable=True),
        sa.Column("subject", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "level IN ('underlying', 'series')", name="ck_filter_hit_level"
        ),
        sa.CheckConstraint(
            "filter_version > 0", name="ck_filter_hit_version_positive"
        ),
        sa.CheckConstraint(
            "(level = 'underlying' AND series_ticker IS NULL AND maturity IS NULL"
            " AND subject = underlying)"
            " OR (level = 'series' AND series_ticker IS NOT NULL AND maturity IS NOT NULL"
            " AND subject = series_ticker || '|' || maturity::text)",
            name="ck_filter_hit_subject",
        ),
        sa.ForeignKeyConstraint(["filter_id"], ["saved_filter.id"]),
        sa.UniqueConstraint(
            "filter_id",
            "filter_version",
            "session",
            "subject",
            name="uq_filter_hit_subject",
        ),
    )
    op.create_index("filter_hit_session_idx", "filter_hit", ["session", "filter_id"])
    op.create_index(
        "filter_hit_filter_idx", "filter_hit", ["filter_id", "session", "subject"]
    )

    for table in ("saved_filter", "filter_hit"):
        op.execute(
            f"""
            CREATE TRIGGER {table}_no_update_delete
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION b3o_reject_journal_mutation()
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER {table}_no_truncate
            BEFORE TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION b3o_reject_journal_mutation()
            """
        )


def downgrade() -> None:
    for table in ("filter_hit", "saved_filter"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_no_update_delete ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS {table}_no_truncate ON {table}")
    op.drop_table("filter_hit")
    op.drop_table("saved_filter")
