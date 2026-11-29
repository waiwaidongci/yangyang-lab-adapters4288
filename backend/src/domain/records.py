"""Parse daily requested units, including unmet demand, and closing stock snapshots.

Each SKU needs a contiguous calendar with an explicit 0 for a confirmed no-order
day. The three stock cells can be blank on older days and are required together
on the final day. That snapshot describes stock after the day closes.

A shelf-removal day (``missing=1``) is a missing measurement: the adapter was not
on the shelf, so no demand cell is required and the day must never be read as
zero demand. Legacy six-column ledgers without the ``missing`` column are still
accepted and every day is treated as observed.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from .spec import COLUMNS, LEGACY_COLUMNS, MAX_UNITS

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_COUNT = re.compile(r"[0-9]+")
_COLUMN_SET = frozenset(COLUMNS)
_LEGACY_COLUMN_SET = frozenset(LEGACY_COLUMNS)
_STOCK_COLUMNS = ("on_hand", "on_order", "backorders")


@dataclass(frozen=True, slots=True)
class DailyDemand:
    date: date
    units: int
    missing: bool = False


@dataclass(frozen=True, slots=True)
class StockSnapshot:
    on_hand: int
    on_order: int
    backorders: int


@dataclass(frozen=True, slots=True)
class SkuHistory:
    sku: str
    days: tuple[DailyDemand, ...]
    stock: StockSnapshot


@dataclass(frozen=True, slots=True)
class DemandLedger:
    histories: tuple[SkuHistory, ...]


def _units(cell: str, key: str, line: int) -> int:
    message = f"第 {line} 行的 {key} 须为 0 至 {MAX_UNITS} 的整数。"
    if not _COUNT.fullmatch(cell):
        raise ValueError(message)
    digits = cell.lstrip("0") or "0"
    if len(digits) > len(str(MAX_UNITS)):
        raise ValueError(message)
    parsed = int(digits)
    if parsed > MAX_UNITS:
        raise ValueError(message)
    return parsed


def _missing_flag(cell: str, line: int) -> bool:
    if cell in ("", "0"):
        return False
    if cell == "1":
        return True
    raise ValueError(f"第 {line} 行的 missing 只能留空、填 0（在架观测）或 1（撤架缺测）。")


def parse_rows(raw_rows: list[dict[str, str]]) -> DemandLedger:
    """Accept unordered CSV records and return immutable, chronological SKU histories."""
    if not isinstance(raw_rows, list) or not raw_rows:
        raise ValueError("需求台账至少需要一行。")

    legacy_columns = raw_rows[0].keys() == _LEGACY_COLUMN_SET
    calendars: dict[str, dict[date, tuple[DailyDemand, StockSnapshot | None]]] = defaultdict(dict)
    for line, raw in enumerate(raw_rows, start=2):
        if not isinstance(raw, dict) or (raw.keys() != _COLUMN_SET and not legacy_columns):
            raise ValueError(f"第 {line} 行的列须与模板一致：{', '.join(COLUMNS)}。")
        if any(not isinstance(value, str) for value in raw.values()):
            raise ValueError(f"第 {line} 行须提供完整的 CSV 单元格。")
        sku, day_text, demand_text = (raw[key].strip() for key in ("sku", "date", "demand"))
        if not 1 <= len(sku) <= 64 or not sku.isprintable():
            raise ValueError(f"第 {line} 行的 sku 须为 1 至 64 个可打印字符。")
        if not _DATE.fullmatch(day_text):
            raise ValueError(f"第 {line} 行的 date 须使用 YYYY-MM-DD 格式。")
        try:
            day = date.fromisoformat(day_text)
        except ValueError as error:
            raise ValueError(f"第 {line} 行的 date 无效：{day_text}。") from error
        if day in calendars[sku]:
            raise ValueError(f"第 {line} 行的 {sku} 在 {day_text} 有重复记录。")

        missing = _missing_flag(raw.get("missing", "0").strip(), line)
        demand_text = demand_text.strip()
        if missing:
            if demand_text:
                raise ValueError(f"第 {line} 行为撤架缺测日，demand 须留空，不能记为零或其他出库数。")
            units = 0
        else:
            if not demand_text:
                raise ValueError(f"第 {line} 行在架观测日的 demand 不能为空，确认零需求请填 0。")
            units = _units(demand_text, "demand", line)

        stock_cells = [raw[key].strip() for key in _STOCK_COLUMNS]
        stock = None
        if any(stock_cells):
            stock = StockSnapshot(*(
                _units(cell, key, line) for key, cell in zip(_STOCK_COLUMNS, stock_cells)
            ))
        calendars[sku][day] = (DailyDemand(day, units, missing), stock)

    histories = []
    for sku, calendar in sorted(calendars.items()):
        dates = sorted(calendar)
        for previous, current in zip(dates, dates[1:]):
            if (current - previous).days != 1:
                raise ValueError(f"{sku} 在 {previous} 与 {current} 之间有缺失日期，确认零需求或撤架后请逐日登记。")
        latest = dates[-1]
        stock = calendar[latest][1]
        if stock is None:
            raise ValueError(f"{sku} 须在最新日期 {latest} 填写现货、在途和欠交库存。")
        days = tuple(calendar[day][0] for day in dates)
        histories.append(SkuHistory(sku, days, stock))
    return DemandLedger(tuple(histories))
