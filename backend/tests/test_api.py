import csv
import io
from datetime import date, datetime, timedelta, timezone

from src.domain.spec import COLUMNS
from src.utils.csv_files import write_rows


def _csv_text(rows):
    return write_rows(COLUMNS, rows, protect_formulas=False).lstrip('﻿')


def _dataset_csv():
    start = date(2026, 9, 1)
    rows = []
    for sku, spikes in (
        ('ADP-A', (3, 10, 17, 24, 31)),
        ('ADP-B', (5, 12, 19, 26, 33)),
    ):
        for offset in range(40):
            day = (start + timedelta(days=offset)).isoformat()
            demand = '6' if offset in spikes else '0'
            stock = ('100', '0', '0') if offset == 39 else ('', '', '')
            rows.append(dict(zip(COLUMNS, (sku, day, demand, '0', *stock))))
    return _csv_text(rows)


def _import(client, headers, name='调拨验收台账'):
    payload = {'name': name, 'csv': _dataset_csv()}
    return client.post('/api/datasets', json=payload, headers=headers).json()['id']


def _init_stocks(client, headers):
    for sku in ('ADP-A', 'ADP-B'):
        payload = {'sku': sku, 'on_hand': 100, 'on_order': 0, 'backorders': 0}
        response = client.post('/api/transfers/stocks', json=payload, headers=headers)
        if response.status_code == 409:
            response = client.put('/api/transfers/stocks', json=payload, headers=headers)
        assert response.status_code in (200, 201), response.text


def test_viewer_cannot_write_and_requires_auth(client, auth):
    response = client.post('/api/transfers/stocks',
                           json={'sku': 'ADP-X', 'on_hand': 1, 'on_order': 0, 'backorders': 0})
    assert response.status_code == 401
    response = client.post('/api/transfers/stocks',
                           json={'sku': 'ADP-X', 'on_hand': 1, 'on_order': 0, 'backorders': 0},
                           headers=auth('viewer'))
    assert response.status_code == 403


