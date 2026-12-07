"""Wave (Bollinger Awesome Alert) indicator used by the native chart."""

import math


BB_LENGTH = 20
BB_MULTIPLIER = 2.0
USE_EMA_FOR_BB = False
BB_FILTER = False
FAST_EMA_LENGTH = 3
AO_FAST_LENGTH = 5
AO_SLOW_LENGTH = 34
SQUEEZE_LENGTH = 100
SQUEEZE_THRESHOLD = 50.0
SQUEEZE_FILTER = False
ATR_LENGTH = 14


def _validate_period(value, name, minimum=1):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}")


def _validate_number(value, name, minimum=None, maximum=None):
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number")
    try:
        value = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}")
    return value


def _sma(values, length):
    result = [None] * len(values)
    if length < 1:
        return result
    for index in range(length - 1, len(values)):
        window = values[index - length + 1 : index + 1]
        if all(value is not None for value in window):
            result[index] = math.fsum(window) / length
    return result


def _stdev(values, length):
    """Population standard deviation, matching Pine's ``stdev``."""
    result = [None] * len(values)
    for index in range(length - 1, len(values)):
        window = values[index - length + 1 : index + 1]
        mean = math.fsum(window) / length
        result[index] = math.sqrt(
            math.fsum((value - mean) ** 2 for value in window) / length
        )
    return result


def _ema(values, length):
    """EMA seeded with the first value, as in Pine's ``ema``."""
    result = [None] * len(values)
    if not values or length < 1:
        return result

    alpha = 2.0 / (length + 1.0)
    previous = values[0]
    result[0] = previous
    for index, value in enumerate(values[1:], start=1):
        previous += alpha * (value - previous)
        result[index] = previous
    return result


def _rma(values, length):
    """Wilder moving average, seeded by the first full-period SMA."""
    result = [None] * len(values)
    if length < 1 or len(values) < length:
        return result

    previous = math.fsum(values[:length]) / length
    result[length - 1] = previous
    for index in range(length, len(values)):
        previous = ((length - 1) * previous + values[index]) / length
        result[index] = previous
    return result


def _true_range(high, low, previous_close=None):
    high_low = high - low
    if previous_close is None:
        return high_low
    return max(
        high_low,
        abs(high - previous_close),
        abs(low - previous_close),
    )


def _crosses(previous_left, left, previous_right, right, direction):
    if any(value is None for value in (previous_left, left, previous_right, right)):
        return False
    if direction == "up":
        return left > right and previous_left <= previous_right
    return left < right and previous_left >= previous_right


def _ao_directions(ao):
    directions = [None] * len(ao)
    previous = None
    for index, value in enumerate(ao):
        if value is None:
            # Pine's nested ternary takes its false branches for na conditions,
            # so AO is -2 until its slow SMA becomes available.
            directions[index] = -2
            continue
        rising = previous is not None and value > previous
        if value >= 0.0:
            directions[index] = 1 if rising else 2
        else:
            directions[index] = -1 if rising else -2
        previous = value
    return directions


def _candle_time(candle, index):
    """Convert chart timestamps to seconds; fall back to ``time``/``timestamp``."""
    if "timestamp_ms" in candle:
        try:
            value = float(candle["timestamp_ms"]) / 1_000.0
        except (TypeError, ValueError) as exc:
            raise ValueError(f"candle {index}: timestamp_ms must be numeric") from exc
    elif "time" in candle:
        value = _validate_number(candle["time"], f"candle {index} time")
    elif "timestamp" in candle:
        value = _validate_number(candle["timestamp"], f"candle {index} timestamp")
    else:
        value = float(index)
    if not math.isfinite(value):
        raise ValueError(f"candle {index}: timestamp must be finite")
    return value


