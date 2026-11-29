from datetime import date, timedelta

import pytest

from src.domain.calibration import calibrate_bounds
from src.domain.evaluation import analyze
from src.domain.records import parse_rows
from src.domain.spec import COLUMNS


def _row(sku, day, demand, missing='0', stock=('', '', '')):
    return dict(zip(COLUMNS, (sku, day, demand, missing, *stock)))


def _ledger_rows(sku='ADP-X', days=40, spike_days=(5, 12, 19, 26, 33), missing_days=()):
    start = date(2026, 9, 1)
    rows = []
    for offset in range(days):
        day = (start + timedelta(days=offset)).isoformat()
        if offset in missing_days:
            rows.append(_row(sku, day, '', '1'))
        else:
            rows.append(_row(sku, day, '6' if offset in spike_days else '0'))
    rows[-1] = _row(sku, rows[-1]['date'], rows[-1]['demand'], rows[-1]['missing'], ('20', '0', '0'))
    return rows


def test_legacy_six_column_ledger_is_accepted():
    legacy_columns = ('sku', 'date', 'demand', 'on_hand', 'on_order', 'backorders')
    start = date(2026, 9, 1)
    rows = []
    for offset in range(35):
        stock = ('5', '0', '0') if offset == 34 else ('', '', '')
        rows.append(dict(zip(legacy_columns, ('ADP-OLD', (start + timedelta(days=offset)).isoformat(), '1', *stock))))
    ledger = parse_rows(rows)
    assert ledger.histories[0].days[0].missing is False


def test_shelf_removal_day_is_missing_not_zero():
    rows = _ledger_rows(missing_days=(10, 11))
    ledger = parse_rows(rows)
    days = ledger.histories[0].days
    assert days[10].missing is True and days[10].units == 0
    assert days[9].missing is False


def test_missing_day_rejects_demand_value():
    rows = _ledger_rows(missing_days=(10,))
    rows[10]['demand'] = '3'
    with pytest.raises(ValueError, match='撤架缺测日'):
        parse_rows(rows)


def test_observed_day_rejects_blank_demand():
    rows = _ledger_rows()
    rows[5]['demand'] = ''
    with pytest.raises(ValueError, match='不能为空'):
        parse_rows(rows)


def test_missing_flag_only_allows_0_or_1():
    rows = _ledger_rows()
    rows[5]['missing'] = '2'
    with pytest.raises(ValueError, match='missing'):
        parse_rows(rows)


def test_evaluation_excludes_missing_windows_and_reports_count():
    rows = _ledger_rows(missing_days=tuple(range(33, 38)))
    result = analyze(rows, {'holdout_days': 21, 'baseline_window_days': 14,
                            'lead_time_days': 5, 'course_week_days': 7})
    sku = result['details']['skus'][0]
    assert sku['missing_days'] == 5
    missing_start = (date(2026, 9, 1) + timedelta(days=33)).isoformat()  # 2026-10-04
    for fold in sku['folds']:
        # No surviving fold may cover a shelf-removal day.
        assert fold['target_end_date'] < missing_start


def test_calibration_skips_windows_touching_missing_days():
    rows = _ledger_rows(missing_days=(20,))
    result = calibrate_bounds(rows, {'course_week_days': 7, 'upper_quantile': 0.9})
    bound = result['bounds'][0]
    assert bound['missing_days'] == 1
    assert all('2026-09-21' not in window['start_date'] for window in bound['windows'])
    assert bound['upper_bound'] >= 1
    assert bound['error_allowance'] >= 0
    assert bound['windows_used'] == len(bound['windows'])


def test_idle_sku_without_course_week_gets_explicit_zero_bound():
    start = date(2026, 9, 1)
    rows = [_row('ADP-Z', (start + timedelta(days=i)).isoformat(), '0') for i in range(30)]
    rows[-1] = _row('ADP-Z', rows[-1]['date'], '0', '0', ('1', '0', '0'))
    result = calibrate_bounds(rows, {'course_week_days': 7})
    bound = result['bounds'][0]
    assert bound['windows_used'] == 0
    assert bound['upper_bound'] == 0
    assert bound['error_allowance'] == 0


def test_upper_bound_uses_actual_minus_predicted_quantile():
    rows = _ledger_rows()
    result = calibrate_bounds(rows, {'course_week_days': 7, 'upper_quantile': 0.95})
    bound = result['bounds'][0]
    residuals = [window['residual'] for window in bound['windows']]
    from math import ceil
    from decimal import Decimal
    rank = ceil(Decimal('0.95') * len(residuals))
    expected_allowance = max(0, ceil(sorted(residuals)[rank - 1]))
    assert bound['error_allowance'] == expected_allowance
