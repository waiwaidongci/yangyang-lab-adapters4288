from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class TransferOrder(Base):
    """A transfer of idle adapters to another school.

    The original quantity is immutable after creation. Reconciliation columns
    accumulate what physically left the shelf, so the formal export can keep
    the original order and the recovered count side by side.
    """

    __tablename__ = 'transfer_orders'

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    sku: Mapped[str] = mapped_column(String(64), ForeignKey('sku_stocks.sku'), index=True)
    target_school: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[int] = mapped_column()                 # 原单数量，创建后不改
    status: Mapped[str] = mapped_column(String(16), index=True)
    upper_bound_at_creation: Mapped[int] = mapped_column()
    created_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32))
    approved_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rejected_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    recalled_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    closed_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    written_off_qty: Mapped[int] = mapped_column(default=0)  # 已核销（含召回前领走）
    recovered_qty: Mapped[int] = mapped_column(default=0)    # 追回签收入库件数
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
