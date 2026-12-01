from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import Optional
from datetime import datetime, date, timezone
from decimal import Decimal, ROUND_HALF_UP
from pydantic import BaseModel, ConfigDict, Field

from ..database import get_db
from ..models import Company, Contact, Deal, DealStage, DealStatus
from ..models.deal import (
    BUYER_OBLIGATIONS, OBLIGATIONS_WITH_MIN_TAKE, PRICE_TYPES,
    STAGE_PROBABILITY, DEAL_DOC_KINDS, OfftakeStageDef, INCOTERMS, LOSS_REASONS, OFFTAKE_REQUIRED_DOCS, OFFTAKE_STAGE_LABEL,
    OFFTAKE_STAGE_ORDER, OFFTAKE_STAGE_PROBABILITY, OFFTAKE_TO_SALES_STAGE, DealPipeline, OfftakeProduct, OfftakeStage,
)
from ..models.p4 import Document
from ..core import offtake_stages as OS
from ..models.tenant import Tenant
from ..core.tenant_refs import ensure_member, ensure_owned
from ..core.legal_entities import resolve_legal_entity_id
from ..schemas.legal_entity import LegalEntityBrief
from ..schemas.common import Message, Page, PageParams, page_params, paginate
from .deps import TenantContext, get_current_context, require, log_action


router = APIRouter(prefix="/api/deals", tags=["deals"])


class UserBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    avatar_url: Optional[str] = None


class RelBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None


class DealCompanyBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class ProductBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    is_active: bool = True


class DealOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    amount_cents: int
    currency: str
    stage: DealStage
    status: DealStatus
    probability: int
    close_date: Optional[date] = None
    note: Optional[str] = None
    order_index: int
    created_at: datetime
    owner: Optional[UserBrief] = None
    contact_id: Optional[int] = None
    company_id: Optional[int] = None
    company: Optional["DealCompanyBrief"] = None
    legal_entity_id: Optional[int] = None
    legal_entity: Optional[LegalEntityBrief] = None
    # Offtake
    pipeline: str = "sales"
    offtake_stage: Optional[str] = None
    # Документы, которых не хватает по правилам стадий (подсветка «нет NDA»); только offtake
    missing_docs: list[dict] = []
    probability_manual: bool = False
    loss_reason: Optional[str] = None
    loss_comment: Optional[str] = None
    product_id: Optional[int] = None
    product: Optional[ProductBrief] = None
    volume_tpy: Optional[float] = None
    term_years: Optional[int] = None
    start_year: Optional[int] = None
    total_volume: Optional[float] = None
    price_type: Optional[str] = None
    price_value: Optional[float] = None
    index_name: Optional[str] = None
    discount_value: Optional[float] = None
    discount_unit: Optional[str] = None
    discount_sign: Optional[str] = None
    price_floor: Optional[float] = None
    price_cap: Optional[float] = None
    netback_costs: Optional[float] = None
    cost_margin: Optional[float] = None
    cost_margin_unit: Optional[str] = None
    buyer_obligation: Optional[str] = None
    min_take_pct: Optional[float] = None
    deficiency_fee: Optional[float] = None
    deficiency_unit: Optional[str] = None
    incoterms: Optional[str] = None
    delivery_point: Optional[str] = None


class OfftakeFields(BaseModel):
    """Поля offtake-сделки. В PATCH явный null очищает поле."""
    offtake_stage: Optional[str] = Field(default=None, max_length=30)  # ключ стадии компании
    loss_reason: Optional[str] = None  # price | volume | timing | logistics | other
    loss_comment: Optional[str] = Field(default=None, max_length=5000)
    product_id: Optional[int] = None
    volume_tpy: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("1e14"))
    term_years: Optional[int] = Field(default=None, ge=1, le=100)
    start_year: Optional[int] = Field(default=None, ge=1900, le=2200)
    price_type: Optional[str] = None  # см. PRICE_TYPES
    price_value: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("1e12"))
    index_name: Optional[str] = Field(default=None, max_length=200)
    discount_value: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("1e12"))
    discount_unit: Optional[str] = None  # per_t (за тонну, в валюте сделки) | pct (% от индекса)
    discount_sign: Optional[str] = None  # discount | premium
    price_floor: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("1e12"))
    price_cap: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("1e12"))
    netback_costs: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("1e12"))
    cost_margin: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("1e12"))
    cost_margin_unit: Optional[str] = None  # per_t | pct
    buyer_obligation: Optional[str] = None  # см. BUYER_OBLIGATIONS
    min_take_pct: Optional[Decimal] = Field(default=None, ge=0, le=100)
    deficiency_fee: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("1e12"))
    deficiency_unit: Optional[str] = None  # per_t | pct
    incoterms: Optional[str] = None
    delivery_point: Optional[str] = Field(default=None, max_length=300)


