"""Согласование документов и договоров по цепочке (миграция 0061).

ApprovalRoute / ApprovalRouteStep — шаблон маршрута: этапы по порядку («Юристы → Финансы → Директор»).
  Этап назначается на сотрудника, роль, отдел или руководителя автора; правило этапа —
  «достаточно одного» (any) или «нужны все» (all); срок этапа в днях — для напоминаний.

ApprovalRequest — запуск маршрута для конкретной записи (документ или договор). Этапы маршрута
  копируются в ApprovalRequestStep: правка шаблона не меняет уже идущие согласования.
  Согласующие этапа вычисляются в момент, когда этап становится активным (approver_ids).
  Этапы идут строго по очереди: пока активный этап не согласован, следующие ждут.
  round — номер «захода» этапа: после возврата на этап решения прошлого захода не считаются.

ApprovalDecision — журнал: кто, когда и что решил (согласовал, вернул, отклонил, отозвал) с комментарием.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

APPROVAL_ENTITY_TYPES = {"document": "Документ", "contract": "Договор"}
# Маршрут для документов, договоров или для того и другого
ROUTE_APPLIES_TO = {"any": "Документы и договоры", "document": "Документы", "contract": "Договоры"}
ASSIGNEE_TYPES = {"user": "Сотрудник", "role": "Роль", "department": "Отдел", "manager": "Руководитель автора"}
STEP_RULES = {"any": "Достаточно одного", "all": "Нужны все"}
REQUEST_STATUSES = {
    "in_progress": "На согласовании",
    "approved": "Согласован",
    "rejected": "Отклонён",
    "cancelled": "Отозван",
}
STEP_STATUSES = {"waiting": "Ожидает", "active": "На этапе", "approved": "Согласовано"}
DECISIONS = {
    "approve": "Согласовал(а)",
    "return": "Вернул(а) на предыдущий этап",
    "reject": "Отклонил(а)",
    "cancel": "Отозвал(а) с согласования",
}


class ApprovalRoute(Base):
    __tablename__ = "approval_routes"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    applies_to: Mapped[str] = mapped_column(String(20), default="any", server_default="any")
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    steps: Mapped[list["ApprovalRouteStep"]] = relationship(
        "ApprovalRouteStep", order_by="ApprovalRouteStep.position", cascade="all, delete-orphan", lazy="selectin",
    )


class ApprovalRouteStep(Base):
    __tablename__ = "approval_route_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("approval_routes.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    assignee_type: Mapped[str] = mapped_column(String(20))
    assignee_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rule: Mapped[str] = mapped_column(String(10), default="any", server_default="any")
    due_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        Index("ix_approval_requests_entity", "tenant_id", "entity_type", "entity_id"),
        # Одно идущее согласование на запись
        Index(
            "uq_approval_requests_active", "tenant_id", "entity_type", "entity_id",
            unique=True, postgresql_where=text("status = 'in_progress'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(20))
    entity_id: Mapped[int] = mapped_column(Integer)
    route_id: Mapped[Optional[int]] = mapped_column(ForeignKey("approval_routes.id", ondelete="SET NULL"), nullable=True)
    route_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="in_progress", server_default="in_progress")
    current_position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    author_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Документ: какая версия файла ушла на согласование (подмену файла потом видно)
    document_version_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True,
    )
    file_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    steps: Mapped[list["ApprovalRequestStep"]] = relationship(
        "ApprovalRequestStep", order_by="ApprovalRequestStep.position", cascade="all, delete-orphan", lazy="selectin",
    )


class ApprovalRequestStep(Base):
    __tablename__ = "approval_request_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("approval_requests.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    assignee_type: Mapped[str] = mapped_column(String(20))
    assignee_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rule: Mapped[str] = mapped_column(String(10), default="any", server_default="any")
    due_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="waiting", server_default="waiting")
    approver_ids: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    round: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reminded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ApprovalDecision(Base):
    __tablename__ = "approval_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("approval_requests.id", ondelete="CASCADE"), index=True)
    step_id: Mapped[Optional[int]] = mapped_column(ForeignKey("approval_request_steps.id", ondelete="CASCADE"), nullable=True)
    round: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decision: Mapped[str] = mapped_column(String(10))
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
