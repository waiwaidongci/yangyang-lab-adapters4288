"""Run lead-time holdouts and produce JSON-native replenishment outputs."""

from math import sqrt
from statistics import fmean

from .decisions import stock_decision
from .fitting import CrostonSBA, RollingMean
from .records import DemandLedger, SkuHistory, parse_rows
from .spec import BASELINE, DIRECTION, METHOD, TITLE, resolve_options


def _score(folds: list[dict]) -> dict:
    if not folds:
        return {"holdout_windows": 0}
    scores = {"holdout_windows": len(folds)}
    for method in ("croston_sba", "rolling_mean"):
        errors = [fold[method] - fold["actual"] for fold in folds]
        scores[f"{method}_mae"] = fmean(map(abs, errors))
        scores[f"{method}_rmse"] = sqrt(fmean(error ** 2 for error in errors))
        scores[f"{method}_bias"] = fmean(errors)
    return scores


def _rolling_origin(history: SkuHistory, options: dict) -> tuple[list[dict], float]:
    days = history.days
    holdout_days = options["holdout_days"]
    baseline_window = options["baseline_window_days"]
    lead_time = options["lead_time_days"]
    observed_count = sum(not day.missing for day in days)
    train_days = len(days) - holdout_days
    if observed_count < baseline_window:
        raise ValueError(
            f"{history.sku} 有 {observed_count} 个在架观测日，至少需要 {baseline_window} 天"
            f"才能支撑完整的 {baseline_window} 天基线窗口（撤架缺测日不计入）。"
        )
    if train_days < baseline_window:
        raise ValueError(
            f"{history.sku} 有 {len(days)} 天记录，至少需要 {holdout_days + baseline_window} 天"
            f"才能保留 {holdout_days} 天留出期和完整的 {baseline_window} 天基线窗口。"
        )

    model = CrostonSBA(options["alpha"])
    baseline = RollingMean(baseline_window)
    folds = []
    for index, day in enumerate(days):
        target_end = index + lead_time
        target_window = days[index:target_end]
        window_observed = len(target_window) == lead_time and all(
            not target.missing for target in target_window
        )
        if train_days <= index and target_end <= len(days) and window_observed:
            folds.append({
                "origin_date": days[index - 1].date.isoformat(),
                "target_start_date": day.date.isoformat(),
                "target_end_date": days[target_end - 1].date.isoformat(),
                "actual": sum(target.units for target in target_window),
                "croston_sba": model.forecast_daily() * lead_time,
                "rolling_mean": baseline.forecast_daily() * lead_time,
            })
        # A shelf-removal day is a missing measurement: neither forecaster sees it,
        # so it can never flatten a short mean or fabricate a zero-demand interval.
        if not day.missing:
            model.observe(day.units)
            baseline.observe(day.units)
    return folds, model.forecast_daily()


def analyze(rows: DemandLedger | list[dict[str, str]], options: dict) -> dict:
    """Compare forecasts per SKU and use the final SBA rate for replenishment."""
    resolved = resolve_options(options)
    ledger = rows if isinstance(rows, DemandLedger) else parse_rows(rows)
    if not ledger.histories:
        raise ValueError("需求台账至少需要一个 SKU。")

    items = []
    all_folds = []
    sku_results = []
    for history in ledger.histories:
        folds, final_rate = _rolling_origin(history, resolved)
        residuals = [fold["actual"] - fold["croston_sba"] for fold in folds]
        items.append(stock_decision(history, final_rate, residuals, resolved))
        all_folds.extend(folds)
        sku_results.append({
            "sku": history.sku,
            "first_date": history.days[0].date.isoformat(),
            "holdout_start_date": folds[0]["target_start_date"] if folds else None,
            "holdout_end_date": history.days[-1].date.isoformat(),
            "history_days": len(history.days),
            "zero_demand_days": sum(not day.missing and day.units == 0 for day in history.days),
            "missing_days": sum(day.missing for day in history.days),
            "metrics": _score(folds),
            "folds": folds,
        })

    return {
        "metrics": {"sku_count": len(items), **_score(all_folds)},
        "items": items,
        "details": {
            "title": TITLE,
            "direction": DIRECTION,
            "method": METHOD,
            "baseline": BASELINE,
            "options": resolved,
            "forecast_basis": (
                "SBA 仅在有需求时更新平滑需求量与间隔，日预测为 (1 − α/2) × 平滑需求量 ÷ 平滑间隔。"
                "基线取最近窗口内含零需求日的平均值，两种方法均用日预测乘到货提前期。"
                "撤架缺测日不喂给任何预测器，也不占滚动窗口的天位。"
            ),
            "holdout": "各 SKU 独立留出最后一段日历日。每天滚动一次，仅评估目标窗口全部落在留出期且全程在架的预测。",
            "metrics_basis": "以提前期累计件数计算 MAE、RMSE 和偏差。偏差为预测减实际。汇总按预测窗口等权，相邻窗口可重叠。",
            "stock_policy": (
                "安全库存取留出期各窗的实际减预测残差的经验分位数，向上取整且最低为 0。"
                "补货点覆盖到货提前期，目标库存另覆盖复核周期，两者均将预测件数向上取整后加安全库存。"
                "库存位置为现货加在途减欠交，达到或低于补货点时补到目标库存。撤架缺测日不参与回测与校准。"
            ),
            "skus": sku_results,
        },
    }
