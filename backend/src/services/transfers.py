"""Transfer-order lifecycle: retained bounds, recall, offline receipts and recovery.

Stock accounting rules implemented here:

* ``reserved`` counts every unit on an open (draft/approved/recalled) order that
  has not been picked up yet. Un-receipted units therefore still occupy the
  transfer quantity and remain unavailable for another order.
* A pickup always removes the units from ``on_hand`` and ``reserved``. Pickups
  before the recall timestamp are written off; later pickups become pending
  recovery instead of being written off.
* Recovering a pending-recovery receipt adds the units back to ``on_hand`` once.
  Retried acknowledgements and recoveries are idempotent and never move stock a
  second time.
* The original order ``quantity`` is never mutated; ``written_off_qty`` and
  ``recovered_qty`` carry the reconciliation figures used by the formal export.
"""

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from src.constants.workflow import ReceiptStatus, Role, TransferStatus
from src.domain.calibration import calibrate_bounds
from src.models.sku_stock import SkuStock
from src.models.transfer_order import TransferOrder
from src.models.transfer_receipt import TransferReceipt
from src.services.audit import record, utc_stamp
from src.services.catalog import get_dataset
from src.utils.csv_files import write_rows

PICKUP_ALLOWED = (TransferStatus.APPROVED, TransferStatus.RECALLED)


def _retained(stock: SkuStock) -> int:
    return stock.on_hand - stock.reserved


def _transferable(stock: SkuStock) -> int | None:
    if stock.upper_bound is None:
        return None
    return max(0, _retained(stock) - stock.upper_bound)


def stock_info(stock: SkuStock) -> dict:
    return {
        'sku': stock.sku, 'on_hand': stock.on_hand, 'on_order': stock.on_order,
        'backorders': stock.backorders, 'reserved': stock.reserved,
        'pending_recovery': stock.pending_recovery, 'upper_bound': stock.upper_bound,
        'bound_run_id': stock.bound_run_id, 'bound_published_at': stock.bound_published_at,
        'retained': _retained(stock), 'transferable': _transferable(stock),
    }


def get_stock(session, sku: str, *, for_update: bool = False) -> SkuStock:
    statement = select(SkuStock).where(SkuStock.sku == sku)
    if for_update:
        statement = statement.with_for_update()
    stock = session.scalar(statement)
    if stock is None:
        raise LookupError(f'找不到 SKU {sku} 的留存台账，请先初始化库存。')
    return stock


def list_stocks(session):
    return [stock_info(stock) for stock in session.scalars(select(SkuStock).order_by(SkuStock.sku))]


def init_stock(session, payload, actor):
    stock = session.get(SkuStock, payload.sku, with_for_update=True)
    if stock is not None:
        raise HTTPException(409, f'{payload.sku} 已存在留存台账，请使用库存同步接口更新。')
    stock = SkuStock(sku=payload.sku, on_hand=payload.on_hand, on_order=payload.on_order,
                     backorders=payload.backorders, reserved=0, pending_recovery=0)
    session.add(stock)
    session.flush()
    record(session, 'stock.initialized', 0, actor.id)
    session.commit()
    return stock_info(stock)


def sync_stock(session, payload, actor):
    stock = get_stock(session, payload.sku, for_update=True)
    open_reserved = stock.reserved
    if payload.on_hand < open_reserved:
        raise HTTPException(409, f'现货 {payload.on_hand} 不足以覆盖未结调拨预占 {open_reserved}，不能同步。')
    stock.on_hand, stock.on_order, stock.backorders = payload.on_hand, payload.on_order, payload.backorders
    session.flush()
    record(session, 'stock.synced', 0, actor.id)
    session.commit()
    return stock_info(stock)


def _next_order_no(session) -> str:
    count = session.query(TransferOrder).count()
    return f'TR-{2600 + count + 1:04d}'


def _recall_open_orders(session, stock: SkuStock) -> list[int]:
    recalled = []
    now = utc_stamp()
    orders = session.scalars(select(TransferOrder).where(
        TransferOrder.sku == stock.sku,
        TransferOrder.status.in_((TransferStatus.DRAFT, TransferStatus.APPROVED)),
    ).with_for_update()).all()
    for order in orders:
        order.status = TransferStatus.RECALLED
        order.recalled_at = now
        recalled.append(order.id)
    return recalled


