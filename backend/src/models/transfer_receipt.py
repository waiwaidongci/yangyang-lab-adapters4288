from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class TransferReceipt(Base):
    """One offline pickup acknowledgement.

    ``client_ref`` makes a retried acknowledgement idempotent: the same ref can
    only ever produce one row and one stock movement.
    """

    __tablename__ = 'transfer_receipts'
    __table_args__ = (UniqueConstraint('order_id', 'client_ref', name='uq_receipt_order_ref'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey('transfer_orders.id'), index=True)
    client_ref: Mapped[str] = mapped_column(String(80))
    quantity: Mapped[int] = mapped_column()
    picked_up_at: Mapped[str] = mapped_column(String(32))   # 实领时间，迟到记录按此核销
    recorded_at: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), index=True)
    recovered_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
