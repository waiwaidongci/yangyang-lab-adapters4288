"""Calibrate the demand upper bound that decides how much stock must stay home.

Idle adapters may only be transferred to another school after the home school
keeps enough for its course weeks. For every SKU we:

1. Roll a course-week window (``course_week_days`` calendar days) over the
   ledger. A window is usable only when every day in it was on the shelf;
   windows touching a shelf-removal day are dropped -- those days are missing
   measurements, never zero demand.
2. Anchor each surviving window on a day that actually recorded a course
   (positive demand) so the rollback covers course weeks instead of long
   holiday stretches.
3. Fit the Croston SBA forecaster purely on the observed days before each
   window and predict the window total.
4. Collect actual minus predicted residuals and take a nearest-rank quantile.
   The upper bound is the window forecast plus that safety allowance, rounded
   up and floored at zero.
"""

from dataclasses import asdict, dataclass
from decimal import Decimal
from math import ceil

from .fitting import CrostonSBA
from .records import DemandLedger, SkuHistory, parse_rows
from .spec import resolve_options


@dataclass(frozen=True, slots=True)
class CourseWeekWindow:
    start_date: str
    end_date: str
    actual: int
    predicted: float
    residual: float
    observed_train_days: int


@dataclass(frozen=True, slots=True)
class SkuUpperBound:
    sku: str
    as_of_date: str
    upper_bound: int
    forecast_course_week: float
    error_allowance: int
    quantile: float
    window_days: int
    windows_used: int
    missing_days: int
    windows: tuple[CourseWeekWindow, ...]


def _nearest_rank_quantile(values: list[float], level: float) -> float:
    ordered = sorted(values)
    rank = ceil(Decimal(str(level)) * len(ordered))
    return ordered[rank - 1]


def calibrate_sku(history: SkuHistory, options: dict) -> SkuUpperBound:
    """Roll course-week windows for one SKU and return its transfer ceiling."""
    window_days = options["course_week_days"]
    alpha = options["alpha"]
    days = history.days
    missing_days = sum(day.missing for day in days)

    windows: list[CourseWeekWindow] = []
    for start in range(0, len(days) - window_days + 1):
        window = days[start:start + window_days]
        if any(day.missing for day in window):
            # Shelf-removal days are missing measurements: skip the whole window.
            continue
        if not any(day.units > 0 for day in window):
            # A window without a single course cannot represent a course week.
            continue

        model = CrostonSBA(alpha)
        train_days = 0
        for day in days[:start]:
            if not day.missing:
                model.observe(day.units)
                train_days += 1

        predicted = model.forecast_daily() * window_days
        actual = sum(day.units for day in window)
        windows.append(CourseWeekWindow(
            start_date=window[0].date.isoformat(),
            end_date=window[-1].date.isoformat(),
            actual=actual,
            predicted=predicted,
            residual=actual - predicted,
            observed_train_days=train_days,
        ))

    residuals = [window.residual for window in windows]
    quantile_level = options["upper_quantile"]
    final_model = CrostonSBA(alpha)
    for day in days:
        if not day.missing:
            final_model.observe(day.units)
    forecast = final_model.forecast_daily() * window_days

    if not windows:
        # Never observed a course week (e.g. a fully idle adapter): nothing has
        # ever been consumed, so no retained stock is required. The empty window
        # count makes this fallback explicit instead of hiding it.
        return SkuUpperBound(
            sku=history.sku,
            as_of_date=days[-1].date.isoformat(),
            upper_bound=0,
            forecast_course_week=forecast,
            error_allowance=0,
            quantile=quantile_level,
            window_days=window_days,
            windows_used=0,
            missing_days=missing_days,
            windows=(),
        )

    allowance = max(0, ceil(_nearest_rank_quantile(residuals, quantile_level)))
    upper_bound = max(0, ceil(forecast) + allowance)

    return SkuUpperBound(
        sku=history.sku,
        as_of_date=days[-1].date.isoformat(),
        upper_bound=upper_bound,
        forecast_course_week=forecast,
        error_allowance=allowance,
        quantile=quantile_level,
        window_days=window_days,
        windows_used=len(windows),
        missing_days=missing_days,
        windows=tuple(windows),
    )


def calibrate_bounds(rows: DemandLedger | list[dict[str, str]], options: dict | None = None) -> dict:
    """Return the per-SKU retained-stock upper bound for the whole ledger."""
    resolved = resolve_options(options or {})
    ledger = rows if isinstance(rows, DemandLedger) else parse_rows(rows)
    if not ledger.histories:
        raise ValueError("需求台账至少需要一个 SKU。")

    results = [calibrate_sku(history, resolved) for history in ledger.histories]
    return {
        "options": {
            "alpha": resolved["alpha"],
            "course_week_days": resolved["course_week_days"],
            "upper_quantile": resolved["upper_quantile"],
        },
        "bounds": [
            {
                "sku": result.sku,
                "as_of_date": result.as_of_date,
                "upper_bound": result.upper_bound,
                "forecast_course_week": result.forecast_course_week,
                "error_allowance": result.error_allowance,
                "quantile": result.quantile,
                "window_days": result.window_days,
                "windows_used": result.windows_used,
                "missing_days": result.missing_days,
                "windows": [asdict(window) for window in result.windows],
            }
            for result in results
        ],
    }