def publish_bounds(session, payload, actor):
    """Calibrate upper bounds from a ledger and recall orders that breach them."""
    dataset = get_dataset(session, payload.dataset_id)
    calibration = calibrate_bounds(dataset.rows, payload.settings)
    now = utc_stamp()
    published = []
    all_recalled: list[int] = []
    for bound in calibration['bounds']:
        stock = session.get(SkuStock, bound['sku'], with_for_update=True)
        if stock is None:
            raise LookupError(f"SKU {bound['sku']} 尚未初始化留存台账，无法发布需求上界。")
        previous = stock.upper_bound
        stock.upper_bound = bound['upper_bound']
        stock.bound_run_id = None
        stock.bound_published_at = now
        stock.bound_basis = bound
        recalled = []
        # 留库跌破新上界就召回未结单。
        if _retained(stock) < bound['upper_bound']:
            recalled = _recall_open_orders(session, stock)
            all_recalled.extend(recalled)
        published.append({
            'sku': bound['sku'], 'upper_bound': bound['upper_bound'], 'previous_bound': previous,
            'forecast_course_week': bound['forecast_course_week'],
            'error_allowance': bound['error_allowance'], 'windows_used': bound['windows_used'],
            'missing_days': bound['missing_days'], 'recalled_order_ids': recalled,
        })
    record(session, 'bound.published', payload.dataset_id, actor.id)
    for order_id in all_recalled:
        record(session, 'order.auto_recalled', order_id, actor.id)
    session.commit()
    return {'published_at': now, 'options': calibration['options'], 'bounds': published}


def create_order(session, payload, actor):
    stock = get_stock(session, payload.sku, for_update=True)
    if stock.upper_bound is None:
        raise HTTPException(409, '该 SKU 尚未发布需求上界，留够上界后才能开调拨单。')
    retained = _retained(stock)
    if retained < stock.upper_bound:
        raise HTTPException(409, f'留库 {retained} 已低于需求上界 {stock.upper_bound}，禁止开调拨单。')
    if retained - payload.quantity < stock.upper_bound:
        raise HTTPException(
            409,
            f'本次调拨 {payload.quantity} 件后留库 {retained - payload.quantity} 会跌破上界 {stock.upper_bound}，'
            f'当前最多可调出 {_transferable(stock)} 件。',
        )
    order = TransferOrder(
        order_no=_next_order_no(session), sku=payload.sku, target_school=payload.target_school,
        quantity=payload.quantity, status=TransferStatus.DRAFT,
        upper_bound_at_creation=stock.upper_bound, created_by=actor.id,
        created_at=utc_stamp(), note=payload.note or None,
        written_off_qty=0, recovered_qty=0, detail={},
    )
    session.add(order)
    session.flush()
    stock.reserved += payload.quantity
    record(session, 'order.created', order.id, actor.id)
    session.commit()
    return order_info(order)


def review_order(session, order_id, payload, actor):
    order = _lock_order(session, order_id)
    if order.status != TransferStatus.DRAFT:
        raise HTTPException(409, '仅草稿单可复核，且只能复核一次。')
    now = utc_stamp()
    stock = get_stock(session, order.sku, for_update=True)
    if payload.decision == 'approved':
        # 批准前再次确认留库仍不低于上界。
        if stock.upper_bound is not None and _retained(stock) < stock.upper_bound:
            raise HTTPException(409, '留库已跌破需求上界，不能批准该调拨单。')
        order.status = TransferStatus.APPROVED
        order.approved_at = now
    else:
        order.status = TransferStatus.REJECTED
        order.rejected_at = now
        stock.reserved -= order.quantity
    order.reviewed_by = actor.id
    order.note = (order.note + ' / ' if order.note else '') + (payload.note or payload.decision)
    record(session, 'order.' + payload.decision, order.id, actor.id)
    session.commit()
    return order_info(order)


def recall_order(session, order_id, actor):
    order = _lock_order(session, order_id)
    if order.status not in (TransferStatus.DRAFT, TransferStatus.APPROVED):
        raise HTTPException(409, '仅未结的草稿或已批准单可以召回。')
    order.status = TransferStatus.RECALLED
    order.recalled_at = utc_stamp()
    record(session, 'order.recalled', order.id, actor.id)
    session.commit()
    return order_info(order)


