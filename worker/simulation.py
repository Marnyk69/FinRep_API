"""Monte Carlo outlook of a portfolio described by weights of index series.

Each simulated month draws one historical month and applies the returns of
all series from that month together, so their co-movement is kept
(bootstrap of history). The weights are held for the whole horizon (monthly
rebalancing). Every scenario uses the same draws, so the difference between
two scenarios comes from their composition, not from chance.
"""
from dataclasses import dataclass

import numpy as np

PERCENTILES = (10, 50, 90)


@dataclass
class Scenario:
    weights: np.ndarray      # weight of each series, in the order of the return columns; sums to 1
    annual_fee: float        # yearly cost deducted every month, 0.012 = 1.2 % a year


def draw_months(history_months: int, simulations: int, horizon_months: int, seed: int) -> np.ndarray:
    """Indices of the historical months used by every path and month."""
    return np.random.default_rng(seed).integers(0, history_months, size=(simulations, horizon_months))


def simulate(start_value: float, returns: np.ndarray, scenario: Scenario, draws: np.ndarray) -> np.ndarray:
    """Return an array [horizon + 1, 3] with the 10th, 50th and 90th percentile
    of the portfolio value; row 0 is the starting value.

    returns: [history months, series] monthly returns of the index series
    draws:   [simulations, horizon] from draw_months()
    """
    monthly = returns @ scenario.weights - scenario.annual_fee / 12   # portfolio, per historical month
    growth = np.cumprod(1 + monthly[draws], axis=1)                  # [simulations, horizon]
    values = start_value * growth
    bands = np.percentile(values, PERCENTILES, axis=0).T             # [horizon, 3]
    return np.vstack([np.full((1, len(PERCENTILES)), start_value), bands])