OFFTAKE_FIELD_NAMES = tuple(OfftakeFields.model_fields.keys())


class DealCreate(OfftakeFields):
    title: str
    amount_cents: int = Field(default=0, ge=0, le=10**17)  # до 1 трлн ₸ в тиынах
    currency: str = "KZT"
    stage: DealStage = DealStage.new
    probability: Optional[int] = None
    close_date: Optional[date] = None
    contact_id: Optional[int] = None
    company_id: Optional[int] = None
    owner_id: Optional[int] = None
    note: Optional[str] = None
    legal_entity_id: Optional[int] = None  # пусто — юрлицо по умолчанию
    pipeline: DealPipeline = DealPipeline.sales


class DealUpdate(OfftakeFields):
    title: Optional[str] = None
    amount_cents: Optional[int] = Field(default=None, ge=0, le=10**17)
    currency: Optional[str] = None
    stage: Optional[DealStage] = None
    probability: Optional[int] = None
    close_date: Optional[date] = None
    contact_id: Optional[int] = None
    company_id: Optional[int] = None
    owner_id: Optional[int] = None
    note: Optional[str] = None
    order_index: Optional[int] = None
    legal_entity_id: Optional[int] = None
    # true — вернуть вероятность по стадии (снять ручное значение), только offtake
    probability_auto: Optional[bool] = None


class ForecastOut(BaseModel):
    currency: str
    total_amount_cents: int
    weighted_amount_cents: int
    won_amount_cents: int
    lost_amount_cents: int = 0
    open_count: int
    won_count: int
    lost_count: int
    by_stage: dict[str, dict]  # {stage: {count, amount_cents, weighted_amount_cents}}


@router.get("", response_model=Page[DealOut])
def list_deals(
    stage: Optional[DealStage] = None,
    owner_id: Optional[int] = None,
    status: Optional[DealStatus] = None,
    company_id: Optional[int] = None,
    legal_entity_id: Optional[int] = None,
    pipeline: Optional[DealPipeline] = None,
    pagination: PageParams = Depends(page_params),
    ctx: TenantContext = Depends(require("deals.view")),
    db: Session = Depends(get_db),
):
    q = db.query(Deal).filter(Deal.tenant_id == ctx.tenant.id)
    if stage is not None:
        q = q.filter(Deal.stage == stage.value)
    if owner_id is not None:
        q = q.filter(Deal.owner_id == owner_id)
    if status is not None:
        q = q.filter(Deal.status == status.value)
    if company_id is not None:
        q = q.filter(Deal.company_id == company_id)
    if legal_entity_id is not None:
        q = q.filter(Deal.legal_entity_id == legal_entity_id)
    if pipeline is not None:
        q = q.filter(Deal.pipeline == pipeline.value)
    q = q.order_by(Deal.order_index.asc(), Deal.created_at.desc())
    page = paginate(q, pagination)
    attach_missing_docs(db, ctx.tenant.id, page.items)
    return page