def close_order(session, order_id, actor):
    order = _lock_order(session, order_id)
    if order.status != TransferStatus.RECALLED:
        raise HTTPException(409, '召回单办结其未领余量；其他状态不能办结。')
    stock = get_stock(session, order.sku, for_update=True)
    picked_total = sum(receipt.quantity for receipt in _receipts(session, order.id))
    remaining = order.quantity - picked_total
    if remaining < 0:
        raise HTTPException(409, '回执总量超过原单数量，请核对。')
    stock.reserved -= remaining
    order.status = TransferStatus.CLOSED
    order.closed_at = utc_stamp()
    order.detail = {**order.detail, 'closed_remaining': remaining}
    record(session, 'order.closed', order.id, actor.id)
    session.commit()
    return order_info(order)


def register_receipt(session, order_id, payload, actor):
    order = _lock_order(session, order_id)
    if order.status not in PICKUP_ALLOWED:
        raise HTTPException(409, '只有已批准或已召回的调拨单可以登记领货回执。')
    now = datetime.now(timezone.utc)
    pickup = payload.picked_up_at
    if pickup.tzinfo is None:
        pickup = pickup.replace(tzinfo=timezone.utc)
    pickup = pickup.astimezone(timezone.utc)
    if pickup > now:
        raise HTTPException(422, '实领时间不能晚于当前时间。')
    pickup_text = pickup.isoformat(timespec='seconds')

    existing = session.scalar(select(TransferReceipt).where(
        TransferReceipt.order_id == order_id,
        TransferReceipt.client_ref == payload.client_ref,
    ).with_for_update())
    idempotent = existing is not None
    if idempotent:
        if existing.quantity != payload.quantity or existing.picked_up_at != pickup_text:
            raise HTTPException(409, '同一回执编号已存在且数量或实领时间不一致，拒绝重复登记。')
        return receipt_info(existing, idempotent=True)

    picked_total = sum(receipt.quantity for receipt in _receipts(session, order_id))
    if picked_total + payload.quantity > order.quantity:
        raise HTTPException(409, f'回执累计件数不能超过原单 {order.quantity} 件。')

    stock = get_stock(session, order.sku, for_update=True)
    if stock.on_hand < payload.quantity or stock.reserved < payload.quantity:
        raise HTTPException(409, '现货或预占数量不足，无法登记该回执。')

    recalled_after_pickup = (
        order.status == TransferStatus.RECALLED
        and order.recalled_at is not None
        and pickup >= datetime.fromisoformat(order.recalled_at)
    )
    if recalled_after_pickup:
        status = ReceiptStatus.PENDING_RECOVERY
        stock.pending_recovery += payload.quantity
    else:
        # 召回前领走的照常核销。
        status = ReceiptStatus.WRITTEN_OFF
        order.written_off_qty += payload.quantity
    stock.on_hand -= payload.quantity
    stock.reserved -= payload.quantity

    receipt = TransferReceipt(
        order_id=order_id, client_ref=payload.client_ref, quantity=payload.quantity,
        picked_up_at=pickup_text, recorded_at=utc_stamp(), status=status,
    )
    session.add(receipt)
    session.flush()
    record(session, 'receipt.registered', receipt.id, actor.id)
    session.commit()
    return receipt_info(receipt)


def recover_receipt(session, order_id, payload, actor):
    order = _lock_order(session, order_id)
    receipt = session.scalar(select(TransferReceipt).where(
        TransferReceipt.order_id == order_id,
        TransferReceipt.client_ref == payload.client_ref,
    ).with_for_update())
    if receipt is None:
        raise LookupError('找不到该回执编号。')
    if receipt.status == ReceiptStatus.RECOVERED:
        # 回执重试不重复增减库存。
        return receipt_info(receipt, idempotent=True)
    if receipt.status != ReceiptStatus.PENDING_RECOVERY:
        raise HTTPException(409, '仅待追回回执可以签收入库。')

    stock = get_stock(session, order.sku, for_update=True)
    receipt.status = ReceiptStatus.RECOVERED
    receipt.recovered_at = utc_stamp()
    stock.on_hand += receipt.quantity
    stock.pending_recovery -= receipt.quantity
    order.recovered_qty += receipt.quantity
    record(session, 'receipt.recovered', receipt.id, actor.id)
    session.commit()
    return receipt_info(receipt)


