from fastapi import APIRouter, Query
from fastapi.responses import Response

from src.controllers.dependencies import Actor, Admin, Db, Writer
from src.schemas.transfers import (
    BoundPublish, ReceiptCreate, RecoveryCreate, StockInit, TransferCreate, TransferReview,
)
from src.services import transfers

router = APIRouter(prefix='/transfers')


@router.get('/stocks')
def stocks(session: Db, actor: Actor):
    return transfers.list_stocks(session)


@router.post('/stocks', status_code=201)
def initialize_stock(payload: StockInit, session: Db, actor: Writer):
    return transfers.init_stock(session, payload, actor)


@router.put('/stocks')
def synchronize_stock(payload: StockInit, session: Db, actor: Writer):
    return transfers.sync_stock(session, payload, actor)


@router.post('/bounds', status_code=201)
def publish_bounds(payload: BoundPublish, session: Db, actor: Writer):
    return transfers.publish_bounds(session, payload, actor)


@router.get('/orders')
def orders(session: Db, actor: Actor, status: str | None = Query(default=None)):
    return transfers.list_orders(session, actor, status)


@router.post('/orders', status_code=201)
def create_order(payload: TransferCreate, session: Db, actor: Writer):
    return transfers.create_order(session, payload, actor)


@router.get('/orders/{order_id}')
def order_detail(order_id: int, session: Db, actor: Actor):
    return transfers.order_detail(session, order_id, actor)


@router.post('/orders/{order_id}/review')
def review_order(order_id: int, payload: TransferReview, session: Db, actor: Admin):
    return transfers.review_order(session, order_id, payload, actor)


@router.post('/orders/{order_id}/recall')
def recall_order(order_id: int, session: Db, actor: Admin):
    return transfers.recall_order(session, order_id, actor)


@router.post('/orders/{order_id}/close')
def close_order(order_id: int, session: Db, actor: Admin):
    return transfers.close_order(session, order_id, actor)


@router.post('/orders/{order_id}/receipts', status_code=201)
def register_receipt(order_id: int, payload: ReceiptCreate, session: Db, actor: Writer):
    return transfers.register_receipt(session, order_id, payload, actor)


@router.post('/orders/{order_id}/recovery')
def recover_receipt(order_id: int, payload: RecoveryCreate, session: Db, actor: Admin):
    return transfers.recover_receipt(session, order_id, payload, actor)


@router.get('/export')
def export_orders(session: Db, actor: Actor):
    return Response(transfers.export_orders(session, actor), media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="transfer-orders.csv"'})
