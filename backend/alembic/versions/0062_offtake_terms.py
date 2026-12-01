"""Offtake: обязательство покупателя (take-or-pay и др.) и новые типы цены (netback, collar, cost-plus…)

Revision ID: 0062_offtake_terms
Revises: 0061_approvals

Существующие «Индекс + дисконт» (price_type=index с заполненным дисконтом) переходят в новый тип
«Индекс с дисконтом или премией» (index_diff, discount_sign=discount) — смысл записи не меняется.
"""
from alembic import op
import sqlalchemy as sa

revision = "0062_offtake_terms"
down_revision = "0061_approvals"
branch_labels = None
depends_on = None

COLUMNS = [
    ("discount_sign", sa.String(10)),
    ("price_floor", sa.Numeric(18, 2)),
    ("price_cap", sa.Numeric(18, 2)),
    ("netback_costs", sa.Numeric(18, 2)),
    ("cost_margin", sa.Numeric(18, 2)),
    ("cost_margin_unit", sa.String(10)),
    ("buyer_obligation", sa.String(30)),
    ("min_take_pct", sa.Numeric(5, 2)),
    ("deficiency_fee", sa.Numeric(18, 2)),
    ("deficiency_unit", sa.String(10)),
]


def upgrade() -> None:
    for name, type_ in COLUMNS:
        op.add_column("deals", sa.Column(name, type_, nullable=True))
    op.execute(
        "UPDATE deals SET price_type = 'index_diff', discount_sign = 'discount' "
        "WHERE price_type = 'index' AND discount_value IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("UPDATE deals SET price_type = 'index' WHERE price_type = 'index_diff'")
    op.execute("UPDATE deals SET price_type = NULL WHERE price_type IN ('netback', 'collar', 'cost_plus')")
    for name, _ in reversed(COLUMNS):
        op.drop_column("deals", name)
