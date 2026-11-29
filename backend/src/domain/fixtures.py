"""Deterministic daily orders and closing stock for three science-lab adapters."""

from datetime import date, timedelta

from .spec import COLUMNS

_DEMO = (
    (
        "ADP-M6-LUER", date(2026, 9, 28),
        {1: 4, 6: 3, 13: 8, 20: 4, 27: 5, 34: 7, 37: 6, 44: 4, 50: 9, 54: 3},
        (2, 1, 2),
    ),
    (
        "ADP-TUBE-68", date(2026, 9, 30),
        {4: 2, 11: 4, 18: 3, 25: 3, 32: 3, 39: 2, 46: 4, 53: 3},
        (8, 5, 0),
    ),
    ("ADP-OPT-14", date(2026, 9, 28), {}, (0, 0, 0)),
)
_DAYS = 56


def demo_rows() -> list[dict[str, str]]:
    """Return fresh CSV-ready rows, including every day with confirmed zero demand."""
    rows = []
    for sku, start, demand_by_day, stock in _DEMO:
        for offset in range(_DAYS):
            day = start + timedelta(days=offset)
            demand = str(demand_by_day.get(offset, 0))
            stock_cells = tuple(map(str, stock)) if offset == _DAYS - 1 else ("", "", "")
            rows.append(dict(zip(COLUMNS, (sku, day.isoformat(), demand, "0", *stock_cells))))
    return rows