def test_full_transfer_lifecycle(client, auth):
    writer = auth('analyst')
    admin = auth('admin')
    viewer = auth('viewer')
    dataset_id = _import(client, writer)
    _init_stocks(client, writer)

    # Publishing requires a retained ledger for every ledger SKU.
    response = client.post('/api/transfers/bounds',
                           json={'dataset_id': dataset_id, 'settings': {}}, headers=viewer)
    assert response.status_code == 403
    response = client.post('/api/transfers/bounds',
                           json={'dataset_id': dataset_id, 'settings': {}}, headers=writer)
    assert response.status_code == 201, response.text
    bound_a = next(item for item in response.json()['bounds'] if item['sku'] == 'ADP-A')
    bound_value = bound_a['upper_bound']
    assert bound_value >= 1 and bound_a['windows_used'] >= 1

    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-A']['retained'] == 100
    transferable = stocks['ADP-A']['transferable']
    assert transferable == 100 - bound_value

    # No bound published for this SKU: opening an order is refused.
    client.post('/api/transfers/stocks',
                json={'sku': 'ADP-NOBOUND', 'on_hand': 50, 'on_order': 0, 'backorders': 0},
                headers=writer)
    response = client.post('/api/transfers/orders',
                           json={'sku': 'ADP-NOBOUND', 'target_school': '二小', 'quantity': 1},
                           headers=writer)
    assert response.status_code == 409

    # Greedy order that would leave retained stock below the bound is refused.
    response = client.post('/api/transfers/orders',
                           json={'sku': 'ADP-A', 'target_school': '二小', 'quantity': 9999},
                           headers=writer)
    assert response.status_code == 409

    # Keep enough for the upper bound, then the order opens and reserves stock.
    response = client.post('/api/transfers/orders',
                           json={'sku': 'ADP-A', 'target_school': '二小', 'quantity': 2},
                           headers=writer)
    assert response.status_code == 201, response.text
    order = response.json()
    assert order['status'] == 'draft' and order['quantity'] == 2
    order_id = order['id']
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-A']['reserved'] == 2 and stocks['ADP-A']['retained'] == 98

    # Analyst cannot review; admin approves, which unlocks offline pickup.
    assert client.post(f'/api/transfers/orders/{order_id}/review',
                       json={'decision': 'approved', 'note': '核对留库与上界'},
                       headers=writer).status_code == 403
    response = client.post(f'/api/transfers/orders/{order_id}/review',
                           json={'decision': 'approved', 'note': '核对留库与上界'},
                           headers=admin)
    assert response.status_code == 200 and response.json()['status'] == 'approved'

    # A pickup before recall is written off by its actual pickup time.
    response = client.post(f'/api/transfers/orders/{order_id}/receipts',
                           json={'client_ref': 'RC-1', 'quantity': 1,
                                 'picked_up_at': '2026-11-20T08:00:00+00:00'},
                           headers=writer)
    assert response.status_code == 201, response.text
    assert response.json()['status'] == 'written_off'
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-A']['on_hand'] == 99 and stocks['ADP-A']['reserved'] == 1

    # Un-receipted units still occupy the transfer quantity: over-receipt is refused.
    response = client.post(f'/api/transfers/orders/{order_id}/receipts',
                           json={'client_ref': 'RC-X', 'quantity': 5,
                                 'picked_up_at': '2026-11-21T08:00:00+00:00'},
                           headers=writer)
    assert response.status_code == 409

    # Drive retained stock below the bound and republish: open order is auto-recalled.
    response = client.put('/api/transfers/stocks',
                          json={'sku': 'ADP-A', 'on_hand': 1, 'on_order': 0, 'backorders': 0},
                          headers=writer)
    assert response.status_code == 200
    response = client.post('/api/transfers/bounds',
                           json={'dataset_id': dataset_id, 'settings': {}}, headers=writer)
    bound_a = next(item for item in response.json()['bounds'] if item['sku'] == 'ADP-A')
    assert order_id in bound_a['recalled_order_ids']
    detail = client.get(f'/api/transfers/orders/{order_id}', headers=writer).json()
    assert detail['status'] == 'recalled' and detail['recalled_at']

    # A late pickup (actual time at/after recall) becomes pending recovery.
    late_time = datetime.now(timezone.utc).isoformat(timespec='seconds')
    response = client.post(f'/api/transfers/orders/{order_id}/receipts',
                           json={'client_ref': 'RC-2', 'quantity': 1, 'picked_up_at': late_time},
                           headers=writer)
    assert response.status_code == 201
    assert response.json()['status'] == 'pending_recovery'
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-A']['on_hand'] == 0 and stocks['ADP-A']['reserved'] == 0
    assert stocks['ADP-A']['pending_recovery'] == 1

    # Retrying the same acknowledgement is idempotent and never moves stock twice.
    response = client.post(f'/api/transfers/orders/{order_id}/receipts',
                           json={'client_ref': 'RC-2', 'quantity': 1, 'picked_up_at': late_time},
                           headers=writer)
    assert response.status_code == 201 and response.json()['idempotent'] is True
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-A']['on_hand'] == 0 and stocks['ADP-A']['pending_recovery'] == 1

    # A retry with conflicting content is rejected rather than silently overwritten.
    response = client.post(f'/api/transfers/orders/{order_id}/receipts',
                           json={'client_ref': 'RC-2', 'quantity': 2, 'picked_up_at': late_time},
                           headers=writer)
    assert response.status_code == 409

    # Recovered units are signed back into stock once.
    response = client.post(f'/api/transfers/orders/{order_id}/recovery',
                           json={'client_ref': 'RC-2'}, headers=admin)
    assert response.status_code == 200 and response.json()['status'] == 'recovered'
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-A']['on_hand'] == 1 and stocks['ADP-A']['pending_recovery'] == 0

    # Recovery retries do not change stock again.
    response = client.post(f'/api/transfers/orders/{order_id}/recovery',
                           json={'client_ref': 'RC-2'}, headers=admin)
    assert response.status_code == 200 and response.json()['idempotent'] is True
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-A']['on_hand'] == 1

    # Close the recalled order; no reserved units remain.
    response = client.post(f'/api/transfers/orders/{order_id}/close', headers=admin)
    assert response.status_code == 200 and response.json()['status'] == 'closed'
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-A']['reserved'] == 0

    # Formal export keeps the original order and shows recovered counts separately.
    response = client.get('/api/transfers/export', headers=viewer)
    assert response.status_code == 200
    export_rows = list(csv.DictReader(io.StringIO(response.text.lstrip('﻿'))))
    exported = next(row for row in export_rows if row['order_no'] == order['order_no'])
    assert exported['quantity'] == '2'
    assert exported['written_off_qty'] == '1'
    assert exported['recovered_qty'] == '1'
    assert exported['status'] == 'closed'


