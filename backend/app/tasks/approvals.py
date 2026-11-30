"""Напоминания по согласованию (Celery beat, раз в час).

Если у активного этапа истёк срок (due_at), согласующим, которые ещё не решили, приходит уведомление.
Повтор — не чаще раза в сутки на этап (reminded_at).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from celery import shared_task

from ..database import SessionLocal
from ..models import ApprovalDecision, ApprovalRequest, ApprovalRequestStep, Contract, Document, Notification, TenantMembership

log = logging.getLogger(__name__)

REPEAT_EVERY = timedelta(hours=23)


@shared_task(name="approvals.overdue_reminders")
def overdue_reminders() -> dict:
    from ..api.approvals import _entity_label, _entity_url

    now = datetime.now(timezone.utc)
    sent = 0
    db = SessionLocal()
    try:
        rows = (
            db.query(ApprovalRequestStep, ApprovalRequest)
            .join(ApprovalRequest, ApprovalRequest.id == ApprovalRequestStep.request_id)
            .filter(
                ApprovalRequest.status == "in_progress",
                ApprovalRequestStep.status == "active",
                ApprovalRequestStep.due_at.is_not(None),
                ApprovalRequestStep.due_at < now,
            )
            .all()
        )
        for step, req in rows:
            if step.reminded_at and step.reminded_at > now - REPEAT_EVERY:
                continue
            decided = {uid for (uid,) in db.query(ApprovalDecision.user_id).filter(
                ApprovalDecision.step_id == step.id, ApprovalDecision.round == step.round,
                ApprovalDecision.decision == "approve")}
            members = {uid for (uid,) in db.query(TenantMembership.user_id).filter(
                TenantMembership.tenant_id == req.tenant_id)}
            row = db.get(Document if req.entity_type == "document" else Contract, req.entity_id)
            label = _entity_label(req.entity_type, row) if row else "Запись"
            for uid in step.approver_ids or []:
                if uid in decided or uid not in members:
                    continue
                db.add(Notification(
                    tenant_id=req.tenant_id, user_id=uid, kind="approval_reminder",
                    title=f"Срок согласования истёк: {label}"[:300],
                    body=f"Этап «{step.title}» ждёт вашего решения",
                    link=_entity_url(req.entity_type, req.entity_id),
                ))
                sent += 1
            step.reminded_at = now
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("approvals.overdue_reminders failed")
        raise
    finally:
        db.close()
    return {"sent": sent}
