"""Monte Carlo outlook by bootstrapping historical months."""
from dataclasses import dataclass

import numpy as np

PERCENTILES = (10, 50, 90)


@dataclass
class Scenario:
    weights: np.ndarray
    annual_fee: float


def draw_months(history_months: int, simulations: int, horizon_months: int, seed: int) -> np.ndarray:
    """Historical month drawn for every path and month."""
    return np.random.default_rng(seed).integers(0, history_months, size=(simulations, horizon_months))


def simulate(start_value: float, returns: np.ndarray, scenario: Scenario, draws: np.ndarray) -> np.ndarray:
    """10th, 50th and 90th percentile of the value for every month."""
    monthly = returns @ scenario.weights - scenario.annual_fee / 12
    growth = np.cumprod(1 + monthly[draws], axis=1)
    values = start_value * growth
    bands = np.percentile(values, PERCENTILES, axis=0).T
    return np.vstack([np.full((1, len(PERCENTILES)), start_value), bands])
