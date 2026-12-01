import enum
from datetime import datetime, date
from typing import Any, Optional

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, String, Integer, ForeignKey, DateTime, Date, Text, Index, Numeric, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from ..database import Base


class DealStage(str, enum.Enum):
    new = "new"
    qualified = "qualified"
    proposal = "proposal"
    negotiation = "negotiation"
    won = "won"
    lost = "lost"


class DealStatus(str, enum.Enum):
    open = "open"
    won = "won"
    lost = "lost"


# Дефолтная вероятность (0..100) по каждой стадии — используется в forecast.
STAGE_PROBABILITY: dict[DealStage, int] = {
    DealStage.new: 10,
    DealStage.qualified: 25,
    DealStage.proposal: 50,
    DealStage.negotiation: 75,
    DealStage.won: 100,
    DealStage.lost: 0,
}


# ---------------------------------------------------------------------------
# Offtake-воронка (включается в настройках компании: tenants.offtake_enabled)
# ---------------------------------------------------------------------------

class DealPipeline(str, enum.Enum):
    sales = "sales"
    offtake = "offtake"


class OfftakeStage(str, enum.Enum):
    initial_contact = "initial_contact"    # 1 Первичный контакт
    materials_sent = "materials_sent"      # 2 Письмо/презентация отправлены
    nda_signed = "nda_signed"              # 3 NDA подписан
    loi_mou = "loi_mou"                    # 4 Получен LOI / MOU
    term_sheet = "term_sheet"              # 5 Term Sheet согласован
    agreement_draft = "agreement_draft"    # 6 Проект Offtake Agreement
    signed = "signed"                      # 7 Подписан (won)
    refused = "refused"                    # 8 Отказ (lost)


OFFTAKE_STAGE_ORDER: list[OfftakeStage] = list(OfftakeStage)

OFFTAKE_STAGE_LABEL: dict[str, str] = {
    "initial_contact": "Первичный контакт",
    "materials_sent": "Письмо/презентация отправлены",
    "nda_signed": "NDA подписан",
    "loi_mou": "Получен LOI / MOU",
    "term_sheet": "Term Sheet согласован",
    "agreement_draft": "Проект Offtake Agreement",
    "signed": "Подписан",
    "refused": "Отказ",
}

# Вероятность по умолчанию для стадии offtake (0..100).
OFFTAKE_STAGE_PROBABILITY: dict[str, int] = {
    "initial_contact": 5,
    "materials_sent": 10,
    "nda_signed": 20,
    "loi_mou": 35,
    "term_sheet": 55,
    "agreement_draft": 75,
    "signed": 100,
    "refused": 0,
}

# Соответствие стадии offtake стадии обычной воронки: deals.stage остаётся
# согласованным, чтобы прогноз и отчёты по stage/status не ломались.
OFFTAKE_TO_SALES_STAGE: dict[str, str] = {
    "initial_contact": "new",
    "materials_sent": "new",
    "nda_signed": "qualified",
    "loi_mou": "qualified",
    "term_sheet": "proposal",
    "agreement_draft": "negotiation",
    "signed": "won",
    "refused": "lost",
}

# Причины отказа
LOSS_REASONS: dict[str, str] = {
    "price": "Цена",
    "volume": "Объём",
    "timing": "Сроки",
    "logistics": "Логистика",
    "other": "Другое",
}

INCOTERMS = ("EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP")

# Обязательство покупателя по offtake-контракту (миграция 0062)
BUYER_OBLIGATIONS: dict[str, str] = {
    "hell_or_high_water": "Hell-or-high-water",
    "take_or_pay": "Take-or-pay",
    "take_or_pay_deficiency": "Take-or-pay с платой за недобор (deficiency fee)",
    "take_and_pay": "Take-and-pay",
    "take_if_offered": "Take-if-offered / take-if-delivered",
    "best_efforts": "Рамочный / best efforts",
}
# Где задаётся минимальный объём и плата за недобор
OBLIGATIONS_WITH_MIN_TAKE = ("take_or_pay", "take_or_pay_deficiency")

# Тип цены (fixed и index были с 0055; остальные — 0062)
PRICE_TYPES: dict[str, str] = {
    "fixed": "Фиксированная цена",
    "index": "Индексная цена",
    "index_diff": "Индекс с дисконтом или премией",
    "netback": "Netback",
    "collar": "Индекс с коридором (floor/cap, collar)",
    "cost_plus": "Cost-plus",
}
# Цены, привязанные к индексу (поле index_name)
INDEX_PRICE_TYPES = ("index", "index_diff", "netback", "collar")

# Документ сделки: вид
DEAL_DOC_KINDS: dict[str, str] = {
    "nda": "NDA",
    "loi": "LOI",
    "mou": "MOU",
    "term_sheet": "Term Sheet",
    "agreement": "Offtake Agreement",
    "other": "Другое",
}

