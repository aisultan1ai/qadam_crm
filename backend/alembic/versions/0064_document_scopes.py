"""Документы: папки внутри записей (контрагент, проект, договор, offtake-контракт) и связь документа с проектом

Revision ID: 0064_document_scopes
Revises: 0063_offtake_stage_defs

document_folders.scope_type/scope_id — чья это папка (NULL — «Документы компании», общие папки).
documents.project_id — проект документа; заполняется из прежних связей документа (links) с проектом.
"""
from alembic import op
import sqlalchemy as sa

revision = "0064_document_scopes"
down_revision = "0063_offtake_stage_defs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_folders", sa.Column("scope_type", sa.String(20), nullable=True))
    op.add_column("document_folders", sa.Column("scope_id", sa.Integer(), nullable=True))
    op.create_index("ix_document_folders_scope", "document_folders", ["tenant_id", "scope_type", "scope_id"])
    op.add_column("documents", sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_documents_project_id", "documents", ["project_id"])
    # Первый связанный проект этой же компании
    op.execute(
        """
        UPDATE documents d SET project_id = sub.pid
        FROM (
            SELECT d2.id AS did, MIN((e->>'id')::int) AS pid
            FROM documents d2, jsonb_array_elements(COALESCE(d2.links, '[]'::jsonb)) e
            JOIN projects p ON p.id = (e->>'id')::int
            WHERE e->>'target' = 'project' AND p.tenant_id = d2.tenant_id
            GROUP BY d2.id
        ) sub
        WHERE d.id = sub.did AND d.project_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_documents_project_id", table_name="documents")
    op.drop_column("documents", "project_id")
    op.drop_index("ix_document_folders_scope", table_name="document_folders")
    op.drop_column("document_folders", "scope_id")
    op.drop_column("document_folders", "scope_type")
