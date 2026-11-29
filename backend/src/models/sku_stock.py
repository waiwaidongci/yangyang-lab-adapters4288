from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class SkuStock(Base):
    """Per-SKU retained ledger at the home warehouse, including transfer reservations."""

    __tablename__ = 'sku_stocks'

    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    on_hand: Mapped[int] = mapped_column()
    on_order: Mapped[int] = mapped_column()
    backorders: Mapped[int] = mapped_column()
    reserved: Mapped[int] = mapped_column(default=0)      # 已开单但尚未领走的调拨量
    pending_recovery: Mapped[int] = mapped_column(default=0)  # 召回后被领走、待追回件数
    upper_bound: Mapped[int | None] = mapped_column(nullable=True)
    bound_run_id: Mapped[int | None] = mapped_column(ForeignKey('analysis_runs.id'), nullable=True)
    bound_published_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bound_basis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
