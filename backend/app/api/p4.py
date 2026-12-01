"""P4 API — все новые endpoints для P4-модулей одним файлом.

Роутеры:
- /api/project-groups
- /api/projects/{id}/roles
- /api/directories (schemas + entries)
- /api/documents (folders + files + versions)
- /api/security-policy
- /api/log-retention
- /api/integrations (витрина)
- /api/me/2fa (setup/verify/disable)
- /api/comments/{id}/pin | unpin | hide | move
- /api/comments/{id}/edit-history
- /api/contacts/import (xlsx/csv) + /merge + /duplicates + /convert-to-employee
- /api/admin/export-account
"""
from __future__ import annotations

import hashlib
import io
import csv
import re
import secrets
import base64
from datetime import date, datetime, timezone
from typing import Optional, Any

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import StreamingResponse, JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import or_, func, and_
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..database import get_db
from ..models import (
    ProjectGroup, ProjectRoleAssignment, Project, CommentEditHistory, Comment, Task, TenantMembership,
    Directory, DirectoryEntry, DocumentFolder, Document, DocumentVersion,
    TenantLogRetention, TenantHoliday, TenantSecurityPolicy, IntegrationProvider, IntegrationRequest,
    Contact, Company, User, TotpBackupCode,
)
from ..schemas.common import Message
from ..schemas.legal_entity import LegalEntityBrief
from .deps import TenantContext, get_current_context, log_action, require


router = APIRouter(tags=["p4"])


# =============================================================================
# 1. Project groups
# =============================================================================

class GroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    color: Optional[str] = None
    order_index: int


class GroupCreate(BaseModel):
    name: str
    color: Optional[str] = None
    order_index: int = 0