def calculate_wave(
    candles,
    bb_length=BB_LENGTH,
    bb_multiplier=BB_MULTIPLIER,
    use_ema_for_bb=USE_EMA_FOR_BB,
    bb_filter=BB_FILTER,
    fast_ema_length=FAST_EMA_LENGTH,
    ao_fast_length=AO_FAST_LENGTH,
    ao_slow_length=AO_SLOW_LENGTH,
    squeeze_length=SQUEEZE_LENGTH,
    squeeze_threshold=SQUEEZE_THRESHOLD,
    squeeze_filter=SQUEEZE_FILTER,
):
    """Return candles enriched with Wave bands, squeeze state, and signals.

    Each result preserves its source candle fields and adds ``time`` (seconds),
    ``basis``, ``upper_band``, ``lower_band``, ``fast_ema``, ``squeeze_upper``,
    ``squeeze_lower``, ``squeeze_pct``, ``squeeze_active``, ``buy``, and ``sell``.
    Incomplete lookback windows are represented by ``None``.
    """
    for value, name, minimum in (
        (bb_length, "bb_length", 1),
        (fast_ema_length, "fast_ema_length", 2),
        (ao_fast_length, "ao_fast_length", 1),
        (ao_slow_length, "ao_slow_length", 1),
        (squeeze_length, "squeeze_length", 5),
    ):
        _validate_period(value, name, minimum)
    bb_multiplier = _validate_number(
        bb_multiplier, "bb_multiplier", minimum=0.5, maximum=10.0
    )
    squeeze_threshold = _validate_number(
        squeeze_threshold, "squeeze_threshold", maximum=99.0
    )
    for value, name in (
        (use_ema_for_bb, "use_ema_for_bb"),
        (bb_filter, "bb_filter"),
        (squeeze_filter, "squeeze_filter"),
    ):
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a boolean")

    rows = []
    highs = []
    lows = []
    closes = []
    times = []
    for index, candle in enumerate(candles):
        try:
            high = float(candle["high"])
            low = float(candle["low"])
            close = float(candle["close"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"candle {index}: numeric high, low, and close are required"
            ) from exc
        if (
            not all(math.isfinite(value) for value in (high, low, close))
            or high < low
        ):
            raise ValueError(
                f"candle {index}: high, low, and close must be finite and high >= low"
            )

        rows.append(dict(candle))
        highs.append(high)
        lows.append(low)
        closes.append(close)
        times.append(_candle_time(candle, index))

    if not rows:
        return rows

    hl2 = [(high + low) * 0.5 for high, low in zip(highs, lows)]
    bb_sma = _sma(closes, bb_length)
    bb_ema = _ema(closes, bb_length)
    basis = bb_ema if use_ema_for_bb else bb_sma
    fast_ema = _ema(closes, fast_ema_length)
    deviation = _stdev(closes, bb_length)

    upper_band = [None] * len(rows)
    lower_band = [None] * len(rows)
    spread = [None] * len(rows)
    for index, (center, dev) in enumerate(zip(basis, deviation)):
        if center is None or dev is None:
            continue
        band_width = bb_multiplier * dev
        upper_band[index] = center + band_width
        lower_band[index] = center - band_width
        spread[index] = upper_band[index] - lower_band[index]

    ao_fast = _sma(hl2, ao_fast_length)
    ao_slow = _sma(hl2, ao_slow_length)
    ao = [
        fast - slow if fast is not None and slow is not None else None
        for fast, slow in zip(ao_fast, ao_slow)
    ]
    ao_direction = _ao_directions(ao)

    average_spread = _sma(spread, squeeze_length)
    squeeze_pct = [
        current / average * 100.0
        if current is not None and average is not None and average > 0.0
        else None
        for current, average in zip(spread, average_spread)
    ]

    true_ranges = [
        _true_range(high, low, closes[index - 1] if index > 0 else None)
        for index, (high, low) in enumerate(zip(highs, lows))
    ]
    atr = _rma(true_ranges, ATR_LENGTH)
    squeeze_upper = [
        upper + average_true_range * 0.5
        if upper is not None and average_true_range is not None
        else None
        for upper, average_true_range in zip(upper_band, atr)
    ]
    squeeze_lower = [
        lower - average_true_range * 0.5
        if lower is not None and average_true_range is not None
        else None
        for lower, average_true_range in zip(lower_band, atr)
    ]

    for index, row in enumerate(rows):
        buy = (
            index > 0
            and _crosses(
                fast_ema[index - 1],
                fast_ema[index],
                basis[index - 1],
                basis[index],
                "up",
            )
            and basis[index] is not None
            and closes[index] > basis[index]
            and ao_direction[index] is not None
            and abs(ao_direction[index]) == 1
            and (
                not bb_filter
                or (
                    upper_band[index] is not None
                    and closes[index] < upper_band[index]
                )
            )
            and (
                not squeeze_filter
                or (
                    squeeze_pct[index] is not None
                    and squeeze_pct[index] > squeeze_threshold
                )
            )
        )
        sell = (
            index > 0
            and _crosses(
                fast_ema[index - 1],
                fast_ema[index],
                basis[index - 1],
                basis[index],
                "down",
            )
            and basis[index] is not None
            and closes[index] < basis[index]
            and ao_direction[index] is not None
            and abs(ao_direction[index]) == 2
            and (
                not bb_filter
                or (
                    lower_band[index] is not None
                    and closes[index] > lower_band[index]
                )
            )
            and (
                not squeeze_filter
                or (
                    squeeze_pct[index] is not None
                    and squeeze_pct[index] > squeeze_threshold
                )
            )
        )
        row.update(
            {
                "time": times[index],
                "basis": basis[index],
                "upper_band": upper_band[index],
                "lower_band": lower_band[index],
                "fast_ema": fast_ema[index],
                "squeeze_upper": squeeze_upper[index],
                "squeeze_lower": squeeze_lower[index],
                "squeeze_pct": squeeze_pct[index],
                "squeeze_active": (
                    squeeze_pct[index] is not None
                    and squeeze_pct[index] > squeeze_threshold
                ),
                "buy": bool(buy),
                "sell": bool(sell),
            }
        )
    return rows