def list_orders(session, actor, status: str | None = None):
    statement = select(TransferOrder).order_by(TransferOrder.id.desc()).limit(200)
    if status:
        if status not in {value.value for value in TransferStatus}:
            raise HTTPException(422, '未知调拨单状态。')
        statement = statement.where(TransferOrder.status == status)
    if actor.role == Role.VIEWER:
        statement = statement.where(TransferOrder.status.in_(
            (TransferStatus.APPROVED, TransferStatus.RECALLED, TransferStatus.CLOSED)))
    return [order_info(order) for order in session.scalars(statement)]


def order_detail(session, order_id, actor):
    order = session.get(TransferOrder, order_id)
    if order is None:
        raise LookupError('找不到调拨单。')
    if actor.role == Role.VIEWER and order.status not in (
        TransferStatus.APPROVED, TransferStatus.RECALLED, TransferStatus.CLOSED,
    ):
        raise LookupError('找不到可查看的调拨单。')
    return {**order_info(order), 'receipts': [receipt_info(receipt) for receipt in _receipts(session, order_id)]}


def export_orders(session, actor):
    statement = select(TransferOrder).order_by(TransferOrder.id)
    if actor.role == Role.VIEWER:
        statement = statement.where(TransferOrder.status.in_(
            (TransferStatus.APPROVED, TransferStatus.RECALLED, TransferStatus.CLOSED)))
    orders = session.scalars(statement).all()
    columns = ['order_no', 'sku', 'target_school', 'quantity', 'status', 'upper_bound_at_creation',
               'written_off_qty', 'pending_recovery_qty', 'recovered_qty', 'open_reserved_qty',
               'created_at', 'approved_at', 'recalled_at', 'closed_at', 'note']
    rows = []
    for order in orders:
        pending = sum(r.quantity for r in _receipts(session, order.id)
                      if r.status == ReceiptStatus.PENDING_RECOVERY)
        picked = sum(r.quantity for r in _receipts(session, order.id))
        rows.append({
            'order_no': order.order_no, 'sku': order.sku, 'target_school': order.target_school,
            'quantity': order.quantity, 'status': order.status,
            'upper_bound_at_creation': order.upper_bound_at_creation,
            'written_off_qty': order.written_off_qty, 'pending_recovery_qty': pending,
            'recovered_qty': order.recovered_qty, 'open_reserved_qty': max(0, order.quantity - picked),
            'created_at': order.created_at, 'approved_at': order.approved_at or '',
            'recalled_at': order.recalled_at or '', 'closed_at': order.closed_at or '',
            'note': order.note or '',
        })
    return write_rows(columns, rows)


def _lock_order(session, order_id) -> TransferOrder:
    order = session.scalar(select(TransferOrder).where(
        TransferOrder.id == order_id).with_for_update())
    if order is None:
        raise LookupError('找不到调拨单。')
    return order


def _receipts(session, order_id):
    return session.scalars(select(TransferReceipt).where(
        TransferReceipt.order_id == order_id).order_by(TransferReceipt.id)).all()


def order_info(order: TransferOrder) -> dict:
    return {
        'id': order.id, 'order_no': order.order_no, 'sku': order.sku,
        'target_school': order.target_school, 'quantity': order.quantity, 'status': order.status,
        'upper_bound_at_creation': order.upper_bound_at_creation, 'created_at': order.created_at,
        'approved_at': order.approved_at, 'rejected_at': order.rejected_at,
        'recalled_at': order.recalled_at, 'closed_at': order.closed_at,
        'written_off_qty': order.written_off_qty, 'recovered_qty': order.recovered_qty,
        'note': order.note,
    }


def receipt_info(receipt: TransferReceipt, *, idempotent: bool = False) -> dict:
    return {
        'id': receipt.id, 'order_id': receipt.order_id, 'client_ref': receipt.client_ref,
        'quantity': receipt.quantity, 'picked_up_at': receipt.picked_up_at,
        'recorded_at': receipt.recorded_at, 'status': receipt.status,
        'recovered_at': receipt.recovered_at, 'idempotent': idempotent,
    }