@router.get("/forecast", response_model=ForecastOut)
def forecast(
    currency: str = "KZT",
    pipeline: Optional[DealPipeline] = None,
    ctx: TenantContext = Depends(require("deals.view")),
    db: Session = Depends(get_db),
):
    q = db.query(Deal).filter(Deal.tenant_id == ctx.tenant.id, Deal.currency == currency)
    if pipeline is not None:
        q = q.filter(Deal.pipeline == pipeline.value)
    rows = q.all()
    total = sum(d.amount_cents for d in rows if d.status == DealStatus.open.value)
    weighted = sum(int(d.amount_cents * d.probability / 100) for d in rows if d.status == DealStatus.open.value)
    won = sum(d.amount_cents for d in rows if d.status == DealStatus.won.value)
    lost = sum(d.amount_cents for d in rows if d.status == DealStatus.lost.value)

    by_stage: dict[str, dict] = {}
    for d in rows:
        s = d.stage  # уже строка
        if s not in by_stage:
            by_stage[s] = {"count": 0, "amount_cents": 0, "weighted_amount_cents": 0}
        by_stage[s]["count"] += 1
        by_stage[s]["amount_cents"] += d.amount_cents
        by_stage[s]["weighted_amount_cents"] += int(d.amount_cents * d.probability / 100)

    return ForecastOut(
        currency=currency,
        total_amount_cents=total,
        weighted_amount_cents=weighted,
        won_amount_cents=won,
        lost_amount_cents=lost,
        open_count=sum(1 for d in rows if d.status == DealStatus.open.value),
        won_count=sum(1 for d in rows if d.status == DealStatus.won.value),
        lost_count=sum(1 for d in rows if d.status == DealStatus.lost.value),
        by_stage=by_stage,
    )


# =============================================================================
# Offtake
# =============================================================================

def _deal_doc_kinds(db: Session, tenant_id: int, deal_ids: list[int]) -> dict[int, set[str]]:
    out: dict[int, set[str]] = {i: set() for i in deal_ids}
    if not deal_ids:
        return out
    for did, kind in db.query(Document.deal_id, Document.doc_kind).filter(
        Document.tenant_id == tenant_id, Document.deal_id.in_(deal_ids), Document.doc_kind.isnot(None),
    ):
        out.setdefault(did, set()).add(kind)
    return out


def _check_required_docs(db: Session, tenant_id: int, deal_id: Optional[int], target: str, stages=None) -> None:
    """Правила стадий компании: документ с режимом «без него нельзя» нужен для входа в стадию и все следующие.
    Режим «предупреждать» переход не останавливает. «Отказ» документов не требует."""
    stages = stages or OS.stages(db, tenant_id)
    kinds = _deal_doc_kinds(db, tenant_id, [deal_id])[deal_id] if deal_id else set()
    need = OS.blocking_missing(stages, target, kinds)
    if need:
        raise HTTPException(400, f"Чтобы перейти в «{OS.label(stages, target)}», прикрепите к контракту файл {need}")


def attach_missing_docs(db: Session, tenant_id: int, rows: list[Deal]) -> None:
    """Проставить сделкам missing_docs (для подсветки «нет NDA») — одним запросом на список."""
    offt = [r for r in rows if r.pipeline == DealPipeline.offtake.value]
    if not offt:
        return
    stages = OS.stages(db, tenant_id)
    kinds = _deal_doc_kinds(db, tenant_id, [r.id for r in offt])
    for r in offt:
        r.missing_docs = OS.missing_docs(stages, r.offtake_stage, kinds.get(r.id, set()))


