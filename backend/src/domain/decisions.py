"""Translate the model rate and lead-time errors into a stock decision."""

from decimal import Decimal
from math import ceil

from .records import SkuHistory


def stock_decision(history: SkuHistory, daily_rate: float, errors: list[float], options: dict) -> dict:
    """Use the nearest-rank quantile of actual minus predicted lead-time units."""
    if not errors:
        raise ValueError(
            f"{history.sku} 的留出期没有全程在架的回测窗口，无法校准安全库存，请缩短留出期或补全在架记录。"
        )
    lead_time = options["lead_time_days"]
    review_period = options["review_period_days"]
    rank = ceil(Decimal(str(options["service_level"])) * len(errors))
    safety_stock = max(0, ceil(sorted(errors)[rank - 1]))
    lead_demand = daily_rate * lead_time
    reorder_point = ceil(lead_demand) + safety_stock
    target_stock = ceil(daily_rate * (lead_time + review_period)) + safety_stock

    stock = history.stock
    inventory_position = stock.on_hand + stock.on_order - stock.backorders
    order_quantity = max(0, target_stock - inventory_position) if inventory_position <= reorder_point else 0
    return {
        "sku": history.sku,
        "as_of_date": history.days[-1].date.isoformat(),
        "on_hand": stock.on_hand,
        "on_order": stock.on_order,
        "backorders": stock.backorders,
        "inventory_position": inventory_position,
        "forecast_daily": daily_rate,
        "forecast_lead_time": lead_demand,
        "safety_stock": safety_stock,
        "reorder_point": reorder_point,
        "target_stock": target_stock,
        "order_quantity": order_quantity,
        "decision": "reorder" if order_quantity else "hold",
    }
