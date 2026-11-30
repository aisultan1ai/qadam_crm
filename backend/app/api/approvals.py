"""Согласование документов и договоров по цепочке («Юристы → Финансы → Директор»).

Маршруты (шаблоны) настраивает сотрудник с правом approvals.manage_routes.
Запуск: автор документа / тот, кто ведёт договор, выбирает маршрут — этапы копируются в запуск.
Этапы идут строго по очереди: решать может только согласующий активного этапа.
Решения: согласовать; вернуть на предыдущий этап (с причиной); отклонить — вернуть автору (с причиной).
Автор (или владелец компании) может отозвать идущее согласование.

Доступ к записи: согласующие и автор запуска видят документ/договор и его файлы даже без права
contracts.view (иначе финансист без доступа к реестру не смог бы прочитать договор) — см.
is_participant(), её используют contracts.py и p4.py.

Статус записи меняется вместе с согласованием:
  документ — «На согласовании» → «Утверждён» (при отклонении/отзыве — «Черновик»);
  договор — «Черновик» → «На согласовании» → «На подписании» (при отклонении/отзыве — «Черновик»).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.ws_hub import publish_to_user
from ..database import get_db
from ..models import (
    Contract, Department, DepartmentMember, Document, DocumentVersion, Notification, Role, TenantMembership, User,
)
from ..models.approval import (
    APPROVAL_ENTITY_TYPES, ASSIGNEE_TYPES, DECISIONS, REQUEST_STATUSES, ROUTE_APPLIES_TO, STEP_RULES,
    ApprovalDecision, ApprovalRequest, ApprovalRequestStep, ApprovalRoute, ApprovalRouteStep,
)
from ..models.role import user_roles
from ..schemas.common import Message
from .deps import TenantContext, get_current_context, log_action

router = APIRouter(prefix="/api/approvals", tags=["approvals"])

MAX_STEPS = 15


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _can(ctx: TenantContext, code: str) -> bool:
    from ..core.permissions import user_has
    return bool(ctx.membership.is_owner) or user_has(ctx.user, [code], tenant_id=ctx.tenant.id)


def _require_routes_manager(ctx: TenantContext) -> None:
    if not _can(ctx, "approvals.manage_routes"):
        raise HTTPException(403, "Нет права настраивать маршруты согласования")


def _member_ids(db: Session, tenant_id: int) -> set[int]:
    return {uid for (uid,) in db.query(TenantMembership.user_id).filter(TenantMembership.tenant_id == tenant_id)}


def _names(db: Session, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.name for u in db.query(User).filter(User.id.in_(ids))}


# =============================================================================
# Запись (документ / договор)
# =============================================================================

def _load_entity(db: Session, ctx: TenantContext, entity_type: str, entity_id: int):
    if entity_type not in APPROVAL_ENTITY_TYPES:
        raise HTTPException(400, "Согласовать можно документ или договор")
    model = Document if entity_type == "document" else Contract
    row = db.get(model, entity_id)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Документ не найден" if entity_type == "document" else "Договор не найден")
    return row


def _entity_label(entity_type: str, row) -> str:
    if entity_type == "document":
        return row.name
    company = row.company.name if getattr(row, "company", None) else None
    return f"Договор № {row.number}" + (f" — {company}" if company else "")


def _entity_url(entity_type: str, entity_id: int) -> str:
    return f"/documents/{entity_id}" if entity_type == "document" else f"/contracts/{entity_id}"


def is_participant(db: Session, tenant_id: int, user_id: int, entity_type: str, entity_id: int) -> bool:
    """Автор запуска или согласующий (любого этапа, в любом запуске) этой записи."""
    base = db.query(ApprovalRequest.id).filter(
        ApprovalRequest.tenant_id == tenant_id,
        ApprovalRequest.entity_type == entity_type,
        ApprovalRequest.entity_id == entity_id,
    )
    if base.filter(ApprovalRequest.author_id == user_id).first():
        return True
    return (
        base.join(ApprovalRequestStep, ApprovalRequestStep.request_id == ApprovalRequest.id)
        .filter(ApprovalRequestStep.approver_ids.contains([user_id]))
        .first()
        is not None
    )


def _can_view_entity(db: Session, ctx: TenantContext, entity_type: str, row) -> bool:
    if ctx.membership.is_owner or is_participant(db, ctx.tenant.id, ctx.user.id, entity_type, row.id):
        return True
    if entity_type == "contract":
        return _can(ctx, "contracts.view")
    if row.contract_id:
        return _can(ctx, "contracts.view") or is_participant(db, ctx.tenant.id, ctx.user.id, "contract", row.contract_id)
    return True


def _can_start(ctx: TenantContext, entity_type: str, row) -> bool:
    """Отправить на согласование: договор — кто может его менять; документ — автор или кто загружает файлы."""
    if ctx.membership.is_owner:
        return True
    if entity_type == "contract":
        return _can(ctx, "contracts.update")
    if row.contract_id and not _can(ctx, "contracts.update"):
        return False
    return row.created_by == ctx.user.id or _can(ctx, "files.upload")


def _current_version(db: Session, doc: Document) -> Optional[DocumentVersion]:
    if not doc.file_path:
        return None
    return (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == doc.id, DocumentVersion.file_path == doc.file_path)
        .order_by(DocumentVersion.version_no.desc())
        .first()
    )


def _set_entity_status(db: Session, req: ApprovalRequest, event: str) -> None:
    """event: start | approved | back (отклонён или отозван)."""
    if req.entity_type == "document":
        doc = db.get(Document, req.entity_id)
        if not doc or doc.tenant_id != req.tenant_id:
            return
        if event == "start" and doc.doc_status in (None, "draft", "review", "approved"):
            doc.doc_status = "review"
        elif event == "approved" and doc.doc_status in (None, "draft", "review"):
            doc.doc_status = "approved"
        elif event == "back" and doc.doc_status == "review":
            doc.doc_status = "draft"
    else:
        c = db.get(Contract, req.entity_id)
        if not c or c.tenant_id != req.tenant_id:
            return
        if event == "start" and c.status == "draft":
            c.status = "approval"
        elif event == "approved" and c.status == "approval":
            c.status = "signing"
        elif event == "back" and c.status == "approval":
            c.status = "draft"


# =============================================================================
# Согласующие этапа
# =============================================================================

def _resolve_approvers(db: Session, tenant_id: int, assignee_type: str, assignee_id: Optional[int], author_id: Optional[int]) -> list[int]:
    members = _member_ids(db, tenant_id)
    ids: set[int] = set()
    if assignee_type == "user" and assignee_id:
        ids = {assignee_id}
    elif assignee_type == "role" and assignee_id:
        role = db.get(Role, assignee_id)
        if role and role.tenant_id == tenant_id:
            ids = {uid for (uid,) in db.query(user_roles.c.user_id).filter(user_roles.c.role_id == role.id)}
            # Роль, назначенная как основная роль участника (membership.role_id)
            ids |= {uid for (uid,) in db.query(TenantMembership.user_id).filter(
                TenantMembership.tenant_id == tenant_id, TenantMembership.role_id == role.id)}
    elif assignee_type == "department" and assignee_id:
        ids = {uid for (uid,) in db.query(DepartmentMember.user_id).filter(
            DepartmentMember.tenant_id == tenant_id, DepartmentMember.department_id == assignee_id)}
    elif assignee_type == "manager" and author_id:
        m = db.query(TenantMembership).filter(
            TenantMembership.tenant_id == tenant_id, TenantMembership.user_id == author_id).first()
        if m and m.manager_id:
            ids = {m.manager_id}
    return sorted(ids & members)


def _assignee_label(db: Session, tenant_id: int, assignee_type: str, assignee_id: Optional[int]) -> str:
    if assignee_type == "manager":
        return "Руководитель автора"
    if not assignee_id:
        return ASSIGNEE_TYPES.get(assignee_type, assignee_type)
    if assignee_type == "user":
        u = db.get(User, assignee_id)
        return u.name if u else "Сотрудник удалён"
    if assignee_type == "role":
        r = db.get(Role, assignee_id)
        return f"Роль «{r.name}»" if r and r.tenant_id == tenant_id else "Роль удалена"
    if assignee_type == "department":
        d = db.get(Department, assignee_id)
        return f"Отдел «{d.name}»" if d and d.tenant_id == tenant_id else "Отдел удалён"
    return assignee_type


def _owner_ids(db: Session, tenant_id: int) -> list[int]:
    return [uid for (uid,) in db.query(TenantMembership.user_id).filter(
        TenantMembership.tenant_id == tenant_id, TenantMembership.is_owner.is_(True))]


# =============================================================================
# Уведомления
# =============================================================================

def _notify(db: Session, req: ApprovalRequest, user_ids, kind: str, title: str, body: Optional[str], outbox: list) -> None:
    members = _member_ids(db, req.tenant_id)
    for uid in {u for u in user_ids if u}:
        if uid not in members:
            continue
        db.add(Notification(
            tenant_id=req.tenant_id, user_id=uid, kind=kind, title=title[:300],
            body=(body or None) and body[:1000], link=_entity_url(req.entity_type, req.entity_id),
        ))
        outbox.append(uid)


def _flush_outbox(tenant_id: int, outbox: list) -> None:
    for uid in set(outbox):
        try:
            publish_to_user(tenant_id, uid, "notification.new", {})
        except Exception:  # noqa: BLE001 — уведомление в базе уже есть
            pass


# =============================================================================
# Ход согласования
# =============================================================================

def _activate(db: Session, req: ApprovalRequest, step: ApprovalRequestStep, label: str, outbox: list, note: Optional[str] = None) -> None:
    ids = _resolve_approvers(db, req.tenant_id, step.assignee_type, step.assignee_id, req.author_id)
    if not ids:
        # Никого не осталось (роль пуста, отдел расформирован) — этап решает владелец компании
        ids = _owner_ids(db, req.tenant_id)
    now = _now()
    step.approver_ids = ids
    step.status = "active"
    step.round = (step.round or 0) + 1
    step.activated_at = now
    step.finished_at = None
    step.reminded_at = None
    step.due_at = now + timedelta(days=step.due_days) if step.due_days else None
    req.current_position = step.position
    author = db.get(User, req.author_id) if req.author_id else None
    body = f"Этап «{step.title}». Отправил(а): {author.name if author else '—'}"
    if note:
        body += f". {note}"
    _notify(db, req, ids, "approval_request", f"На согласование: {label}", body, outbox)


def _active_step(req: ApprovalRequest) -> Optional[ApprovalRequestStep]:
    return next((s for s in req.steps if s.status == "active"), None)


def _round_approvals(db: Session, step: ApprovalRequestStep) -> set[int]:
    return {uid for (uid,) in db.query(ApprovalDecision.user_id).filter(
        ApprovalDecision.step_id == step.id, ApprovalDecision.round == step.round,
        ApprovalDecision.decision == "approve")}


def _decide_perms(db: Session, ctx: TenantContext, req: ApprovalRequest) -> dict[str, bool]:
    out = {"can_approve": False, "can_return": False, "can_reject": False, "can_cancel": False}
    if req.status != "in_progress":
        return out
    step = _active_step(req)
    if step and ctx.user.id in (step.approver_ids or []) and ctx.user.id not in _round_approvals(db, step):
        out["can_approve"] = out["can_reject"] = True
        out["can_return"] = step.position > 0
    out["can_cancel"] = req.author_id == ctx.user.id or bool(ctx.membership.is_owner)
    return out


# =============================================================================
# Схемы
# =============================================================================

class StepIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    assignee_type: str
    assignee_id: Optional[int] = None
    rule: str = "any"
    due_days: Optional[int] = Field(default=None, ge=1, le=90)


class RouteIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    applies_to: str = "any"
    is_active: bool = True
    steps: list[StepIn] = Field(min_length=1)


class RouteStepOut(BaseModel):
    title: str
    assignee_type: str
    assignee_id: Optional[int]
    assignee_label: str
    rule: str
    due_days: Optional[int]


class RouteOut(BaseModel):
    id: int
    name: str
    applies_to: str
    is_active: bool
    steps: list[RouteStepOut]


class StartIn(BaseModel):
    entity_type: str
    entity_id: int
    route_id: int
    comment: Optional[str] = Field(default=None, max_length=2000)


class DecideIn(BaseModel):
    decision: str  # approve | return | reject
    comment: Optional[str] = Field(default=None, max_length=2000)


class CancelIn(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=2000)


def _route_out(db: Session, tenant_id: int, r: ApprovalRoute) -> RouteOut:
    return RouteOut(
        id=r.id, name=r.name, applies_to=r.applies_to, is_active=r.is_active,
        steps=[
            RouteStepOut(
                title=s.title, assignee_type=s.assignee_type, assignee_id=s.assignee_id,
                assignee_label=_assignee_label(db, tenant_id, s.assignee_type, s.assignee_id),
                rule=s.rule, due_days=s.due_days,
            )
            for s in r.steps
        ],
    )


def _request_out(db: Session, ctx: TenantContext, req: ApprovalRequest, label: Optional[str] = None) -> dict[str, Any]:
    decisions = (
        db.query(ApprovalDecision)
        .filter(ApprovalDecision.request_id == req.id)
        .order_by(ApprovalDecision.created_at.asc(), ApprovalDecision.id.asc())
        .all()
    )
    names = _names(db, {d.user_id for d in decisions} | {req.author_id}
                   | {u for s in req.steps for u in (s.approver_ids or [])})
    step_title = {s.id: s.title for s in req.steps}
    steps = []
    for s in req.steps:
        approved = {d.user_id for d in decisions if d.step_id == s.id and d.round == s.round and d.decision == "approve"}
        steps.append({
            "id": s.id,
            "position": s.position,
            "title": s.title,
            "assignee_label": _assignee_label(db, req.tenant_id, s.assignee_type, s.assignee_id),
            "rule": s.rule,
            "rule_label": STEP_RULES.get(s.rule, s.rule),
            "status": s.status,
            "due_at": s.due_at.isoformat() if s.due_at else None,
            "overdue": bool(s.status == "active" and s.due_at and s.due_at < _now()),
            "approvers": [
                {"id": uid, "name": names.get(uid, "—"), "approved": uid in approved}
                for uid in (s.approver_ids or [])
            ],
        })
    version_changed = False
    if req.entity_type == "document" and req.document_version_id:
        doc = db.get(Document, req.entity_id)
        cur = _current_version(db, doc) if doc else None
        version_changed = bool(cur and cur.id != req.document_version_id)
    if label is None:
        row = db.get(Document if req.entity_type == "document" else Contract, req.entity_id)
        label = _entity_label(req.entity_type, row) if row else "Запись удалена"
    return {
        "id": req.id,
        "entity_type": req.entity_type,
        "entity_id": req.entity_id,
        "entity_label": label,
        "entity_url": _entity_url(req.entity_type, req.entity_id),
        "route_name": req.route_name,
        "status": req.status,
        "status_label": REQUEST_STATUSES.get(req.status, req.status),
        "author": {"id": req.author_id, "name": names.get(req.author_id, "—")} if req.author_id else None,
        "comment": req.comment,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "finished_at": req.finished_at.isoformat() if req.finished_at else None,
        "version_changed": version_changed,
        "steps": steps,
        "decisions": [
            {
                "id": d.id,
                "user_name": names.get(d.user_id, "—"),
                "decision": d.decision,
                "label": DECISIONS.get(d.decision, d.decision),
                "comment": d.comment,
                "step_title": step_title.get(d.step_id),
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in decisions
        ],
        **_decide_perms(db, ctx, req),
    }


# =============================================================================
# Маршруты
# =============================================================================

def _validate_steps(db: Session, tenant_id: int, steps: list[StepIn]) -> None:
    if len(steps) > MAX_STEPS:
        raise HTTPException(400, f"Не больше {MAX_STEPS} этапов")
    members = _member_ids(db, tenant_id)
    for i, s in enumerate(steps, 1):
        where = f"Этап {i}"
        if not s.title.strip():
            raise HTTPException(400, f"{where}: укажите название")
        if s.assignee_type not in ASSIGNEE_TYPES:
            raise HTTPException(400, f"{where}: выберите, кто согласует")
        if s.rule not in STEP_RULES:
            raise HTTPException(400, f"{where}: неизвестное правило")
        if s.assignee_type == "manager":
            continue
        if not s.assignee_id:
            raise HTTPException(400, f"{where}: выберите {ASSIGNEE_TYPES[s.assignee_type].lower()}")
        if s.assignee_type == "user" and s.assignee_id not in members:
            raise HTTPException(400, f"{where}: сотрудник не найден в компании")
        if s.assignee_type == "role":
            r = db.get(Role, s.assignee_id)
            if not r or r.tenant_id != tenant_id:
                raise HTTPException(400, f"{where}: роль не найдена")
        if s.assignee_type == "department":
            d = db.get(Department, s.assignee_id)
            if not d or d.tenant_id != tenant_id:
                raise HTTPException(400, f"{where}: отдел не найден")


def _apply_route(db: Session, tenant_id: int, route: ApprovalRoute, payload: RouteIn) -> None:
    if payload.applies_to not in ROUTE_APPLIES_TO:
        raise HTTPException(400, "Неизвестный тип маршрута")
    _validate_steps(db, tenant_id, payload.steps)
    route.name = payload.name.strip()
    route.applies_to = payload.applies_to
    route.is_active = payload.is_active
    route.steps = [
        ApprovalRouteStep(
            tenant_id=tenant_id, position=i, title=s.title.strip(), assignee_type=s.assignee_type,
            assignee_id=None if s.assignee_type == "manager" else s.assignee_id, rule=s.rule, due_days=s.due_days,
        )
        for i, s in enumerate(payload.steps)
    ]


@router.get("/routes", response_model=list[RouteOut])
def list_routes(
    entity_type: Optional[str] = None,
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    """Все маршруты — тому, кто их настраивает; остальным — активные (для выбора при отправке)."""
    q = db.query(ApprovalRoute).filter(ApprovalRoute.tenant_id == ctx.tenant.id)
    if entity_type:
        q = q.filter(ApprovalRoute.applies_to.in_(["any", entity_type]))
    if entity_type or not _can(ctx, "approvals.manage_routes"):
        q = q.filter(ApprovalRoute.is_active.is_(True))
    return [_route_out(db, ctx.tenant.id, r) for r in q.order_by(ApprovalRoute.name).all()]


@router.get("/assignee-options")
def assignee_options(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    _require_routes_manager(ctx)
    t = ctx.tenant.id
    users = (
        db.query(User).join(TenantMembership, TenantMembership.user_id == User.id)
        .filter(TenantMembership.tenant_id == t).order_by(User.name).all()
    )
    return {
        "users": [{"id": u.id, "name": u.name} for u in users],
        "roles": [{"id": r.id, "name": r.name} for r in db.query(Role).filter(Role.tenant_id == t).order_by(Role.name)],
        "departments": [{"id": d.id, "name": d.name} for d in db.query(Department).filter(Department.tenant_id == t).order_by(Department.name)],
        "assignee_types": ASSIGNEE_TYPES,
        "rules": STEP_RULES,
        "applies_to": ROUTE_APPLIES_TO,
    }


@router.post("/routes", response_model=RouteOut, status_code=201)
def create_route(payload: RouteIn, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    _require_routes_manager(ctx)
    route = ApprovalRoute(tenant_id=ctx.tenant.id, name="", created_by=ctx.user.id)
    _apply_route(db, ctx.tenant.id, route, payload)
    db.add(route)
    db.flush()
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="create", entity="approval_route",
               entity_id=route.id, detail=route.name)
    db.commit()
    db.refresh(route)
    return _route_out(db, ctx.tenant.id, route)


def _get_route(db: Session, ctx: TenantContext, rid: int) -> ApprovalRoute:
    r = db.get(ApprovalRoute, rid)
    if not r or r.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Маршрут не найден")
    return r


@router.put("/routes/{rid}", response_model=RouteOut)
def update_route(rid: int, payload: RouteIn, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """Правка шаблона не трогает уже идущие согласования — у них своя копия этапов."""
    _require_routes_manager(ctx)
    route = _get_route(db, ctx, rid)
    _apply_route(db, ctx.tenant.id, route, payload)
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="approval_route",
               entity_id=route.id, detail=route.name)
    db.commit()
    db.refresh(route)
    return _route_out(db, ctx.tenant.id, route)


@router.delete("/routes/{rid}", response_model=Message)
def delete_route(rid: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    _require_routes_manager(ctx)
    route = _get_route(db, ctx, rid)
    name = route.name
    db.delete(route)
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="delete", entity="approval_route",
               entity_id=rid, detail=name)
    db.commit()
    return Message(message="Маршрут удалён")


# =============================================================================
# Согласования записи
# =============================================================================

@router.get("/for/{entity_type}/{entity_id}")
def for_entity(entity_type: str, entity_id: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    row = _load_entity(db, ctx, entity_type, entity_id)
    if not _can_view_entity(db, ctx, entity_type, row):
        raise HTTPException(403, "Нет доступа к записи")
    label = _entity_label(entity_type, row)
    reqs = (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.tenant_id == ctx.tenant.id, ApprovalRequest.entity_type == entity_type,
                ApprovalRequest.entity_id == entity_id)
        .order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())
        .limit(20)
        .all()
    )
    active = any(r.status == "in_progress" for r in reqs)
    can_start = not active and _can_start(ctx, entity_type, row)
    routes = []
    if can_start:
        routes = [
            _route_out(db, ctx.tenant.id, r)
            for r in db.query(ApprovalRoute).filter(
                ApprovalRoute.tenant_id == ctx.tenant.id, ApprovalRoute.is_active.is_(True),
                ApprovalRoute.applies_to.in_(["any", entity_type]),
            ).order_by(ApprovalRoute.name)
        ]
    return {
        "requests": [_request_out(db, ctx, r, label) for r in reqs],
        "can_start": can_start,
        "routes": routes,
        "can_manage_routes": _can(ctx, "approvals.manage_routes"),
    }


@router.post("/start")
def start(payload: StartIn, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    row = _load_entity(db, ctx, payload.entity_type, payload.entity_id)
    if not _can_start(ctx, payload.entity_type, row):
        raise HTTPException(403, "Нет права отправлять эту запись на согласование")
    route = _get_route(db, ctx, payload.route_id)
    if not route.is_active or route.applies_to not in ("any", payload.entity_type):
        raise HTTPException(400, "Этот маршрут нельзя выбрать для записи")
    if not route.steps:
        raise HTTPException(400, "В маршруте нет этапов")
    exists = db.query(ApprovalRequest.id).filter(
        ApprovalRequest.tenant_id == ctx.tenant.id, ApprovalRequest.entity_type == payload.entity_type,
        ApprovalRequest.entity_id == row.id, ApprovalRequest.status == "in_progress",
    ).first()
    if exists:
        raise HTTPException(409, "Запись уже на согласовании")
    # Каждый этап должен кому-то достаться — иначе маршрут встанет
    for s in route.steps:
        if not _resolve_approvers(db, ctx.tenant.id, s.assignee_type, s.assignee_id, ctx.user.id):
            who = _assignee_label(db, ctx.tenant.id, s.assignee_type, s.assignee_id)
            hint = " — у вас не указан руководитель" if s.assignee_type == "manager" else ""
            raise HTTPException(400, f"На этапе «{s.title}» нет согласующих ({who}){hint}")

    label = _entity_label(payload.entity_type, row)
    req = ApprovalRequest(
        tenant_id=ctx.tenant.id, entity_type=payload.entity_type, entity_id=row.id, route_id=route.id,
        route_name=route.name, status="in_progress", author_id=ctx.user.id,
        comment=(payload.comment or "").strip() or None,
    )
    if payload.entity_type == "document":
        v = _current_version(db, row)
        if v:
            req.document_version_id = v.id
            req.file_sha256 = v.sha256
    req.steps = [
        ApprovalRequestStep(
            tenant_id=ctx.tenant.id, position=s.position, title=s.title, assignee_type=s.assignee_type,
            assignee_id=s.assignee_id, rule=s.rule, due_days=s.due_days, status="waiting",
        )
        for s in route.steps
    ]
    db.add(req)
    db.flush()
    outbox: list = []
    _activate(db, req, req.steps[0], label, outbox, note=req.comment)
    _set_entity_status(db, req, "start")
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="approval_start",
               entity=payload.entity_type, entity_id=row.id, detail=f"{label}: маршрут «{route.name}»")
    db.commit()
    _flush_outbox(ctx.tenant.id, outbox)
    db.refresh(req)
    return _request_out(db, ctx, req, label)


def _get_request(db: Session, ctx: TenantContext, rid: int) -> ApprovalRequest:
    req = db.get(ApprovalRequest, rid)
    if not req or req.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Согласование не найдено")
    return req


@router.post("/{rid}/decide")
def decide(rid: int, payload: DecideIn, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    req = (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.id == rid, ApprovalRequest.tenant_id == ctx.tenant.id)
        .with_for_update()
        .first()
    )
    if not req:
        raise HTTPException(404, "Согласование не найдено")
    if req.status != "in_progress":
        raise HTTPException(400, "Согласование уже завершено")
    if payload.decision not in ("approve", "return", "reject"):
        raise HTTPException(400, "Неизвестное решение")
    step = _active_step(req)
    if not step or ctx.user.id not in (step.approver_ids or []):
        raise HTTPException(403, "Сейчас решение принимают согласующие другого этапа")
    if ctx.user.id in _round_approvals(db, step):
        raise HTTPException(400, "Вы уже согласовали этот этап")
    comment = (payload.comment or "").strip() or None
    if payload.decision in ("return", "reject") and not comment:
        raise HTTPException(400, "Укажите причину")
    if payload.decision == "return" and step.position == 0:
        raise HTTPException(400, "Это первый этап — верните документ автору (отклонить)")

    row = db.get(Document if req.entity_type == "document" else Contract, req.entity_id)
    label = _entity_label(req.entity_type, row) if row else "Запись"
    now = _now()
    outbox: list = []
    db.add(ApprovalDecision(tenant_id=req.tenant_id, request_id=req.id, step_id=step.id, round=step.round,
                            user_id=ctx.user.id, decision=payload.decision, comment=comment))
    db.flush()

    if payload.decision == "approve":
        members = _member_ids(db, req.tenant_id)
        required = {u for u in (step.approver_ids or []) if u in members} or set(step.approver_ids or [])
        done = step.rule == "any" or required <= _round_approvals(db, step)
        if done:
            step.status = "approved"
            step.finished_at = now
            nxt = next((s for s in req.steps if s.position == step.position + 1), None)
            if nxt:
                _activate(db, req, nxt, label, outbox)
                _notify(db, req, [req.author_id], "approval_progress", f"Этап «{step.title}» согласован: {label}",
                        f"Дальше — «{nxt.title}»", outbox)
            else:
                req.status = "approved"
                req.finished_at = now
                _set_entity_status(db, req, "approved")
                _notify(db, req, [req.author_id], "approval_done", f"Согласовано: {label}",
                        f"Маршрут «{req.route_name}» пройден полностью", outbox)
    elif payload.decision == "return":
        prev = next((s for s in req.steps if s.position == step.position - 1), None)
        step.status = "waiting"
        step.finished_at = None
        step.due_at = None
        if prev:
            _activate(db, req, prev, label, outbox, note=f"Возвращено с этапа «{step.title}» ({ctx.user.name}): {comment}")
        _notify(db, req, [req.author_id], "approval_returned", f"Возвращено на этап «{prev.title if prev else ''}»: {label}",
                f"{ctx.user.name}: {comment}", outbox)
    else:  # reject
        req.status = "rejected"
        req.finished_at = now
        _set_entity_status(db, req, "back")
        _notify(db, req, [req.author_id], "approval_rejected", f"Отклонено: {label}", f"{ctx.user.name}: {comment}", outbox)

    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action=f"approval_{payload.decision}",
               entity=req.entity_type, entity_id=req.entity_id,
               detail=f"{label}: этап «{step.title}»" + (f" — {comment}" if comment else ""))
    db.commit()
    _flush_outbox(ctx.tenant.id, outbox)
    db.refresh(req)
    return _request_out(db, ctx, req, label)


@router.post("/{rid}/cancel")
def cancel(rid: int, payload: CancelIn, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    req = _get_request(db, ctx, rid)
    if req.status != "in_progress":
        raise HTTPException(400, "Согласование уже завершено")
    if not (req.author_id == ctx.user.id or ctx.membership.is_owner):
        raise HTTPException(403, "Отозвать может автор согласования или владелец компании")
    row = db.get(Document if req.entity_type == "document" else Contract, req.entity_id)
    label = _entity_label(req.entity_type, row) if row else "Запись"
    step = _active_step(req)
    comment = (payload.comment or "").strip() or None
    db.add(ApprovalDecision(tenant_id=req.tenant_id, request_id=req.id, step_id=step.id if step else None,
                            round=step.round if step else 0, user_id=ctx.user.id, decision="cancel", comment=comment))
    req.status = "cancelled"
    req.finished_at = _now()
    _set_entity_status(db, req, "back")
    outbox: list = []
    if step:
        _notify(db, req, [u for u in (step.approver_ids or []) if u != ctx.user.id], "approval_cancelled",
                f"Отозвано с согласования: {label}", comment, outbox)
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="approval_cancel",
               entity=req.entity_type, entity_id=req.entity_id, detail=label)
    db.commit()
    _flush_outbox(ctx.tenant.id, outbox)
    db.refresh(req)
    return _request_out(db, ctx, req, label)


# =============================================================================
# «На согласовании»: мои решения и отправленные мной
# =============================================================================

def _waiting_for_me(db: Session, ctx: TenantContext):
    rows = (
        db.query(ApprovalRequestStep, ApprovalRequest)
        .join(ApprovalRequest, ApprovalRequest.id == ApprovalRequestStep.request_id)
        .filter(
            ApprovalRequest.tenant_id == ctx.tenant.id,
            ApprovalRequest.status == "in_progress",
            ApprovalRequestStep.status == "active",
            ApprovalRequestStep.approver_ids.contains([ctx.user.id]),
        )
        .order_by(ApprovalRequestStep.activated_at.asc())
        .all()
    )
    return [(s, r) for s, r in rows if ctx.user.id not in _round_approvals(db, s)]


def _brief(db: Session, req: ApprovalRequest, step: Optional[ApprovalRequestStep]) -> dict[str, Any]:
    row = db.get(Document if req.entity_type == "document" else Contract, req.entity_id)
    author = db.get(User, req.author_id) if req.author_id else None
    return {
        "id": req.id,
        "entity_type": req.entity_type,
        "entity_type_label": APPROVAL_ENTITY_TYPES.get(req.entity_type, req.entity_type),
        "entity_label": _entity_label(req.entity_type, row) if row else "Запись удалена",
        "url": _entity_url(req.entity_type, req.entity_id),
        "route_name": req.route_name,
        "author_name": author.name if author else "—",
        "step_title": step.title if step else None,
        "step_no": (step.position + 1) if step else None,
        "steps_total": len(req.steps),
        "activated_at": step.activated_at.isoformat() if step and step.activated_at else None,
        "due_at": step.due_at.isoformat() if step and step.due_at else None,
        "overdue": bool(step and step.due_at and step.due_at < _now()),
        "created_at": req.created_at.isoformat() if req.created_at else None,
    }


def waiting_count(db: Session, ctx: TenantContext) -> int:
    return len(_waiting_for_me(db, ctx))


@router.get("/inbox")
def inbox(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    to_decide = [_brief(db, r, s) for s, r in _waiting_for_me(db, ctx)]
    sent_rows = (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.tenant_id == ctx.tenant.id, ApprovalRequest.author_id == ctx.user.id)
        .order_by(ApprovalRequest.created_at.desc())
        .limit(50)
        .all()
    )
    sent = []
    for r in sent_rows:
        b = _brief(db, r, _active_step(r))
        b["status"] = r.status
        b["status_label"] = REQUEST_STATUSES.get(r.status, r.status)
        b["finished_at"] = r.finished_at.isoformat() if r.finished_at else None
        sent.append(b)
    return {"to_decide": to_decide, "sent": sent}


@router.get("/inbox/count")
def inbox_count(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    return {"count": waiting_count(db, ctx)}