def _apply_offtake(
    db: Session,
    ctx: TenantContext,
    row: Deal,
    data: dict,
    *,
    probability: Optional[int],
    probability_auto: bool,
) -> None:
    """Применяет поля offtake к сделке и проверяет правила стадий. Не коммитит.

    Вероятность: у «Подписан» всегда 100, у «Отказ» — 0. На остальных стадиях — значение
    по стадии, пока пользователь не задал своё (probability_manual=True); ручное значение
    смена стадии не перезаписывает. probability_auto=True возвращает значение по стадии.
    """
    if data.get("product_id"):
        ensure_owned(db, OfftakeProduct, data["product_id"], ctx.tenant.id, "Продукт")
    if data.get("price_type") not in (None, "", *PRICE_TYPES.keys()):
        raise HTTPException(400, "Неизвестный тип цены")
    if data.get("discount_unit") not in (None, "per_t", "pct"):
        raise HTTPException(400, "Скидка указывается за тонну или в процентах")
    if data.get("discount_sign") not in (None, "", "discount", "premium"):
        raise HTTPException(400, "Укажите дисконт или премию")
    for f in ("cost_margin_unit", "deficiency_unit"):
        if data.get(f) not in (None, "", "per_t", "pct"):
            raise HTTPException(400, "Указывается за тонну или в процентах")
    if data.get("buyer_obligation") not in (None, "", *BUYER_OBLIGATIONS.keys()):
        raise HTTPException(400, "Неизвестный вид обязательства покупателя")
    floor_v = data.get("price_floor", row.price_floor)
    cap_v = data.get("price_cap", row.price_cap)
    if floor_v is not None and cap_v is not None and Decimal(floor_v) > Decimal(cap_v):
        raise HTTPException(400, "Нижняя граница цены больше верхней")
    if data.get("incoterms") is not None:
        data["incoterms"] = str(data["incoterms"]).strip().upper() or None
        if data["incoterms"] is not None and data["incoterms"] not in INCOTERMS:
            raise HTTPException(400, "Выберите условия поставки из списка Incoterms")
    if data.get("loss_reason") not in (None, *LOSS_REASONS.keys()):
        raise HTTPException(400, "Неизвестная причина отказа")

    stages = OS.stages(db, ctx.tenant.id)
    target_v = data.pop("offtake_stage", None)
    if target_v is not None and target_v not in OS.keys(stages):
        raise HTTPException(400, "Такой стадии нет — обновите страницу")

    for f in ("product_id", "volume_tpy", "term_years", "start_year", "price_type", "price_value", "index_name",
              "discount_value", "discount_unit", "discount_sign", "price_floor", "price_cap", "netback_costs",
              "cost_margin", "cost_margin_unit", "buyer_obligation", "min_take_pct", "deficiency_fee", "deficiency_unit",
              "incoterms", "delivery_point", "loss_reason", "loss_comment"):
        if f in data:
            v = data[f]
            if isinstance(v, str):
                v = v.strip() or None
            if f == "product_id" and v == 0:
                v = None
            setattr(row, f, v)

    # Минимальный объём и плата за недобор имеют смысл только для take-or-pay
    if row.buyer_obligation not in OBLIGATIONS_WITH_MIN_TAKE:
        row.min_take_pct = None
    if row.buyer_obligation != "take_or_pay_deficiency":
        row.deficiency_fee = None
        row.deficiency_unit = None

    # Общий объём считает сервер
    if row.volume_tpy is not None and row.term_years:
        row.total_volume = (Decimal(row.volume_tpy) * row.term_years).quantize(Decimal("0.001"))
    else:
        row.total_volume = None
    # Сумма контракта при фиксированной цене: общий объём × цена за тонну
    if row.price_type == "fixed" and row.price_value is not None and row.total_volume is not None:
        cents = (Decimal(row.total_volume) * Decimal(row.price_value) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        row.amount_cents = min(int(cents), 10**17)

    if row.offtake_stage is not None and row.offtake_stage not in OS.keys(stages):
        row.offtake_stage = OS.first_open(stages)  # стадию удалили, а контракт остался — на первую
    if target_v is not None and target_v != row.offtake_stage:
        _check_required_docs(db, ctx.tenant.id, row.id, target_v, stages)
        if target_v != OS.LOST and row.offtake_stage == OS.LOST:
            # Сделка вернулась в работу — причина отказа больше не актуальна
            row.loss_reason = None
            row.loss_comment = None
        row.offtake_stage = target_v
        row.stage = OS.sales_stage(stages, target_v)
        row.status = (
            DealStatus.won.value if target_v == OS.WON
            else DealStatus.lost.value if target_v == OS.LOST
            else DealStatus.open.value
        )

    if row.offtake_stage == OS.LOST:
        if not row.loss_reason:
            raise HTTPException(400, "Укажите причину отказа")
        if row.loss_reason == "other" and not (row.loss_comment or "").strip():
            raise HTTPException(400, "Опишите причину отказа в комментарии")

    stage_default = OS.probability(stages, row.offtake_stage)
    if row.offtake_stage in OS.FINAL or probability_auto:
        row.probability = stage_default
        row.probability_manual = False
    elif probability is not None:
        p = max(0, min(100, probability))
        row.probability = p
        row.probability_manual = p != stage_default
    elif not row.probability_manual:
        row.probability = stage_default


class OfftakeStageOut(BaseModel):
    key: str
    label: str
    probability: int
    kind: str = "open"  # open | won | lost
    doc_kind: Optional[str] = None
    doc_mode: str = "block"  # block | warn
    deals_count: int = 0


class OfftakeSettingsOut(BaseModel):
    enabled: bool
    stages: list[OfftakeStageOut]
    loss_reasons: dict[str, str]
    doc_kinds: dict[str, str]
    incoterms: list[str]


class OfftakeSettingsIn(BaseModel):
    enabled: bool


def _offtake_settings(tenant: Tenant, db: Session) -> OfftakeSettingsOut:
    from sqlalchemy import func as _f
    counts = dict(
        db.query(Deal.offtake_stage, _f.count(Deal.id))
        .filter(Deal.tenant_id == tenant.id, Deal.pipeline == DealPipeline.offtake.value)
        .group_by(Deal.offtake_stage)
        .all()
    )
    return OfftakeSettingsOut(
        enabled=bool(tenant.offtake_enabled),
        stages=[
            OfftakeStageOut(
                key=s.key, label=s.label, probability=OS.probability([s], s.key) if s.key in OS.FINAL else s.probability,
                kind="won" if s.key == OS.WON else "lost" if s.key == OS.LOST else "open",
                doc_kind=s.doc_kind, doc_mode=s.doc_mode or "block", deals_count=int(counts.get(s.key, 0)),
            )
            for s in OS.stages(db, tenant.id)
        ],
        loss_reasons=LOSS_REASONS,
        doc_kinds=DEAL_DOC_KINDS,
        incoterms=list(INCOTERMS),
    )


@router.get("/offtake/settings", response_model=OfftakeSettingsOut)
def get_offtake_settings(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    return _offtake_settings(ctx.tenant, db)


class StageIn(BaseModel):
    key: Optional[str] = Field(default=None, max_length=30)  # нет — новая стадия
    label: str = Field(min_length=1, max_length=100)
    probability: int = Field(default=0, ge=0, le=100)
    doc_kind: Optional[str] = None
    doc_mode: str = "block"


class StagesIn(BaseModel):
    # Открытые стадии по порядку + «Подписан» и «Отказ» (их можно только переименовать)
    stages: list[StageIn]
    # Удаляемая стадия → в какую перенести её контракты
    moves: dict[str, str] = {}


@router.put("/offtake/stages", response_model=OfftakeSettingsOut)
def save_offtake_stages(
    payload: StagesIn,
    ctx: TenantContext = Depends(require("settings.dictionaries")),
    db: Session = Depends(get_db),
):
    """Стадии компании: добавить, переименовать, переставить, удалить (с переносом контрактов),
    вероятность и правило документа (block — без него нельзя, warn — предупреждать)."""
    current = OS.stages(db, ctx.tenant.id)
    by_key = {s.key: s for s in current}
    open_in = [s for s in payload.stages if s.key not in OS.FINAL]
    final_in = {s.key: s for s in payload.stages if s.key in OS.FINAL}
    if not open_in:
        raise HTTPException(400, "Нужна хотя бы одна рабочая стадия")
    if len(open_in) > OS.MAX_OPEN_STAGES:
        raise HTTPException(400, f"Не больше {OS.MAX_OPEN_STAGES} стадий")
    labels = [s.label.strip().lower() for s in payload.stages]
    if any(not x for x in labels):
        raise HTTPException(400, "У стадии должно быть название")
    if len(set(labels)) != len(labels):
        raise HTTPException(400, "Названия стадий повторяются")
    for s in open_in:
        if s.key is not None and s.key not in by_key:
            raise HTTPException(400, "Стадия не найдена — обновите страницу")
        if s.doc_kind not in (None, "", *DEAL_DOC_KINDS.keys()):
            raise HTTPException(400, "Неизвестный вид документа")
        if s.doc_mode not in ("block", "warn"):
            raise HTTPException(400, "Правило документа: «без него нельзя» или «предупреждать»")

    kept = {s.key for s in open_in if s.key}
    removed = [k for k in by_key if k not in OS.FINAL and k not in kept]
    # Контракты удаляемых стадий — в выбранные стадии
    for k in removed:
        n = db.query(Deal.id).filter(Deal.tenant_id == ctx.tenant.id, Deal.offtake_stage == k).count()
        if not n:
            continue
        dst = payload.moves.get(k)
        if not dst or dst == k or (dst not in kept and dst not in OS.FINAL):
            raise HTTPException(400, f"В стадии «{by_key[k].label}» есть контракты ({n}) — выберите, куда их перенести")
        if dst == OS.LOST:
            raise HTTPException(400, "Контракты нельзя перенести в «Отказ» без причины — выберите рабочую стадию")

    for i, s in enumerate(open_in):
        row = by_key.get(s.key) if s.key else None
        if row is None:
            row = OfftakeStageDef(tenant_id=ctx.tenant.id, key=OS.new_key())
            db.add(row)
        row.label = s.label.strip()
        row.probability = s.probability
        row.position = i
        row.doc_kind = s.doc_kind or None
        row.doc_mode = s.doc_mode
    for k in OS.FINAL:
        if k in final_in:
            by_key[k].label = final_in[k].label.strip()
            by_key[k].position = 900 + OS.FINAL.index(k)
    db.flush()

    new_stages = OS.stages(db, ctx.tenant.id)
    for k in removed:
        dst = payload.moves.get(k)
        if dst:
            for d in db.query(Deal).filter(Deal.tenant_id == ctx.tenant.id, Deal.offtake_stage == k).all():
                d.offtake_stage = dst
                d.stage = OS.sales_stage(new_stages, dst)
                d.status = DealStatus.won.value if dst == OS.WON else DealStatus.open.value
                if dst == OS.WON or not d.probability_manual:
                    d.probability = OS.probability(new_stages, dst)
                    d.probability_manual = False
        db.query(OfftakeStageDef).filter(OfftakeStageDef.tenant_id == ctx.tenant.id, OfftakeStageDef.key == k).delete(
            synchronize_session=False)
    # Вероятность по стадии у контрактов без своей вероятности — по новым значениям
    for d in db.query(Deal).filter(
        Deal.tenant_id == ctx.tenant.id, Deal.pipeline == DealPipeline.offtake.value,
        Deal.probability_manual.is_(False), Deal.offtake_stage.notin_(list(OS.FINAL)),
    ).all():
        d.probability = OS.probability(new_stages, d.offtake_stage)
        d.stage = OS.sales_stage(new_stages, d.offtake_stage)
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="offtake_stages",
               entity_id=None, detail=" → ".join(s.label for s in new_stages if s.key not in removed))
    db.commit()
    db.expire_all()
    return _offtake_settings(ctx.tenant, db)


@router.put("/offtake/settings", response_model=OfftakeSettingsOut)
def set_offtake_settings(
    payload: OfftakeSettingsIn,
    ctx: TenantContext = Depends(require("settings.system")),
    db: Session = Depends(get_db),
):
    tenant = db.get(Tenant, ctx.tenant.id)
    tenant.offtake_enabled = payload.enabled
    log_action(
        db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="tenant", entity_id=tenant.id,
        detail="Воронка offtake включена" if payload.enabled else "Воронка offtake выключена",
    )
    db.commit()
    db.refresh(tenant)
    return _offtake_settings(tenant, db)


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    is_active: bool
    order_index: int


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProductPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    is_active: Optional[bool] = None
    order_index: Optional[int] = None


@router.get("/offtake/products", response_model=list[ProductOut])
def list_products(ctx: TenantContext = Depends(get_current_context), db: Session = Depends(get_db)):
    return (
        db.query(OfftakeProduct)
        .filter(OfftakeProduct.tenant_id == ctx.tenant.id)
        .order_by(OfftakeProduct.order_index.asc(), OfftakeProduct.id.asc())
        .all()
    )


@router.post("/offtake/products", response_model=ProductOut, status_code=201)
def create_product(
    payload: ProductIn,
    ctx: TenantContext = Depends(require("settings.dictionaries")),
    db: Session = Depends(get_db),
):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Укажите название продукта")
    last = db.query(func.max(OfftakeProduct.order_index)).filter(OfftakeProduct.tenant_id == ctx.tenant.id).scalar()
    row = OfftakeProduct(tenant_id=ctx.tenant.id, name=name, is_active=True, order_index=(last or 0) + 1)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.patch("/offtake/products/{pid}", response_model=ProductOut)
def update_product(
    pid: int,
    payload: ProductPatch,
    ctx: TenantContext = Depends(require("settings.dictionaries")),
    db: Session = Depends(get_db),
):
    row = db.get(OfftakeProduct, pid)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Продукт не найден")
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(400, "Укажите название продукта")
        row.name = name
    if payload.is_active is not None:
        row.is_active = payload.is_active
    if payload.order_index is not None:
        row.order_index = payload.order_index
    db.commit()
    db.refresh(row)
    return row


class VolumeYear(BaseModel):
    year: int
    total: float
    by_product: dict[str, float]  # ключ — id продукта или "none" (продукт не указан)


class ContractedVolumeOut(BaseModel):
    years: list[VolumeYear]
    products: list[ProductBrief]
    deals_count: int


@router.get("/offtake/contracted-volume", response_model=ContractedVolumeOut)
def contracted_volume(
    legal_entity_id: Optional[int] = None,
    ctx: TenantContext = Depends(require("deals.view")),
    db: Session = Depends(get_db),
):
    """Законтрактованный объём (т) по календарным годам: подписанные offtake-сделки,
    volume_tpy за каждый год с start_year по start_year + term_years − 1."""
    q = db.query(Deal).filter(
        Deal.tenant_id == ctx.tenant.id,
        Deal.pipeline == DealPipeline.offtake.value,
        Deal.offtake_stage == OfftakeStage.signed.value,
        Deal.volume_tpy.isnot(None),
        Deal.start_year.isnot(None),
        Deal.term_years.isnot(None),
    )
    if legal_entity_id is not None:
        q = q.filter(Deal.legal_entity_id == legal_entity_id)
    rows = q.all()
    years: dict[int, dict[str, Decimal]] = {}
    used_products: set[int] = set()
    for d in rows:
        key = str(d.product_id) if d.product_id else "none"
        if d.product_id:
            used_products.add(d.product_id)
        for y in range(d.start_year, d.start_year + max(0, min(d.term_years, 100))):
            bucket = years.setdefault(y, {})
            bucket[key] = bucket.get(key, Decimal(0)) + Decimal(d.volume_tpy)
    out_years: list[VolumeYear] = []
    if years:
        for y in range(min(years), max(years) + 1):  # без пропусков между годами
            b = years.get(y, {})
            out_years.append(VolumeYear(
                year=y,
                total=float(sum(b.values(), Decimal(0))),
                by_product={k: float(v) for k, v in b.items()},
            ))
    products = []
    if used_products:
        products = (
            db.query(OfftakeProduct)
            .filter(OfftakeProduct.tenant_id == ctx.tenant.id, OfftakeProduct.id.in_(used_products))
            .order_by(OfftakeProduct.order_index.asc(), OfftakeProduct.id.asc())
            .all()
        )
    return ContractedVolumeOut(years=out_years, products=products, deals_count=len(rows))


@router.post("", response_model=DealOut, status_code=201)
def create_deal(
    payload: DealCreate,
    ctx: TenantContext = Depends(require("deals.create")),
    db: Session = Depends(get_db),
):
    prob = payload.probability if payload.probability is not None else STAGE_PROBABILITY.get(payload.stage, 10)
    status_v = DealStatus.open.value
    if payload.stage == DealStage.won:
        status_v = DealStatus.won.value
    elif payload.stage == DealStage.lost:
        status_v = DealStatus.lost.value

    is_offtake = payload.pipeline == DealPipeline.offtake
    if is_offtake and not ctx.tenant.offtake_enabled:
        raise HTTPException(400, "Воронка offtake выключена в настройках компании")

    ensure_owned(db, Contact, payload.contact_id, ctx.tenant.id, "Контакт")
    ensure_owned(db, Company, payload.company_id, ctx.tenant.id, "Компания")
    ensure_member(db, ctx.tenant.id, payload.owner_id, "Ответственный")
    row = Deal(
        tenant_id=ctx.tenant.id,
        title=payload.title,
        amount_cents=payload.amount_cents,
        currency=payload.currency,
        stage=payload.stage.value,
        status=status_v,
        probability=prob,
        close_date=payload.close_date,
        contact_id=payload.contact_id or None,
        company_id=payload.company_id or None,
        owner_id=payload.owner_id or ctx.user.id,
        note=payload.note,
        legal_entity_id=resolve_legal_entity_id(db, ctx.tenant.id, payload.legal_entity_id),
        pipeline=payload.pipeline.value,
    )
    if is_offtake:
        if "currency" not in payload.model_fields_set:
            row.currency = "USD"
        data = payload.model_dump(include=set(OFFTAKE_FIELD_NAMES), exclude_unset=True)
        if data.get("offtake_stage") is None:
            data["offtake_stage"] = OS.first_open(OS.stages(db, ctx.tenant.id))
        row.probability_manual = False
        _apply_offtake(db, ctx, row, data, probability=payload.probability, probability_auto=False)
    db.add(row)
    db.flush()
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="create", entity="deal", entity_id=row.id, detail=row.title)
    db.commit()
    db.refresh(row)
    return row


