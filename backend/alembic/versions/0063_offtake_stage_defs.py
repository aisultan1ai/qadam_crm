"""Offtake: свои стадии компании и гибкие правила документов (offtake_stage_defs)

Revision ID: 0063_offtake_stage_defs
Revises: 0062_offtake_terms

Каждой компании заводятся прежние 8 стадий с прежними правилами (NDA и Term Sheet — «без них нельзя»),
так что у всех всё работает как раньше, пока компания сама не поменяет стадии.
"""
from alembic import op
import sqlalchemy as sa

revision = "0063_offtake_stage_defs"
down_revision = "0062_offtake_terms"
branch_labels = None
depends_on = None

DEFAULTS = [
    ("initial_contact", "Первичный контакт", 5, None),
    ("materials_sent", "Письмо/презентация отправлены", 10, None),
    ("nda_signed", "NDA подписан", 20, "nda"),
    ("loi_mou", "Получен LOI / MOU", 35, None),
    ("term_sheet", "Term Sheet согласован", 55, "term_sheet"),
    ("agreement_draft", "Проект Offtake Agreement", 75, None),
    ("signed", "Подписан", 100, None),
    ("refused", "Отказ", 0, None),
]


def upgrade() -> None:
    op.create_table(
        "offtake_stage_defs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(30), nullable=False),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("probability", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("doc_kind", sa.String(20), nullable=True),
        sa.Column("doc_mode", sa.String(10), nullable=False, server_default="block"),
        sa.UniqueConstraint("tenant_id", "key", name="uq_offtake_stage_defs_tenant_key"),
    )
    op.create_index("ix_offtake_stage_defs_tenant_id", "offtake_stage_defs", ["tenant_id"])
    conn = op.get_bind()
    for i, (key, label, prob, doc) in enumerate(DEFAULTS):
        conn.execute(
            sa.text(
                "INSERT INTO offtake_stage_defs (tenant_id, key, label, probability, position, doc_kind, doc_mode) "
                "SELECT id, :key, :label, :prob, :pos, :doc, 'block' FROM tenants"
            ),
            {"key": key, "label": label, "prob": prob, "pos": i, "doc": doc},
        )


def downgrade() -> None:
    op.drop_index("ix_offtake_stage_defs_tenant_id", table_name="offtake_stage_defs")
    op.drop_table("offtake_stage_defs")
