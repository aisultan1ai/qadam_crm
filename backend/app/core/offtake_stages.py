"""Стадии offtake-воронки компании и правила документов.

Стадии — строки offtake_stage_defs компании (раньше были зашиты в коде; заводятся из DEFAULTS).
Порядок: открытые стадии по position, затем «signed» (выигрыш) и «refused» (проигрыш) — они есть всегда.

Правило документа у стадии (doc_kind + doc_mode) действует на эту стадию и все следующие (кроме «Отказа»):
  block — без документа перейти нельзя;
  warn  — переход разрешён, а контракт подсвечивается «нет документа», пока файл не прикрепят.
"""
from __future__ import annotations

import secrets
from typing import Iterable, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models.deal import DEAL_DOC_KINDS, OFFTAKE_TO_SALES_STAGE, OfftakeStageDef

WON, LOST = "signed", "refused"
FINAL = (WON, LOST)
MAX_OPEN_STAGES = 20

# key, название, вероятность, документ, режим
DEFAULTS: list[tuple[str, str, int, Optional[str], str]] = [
    ("initial_contact", "Первичный контакт", 5, None, "block"),
    ("materials_sent", "Письмо/презентация отправлены", 10, None, "block"),
    ("nda_signed", "NDA подписан", 20, "nda", "block"),
    ("loi_mou", "Получен LOI / MOU", 35, None, "block"),
    ("term_sheet", "Term Sheet согласован", 55, "term_sheet", "block"),
    ("agreement_draft", "Проект Offtake Agreement", 75, None, "block"),
    (WON, "Подписан", 100, None, "block"),
    (LOST, "Отказ", 0, None, "block"),
]


def new_key() -> str:
    return "s_" + secrets.token_hex(4)


def _ordered(rows: Iterable[OfftakeStageDef]) -> list[OfftakeStageDef]:
    rows = list(rows)
    open_ = sorted((r for r in rows if r.key not in FINAL), key=lambda r: (r.position, r.id or 0))
    tail = [r for k in FINAL for r in rows if r.key == k]
    return open_ + tail


def seed(db: Session, tenant_id: int) -> None:
    for i, (key, label, prob, doc, mode) in enumerate(DEFAULTS):
        db.add(OfftakeStageDef(tenant_id=tenant_id, key=key, label=label, probability=prob, position=i, doc_kind=doc, doc_mode=mode))


def _ensure_seeded(tenant_id: int) -> None:
    """Стандартные стадии (или недостающие «Подписан»/«Отказ») — в отдельной сессии, чтобы не закоммитить
    чужие незавершённые изменения текущего запроса."""
    from ..database import SessionLocal
    s = SessionLocal()
    try:
        have = {k for (k,) in s.query(OfftakeStageDef.key).filter(OfftakeStageDef.tenant_id == tenant_id)}
        if not have:
            seed(s, tenant_id)
        else:
            for key, label, prob, _doc, _mode in DEFAULTS:
                if key in FINAL and key not in have:
                    s.add(OfftakeStageDef(tenant_id=tenant_id, key=key, label=label, probability=prob, position=999))
        s.commit()
    except IntegrityError:
        s.rollback()  # параллельный запрос уже завёл
    finally:
        s.close()


def stages(db: Session, tenant_id: int) -> list[OfftakeStageDef]:
    """Стадии компании по порядку. У компании без стадий (создана после миграции) — заводит стандартные."""
    rows = db.query(OfftakeStageDef).filter(OfftakeStageDef.tenant_id == tenant_id).all()
    if not rows or not {WON, LOST} <= {r.key for r in rows}:
        _ensure_seeded(tenant_id)
        rows = db.query(OfftakeStageDef).filter(OfftakeStageDef.tenant_id == tenant_id).all()
    return _ordered(rows)


def keys(st: list[OfftakeStageDef]) -> list[str]:
    return [s.key for s in st]


def index_of(st: list[OfftakeStageDef], key: Optional[str]) -> int:
    ks = keys(st)
    return ks.index(key) if key in ks else 0


def first_open(st: list[OfftakeStageDef]) -> str:
    return next((s.key for s in st if s.key not in FINAL), WON)


def label(st: list[OfftakeStageDef], key: Optional[str]) -> str:
    return next((s.label for s in st if s.key == key), key or "—")


def probability(st: list[OfftakeStageDef], key: str) -> int:
    if key == WON:
        return 100
    if key == LOST:
        return 0
    return next((int(s.probability) for s in st if s.key == key), 0)


def sales_stage(st: list[OfftakeStageDef], key: str) -> str:
    """Стадия обычной воронки для прогноза и отчётов: у стандартных стадий — как раньше,
    у своих — как у ближайшей стандартной выше по списку."""
    if key in FINAL:
        return OFFTAKE_TO_SALES_STAGE[key]
    last = "new"
    for s in st:
        if s.key in OFFTAKE_TO_SALES_STAGE and s.key not in FINAL:
            last = OFFTAKE_TO_SALES_STAGE[s.key]
        if s.key == key:
            return last
    return "new"


def rules_up_to(st: list[OfftakeStageDef], key: str) -> list[OfftakeStageDef]:
    """Стадии с правилом документа, которые действуют на стадию key (она сама и все до неё)."""
    if key == LOST:
        return []
    upto = index_of(st, key)
    return [s for i, s in enumerate(st) if i <= upto and s.doc_kind and s.key != LOST]


def missing_docs(st: list[OfftakeStageDef], key: Optional[str], kinds: set[str]) -> list[dict]:
    """Документы, которых не хватает для текущей стадии (и для block-, и для warn-правил)."""
    out: list[dict] = []
    seen: set[str] = set()
    for s in rules_up_to(st, key or first_open(st)):
        if s.doc_kind in kinds or s.doc_kind in seen:
            continue
        seen.add(s.doc_kind)
        out.append({
            "kind": s.doc_kind,
            "label": DEAL_DOC_KINDS.get(s.doc_kind, s.doc_kind),
            "stage": s.label,
            "mode": s.doc_mode,
        })
    return out


def blocking_missing(st: list[OfftakeStageDef], target: str, kinds: set[str]) -> Optional[str]:
    """Название документа, без которого нельзя перейти в target (режим block), иначе None."""
    for s in rules_up_to(st, target):
        if s.doc_mode == "block" and s.doc_kind not in kinds:
            return DEAL_DOC_KINDS.get(s.doc_kind, s.doc_kind)
    return None
