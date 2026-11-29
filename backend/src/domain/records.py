"""Parse daily requested units, including unmet demand, and closing stock snapshots.

Each SKU needs a contiguous calendar with an explicit 0 for a confirmed no-order
day. The three stock cells can be blank on older days and are required together
on the final day. That snapshot describes stock after the day closes.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from .spec import COLUMNS, MAX_UNITS

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_COUNT = re.compile(r"[0-9]+")
_COLUMN_SET = frozenset(COLUMNS)
_STOCK_COLUMNS = ("on_hand", "on_order", "backorders")


@dataclass(frozen=True, slots=True)
class DailyDemand:
    date: date
    units: int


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


def parse_rows(raw_rows: list[dict[str, str]]) -> DemandLedger:
    """Accept unordered CSV records and return immutable, chronological SKU histories."""
    if not isinstance(raw_rows, list) or not raw_rows:
        raise ValueError("需求台账至少需要一行。")

    calendars: dict[str, dict[date, tuple[int, StockSnapshot | None]]] = defaultdict(dict)
    for line, raw in enumerate(raw_rows, start=2):
        if not isinstance(raw, dict) or raw.keys() != _COLUMN_SET:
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

        demand = _units(demand_text, "demand", line)
        stock_cells = [raw[key].strip() for key in _STOCK_COLUMNS]
        stock = None
        if any(stock_cells):
            stock = StockSnapshot(*(
                _units(cell, key, line) for key, cell in zip(_STOCK_COLUMNS, stock_cells)
            ))
        calendars[sku][day] = (demand, stock)

    histories = []
    for sku, calendar in sorted(calendars.items()):
        dates = sorted(calendar)
        for previous, current in zip(dates, dates[1:]):
            if (current - previous).days != 1:
                raise ValueError(f"{sku} 在 {previous} 与 {current} 之间有缺失日期，确认零需求后请逐日填 0。")
        latest = dates[-1]
        stock = calendar[latest][1]
        if stock is None:
            raise ValueError(f"{sku} 须在最新日期 {latest} 填写现货、在途和欠交库存。")
        days = tuple(DailyDemand(day, calendar[day][0]) for day in dates)
        histories.append(SkuHistory(sku, days, stock))
    return DemandLedger(tuple(histories))
