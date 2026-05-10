"""
Technical indicators.

Per the simplified spec for this bot:
  - No previous-candle confirmation.
  - No requirement that the current candle has closed.
  - Just: is the live price above the current 1H upper band?

The current upper band is computed from the last 20 *closed* (or
currently-forming) hourly closes returned by Coinglass. The breakout test
compares the live price (from `coins-markets`) against that band level.
"""

from __future__ import annotations

import pandas as pd


def bollinger_bands(
    close: pd.Series,
    length: int = 20,
    std_mult: float = 2.0,
) -> pd.DataFrame:
    """Standard Bollinger Bands.

    Uses population std (ddof=0) to match TradingView's `stdev()` /
    TA-Lib's STDDEV. Don't switch to ddof=1 unless you also re-tune
    `std_mult`.
    """
    middle = close.rolling(window=length, min_periods=length).mean()
    std = close.rolling(window=length, min_periods=length).std(ddof=0)
    upper = middle + std_mult * std
    lower = middle - std_mult * std
    return pd.DataFrame({"middle": middle, "upper": upper, "lower": lower})


def is_above_upper_band(
    close_series: pd.Series,
    current_price: float,
    length: int = 20,
    std_mult: float = 2.0,
) -> dict | None:
    """Return breakout details if `current_price` > current upper band, else None.

    Returns a dict with keys: price, upper, middle, lower.
    """
    if len(close_series) < length:
        return None

    bb = bollinger_bands(close_series, length=length, std_mult=std_mult)
    upper = bb["upper"].iloc[-1]
    middle = bb["middle"].iloc[-1]
    lower = bb["lower"].iloc[-1]

    if pd.isna(upper):
        return None

    if current_price > float(upper):
        return {
            "price": float(current_price),
            "upper": float(upper),
            "middle": float(middle),
            "lower": float(lower),
        }
    return None