@router.get("/{did}", response_model=DealOut)
def get_deal(did: int, ctx: TenantContext = Depends(require("deals.view")), db: Session = Depends(get_db)):
    row = db.get(Deal, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Сделка не найдена")
    attach_missing_docs(db, ctx.tenant.id, [row])
    return row


@router.patch("/{did}", response_model=DealOut)
def update_deal(
    did: int,
    payload: DealUpdate,
    ctx: TenantContext = Depends(require("deals.update")),
    db: Session = Depends(get_db),
):
    row = db.get(Deal, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Сделка не найдена")

    changed_stage = payload.stage is not None and payload.stage.value != row.stage
    ensure_owned(db, Contact, payload.contact_id, ctx.tenant.id, "Контакт")
    ensure_owned(db, Company, payload.company_id, ctx.tenant.id, "Компания")
    ensure_member(db, ctx.tenant.id, payload.owner_id, "Ответственный")

    if payload.legal_entity_id is not None:
        row.legal_entity_id = resolve_legal_entity_id(db, ctx.tenant.id, payload.legal_entity_id, current_id=row.legal_entity_id)

    for f in ("title", "amount_cents", "currency", "close_date", "contact_id", "company_id", "owner_id", "note", "order_index"):
        v = getattr(payload, f)
        if v is not None:
            if f in ("contact_id", "company_id") and v == 0:
                v = None  # 0 — снять связь
            setattr(row, f, v)

    if row.pipeline == DealPipeline.offtake.value:
        # Стадии обычной воронки к offtake-сделке не применяются: stage выводится из offtake_stage.
        data = payload.model_dump(include=set(OFFTAKE_FIELD_NAMES), exclude_unset=True)
        if "offtake_stage" in data and data["offtake_stage"] is None:
            data.pop("offtake_stage")
        _apply_offtake(db, ctx, row, data, probability=payload.probability, probability_auto=bool(payload.probability_auto))
        log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="deal", entity_id=row.id)
        db.commit()
        db.refresh(row)
        attach_missing_docs(db, ctx.tenant.id, [row])
        return row

    if changed_stage:
        row.stage = payload.stage.value
        # авто-статус и авто-вероятность (если явно не указана)
        if payload.probability is None:
            row.probability = STAGE_PROBABILITY.get(payload.stage, row.probability)
        if payload.stage == DealStage.won:
            row.status = DealStatus.won.value
        elif payload.stage == DealStage.lost:
            row.status = DealStatus.lost.value
        else:
            row.status = DealStatus.open.value

    if payload.probability is not None:
        row.probability = max(0, min(100, payload.probability))

    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="update", entity="deal", entity_id=row.id)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{did}", response_model=Message)
def delete_deal(did: int, ctx: TenantContext = Depends(require("deals.delete")), db: Session = Depends(get_db)):
    row = db.get(Deal, did)
    if not row or row.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "Сделка не найдена")
    log_action(db, tenant_id=ctx.tenant.id, user_id=ctx.user.id, action="delete", entity="deal", entity_id=row.id, detail=row.title)
    db.delete(row)
    db.commit()
    return Message(message="Сделка удалена")
