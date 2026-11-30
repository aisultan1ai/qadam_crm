"""Согласование документов и договоров по цепочке: маршруты, запуски, этапы, решения

Revision ID: 0061_approvals
Revises: 0060_contract_obligations
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0061_approvals"
down_revision = "0060_contract_obligations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "approval_routes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("applies_to", sa.String(20), nullable=False, server_default="any"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_approval_routes_tenant_id", "approval_routes", ["tenant_id"])

    op.create_table(
        "approval_route_steps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("route_id", sa.Integer(), sa.ForeignKey("approval_routes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("assignee_type", sa.String(20), nullable=False),
        sa.Column("assignee_id", sa.Integer(), nullable=True),
        sa.Column("rule", sa.String(10), nullable=False, server_default="any"),
        sa.Column("due_days", sa.Integer(), nullable=True),
    )
    op.create_index("ix_approval_route_steps_tenant_id", "approval_route_steps", ["tenant_id"])
    op.create_index("ix_approval_route_steps_route_id", "approval_route_steps", ["route_id"])

    op.create_table(
        "approval_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_type", sa.String(20), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("route_id", sa.Integer(), sa.ForeignKey("approval_routes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("route_name", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="in_progress"),
        sa.Column("current_position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("document_version_id", sa.Integer(), sa.ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("file_sha256", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_approval_requests_tenant_id", "approval_requests", ["tenant_id"])
    op.create_index("ix_approval_requests_author_id", "approval_requests", ["author_id"])
    op.create_index("ix_approval_requests_entity", "approval_requests", ["tenant_id", "entity_type", "entity_id"])
    op.create_index(
        "uq_approval_requests_active", "approval_requests", ["tenant_id", "entity_type", "entity_id"],
        unique=True, postgresql_where=sa.text("status = 'in_progress'"),
    )

    op.create_table(
        "approval_request_steps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("assignee_type", sa.String(20), nullable=False),
        sa.Column("assignee_id", sa.Integer(), nullable=True),
        sa.Column("rule", sa.String(10), nullable=False, server_default="any"),
        sa.Column("due_days", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False, server_default="waiting"),
        sa.Column("approver_ids", JSONB(), nullable=False, server_default="[]"),
        sa.Column("round", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_approval_request_steps_tenant_id", "approval_request_steps", ["tenant_id"])
    op.create_index("ix_approval_request_steps_request_id", "approval_request_steps", ["request_id"])

    op.create_table(
        "approval_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_id", sa.Integer(), sa.ForeignKey("approval_request_steps.id", ondelete="CASCADE"), nullable=True),
        sa.Column("round", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_approval_decisions_tenant_id", "approval_decisions", ["tenant_id"])
    op.create_index("ix_approval_decisions_request_id", "approval_decisions", ["request_id"])


def downgrade() -> None:
    op.drop_table("approval_decisions")
    op.drop_table("approval_request_steps")
    op.drop_index("uq_approval_requests_active", table_name="approval_requests")
    op.drop_table("approval_requests")
    op.drop_table("approval_route_steps")
    op.drop_table("approval_routes")
