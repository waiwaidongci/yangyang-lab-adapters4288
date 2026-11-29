"""Online forecasters. A forecast reads only observations already recorded."""

from collections import deque


class CrostonSBA:
    """Smooth positive order sizes and the calendar intervals between them."""

    def __init__(self, alpha: float):
        self.alpha = alpha
        self.demand_size = 0.0
        self.interval = 0.0
        self.elapsed_days = 0

    def observe(self, units: int) -> None:
        self.elapsed_days += 1
        if units == 0:
            return
        if self.interval == 0:
            # The first interval counts from the first tracked day through this order.
            self.demand_size = float(units)
            self.interval = float(self.elapsed_days)
        else:
            self.demand_size += self.alpha * (units - self.demand_size)
            self.interval += self.alpha * (self.elapsed_days - self.interval)
        self.elapsed_days = 0

    def forecast_daily(self) -> float:
        if self.interval == 0:
            return 0.0
        return (1 - self.alpha / 2) * self.demand_size / self.interval


class RollingMean:
    """Naive trailing mean over calendar days, including explicit zeroes."""

    def __init__(self, window_days: int):
        self.recent = deque(maxlen=window_days)
        self.total = 0

    def observe(self, units: int) -> None:
        if len(self.recent) == self.recent.maxlen:
            self.total -= self.recent[0]
        self.recent.append(units)
        self.total += units

    def forecast_daily(self) -> float:
        return self.total / len(self.recent) if self.recent else 0.0