@router.get("/api/project-groups", response_model=list[GroupOut])
def list_project_groups(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    return (
        db.query(ProjectGroup)
        .filter(ProjectGroup.tenant_id == ctx.tenant.id)
        .order_by(ProjectGroup.order_index, ProjectGroup.name)
        .all()
    )


@router.post("/api/project-groups", response_model=GroupOut, status_code=201)
def create_project_group(payload: GroupCreate, ctx: TenantContext = Depends(require("projects.update")), db: Session = Depends(get_db)):
    row = ProjectGroup(tenant_id=ctx.tenant.id, **payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.patch("/api/project-groups/{gid}", response_model=GroupOut)
def update_project_group(gid: int, payload: GroupCreate, ctx: TenantContext = Depends(require("projects.update")), db: Session = Depends(get_db)):
    row = db.get(ProjectGroup, gid)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Группа не найдена")
    row.name, row.color, row.order_index = payload.name, payload.color, payload.order_index
    db.commit()
    db.refresh(row)
    return row


@router.delete("/api/project-groups/{gid}", response_model=Message)
def delete_project_group(gid: int, ctx: TenantContext = Depends(require("projects.update")), db: Session = Depends(get_db)):
    row = db.get(ProjectGroup, gid)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Группа не найдена")
    db.delete(row)
    db.commit()
    return Message(message="Удалено")


# =============================================================================
# 2. Project roles
# =============================================================================

class ProjectRoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: int
    user_id: int
    role_name: str


class ProjectRoleAssign(BaseModel):
    user_id: int
    role_name: str


@router.get("/api/projects/{project_id}/roles", response_model=list[ProjectRoleOut])
def list_project_roles(project_id: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    proj = db.get(Project, project_id)
    if not proj or proj.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Проект не найден")
    return db.query(ProjectRoleAssignment).filter(ProjectRoleAssignment.project_id == project_id).all()


def _project_in_tenant(db: Session, ctx: TenantContext, project_id: int) -> Project:
    proj = db.get(Project, project_id)
    if not proj or proj.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Проект не найден")
    return proj


@router.post("/api/projects/{project_id}/roles", response_model=ProjectRoleOut, status_code=201)
def assign_project_role(project_id: int, payload: ProjectRoleAssign, ctx: TenantContext = Depends(require("projects.update")), db: Session = Depends(get_db)):
    _project_in_tenant(db, ctx, project_id)
    # Назначать можно только сотрудника этой же компании.
    member = (
        db.query(TenantMembership)
        .filter(TenantMembership.tenant_id == ctx.tenant.id, TenantMembership.user_id == payload.user_id)
        .first()
    )
    if not member:
        raise HTTPException(404, "Пользователь не найден в компании")
    row = ProjectRoleAssignment(project_id=project_id, user_id=payload.user_id, role_name=payload.role_name)
    db.add(row)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "Такая роль уже назначена")
    db.refresh(row)
    return row


@router.delete("/api/projects/{project_id}/roles/{rid}", response_model=Message)
def remove_project_role(project_id: int, rid: int, ctx: TenantContext = Depends(require("projects.update")), db: Session = Depends(get_db)):
    _project_in_tenant(db, ctx, project_id)
    row = db.get(ProjectRoleAssignment, rid)
    if not row or row.project_id != project_id:
        raise HTTPException(404, "Роль не найдена")
    db.delete(row)
    db.commit()
    return Message(message="Удалено")


# =============================================================================
# 3. Comments — pin/hide/edit-history/move
# =============================================================================

class CommentAction(BaseModel):
    pinned: Optional[bool] = None
    hidden: Optional[bool] = None
    draft: Optional[bool] = None


@router.patch("/api/comments/{cid}/flags", response_model=Message)
def update_comment_flags(cid: int, payload: CommentAction, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    c = db.get(Comment, cid)
    if not c or c.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Комментарий не найден")
    _comment_access(db, ctx, c, moderate=True)
    if payload.pinned is not None:
        c.is_pinned = payload.pinned
    if payload.hidden is not None:
        c.is_hidden = payload.hidden
    if payload.draft is not None:
        c.is_draft = payload.draft
    db.commit()
    return Message(message="OK")


class EditHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    old_body: str
    edited_by: Optional[int] = None
    edited_at: datetime


@router.get("/api/comments/{cid}/edit-history", response_model=list[EditHistoryOut])
def comment_edit_history(cid: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    c = db.get(Comment, cid)
    if not c or c.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Комментарий не найден")
    _comment_access(db, ctx, c, moderate=False)
    return (
        db.query(CommentEditHistory)
        .filter(CommentEditHistory.comment_id == cid)
        .order_by(CommentEditHistory.edited_at.desc())
        .all()
    )


class MoveComment(BaseModel):
    to_task_id: int


@router.post("/api/comments/{cid}/move", response_model=Message)
def move_comment(cid: int, payload: MoveComment, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    c = db.get(Comment, cid)
    if not c or c.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Комментарий не найден")
    _comment_access(db, ctx, c, moderate=True)
    target = db.get(Task, payload.to_task_id)
    from ..core.task_scope import can_view_task as _cvt
    if not target or target.tenant_id != ctx.tenant.id or not _cvt(ctx.user, target, db):
        raise HTTPException(400, "Целевая задача не найдена")
    c.task_id = payload.to_task_id
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="move_comment", entity="comment", entity_id=cid, task_id=payload.to_task_id)
    db.commit()
    return Message(message=f"Перенесён в задачу #{payload.to_task_id}")


def _comment_access(db: Session, ctx: TenantContext, c, moderate: bool) -> None:
    """Комментарий виден, только если видна задача. Менять флаги/переносить — автор или модератор."""
    from ..core.permissions import user_has
    from ..core.task_scope import can_view_task
    task = db.get(Task, c.task_id) if c.task_id else None
    if task is None or not can_view_task(ctx.user, task, db):
        raise HTTPException(404, "Комментарий не найден")
    if moderate and c.author_id != ctx.user.id and not ctx.membership.is_owner and not user_has(
        ctx.user, ["comments.update_any"], tenant_id=ctx.tenant.id,
    ):
        raise HTTPException(403, "Это может сделать автор комментария или модератор")


# =============================================================================
# 4. Directories (справочники)
# =============================================================================

CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,49}$")


class DirectoryField(BaseModel):
    name: str
    label: str
    type: str = "text"
    required: bool = False


class DirectoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    label: str
    icon: Optional[str] = None
    fields: list[dict] = []


class DirectoryCreate(BaseModel):
    code: str
    label: str
    icon: Optional[str] = None
    fields: list[DirectoryField] = []

    @field_validator("code")
    @classmethod
    def _code(cls, v: str) -> str:
        if not CODE_RE.match(v):
            raise ValueError("code must be snake_case")
        return v


@router.get("/api/directories", response_model=list[DirectoryOut])
def list_directories(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    return (
        db.query(Directory)
        .filter(Directory.tenant_id == ctx.tenant.id)
        .order_by(Directory.label)
        .all()
    )


@router.post("/api/directories", response_model=DirectoryOut, status_code=201)
def create_directory(payload: DirectoryCreate, ctx: TenantContext = Depends(require("settings.dictionaries")), db: Session = Depends(get_db)):
    if db.query(Directory).filter(Directory.tenant_id == ctx.tenant.id, Directory.code == payload.code).first():
        raise HTTPException(409, "Справочник с таким кодом уже существует")
    row = Directory(
        tenant_id=ctx.tenant.id,
        code=payload.code,
        label=payload.label,
        icon=payload.icon,
        fields=[f.model_dump() for f in payload.fields],
        created_by=ctx.user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/api/directories/{did}", response_model=Message)
def delete_directory(did: int, ctx: TenantContext = Depends(require("settings.dictionaries")), db: Session = Depends(get_db)):
    row = db.get(Directory, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Справочник не найден")
    db.delete(row)
    db.commit()
    return Message(message="Удалено")


class EntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    label: Optional[str] = None
    values: dict[str, Any] = {}


class EntryCreate(BaseModel):
    label: Optional[str] = None
    values: dict[str, Any] = {}


@router.get("/api/directories/{code}/entries", response_model=list[EntryOut])
def list_entries(code: str, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    d = db.query(Directory).filter(Directory.tenant_id == ctx.tenant.id, Directory.code == code).first()
    if not d:
        raise HTTPException(404, "Справочник не найден")
    return db.query(DirectoryEntry).filter(DirectoryEntry.directory_id == d.id).order_by(DirectoryEntry.id.desc()).limit(500).all()


@router.post("/api/directories/{code}/entries", response_model=EntryOut, status_code=201)
def create_entry(code: str, payload: EntryCreate, ctx: TenantContext = Depends(require("settings.dictionaries")), db: Session = Depends(get_db)):
    d = db.query(Directory).filter(Directory.tenant_id == ctx.tenant.id, Directory.code == code).first()
    if not d:
        raise HTTPException(404, "Справочник не найден")
    row = DirectoryEntry(tenant_id=ctx.tenant.id, directory_id=d.id, label=payload.label, values=payload.values, created_by=ctx.user.id)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/api/directory-entries/{eid}", response_model=Message)
def delete_entry(eid: int, ctx: TenantContext = Depends(require("settings.dictionaries")), db: Session = Depends(get_db)):
    row = db.get(DirectoryEntry, eid)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Запись не найдена")
    db.delete(row)
    db.commit()
    return Message(message="Удалено")


# =============================================================================
# 5. Documents (отдельный модуль)
# =============================================================================

class FolderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    parent_id: Optional[int] = None
    name: str
    created_at: datetime
    scope_type: Optional[str] = None
    scope_id: Optional[int] = None
    created_by: Optional[int] = None


class FolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    parent_id: Optional[int] = None
    scope_type: Optional[str] = None  # company | project | contract | deal; нет — «Документы компании»
    scope_id: Optional[int] = None


class FolderPatch(BaseModel):
    name: str = Field(min_length=1, max_length=200)


# Документы записи: где лежат и какое право нужно, чтобы их видеть
DOC_SCOPES: dict[str, tuple[str, str, str]] = {
    # scope_type: (поле документа, право на просмотр, «что это»)
    "company": ("company_id", "contacts.view", "Контрагент"),
    "project": ("project_id", "projects.view", "Проект"),
    "contract": ("contract_id", "contracts.view", "Договор"),
    "deal": ("deal_id", "deals.view", "Контракт"),
}


def _scope_model(scope_type: str):
    from ..models import Contract, Deal
    return {"company": Company, "project": Project, "contract": Contract, "deal": Deal}[scope_type]


def _can_scope(ctx: TenantContext, scope_type: str, db: Optional[Session] = None, scope_id: Optional[int] = None) -> bool:
    from ..core.permissions import user_has
    if ctx.membership.is_owner or user_has(ctx.user, [DOC_SCOPES[scope_type][1]], tenant_id=ctx.tenant.id):
        return True
    if scope_type == "contract" and db is not None and scope_id:
        from .approvals import is_participant
        return is_participant(db, ctx.tenant.id, ctx.user.id, "contract", scope_id)
    return False


def _check_scope(db: Session, ctx: TenantContext, scope_type: Optional[str], scope_id: Optional[int]):
    """Запись, к которой относятся папки/документы: своей компании и с правом на просмотр."""
    if scope_type is None:
        return None
    if scope_type not in DOC_SCOPES or not scope_id:
        raise HTTPException(400, "Неизвестный раздел документов")
    row = db.get(_scope_model(scope_type), scope_id)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, f"{DOC_SCOPES[scope_type][2]} не найден")
    if not _can_scope(ctx, scope_type, db, scope_id):
        raise HTTPException(403, "Нет доступа к документам этой записи")
    return row


def _scope_label(scope_type: str, row) -> str:
    if scope_type == "contract":
        return f"Договор № {row.number}" + (f" — {row.company.name}" if row.company else "")
    return getattr(row, "name", None) or getattr(row, "title", None) or f"#{row.id}"


def _scope_url(scope_type: str, sid: int) -> str:
    return {"company": f"/contacts/companies/{sid}", "project": f"/projects/{sid}",
            "contract": f"/contracts/{sid}", "deal": f"/deals/{sid}"}[scope_type]


def _get_folder(db: Session, ctx: TenantContext, fid: int) -> DocumentFolder:
    f = db.get(DocumentFolder, fid)
    if not f or f.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Папка не найдена")
    if f.scope_type:
        _check_scope(db, ctx, f.scope_type, f.scope_id)
    return f


@router.get("/api/documents/folders", response_model=list[FolderOut])
def list_folders(
    parent_id: Optional[int] = None,
    scope_type: Optional[str] = None,
    scope_id: Optional[int] = None,
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    q = db.query(DocumentFolder).filter(DocumentFolder.tenant_id == ctx.tenant.id)
    if parent_id is not None:
        parent = _get_folder(db, ctx, parent_id)
        q = q.filter(DocumentFolder.parent_id == parent.id)
    else:
        q = q.filter(DocumentFolder.parent_id.is_(None))
        if scope_type:
            _check_scope(db, ctx, scope_type, scope_id)
            q = q.filter(DocumentFolder.scope_type == scope_type, DocumentFolder.scope_id == scope_id)
        else:
            q = q.filter(DocumentFolder.scope_type.is_(None))
    return q.order_by(DocumentFolder.name).all()


@router.get("/api/documents/folders/{fid}/path", response_model=list[FolderOut])
def folder_path(fid: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """Цепочка папок от корня до этой — для «хлебных крошек»."""
    out: list[DocumentFolder] = []
    f: Optional[DocumentFolder] = _get_folder(db, ctx, fid)
    while f is not None and len(out) < 20:
        out.append(f)
        f = db.get(DocumentFolder, f.parent_id) if f.parent_id else None
    return list(reversed(out))


@router.post("/api/documents/folders", response_model=FolderOut, status_code=201)
def create_folder(payload: FolderCreate, ctx: TenantContext = Depends(require("files.upload")), db: Session = Depends(get_db)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Укажите название папки")
    scope_type, scope_id = payload.scope_type, payload.scope_id
    if payload.parent_id:
        parent = _get_folder(db, ctx, payload.parent_id)
        # Подпапка живёт там же, где родитель
        scope_type, scope_id = parent.scope_type, parent.scope_id
    else:
        _check_scope(db, ctx, scope_type, scope_id)
    row = DocumentFolder(tenant_id=ctx.tenant.id, parent_id=payload.parent_id, name=name, created_by=ctx.user.id,
                         scope_type=scope_type, scope_id=scope_id if scope_type else None)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.patch("/api/documents/folders/{fid}", response_model=FolderOut)
def rename_folder(fid: int, payload: FolderPatch, ctx: TenantContext = Depends(require("files.upload")), db: Session = Depends(get_db)):
    f = _get_folder(db, ctx, fid)
    f.name = payload.name.strip()
    if not f.name:
        raise HTTPException(400, "Укажите название папки")
    db.commit()
    db.refresh(f)
    return f


@router.delete("/api/documents/folders/{fid}", response_model=Message)
def delete_folder(fid: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    from ..core.permissions import user_has
    f = _get_folder(db, ctx, fid)
    if not (f.created_by == ctx.user.id or ctx.membership.is_owner or user_has(ctx.user, ["files.delete"], tenant_id=ctx.tenant.id)):
        raise HTTPException(403, "Удалить папку может её автор или администратор")
    if db.query(Document.id).filter(Document.folder_id == f.id).first() or \
            db.query(DocumentFolder.id).filter(DocumentFolder.parent_id == f.id).first():
        raise HTTPException(400, "Папка не пуста — сначала перенесите или удалите её содержимое")
    db.delete(f)
    db.commit()
    return Message(message="Папка удалена")


class DocGroupOut(BaseModel):
    id: int
    label: str
    url: str
    count: int


@router.get("/api/documents/groups", response_model=list[DocGroupOut])
def document_groups(by: str, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """Документы по контрагентам / проектам / договорам / offtake-контрактам: записи, у которых есть документы
    или свои папки, и сколько в них документов."""
    if by not in DOC_SCOPES:
        raise HTTPException(400, "Неизвестная группировка")
    if not _can_scope(ctx, by):
        raise HTTPException(403, "Нет доступа")
    field = getattr(Document, DOC_SCOPES[by][0])
    q = db.query(field, func.count(Document.id)).filter(Document.tenant_id == ctx.tenant.id, field.isnot(None))
    if by != "contract":
        q = q.filter(Document.contract_id.is_(None))  # файлы договоров — только по праву на реестр
    counts = dict(q.group_by(field).all())
    for (sid,) in db.query(DocumentFolder.scope_id).filter(
        DocumentFolder.tenant_id == ctx.tenant.id, DocumentFolder.scope_type == by,
    ).distinct():
        counts.setdefault(sid, 0)
    if not counts:
        return []
    model = _scope_model(by)
    rows = db.query(model).filter(model.tenant_id == ctx.tenant.id, model.id.in_(list(counts))).all()
    out = [DocGroupOut(id=r.id, label=_scope_label(by, r), url=_scope_url(by, r.id), count=int(counts.get(r.id, 0))) for r in rows]
    return sorted(out, key=lambda g: g.label.lower())


@router.get("/api/documents/scope")
def document_scope(scope_type: str, scope_id: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """Название и ссылка записи — шапка «Документы контрагента …»."""
    row = _check_scope(db, ctx, scope_type, scope_id)
    return {"type": scope_type, "id": row.id, "label": _scope_label(scope_type, row), "url": _scope_url(scope_type, row.id),
            "kind": DOC_SCOPES[scope_type][2]}


class DocCompanyBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class DocOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    folder_id: Optional[int] = None
    name: str
    mime: Optional[str] = None
    size: int
    version_count: int
    is_public: bool
    public_slug: Optional[str] = None
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    legal_entity_id: Optional[int] = None
    legal_entity: Optional[LegalEntityBrief] = None
    company_id: Optional[int] = None
    company: Optional[DocCompanyBrief] = None
    deal_id: Optional[int] = None
    contract_id: Optional[int] = None
    project_id: Optional[int] = None
    doc_kind: Optional[str] = None
    doc_number: Optional[str] = None
    doc_date: Optional[date] = None
    doc_status: Optional[str] = None
    links: list[dict[str, Any]] = []


DOC_STATUSES = {"draft": "Черновик", "review": "На согласовании", "approved": "Утверждён", "signed": "Подписан", "archived": "В архиве"}
MAX_DOC_LINKS = 20


def _clean_links(db: Session, tenant_id: int, links: list[Any]) -> list[dict[str, Any]]:
    """Связи документа с записями (проекты, задачи, сделки, записи Объектов…): только записи этой компании."""
    from ..core import record_refs
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for item in links or []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), int):
            raise HTTPException(400, "Неверная связь")
        target = record_refs.validate_target(db, tenant_id, item.get("target"))
        if target == "user":
            raise HTTPException(400, "Документ связывается с записями, а не с сотрудниками")
        key = (target, item["id"])
        if key in seen:
            continue
        record_refs.ensure_exists(db, tenant_id, target, item["id"])
        seen.add(key)
        out.append({"target": target, "id": item["id"]})
    if len(out) > MAX_DOC_LINKS:
        raise HTTPException(400, f"Не больше {MAX_DOC_LINKS} связей у документа")
    return out


def _check_doc_kind(kind: Optional[str]) -> Optional[str]:
    from ..models.deal import DEAL_DOC_KINDS
    kind = (kind or "").strip() or None
    if kind is not None and kind not in DEAL_DOC_KINDS:
        raise HTTPException(400, "Неизвестный вид документа")
    return kind


@router.get("/api/documents", response_model=list[DocOut])
def list_documents(
    folder_id: Optional[int] = None,
    company_id: Optional[int] = None,
    deal_id: Optional[int] = None,
    project_id: Optional[int] = None,
    contract_id: Optional[int] = None,
    root_only: bool = False,
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    """Без параметров — «Документы компании»: свои файлы вне папок, не привязанные к записям.
    folder_id — содержимое папки. company_id / deal_id / project_id / contract_id — документы записи
    (все; с root_only — только лежащие вне папок этой записи)."""
    q = db.query(Document).filter(Document.tenant_id == ctx.tenant.id)
    scope = next(((t, v) for t, v in (("deal", deal_id), ("company", company_id), ("project", project_id),
                                      ("contract", contract_id)) if v is not None), None)
    if scope and folder_id is None:
        st, sid = scope
        if st in ("project", "contract") or root_only:
            _check_scope(db, ctx, st, sid)
        if st != "contract":
            # Файлы договоров живут в карточке договора (доступ — по праву contracts.view)
            q = q.filter(Document.contract_id.is_(None))
        q = q.filter(getattr(Document, DOC_SCOPES[st][0]) == sid)
        if root_only:
            own = db.query(DocumentFolder.id).filter(
                DocumentFolder.tenant_id == ctx.tenant.id, DocumentFolder.scope_type == st, DocumentFolder.scope_id == sid,
            )
            q = q.filter(or_(Document.folder_id.is_(None), Document.folder_id.notin_(own)))
    elif folder_id is not None:
        f = _get_folder(db, ctx, folder_id)
        q = q.filter(Document.folder_id == f.id)
        if f.scope_type != "contract":
            q = q.filter(Document.contract_id.is_(None))
    else:
        q = q.filter(
            Document.folder_id.is_(None), Document.contract_id.is_(None), Document.company_id.is_(None),
            Document.deal_id.is_(None), Document.project_id.is_(None),
        )
    return q.order_by(Document.updated_at.desc()).limit(500).all()


class DocPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=300)
    folder_id: Optional[int] = None
    legal_entity_id: Optional[int] = None
    company_id: Optional[int] = None  # 0 — отвязать от контрагента
    deal_id: Optional[int] = None  # 0 — отвязать от сделки
    project_id: Optional[int] = None  # 0 — отвязать от проекта
    doc_kind: Optional[str] = None  # nda | loi | mou | term_sheet | agreement | other; "" — снять
    doc_number: Optional[str] = Field(default=None, max_length=100)  # "" — снять
    doc_date: Optional[date] = None
    doc_status: Optional[str] = None  # draft | review | approved | signed | archived; "" — снять
    links: Optional[list[dict[str, Any]]] = None


@router.patch("/api/documents/{did}", response_model=DocOut)
def update_document(did: int, payload: DocPatch, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    row = db.get(Document, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Документ не найден")
    _require_doc_manager(ctx, row)
    from ..core.legal_entities import resolve_legal_entity_id
    from ..core.tenant_refs import ensure_owned
    data = payload.model_dump(exclude_unset=True)
    if data.get("name") is not None:
        name = data["name"].strip()
        if not name:
            raise HTTPException(400, "Укажите название документа")
        row.name = name
    if "folder_id" in data:
        ensure_owned(db, DocumentFolder, data["folder_id"], ctx.tenant.id, "Папка")
        row.folder_id = data["folder_id"] or None
    if data.get("legal_entity_id") is not None:
        row.legal_entity_id = resolve_legal_entity_id(db, ctx.tenant.id, data["legal_entity_id"], current_id=row.legal_entity_id)
    if "company_id" in data:
        ensure_owned(db, Company, data["company_id"], ctx.tenant.id, "Контрагент")
        row.company_id = data["company_id"] or None
    if "deal_id" in data:
        from ..models import Deal
        ensure_owned(db, Deal, data["deal_id"], ctx.tenant.id, "Сделка")
        row.deal_id = data["deal_id"] or None
    if "project_id" in data:
        if data["project_id"]:
            _check_scope(db, ctx, "project", data["project_id"])
        row.project_id = data["project_id"] or None
    if "doc_kind" in data:
        row.doc_kind = _check_doc_kind(data["doc_kind"])
    if "doc_number" in data:
        row.doc_number = (data["doc_number"] or "").strip() or None
    if "doc_date" in data:
        row.doc_date = data["doc_date"]
    if "doc_status" in data:
        st = (data["doc_status"] or "").strip() or None
        if st is not None and st not in DOC_STATUSES:
            raise HTTPException(400, "Неизвестный статус документа")
        row.doc_status = st
    if data.get("links") is not None:
        row.links = _clean_links(db, ctx.tenant.id, data["links"])
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="document", entity_id=row.id, detail=row.name)
    db.commit()
    db.refresh(row)
    return row


@router.post("/api/documents/upload", response_model=DocOut, status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    folder_id: Optional[int] = Form(None),
    legal_entity_id: Optional[int] = Form(None),
    company_id: Optional[int] = Form(None),
    deal_id: Optional[int] = Form(None),
    project_id: Optional[int] = Form(None),
    contract_id: Optional[int] = Form(None),
    doc_kind: Optional[str] = Form(None),
    ctx: TenantContext = Depends(require("files.upload")),
    db: Session = Depends(get_db),
):
    from ..config import settings
    from ..core.legal_entities import resolve_legal_entity_id
    from ..core.tenant_refs import ensure_owned
    from ..models import Deal
    import os
    if folder_id:
        folder = _get_folder(db, ctx, folder_id)
        # Файл в папке записи — документ этой записи
        if folder.scope_type == "company" and not company_id:
            company_id = folder.scope_id
        elif folder.scope_type == "deal" and not deal_id:
            deal_id = folder.scope_id
        elif folder.scope_type == "project" and not project_id:
            project_id = folder.scope_id
        elif folder.scope_type == "contract" and not contract_id:
            contract_id = folder.scope_id
    ensure_owned(db, Company, company_id, ctx.tenant.id, "Контрагент")
    ensure_owned(db, Deal, deal_id, ctx.tenant.id, "Сделка")
    if project_id:
        _check_scope(db, ctx, "project", project_id)
    if contract_id:
        _check_scope(db, ctx, "contract", contract_id)
    doc_kind = _check_doc_kind(doc_kind)
    if deal_id:
        # Документ сделки по умолчанию наследует её контрагента и юрлицо
        deal = db.get(Deal, deal_id)
        if not company_id:
            company_id = deal.company_id
        if not legal_entity_id:
            legal_entity_id = deal.legal_entity_id
    le_id = resolve_legal_entity_id(db, ctx.tenant.id, legal_entity_id, current_id=deal.legal_entity_id if deal_id else None)
    upload_dir = os.path.join(settings.UPLOAD_DIR, f"tenant_{ctx.tenant.id}", "documents")
    os.makedirs(upload_dir, exist_ok=True)
    safe_name = re.sub(r"[^\w.\-]", "_", file.filename or "unnamed")
    unique = secrets.token_hex(8)
    path = os.path.join(upload_dir, f"{unique}_{safe_name}")
    content = await file.read()
    with open(path, "wb") as f:
        f.write(content)

    row = Document(
        tenant_id=ctx.tenant.id,
        folder_id=folder_id,
        name=file.filename or "unnamed",
        mime=file.content_type,
        size=len(content),
        file_path=path,
        version_count=1,
        created_by=ctx.user.id,
        legal_entity_id=le_id,
        company_id=company_id or None,
        deal_id=deal_id or None,
        project_id=project_id or None,
        contract_id=contract_id or None,
        doc_kind=doc_kind,
    )
    db.add(row)
    db.flush()
    db.add(DocumentVersion(document_id=row.id, version_no=1, file_path=path, size=len(content), uploaded_by=ctx.user.id,
                           filename=row.name, mime=row.mime, sha256=hashlib.sha256(content).hexdigest()))
    db.commit()
    db.refresh(row)
    return row


# ---- Карточка и версии документа -------------------------------------------------

MAX_DOC_BYTES = 50 * 1024 * 1024


class DocLinkOut(BaseModel):
    target: str
    id: int
    kind: str
    label: str
    url: Optional[str] = None
    accessible: bool = True


class DocVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    version_no: int
    filename: Optional[str] = None
    size: int
    sha256: Optional[str] = None
    comment: Optional[str] = None
    uploaded_by: Optional[int] = None
    uploaded_by_name: Optional[str] = None
    created_at: datetime
    is_current: bool = False


class DocCardOut(BaseModel):
    document: DocOut
    links: list[DocLinkOut]
    versions: list[DocVersionOut]
    statuses: dict[str, str]
    can_upload_version: bool


def _get_doc(db: Session, ctx: TenantContext, did: int) -> Document:
    row = db.get(Document, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Документ не найден")
    _require_contract_file_access(ctx, row)
    return row


def _can_upload_version(ctx: TenantContext, row: Document) -> bool:
    """Новую версию загружает тот, кому можно загружать файлы; файл договора — ещё и с правом на договоры."""
    from ..core.permissions import user_has
    if ctx.membership.is_owner:
        return True
    if not user_has(ctx.user, ["files.upload"], tenant_id=ctx.tenant.id):
        return False
    return not row.contract_id or user_has(ctx.user, ["contracts.update"], tenant_id=ctx.tenant.id)


def _require_doc_upload(ctx: TenantContext, row: Document) -> None:
    if not _can_upload_version(ctx, row):
        raise HTTPException(403, "Нет права загружать новые версии этого документа")


def _versions_out(db: Session, row: Document) -> list[DocVersionOut]:
    from ..models import User
    vs = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == row.id)
        .order_by(DocumentVersion.version_no.desc())
        .all()
    )
    uids = {v.uploaded_by for v in vs if v.uploaded_by}
    names = {u.id: u.name for u in db.query(User).filter(User.id.in_(uids))} if uids else {}
    out = []
    current_marked = False
    for v in vs:
        o = DocVersionOut.model_validate(v)
        o.uploaded_by_name = names.get(v.uploaded_by)
        # Текущая — самая свежая версия с файлом документа (после отката файл повторяется)
        if not current_marked and v.file_path == row.file_path:
            o.is_current = current_marked = True
        out.append(o)
    return out


@router.get("/api/documents/{did}/card", response_model=DocCardOut)
def document_card(did: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    from ..core import record_refs
    row = _get_doc(db, ctx, did)
    links: list[DocLinkOut] = []
    by_target: dict[str, list[int]] = {}
    for ln in row.links or []:
        by_target.setdefault(ln["target"], []).append(ln["id"])
    for target, ids in by_target.items():
        try:
            record_refs.validate_target(db, ctx.tenant.id, target)
            kind = record_refs.target_label(db, ctx.tenant.id, target)
        except HTTPException:
            continue  # реестр удалён
        refs = record_refs.resolve(db, ctx.user, ctx.tenant.id, ctx.membership.is_owner, target, ids)
        for i in ids:
            ref = refs.get(i)
            links.append(DocLinkOut(target=target, id=i, kind=kind, label=ref.label if ref else f"#{i}",
                                    url=ref.url if ref else None, accessible=ref is not None))
    return DocCardOut(
        document=DocOut.model_validate(row), links=links, versions=_versions_out(db, row),
        statuses=DOC_STATUSES, can_upload_version=_can_upload_version(ctx, row),
    )


@router.post("/api/documents/{did}/versions", response_model=DocOut, status_code=201)
async def upload_document_version(
    did: int,
    file: UploadFile = File(...),
    comment: Optional[str] = Form(None),
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    from ..config import settings
    import os
    row = _get_doc(db, ctx, did)
    _require_doc_upload(ctx, row)
    content = await file.read(MAX_DOC_BYTES + 1)
    if len(content) > MAX_DOC_BYTES:
        raise HTTPException(400, "Файл больше 50 МБ")
    if not content:
        raise HTTPException(400, "Файл пустой")
    upload_dir = os.path.join(settings.UPLOAD_DIR, f"tenant_{ctx.tenant.id}", "documents")
    os.makedirs(upload_dir, exist_ok=True)
    safe_name = re.sub(r"[^\w.\-]", "_", file.filename or "unnamed")
    path = os.path.join(upload_dir, f"{secrets.token_hex(8)}_{safe_name}")
    with open(path, "wb") as f:
        f.write(content)
    last = db.query(func.max(DocumentVersion.version_no)).filter(DocumentVersion.document_id == row.id).scalar() or 0
    db.add(DocumentVersion(
        document_id=row.id, version_no=last + 1, file_path=path, size=len(content), uploaded_by=ctx.user.id,
        comment=(comment or "").strip()[:2000] or None, filename=file.filename or row.name, mime=file.content_type,
        sha256=hashlib.sha256(content).hexdigest(),
    ))
    row.file_path, row.size, row.mime = path, len(content), file.content_type or row.mime
    row.version_count = last + 1
    row.updated_at = datetime.now(timezone.utc)
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="document", entity_id=row.id,
               detail=f"{row.name}: версия {last + 1}")
    db.commit()
    db.refresh(row)
    return row


@router.post("/api/documents/{did}/versions/{vid}/restore", response_model=DocOut)
def restore_document_version(did: int, vid: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """Откат: выбранная версия становится новой текущей. История не теряется."""
    row = _get_doc(db, ctx, did)
    _require_doc_upload(ctx, row)
    v = db.get(DocumentVersion, vid)
    if not v or v.document_id != row.id:
        raise HTTPException(404, "Версия не найдена")
    if v.file_path == row.file_path:
        raise HTTPException(400, "Эта версия и так текущая")
    last = db.query(func.max(DocumentVersion.version_no)).filter(DocumentVersion.document_id == row.id).scalar() or 0
    db.add(DocumentVersion(
        document_id=row.id, version_no=last + 1, file_path=v.file_path, size=v.size, uploaded_by=ctx.user.id,
        comment=f"Возврат к версии {v.version_no}", filename=v.filename, mime=v.mime, sha256=v.sha256,
    ))
    row.file_path, row.size, row.mime = v.file_path, v.size, v.mime or row.mime
    row.version_count = last + 1
    row.updated_at = datetime.now(timezone.utc)
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="document", entity_id=row.id,
               detail=f"{row.name}: возврат к версии {v.version_no}")
    db.commit()
    db.refresh(row)
    return row


@router.get("/api/documents/{did}/versions/{vid}/download")
def download_document_version(did: int, vid: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    import os
    from urllib.parse import quote
    from ..core.view_log import log_view
    row = _get_doc(db, ctx, did)
    v = db.get(DocumentVersion, vid)
    if not v or v.document_id != row.id or not v.file_path or not os.path.exists(v.file_path):
        raise HTTPException(404, "Файл версии не найден")
    if not v.sha256:
        # У версий, загруженных до появления хэшей, считаем его при первой выгрузке
        h = hashlib.sha256()
        with open(v.file_path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        v.sha256 = h.hexdigest()
    log_view(db, ctx, "document", row.id)
    db.commit()
    file_path, mime = v.file_path, v.mime or row.mime
    fname = v.filename or row.name

    def gen():
        with open(file_path, "rb") as f:
            while chunk := f.read(65536):
                yield chunk
    return StreamingResponse(
        gen(), media_type=mime or "application/octet-stream",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(fname)},
    )


@router.post("/api/documents/{did}/publish", response_model=DocOut)
def publish_document(did: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    row = db.get(Document, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Документ не найден")
    _require_doc_manager(ctx, row)
    if not row.public_slug:
        row.public_slug = secrets.token_urlsafe(16)
    row.is_public = True
    db.commit()
    db.refresh(row)
    return row


@router.post("/api/documents/{did}/unpublish", response_model=DocOut)
def unpublish_document(did: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    row = db.get(Document, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Документ не найден")
    _require_doc_manager(ctx, row)
    row.is_public = False
    db.commit()
    db.refresh(row)
    return row


@router.delete("/api/documents/{did}", response_model=Message)
def delete_document(did: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    row = db.get(Document, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Документ не найден")
    _require_doc_manager(ctx, row)
    db.delete(row)
    db.commit()
    return Message(message="Удалено")


class PreviewOut(BaseModel):
    kind: str  # "google_docs_viewer" | "onlyoffice" | "download_only"
    url: Optional[str] = None
    config: Optional[dict[str, Any]] = None  # для OnlyOffice — конфиг iframe/API
    message: Optional[str] = None


@router.get("/api/documents/{did}/preview-url", response_model=PreviewOut)
def document_preview(did: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """P4t.4: возвращает URL для просмотра документа.

    - Если документ публичный (is_public=true) → Google Docs Viewer URL (использует public_slug).
    - Иначе, если настроен ONLYOFFICE_URL → OnlyOffice конфиг с JWT.
    - Иначе → download_only (фронт покажет кнопку скачивания).
    """
    from ..config import settings
    row = db.get(Document, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Документ не найден")
    _require_contract_file_access(ctx, row)
    from ..core.view_log import log_view
    log_view(db, ctx, "document", row.id)

    base = (getattr(settings, "APP_BASE_URL", None) or "http://localhost").rstrip("/")

    if row.is_public and row.public_slug:
        # Google Docs Viewer работает с любым публичным URL — рендерит превью Office/PDF.
        public_url = f"{base}/api/public/documents/{row.public_slug}/download"
        return PreviewOut(
            kind="google_docs_viewer",
            url=f"https://docs.google.com/viewer?url={public_url}&embedded=true",
        )

    onlyoffice = getattr(settings, "ONLYOFFICE_URL", None)
    if onlyoffice:
        # Собираем OnlyOffice config. JWT подпись обязательна на prod OO серверах.
        from jose import jwt as pyjwt  # python-jose уже в requirements
        secret = getattr(settings, "ONLYOFFICE_JWT_SECRET", None) or ""
        ext = (row.name.rsplit(".", 1)[-1] if "." in row.name else "").lower() or "docx"
        cfg = {
            "document": {
                "fileType": ext,
                "key": f"doc-{row.id}-{int(row.updated_at.timestamp())}",
                "title": row.name,
                "url": f"{base}/api/documents/{row.id}/download-internal",  # OnlyOffice дёрнет этот URL
            },
            "documentType": "text" if ext in ("docx", "doc", "odt", "rtf", "txt") else "spreadsheet" if ext in ("xlsx", "xls", "ods", "csv") else "presentation" if ext in ("pptx", "ppt", "odp") else "text",
            "editorConfig": {
                "mode": "view",
                "user": {"id": str(ctx.user.id), "name": ctx.user.name},
            },
        }
        if secret:
            cfg["token"] = pyjwt.encode(cfg, secret, algorithm="HS256")
        return PreviewOut(kind="onlyoffice", url=onlyoffice, config=cfg)

    return PreviewOut(kind="download_only", message="Онлайн-просмотр недоступен. Скачайте файл.")


@router.get("/api/documents/{did}/download-internal")
def download_internal(did: int, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """Внутренний download для OnlyOffice — с auth."""
    row = db.get(Document, did)
    if not row or row.tenant_id != ctx.tenant.id or not row.file_path:
        raise HTTPException(404, "Not found")
    _require_contract_file_access(ctx, row)
    from ..core.view_log import log_view
    file_path, mime = row.file_path, row.mime
    log_view(db, ctx, "document", row.id)
    def gen():
        with open(file_path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                yield chunk
    return StreamingResponse(gen(), media_type=mime or "application/octet-stream")


# 6. Праздники убраны из продукта (таблица tenant_holidays оставлена, данные попадают в полный экспорт).


# =============================================================================
# 7. Security policy
# =============================================================================

class SecPolicyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    # IP, с которого открыта страница — чтобы не заблокировать себя IP-ограничением.
    your_ip: Optional[str] = None
    password_min_length: int
    password_require_upper: bool
    password_require_number: bool
    password_require_special: bool
    password_rotation_days: Optional[int] = None
    session_timeout_minutes: Optional[int] = None
    ip_allowlist: list[str] = []
    require_2fa: bool
    require_2fa_for_admins: bool


class SecPolicyUpdate(BaseModel):
    password_min_length: Optional[int] = None
    password_require_upper: Optional[bool] = None
    password_require_number: Optional[bool] = None
    password_require_special: Optional[bool] = None
    password_rotation_days: Optional[int] = None
    session_timeout_minutes: Optional[int] = None
    ip_allowlist: Optional[list[str]] = None
    require_2fa: Optional[bool] = None
    require_2fa_for_admins: Optional[bool] = None


def _get_or_create_policy(db: Session, tenant_id: int) -> TenantSecurityPolicy:
    p = db.query(TenantSecurityPolicy).filter(TenantSecurityPolicy.tenant_id == tenant_id).first()
    if not p:
        p = TenantSecurityPolicy(tenant_id=tenant_id)
        db.add(p)
        db.commit()
        db.refresh(p)
    return p


def _require_security_admin(ctx: TenantContext) -> None:
    """Политику безопасности и хранение журналов меняет только владелец или админ с settings.system."""
    from ..core.permissions import user_has
    if ctx.membership.is_owner or ctx.user.is_platform_admin:
        return
    if not user_has(ctx.user, ["settings.system"], tenant_id=ctx.tenant.id):
        raise HTTPException(403, "Настройки безопасности меняет владелец компании или администратор")


def _client_ip(request: Request) -> Optional[str]:
    return request.client.host if request.client else None


def _policy_out(p: TenantSecurityPolicy, request: Request) -> SecPolicyOut:
    return SecPolicyOut.model_validate(p).model_copy(update={"your_ip": _client_ip(request)})


@router.get("/api/security-policy", response_model=SecPolicyOut)
def get_security_policy(request: Request, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    return _policy_out(_get_or_create_policy(db, ctx.tenant.id), request)


@router.patch("/api/security-policy", response_model=SecPolicyOut)
def update_security_policy(
    payload: SecPolicyUpdate,
    request: Request,
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    import ipaddress
    _require_security_admin(ctx)
    p = _get_or_create_policy(db, ctx.tenant.id)
    sent = payload.model_fields_set

    if payload.password_min_length is not None and not 6 <= payload.password_min_length <= 128:
        raise HTTPException(400, "Минимальная длина пароля: от 6 до 128 символов")
    if "password_rotation_days" in sent and payload.password_rotation_days is not None and payload.password_rotation_days < 1:
        raise HTTPException(400, "Срок смены пароля — от 1 дня (или пусто, чтобы не требовать)")
    if "session_timeout_minutes" in sent and payload.session_timeout_minutes is not None and payload.session_timeout_minutes < 5:
        raise HTTPException(400, "Таймаут неактивности — от 5 минут (или пусто, чтобы не ограничивать)")

    if payload.ip_allowlist is not None:
        cleaned: list[str] = []
        for raw in payload.ip_allowlist:
            entry = (raw or "").strip()
            if not entry:
                continue
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError:
                raise HTTPException(400, f"Неверный IP или подсеть: {entry}")
            cleaned.append(entry)
        # Не даём заблокировать самого себя: текущий адрес должен входить в список.
        ip = _client_ip(request)
        if cleaned and ip:
            addr = ipaddress.ip_address(ip)
            if not any(addr in ipaddress.ip_network(e, strict=False) for e in cleaned):
                raise HTTPException(
                    400,
                    f"Ваш текущий IP {ip} не входит в список — после сохранения вы потеряете доступ. Добавьте его в список.",
                )
        payload.ip_allowlist = cleaned

    if (payload.require_2fa or payload.require_2fa_for_admins) and not ctx.user.totp_enabled:
        raise HTTPException(400, "Сначала включите двухфакторную аутентификацию себе (Профиль → Настройки), иначе потеряете доступ")

    # Поля «пусто = выключено» (ротация, таймаут) можно сбросить явным null.
    nullable = {"password_rotation_days", "session_timeout_minutes"}
    for f in sent:
        v = getattr(payload, f)
        if v is not None or f in nullable:
            setattr(p, f, v)
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="security_policy", detail=", ".join(sorted(sent)))
    db.commit()
    db.refresh(p)
    return _policy_out(p, request)


# =============================================================================
# 8. Log retention
# =============================================================================

class RetentionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    entity_type: str
    retention_days: Optional[int] = None


class RetentionSet(BaseModel):
    entity_type: str = Field(min_length=1, max_length=50)  # «*» — весь журнал действий, «record_view» — просмотры
    retention_days: Optional[int] = Field(default=None, ge=30, le=3650)  # None — хранить бессрочно


@router.get("/api/log-retention", response_model=list[RetentionOut])
def list_retention(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    return db.query(TenantLogRetention).filter(TenantLogRetention.tenant_id == ctx.tenant.id).all()


@router.post("/api/log-retention", response_model=RetentionOut)
def set_retention(payload: RetentionSet, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    _require_security_admin(ctx)
    row = (
        db.query(TenantLogRetention)
        .filter(TenantLogRetention.tenant_id == ctx.tenant.id, TenantLogRetention.entity_type == payload.entity_type)
        .first()
    )
    if not row:
        row = TenantLogRetention(tenant_id=ctx.tenant.id, entity_type=payload.entity_type, retention_days=payload.retention_days)
        db.add(row)
    else:
        row.retention_days = payload.retention_days
    db.commit()
    db.refresh(row)
    return row


# =============================================================================
# 9. Integration providers (витрина)
# =============================================================================

class ProviderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    label: str
    category: str
    status: str
    is_enabled: bool
    requested: bool = False  # «Хочу эту интеграцию» — уже отправлено этим пользователем


@router.get("/api/integrations", response_model=list[ProviderOut])
def list_integrations(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """Каталог платформы + «включено ли» у этой компании. Одна карточка на интеграцию:
    раньше отдавались и общая запись, и копия компании (после «Вкл.») — карточки дублировались."""
    rows = (
        db.query(IntegrationProvider)
        .filter(or_(IntegrationProvider.tenant_id == ctx.tenant.id, IntegrationProvider.tenant_id.is_(None)))
        .all()
    )
    catalog = {r.code: r for r in rows if r.tenant_id is None}
    own = {r.code: r for r in rows if r.tenant_id is not None}
    my_requests = {
        c for (c,) in db.query(IntegrationRequest.code).filter(
            IntegrationRequest.tenant_id == ctx.tenant.id, IntegrationRequest.user_id == ctx.user.id,
        )
    }
    out = []
    for code, base in catalog.items():
        mine = own.get(code)
        # Название, категория и статус — из каталога (актуальные), включённость — своя у компании.
        out.append(ProviderOut(
            id=(mine or base).id, code=code, label=base.label, category=base.category,
            status=base.status, is_enabled=bool(mine and mine.is_enabled),
            requested=code in my_requests,
        ))
    out.sort(key=lambda p: (p.category, p.label))
    return out


@router.post("/api/integrations/{code}/toggle", response_model=ProviderOut)
def toggle_integration(code: str, ctx: TenantContext = Depends(require("settings.system")), db: Session = Depends(get_db)):
    row = (
        db.query(IntegrationProvider)
        .filter(IntegrationProvider.tenant_id == ctx.tenant.id, IntegrationProvider.code == code)
        .first()
    )
    template = db.query(IntegrationProvider).filter(IntegrationProvider.tenant_id.is_(None), IntegrationProvider.code == code).first()
    if template and template.status == "coming_soon":
        raise HTTPException(400, "Эта интеграция ещё в разработке")
    if not row:
        if not template:
            raise HTTPException(404, f"Провайдер {code} не найден")
        row = IntegrationProvider(
            tenant_id=ctx.tenant.id, code=code, label=template.label, category=template.category,
            status=template.status, is_enabled=False,
        )
        db.add(row)
        db.flush()
    row.is_enabled = not row.is_enabled
    db.commit()
    db.refresh(row)
    return row


class IntegrationRequestIn(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=500)


class IntegrationRequestOut(BaseModel):
    code: str
    requested: bool


@router.post("/api/integrations/{code}/request", response_model=IntegrationRequestOut)
def request_integration(
    code: str,
    payload: IntegrationRequestIn = IntegrationRequestIn(),
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    """«Хочу эту интеграцию»: голос за интеграцию из списка «Скоро». Повторный вызов снимает голос."""
    base = db.query(IntegrationProvider).filter(
        IntegrationProvider.tenant_id.is_(None), IntegrationProvider.code == code,
    ).first()
    if not base or base.status != "coming_soon":
        raise HTTPException(404, "Такой интеграции нет в списке планируемых")
    row = db.query(IntegrationRequest).filter(
        IntegrationRequest.tenant_id == ctx.tenant.id,
        IntegrationRequest.user_id == ctx.user.id,
        IntegrationRequest.code == code,
    ).first()
    if row:
        db.delete(row)
        db.commit()
        return IntegrationRequestOut(code=code, requested=False)
    comment = (payload.comment or "").strip() or None
    db.add(IntegrationRequest(tenant_id=ctx.tenant.id, user_id=ctx.user.id, code=code, comment=comment))
    db.commit()
    return IntegrationRequestOut(code=code, requested=True)


class TwilioWebhookOut(BaseModel):
    url: str
    enabled: bool


@router.get("/api/integrations/twilio/webhook", response_model=TwilioWebhookOut)
def twilio_webhook_url(ctx: TenantContext = Depends(require("settings.system")), db: Session = Depends(get_db)):
    """Адрес для Twilio (Status callback): с секретом компании. Включает интеграцию, если она выключена."""
    import secrets as _secrets
    from ..config import settings as _settings
    template = db.query(IntegrationProvider).filter(
        IntegrationProvider.tenant_id.is_(None), IntegrationProvider.code == "twilio",
    ).first()
    row = db.query(IntegrationProvider).filter(
        IntegrationProvider.tenant_id == ctx.tenant.id, IntegrationProvider.code == "twilio",
    ).first()
    if not row:
        row = IntegrationProvider(
            tenant_id=ctx.tenant.id, code="twilio", label=template.label if template else "Twilio",
            category="telephony", status=template.status if template else "beta", is_enabled=True, config={},
        )
        db.add(row)
    cfg = dict(row.config or {})
    if not cfg.get("webhook_secret"):
        cfg["webhook_secret"] = _secrets.token_urlsafe(24)
        row.config = cfg
    row.is_enabled = True
    db.commit()
    url = f"{_settings.APP_BASE_URL.rstrip('/')}/api/webhooks/telephony/twilio?tenant_id={ctx.tenant.id}&key={cfg['webhook_secret']}"
    return TwilioWebhookOut(url=url, enabled=row.is_enabled)


# --- P4t.5: OAuth-инициация для интеграций ---
# MVP: возвращаем redirect URL на consent screen провайдера. Callback реализован
# для google_drive (переиспользуем /api/integrations/google/callback), для остальных
# провайдеров — URL на официальные consent, но обработчик callback пока placeholder.

class OAuthStartOut(BaseModel):
    provider: str
    consent_url: str
    note: Optional[str] = None


@router.get("/api/integrations/{code}/oauth-start", response_model=OAuthStartOut)
def integration_oauth_start(code: str, ctx: TenantContext = Depends(get_current_context)):
    """Возвращает URL для перехода на consent-экран провайдера.

    Для google_drive и dropbox — генерируем реальный consent URL с state (P5.4/P5.5).
    Для остальных — заглушки на официальные страницы.
    """
    import secrets as _secrets
    import base64 as _b64
    import json as _json

    if code in ("google_drive", "dropbox"):
        from ..services import google_drive as gdrive
        from ..services import dropbox_service as dbx_svc
        from ..services import google_calendar as gcal
        configured = (
            gcal.tenant_configured(ctx.tenant) if code == "google_drive"
            else dbx_svc.tenant_configured(ctx.tenant)
        )
        if not configured:
            raise HTTPException(
                503,
                f"{code} не настроен: owner должен ввести client credentials в /settings/integrations",
            )
        from ..core import google_oauth
        state = google_oauth.issue_state(ctx.tenant.id, ctx.user.id, code)
        if code == "google_drive":
            url = gdrive.build_auth_url(ctx.tenant, state)
        else:
            url = dbx_svc.build_auth_url(ctx.tenant, state)
        return OAuthStartOut(provider=code, consent_url=url)

    # Остальные интеграции пока не сделаны — их можно отметить «Хочу эту интеграцию».
    raise HTTPException(404, "Эта интеграция пока недоступна")


# =============================================================================
# 10. 2FA TOTP
# =============================================================================

class TotpSetupOut(BaseModel):
    secret: str
    otpauth_url: str


@router.post("/api/me/2fa/setup", response_model=TotpSetupOut)
def totp_setup(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    try:
        import pyotp
    except ImportError:
        raise HTTPException(501, "pyotp не установлен")
    from ..core.totp_crypto import decrypt_totp, encrypt_totp
    user = ctx.user
    plain_secret = decrypt_totp(user.totp_secret)
    if not plain_secret:
        plain_secret = pyotp.random_base32()
        user.totp_secret = encrypt_totp(plain_secret)
    db.commit()
    totp = pyotp.TOTP(plain_secret)
    otpauth = totp.provisioning_uri(name=user.email, issuer_name=f"Qadam CRM ({ctx.tenant.name})")
    return TotpSetupOut(secret=plain_secret, otpauth_url=otpauth)


class TotpVerifyIn(BaseModel):
    code: str


@router.post("/api/me/2fa/verify", response_model=Message)
def totp_verify(payload: TotpVerifyIn, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    try:
        import pyotp
    except ImportError:
        raise HTTPException(501, "pyotp не установлен")
    from ..core.totp_crypto import decrypt_totp, encrypt_totp
    user = ctx.user
    plain_secret = decrypt_totp(user.totp_secret)
    if not plain_secret:
        raise HTTPException(400, "Сначала /2fa/setup")
    totp = pyotp.TOTP(plain_secret)
    if not totp.verify(payload.code, valid_window=1):
        raise HTTPException(400, "Неверный код")
    user.totp_enabled = True
    # На случай если секрет был legacy plain — перезапишем зашифрованным.
    if user.totp_secret and not user.totp_secret.startswith("enc:v1:"):
        user.totp_secret = encrypt_totp(plain_secret)
    db.commit()
    return Message(message="2FA включена")


@router.post("/api/me/2fa/disable", response_model=Message)
def totp_disable(payload: TotpVerifyIn, ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    try:
        import pyotp
    except ImportError:
        raise HTTPException(501, "pyotp не установлен")
    from ..core.totp_crypto import decrypt_totp
    user = ctx.user
    if getattr(ctx.membership, "require_2fa", False):
        raise HTTPException(403, "Владелец компании требует от вас двухфакторную защиту — выключить её нельзя")
    plain_secret = decrypt_totp(user.totp_secret)
    if plain_secret:
        totp = pyotp.TOTP(plain_secret)
        if not totp.verify(payload.code, valid_window=1):
            raise HTTPException(400, "Неверный код")
    user.totp_secret = None
    user.totp_enabled = False
    # Backup-коды становятся бесполезными без TOTP — чистим сразу, чтобы не
    # висели «неиспользованные» в списке при повторном включении.
    db.query(TotpBackupCode).filter(TotpBackupCode.user_id == user.id).delete(synchronize_session=False)
    db.commit()
    return Message(message="2FA выключена")


# =============================================================================
# 10a. 2FA backup codes
# =============================================================================

BACKUP_CODE_COUNT = 10


def _generate_backup_code() -> str:
    """Формат XXXX-XXXX: 8 hex-символов через дефис, ~32 бита энтропии.

    Достаточно для одноразового кода — bruteforce за ~2 млрд попыток с rate-limit
    в 10/hour нереалистичен. Формат легко читать/вводить вручную.
    """
    raw = secrets.token_hex(4).upper()  # 8 hex chars
    return f"{raw[:4]}-{raw[4:]}"


def _hash_backup_code(code: str) -> str:
    from ..core.security import hash_password
    return hash_password(code.strip().upper())


def _verify_backup_code(plain: str, hashed: str) -> bool:
    from ..core.security import verify_password
    return verify_password(plain.strip().upper(), hashed)


class BackupCodesOut(BaseModel):
    codes: list[str]
    message: str


class BackupCodesStatus(BaseModel):
    total: int
    unused: int
    generated_at: Optional[datetime] = None


@router.post("/api/me/2fa/backup-codes/regenerate", response_model=BackupCodesOut)
def regenerate_backup_codes(
    payload: TotpVerifyIn,
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    """Генерирует новые backup-коды. Требует валидный TOTP-код: без него любой
    угнавший access-токен смог бы сгенерить новые коды и обойти 2FA.

    Возвращает plain-коды один раз — UI обязан показать их пользователю и
    предложить сохранить/распечатать. При повторном вызове старые коды удаляются.
    """
    try:
        import pyotp
    except ImportError:
        raise HTTPException(501, "pyotp не установлен")
    from ..core.totp_crypto import decrypt_totp
    user = ctx.user
    if not user.totp_enabled:
        raise HTTPException(400, "2FA не включена — сначала /2fa/verify")
    plain_secret = decrypt_totp(user.totp_secret)
    if not plain_secret:
        raise HTTPException(400, "TOTP-секрет недоступен, переустановите 2FA")
    totp = pyotp.TOTP(plain_secret)
    if not totp.verify((payload.code or "").strip(), valid_window=1):
        raise HTTPException(400, "Неверный TOTP-код")

    # Удаляем старые (все — used и unused). Пользователь при взгляде на список
    # должен видеть только актуальные коды.
    db.query(TotpBackupCode).filter(TotpBackupCode.user_id == user.id).delete(synchronize_session=False)

    plain_codes: list[str] = []
    for _ in range(BACKUP_CODE_COUNT):
        code = _generate_backup_code()
        plain_codes.append(code)
        db.add(TotpBackupCode(user_id=user.id, code_hash=_hash_backup_code(code)))
    db.commit()

    return BackupCodesOut(
        codes=plain_codes,
        message="Сохраните коды в надёжном месте. Мы больше не покажем их — только пересгенерируем новые.",
    )


@router.get("/api/me/2fa/backup-codes/status", response_model=BackupCodesStatus)
def backup_codes_status(
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    """Сводка по backup-кодам: сколько всего, сколько неиспользованных."""
    rows = db.query(TotpBackupCode).filter(TotpBackupCode.user_id == ctx.user.id).all()
    total = len(rows)
    unused = sum(1 for r in rows if r.used_at is None)
    latest = max((r.created_at for r in rows), default=None)
    return BackupCodesStatus(total=total, unused=unused, generated_at=latest)


class BackupCodeConsumeIn(BaseModel):
    code: str


@router.post("/api/me/2fa/backup-codes/consume", response_model=Message)
def consume_backup_code(
    payload: BackupCodeConsumeIn,
    ctx: TenantContext = Depends(get_current_context),
    db: Session = Depends(get_db),
):
    """Использует backup-код (вместо TOTP). Одноразово — помечает used_at.

    Отдельный endpoint (не в /2fa/verify) даёт чётко читаемое разделение и
    отдельный лимит на попытки brute-force.
    """
    code = (payload.code or "").strip().upper()
    if not code:
        raise HTTPException(400, "Код не передан")
    rows = (
        db.query(TotpBackupCode)
        .filter(
            TotpBackupCode.user_id == ctx.user.id,
            TotpBackupCode.used_at.is_(None),
        )
        .all()
    )
    matched: Optional[TotpBackupCode] = None
    for row in rows:
        if _verify_backup_code(code, row.code_hash):
            matched = row
            break
    if not matched:
        raise HTTPException(400, "Код недействителен или уже использован")
    matched.used_at = datetime.now(timezone.utc)
    db.commit()
    return Message(message="Код принят")


# =============================================================================
# 11. Contacts import / merge / duplicates / convert-to-employee
# =============================================================================

class DuplicateGroup(BaseModel):
    key: str
    ids: list[int]


@router.get("/api/contacts/duplicates", response_model=list[DuplicateGroup])
def find_duplicates(ctx: TenantContext = Depends(require("contacts.view")), db: Session = Depends(get_db)):
    """Простой алгоритм: группировка по email или phone."""
    from collections import defaultdict
    contacts = db.query(Contact).filter(Contact.tenant_id == ctx.tenant.id).all()
    by_email = defaultdict(list)
    by_phone = defaultdict(list)
    for c in contacts:
        if c.email:
            by_email[c.email.lower().strip()].append(c.id)
        if c.phone:
            by_phone[re.sub(r"\D", "", c.phone)].append(c.id)
    out = []
    for key, ids in by_email.items():
        if len(ids) > 1:
            out.append(DuplicateGroup(key=f"email:{key}", ids=ids))
    for key, ids in by_phone.items():
        if len(ids) > 1:
            out.append(DuplicateGroup(key=f"phone:{key}", ids=ids))
    return out


class MergeIn(BaseModel):
    primary_id: int
    other_ids: list[int]


@router.post("/api/contacts/merge", response_model=Message)
def merge_contacts(payload: MergeIn, ctx: TenantContext = Depends(require("contacts.update", "contacts.delete")), db: Session = Depends(get_db)):
    primary = db.get(Contact, payload.primary_id)
    if not primary or primary.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Primary не найден")
    others = db.query(Contact).filter(Contact.tenant_id == ctx.tenant.id, Contact.id.in_(payload.other_ids)).all()
    for o in others:
        # склеиваем пустые поля primary из других
        for f in ("last_name", "email", "phone", "position", "note", "source", "company_id", "owner_id"):
            if getattr(primary, f) in (None, "") and getattr(o, f) not in (None, ""):
                setattr(primary, f, getattr(o, f))
        # мержим custom_data
        merged = dict(primary.custom_data or {})
        merged.update(o.custom_data or {})
        primary.custom_data = merged
        db.delete(o)
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="merge", entity="contact", entity_id=primary.id, detail=f"merged {len(others)}")
    db.commit()
    return Message(message=f"Склеено: {len(others)}")


@router.post("/api/contacts/import", response_model=Message)
async def import_contacts(
    file: UploadFile = File(...),
    ctx: TenantContext = Depends(require("contacts.create")),
    db: Session = Depends(get_db),
):
    content = await file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(400, "Файл больше 5 МБ")
    imported = 0
    if (file.filename or "").lower().endswith(".csv") or (file.content_type or "").startswith("text/csv"):
        text = content.decode("utf-8", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            c = Contact(
                tenant_id=ctx.tenant.id,
                first_name=(row.get("first_name") or row.get("Имя") or "").strip()[:100] or "—",
                last_name=(row.get("last_name") or row.get("Фамилия") or "").strip()[:100] or None,
                email=(row.get("email") or row.get("Email") or "").strip() or None,
                phone=(row.get("phone") or row.get("Телефон") or "").strip() or None,
                position=(row.get("position") or row.get("Должность") or "").strip() or None,
                owner_id=ctx.user.id,
            )
            db.add(c)
            imported += 1
    elif (file.filename or "").lower().endswith((".xlsx", ".xls")):
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise HTTPException(501, "openpyxl не установлен")
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return Message(message="Файл пуст")
        headers = [str(h).strip().lower() if h else "" for h in rows[0]]
        for r in rows[1:]:
            data = dict(zip(headers, r))
            fn = str(data.get("first_name") or data.get("имя") or "").strip()
            if not fn:
                continue
            c = Contact(
                tenant_id=ctx.tenant.id,
                first_name=fn[:100],
                last_name=(str(data.get("last_name") or data.get("фамилия") or "").strip() or None),
                email=(str(data.get("email") or "").strip() or None),
                phone=(str(data.get("phone") or data.get("телефон") or "").strip() or None),
                position=(str(data.get("position") or data.get("должность") or "").strip() or None),
                owner_id=ctx.user.id,
            )
            db.add(c)
            imported += 1
    else:
        raise HTTPException(400, "Поддерживаются только .csv / .xlsx")

    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="import", entity="contact", detail=f"{imported} rows")
    db.commit()
    return Message(message=f"Импортировано контактов: {imported}")


class ConvertToEmployeeIn(BaseModel):
    email: str
    password: str


@router.post("/api/contacts/{cid}/convert-to-employee", response_model=Message)
def convert_to_employee(cid: int, payload: ConvertToEmployeeIn, ctx: TenantContext = Depends(require("users.create")), db: Session = Depends(get_db)):
    from ..core.security import hash_password
    c = db.get(Contact, cid)
    if not c or c.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Контакт не найден")
    if db.query(User).filter(User.email == payload.email).first():
        raise HTTPException(409, "Пользователь с таким email уже существует")
    from ..core.security import validate_password, PasswordPolicyError
    try:
        validate_password(payload.password, tenant_id=ctx.tenant.id)
    except PasswordPolicyError as e:
        raise HTTPException(400, str(e))
    u = User(
        email=payload.email,
        name=f"{c.first_name} {c.last_name or ''}".strip(),
        password_hash=hash_password(payload.password),
        position=c.position,
        phone=c.phone,
    )
    db.add(u)
    db.flush()
    from ..core.plans import check_user_limit
    check_user_limit(db, ctx.tenant)
    db.add(TenantMembership(tenant_id=ctx.tenant.id, user_id=u.id, position=c.position))
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="convert", entity="contact", entity_id=cid, detail=f"→ user {u.id}")
    db.commit()
    return Message(message=f"Создан сотрудник #{u.id}")


# =============================================================================
# 12. Full account export
# =============================================================================

@router.get("/api/admin/export-account")
def export_account(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    """Экспорт данных tenant в один JSON. Только для владельца/админа."""
    import json
    _require_security_admin(ctx)
    tid = ctx.tenant.id
    def dump(model, extra_filter=None):
        q = db.query(model)
        if hasattr(model, "tenant_id"):
            q = q.filter(model.tenant_id == tid)
        if extra_filter is not None:
            q = q.filter(extra_filter)
        rows = q.all()
        out = []
        for r in rows:
            d = {c.name: getattr(r, c.name) for c in r.__table__.columns}
            for k, v in list(d.items()):
                if isinstance(v, (date, datetime)):
                    d[k] = v.isoformat()
            out.append(d)
        return out

    from ..models import (
        Task, Project, Contact, Company, Deal, Comment, Attachment,
        Directory, DirectoryEntry, Document, TenantHoliday,
    )

    data = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "tenant": {
            "id": ctx.tenant.id, "name": ctx.tenant.name,
            "slug": getattr(ctx.tenant, "slug", None),
        },
        "tasks": dump(Task),
        "projects": dump(Project),
        "contacts": dump(Contact),
        "companies": dump(Company),
        "deals": dump(Deal),
        "comments": dump(Comment),
        "directories": dump(Directory),
        "directory_entries": dump(DirectoryEntry),
        "documents": dump(Document),
        "holidays": dump(TenantHoliday),
    }

    body = json.dumps(data, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    stream = io.BytesIO(body)
    return StreamingResponse(
        stream,
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename=qadam_account_{tid}_{int(datetime.now().timestamp())}.json"},
    )


def _require_contract_file_access(ctx: TenantContext, row) -> None:
    """Файл, приложенный к договору, открывают только те, кому виден реестр договоров."""
    if not getattr(row, "contract_id", None) or ctx.membership.is_owner:
        return
    from ..core.permissions import user_has
    if user_has(ctx.user, ["contracts.view"], tenant_id=ctx.tenant.id):
        return
    # Участник согласования договора или самого файла видит файл и без доступа к реестру
    from sqlalchemy.orm import object_session
    from .approvals import is_participant
    db = object_session(row)
    if db is not None and (
        is_participant(db, ctx.tenant.id, ctx.user.id, "contract", row.contract_id)
        or is_participant(db, ctx.tenant.id, ctx.user.id, "document", row.id)
    ):
        return
    raise HTTPException(403, "Файл приложен к договору — нужен доступ к реестру договоров")


def _require_doc_manager(ctx: TenantContext, row) -> None:
    """Выложить документ в открытый доступ или удалить его может автор, владелец компании
    или сотрудник с правом «Удаление файлов». Иначе любой мог бы опубликовать чужой файл в интернет."""
    from ..core.permissions import user_has
    if row.created_by == ctx.user.id or ctx.membership.is_owner:
        return
    if not user_has(ctx.user, ["files.delete"], tenant_id=ctx.tenant.id):
        raise HTTPException(403, "Это может сделать автор документа или администратор")


# =============================================================================
# 13. Public document view (unauthenticated)
# =============================================================================

public_router = APIRouter(tags=["p4-public"])


@public_router.get("/api/public/documents/{slug}")
def public_doc_info(slug: str, db: Session = Depends(get_db)):
    d = db.query(Document).filter(Document.public_slug == slug, Document.is_public == True).first()  # noqa: E712
    if not d:
        raise HTTPException(404, "Not found")
    return {"name": d.name, "size": d.size, "mime": d.mime, "download_url": f"/api/public/documents/{slug}/download"}


@public_router.get("/api/public/documents/{slug}/download")
def public_doc_download(slug: str, db: Session = Depends(get_db)):
    d = db.query(Document).filter(Document.public_slug == slug, Document.is_public == True).first()  # noqa: E712
    if not d or not d.file_path:
        raise HTTPException(404, "Not found")
    # Скачали по публичной ссылке без входа — пишем без сотрудника, только IP.
    from ..core.view_log import log_view
    file_path, mime, name = d.file_path, d.mime, d.name
    log_view(db, None, "document", d.id, tenant_id=d.tenant_id)
    def gen():
        with open(file_path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                yield chunk
    return StreamingResponse(
        gen(),
        media_type=mime or "application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