# Какой документ нужен, чтобы перейти в стадию (и все последующие, кроме «Отказ»)
OFFTAKE_REQUIRED_DOCS: list[tuple[str, str]] = [
    ("nda_signed", "nda"),
    ("term_sheet", "term_sheet"),
]


class OfftakeStageDef(Base):
    """Стадия offtake-воронки компании (миграция 0063): название, вероятность, порядок и правило документа.

    Ключи «signed» (выигрыш) и «refused» (проигрыш) есть всегда и стоят в конце; остальные стадии
    компания добавляет, переименовывает, переставляет и удаляет сама (core/offtake_stages.py).
    doc_kind — документ, нужный для входа в стадию (NDA, Term Sheet…); doc_mode:
    block — без документа перейти нельзя; warn — переходить можно, но контракт подсвечивается «нет документа».
    """
    __tablename__ = "offtake_stage_defs"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_offtake_stage_defs_tenant_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(30))
    label: Mapped[str] = mapped_column(String(100))
    probability: Mapped[int] = mapped_column(Integer, default=0)
    position: Mapped[int] = mapped_column(Integer, default=0)
    doc_kind: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    doc_mode: Mapped[str] = mapped_column(String(10), default="block", server_default="block")


class OfftakeProduct(Base):
    """Продукт для offtake-сделок — справочник компании, заполняется в настройках."""
    __tablename__ = "offtake_products"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    order_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Deal(Base):
    __tablename__ = "deals"
    __table_args__ = (
        Index("ix_deals_tenant_stage", "tenant_id", "stage"),
        Index("ix_deals_tenant_owner", "tenant_id", "owner_id"),
        Index("ix_deals_close_date", "close_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)

    title: Mapped[str] = mapped_column(String(200))
    amount_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # тиыны; BIGINT — крупные сделки (сотни млн ₸)
    currency: Mapped[str] = mapped_column(String(3), default="KZT")

    stage: Mapped[str] = mapped_column(String(20), default=DealStage.new.value, server_default="new", index=True)
    status: Mapped[str] = mapped_column(String(20), default=DealStatus.open.value, server_default="open", index=True)
    probability: Mapped[int] = mapped_column(Integer, default=10)  # 0..100, override дефолта

    contact_id: Mapped[Optional[int]] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True, index=True)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)

    owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    close_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)

    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    owner: Mapped[Optional["User"]] = relationship("User", foreign_keys=[owner_id], lazy="joined")  # type: ignore  # noqa: F821
    contact: Mapped[Optional["Contact"]] = relationship("Contact", foreign_keys=[contact_id], lazy="joined")  # type: ignore  # noqa: F821
    company: Mapped[Optional["Company"]] = relationship("Company", foreign_keys=[company_id], lazy="joined")  # type: ignore  # noqa: F821

    custom_data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    # Юрлицо компании, от имени которого ведётся запись (миграция 0051)
    legal_entity_id: Mapped[Optional[int]] = mapped_column(ForeignKey("legal_entities.id", ondelete="SET NULL"), nullable=True, index=True)
    legal_entity: Mapped[Optional["LegalEntity"]] = relationship("LegalEntity", foreign_keys=[legal_entity_id], lazy="joined")  # type: ignore  # noqa: F821

    # --- Offtake (миграция 0055); для обычной воронки pipeline="sales", остальные поля пусты
    pipeline: Mapped[str] = mapped_column(String(20), default=DealPipeline.sales.value, server_default="sales")
    offtake_stage: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    # Вероятность задана вручную: смена стадии её не перезаписывает (кроме «Подписан»/«Отказ»)
    probability_manual: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    loss_reason: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    loss_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("offtake_products.id", ondelete="SET NULL"), nullable=True, index=True)
    product: Mapped[Optional["OfftakeProduct"]] = relationship("OfftakeProduct", foreign_keys=[product_id], lazy="joined")
    volume_tpy: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 3), nullable=True)  # тонн в год
    term_years: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    start_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_volume: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 3), nullable=True)  # = volume_tpy × term_years (сервер)
    price_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)  # см. PRICE_TYPES
    price_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)  # за тонну, фикс
    index_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    discount_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)
    discount_unit: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # per_t | pct
    # Индекс с дисконтом или премией: discount — минус, premium — плюс к индексу (миграция 0062)
    discount_sign: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    # Коридор цены (collar): не ниже floor и не выше cap, за тонну
    price_floor: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)
    price_cap: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)
    # Netback: вычеты из цены рынка назначения (логистика, пошлины), за тонну
    netback_costs: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)
    # Cost-plus: наценка к себестоимости — за тонну или в %
    cost_margin: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)
    cost_margin_unit: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # per_t | pct
    # Обязательство покупателя (BUYER_OBLIGATIONS); минимальный объём — % от годового;
    # плата за недобор — за тонну недобора или % от цены
    buyer_obligation: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    min_take_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), nullable=True)
    deficiency_fee: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)
    deficiency_unit: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # per_t | pct
    incoterms: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    delivery_point: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