def test_naive_pickup_timestamp_is_accepted_as_utc(client, auth):
    writer = auth('analyst')
    dataset_id = _import(client, writer, name='裸时间戳台账')
    _init_stocks(client, writer)
    client.post('/api/transfers/bounds',
                json={'dataset_id': dataset_id, 'settings': {}}, headers=writer)
    order_id = client.post('/api/transfers/orders',
                           json={'sku': 'ADP-A', 'target_school': '四小', 'quantity': 1},
                           headers=writer).json()['id']
    client.post(f'/api/transfers/orders/{order_id}/review',
                json={'decision': 'approved', 'note': 'ok'}, headers=auth('admin'))
    response = client.post(f'/api/transfers/orders/{order_id}/receipts',
                           json={'client_ref': 'RC-NAIVE', 'quantity': 1,
                                 'picked_up_at': '2026-11-20T08:00:00'},
                           headers=writer)
    assert response.status_code == 201, response.text
    assert response.json()['status'] == 'written_off'
    assert response.json()['picked_up_at'].endswith('+00:00')


def test_rejected_order_releases_reservation(client, auth):
    writer = auth('analyst')
    admin = auth('admin')
    dataset_id = _import(client, writer, name='退回释放台账')
    _init_stocks(client, writer)
    client.post('/api/transfers/bounds',
                json={'dataset_id': dataset_id, 'settings': {}}, headers=writer)
    response = client.post('/api/transfers/orders',
                           json={'sku': 'ADP-B', 'target_school': '三小', 'quantity': 3},
                           headers=writer)
    order_id = response.json()['id']
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-B']['reserved'] == 3
    response = client.post(f'/api/transfers/orders/{order_id}/review',
                           json={'decision': 'rejected', 'note': '本批留用'}, headers=admin)
    assert response.status_code == 200 and response.json()['status'] == 'rejected'
    stocks = {item['sku']: item for item in client.get('/api/transfers/stocks', headers=writer).json()}
    assert stocks['ADP-B']['reserved'] == 0 and stocks['ADP-B']['retained'] == 100

    # A rejected order can no longer receive pickups.
    response = client.post(f'/api/transfers/orders/{order_id}/receipts',
                           json={'client_ref': 'RC-R', 'quantity': 1,
                                 'picked_up_at': '2026-11-20T08:00:00+00:00'},
                           headers=writer)
    assert response.status_code == 409


def test_viewer_cannot_see_draft_order(client, auth):
    writer = auth('analyst')
    viewer = auth('viewer')
    dataset_id = _import(client, writer, name='查阅权限台账')
    _init_stocks(client, writer)
    client.post('/api/transfers/bounds',
                json={'dataset_id': dataset_id, 'settings': {}}, headers=writer)
    order_id = client.post('/api/transfers/orders',
                           json={'sku': 'ADP-A', 'target_school': '五小', 'quantity': 1},
                           headers=writer).json()['id']
    assert client.get(f'/api/transfers/orders/{order_id}', headers=viewer).status_code == 404
    assert client.get('/api/transfers/orders', headers=viewer).json() == []
    client.post(f'/api/transfers/orders/{order_id}/review',
                json={'decision': 'approved', 'note': 'ok'}, headers=auth('admin'))
    assert client.get(f'/api/transfers/orders/{order_id}', headers=viewer).status_code == 200
