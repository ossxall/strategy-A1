import math
import random
import unittest
from pathlib import Path

from indicators.wave import calculate_wave


class WaveIndicatorTests(unittest.TestCase):
    def test_default_bands_and_squeeze_follow_pine_warmups(self):
        candles = [
            {"timestamp_ms": index * 60_000, "high": price, "low": price, "close": price}
            for index, price in enumerate(100.0 + index for index in range(130))
        ]

        rows = calculate_wave(candles)

        self.assertEqual(len(rows), len(candles))
        self.assertEqual(rows[18]["basis"], None)
        self.assertEqual(rows[19]["basis"], 109.5)
        expected_deviation = math.sqrt(33.25)
        self.assertAlmostEqual(
            rows[19]["upper_band"], 109.5 + 2.0 * expected_deviation
        )
        self.assertAlmostEqual(
            rows[19]["lower_band"], 109.5 - 2.0 * expected_deviation
        )
        self.assertAlmostEqual(rows[19]["fast_ema"], 118.0, delta=1e-5)
        self.assertIsNone(rows[117]["squeeze_pct"])
        self.assertIsNotNone(rows[118]["squeeze_pct"])
        self.assertIsNotNone(rows[19]["squeeze_upper"])
        self.assertEqual(rows[19]["time"], 1_140.0)

    def test_buy_and_sell_require_crosses_and_awesome_direction(self):
        candles = flat_price_candles((10.0, 10.0, 12.0, 10.0))

        rows = calculate_wave(
            candles,
            bb_length=2,
            fast_ema_length=2,
            ao_fast_length=1,
            ao_slow_length=2,
            squeeze_length=5,
        )

        self.assertFalse(any(row["buy"] or row["sell"] for row in rows[:2]))
        self.assertTrue(rows[2]["buy"])
        self.assertTrue(rows[3]["sell"])

    def test_sell_matches_pine_while_awesome_is_not_warmed_up(self):
        prices = tuple(100.0 + index for index in range(20)) + (90.0,)
        rows = calculate_wave(flat_price_candles(prices))

        # Pine's nested AO ternary resolves na comparisons through its false
        # branches, yielding AO == -2 before the slow SMA has warmed up.
        self.assertTrue(rows[20]["sell"])

    def test_optional_band_filter_rejects_close_outside_outer_band(self):
        rows = calculate_wave(
            flat_price_candles((10.0, 10.0, 12.0, 10.0)),
            bb_length=2,
            bb_multiplier=0.5,
            bb_filter=True,
            fast_ema_length=2,
            ao_fast_length=1,
            ao_slow_length=2,
            squeeze_length=5,
        )

        self.assertFalse(rows[2]["buy"])

    def test_preserves_candle_fields_and_empty_input(self):
        candles = [{"time": 12.5, "high": 11, "low": 9, "close": 10, "tag": "x"}]
        rows = calculate_wave(candles)

        self.assertEqual(rows[0]["tag"], "x")
        self.assertEqual(rows[0]["time"], 12.5)
        self.assertEqual(calculate_wave([]), [])

    def test_rejects_invalid_periods_and_candles(self):
        for period in (True, 0, 2.5):
            with self.subTest(period=period), self.assertRaises(ValueError):
                calculate_wave([], bb_length=period)
        for config in (
            {"fast_ema_length": 1},
            {"squeeze_length": 4},
            {"squeeze_threshold": 100},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                calculate_wave([], **config)

        invalid_candles = [
            {"high": math.inf, "low": 1.0, "close": 1.0},
            {"high": 1.0, "low": 2.0, "close": 1.5},
            {"high": 2.0, "low": 1.0},
        ]
        for candle in invalid_candles:
            with self.subTest(candle=candle), self.assertRaises(ValueError):
                calculate_wave([candle])

    def test_generated_ohlc_matches_independent_pine_reference(self):
        pine_source = Path(__file__).with_name("wave.pine").read_text()
        for formula in PINE_FORMULAS:
            with self.subTest(formula=formula):
                self.assertIn(formula, pine_source)

        configs = [
            {
                "bb_length": 20,
                "bb_multiplier": 2.0,
                "use_ema_for_bb": False,
                "bb_filter": False,
                "fast_ema_length": 3,
                "ao_fast_length": 5,
                "ao_slow_length": 34,
                "squeeze_length": 100,
                "squeeze_threshold": 50,
                "squeeze_filter": False,
            },
            {
                "bb_length": 17,
                "bb_multiplier": 1.5,
                "use_ema_for_bb": True,
                "bb_filter": True,
                "fast_ema_length": 4,
                "ao_fast_length": 7,
                "ao_slow_length": 21,
                "squeeze_length": 25,
                "squeeze_threshold": 55,
                "squeeze_filter": True,
            },
            {
                "bb_length": 8,
                "bb_multiplier": 3.25,
                "use_ema_for_bb": False,
                "bb_filter": True,
                "fast_ema_length": 2,
                "ao_fast_length": 3,
                "ao_slow_length": 13,
                "squeeze_length": 5,
                "squeeze_threshold": 95,
                "squeeze_filter": True,
            },
        ]

        buy_count = 0
        sell_count = 0
        for seed in (0x12345678, 0xA5A52020, 0xDEADBEEF):
            candles = generated_ohlc(seed, 720)
            for config_index, config in enumerate(configs):
                with self.subTest(seed=seed, config=config_index):
                    actual = calculate_wave(candles, **config)
                    expected = pine_reference(candles, config)
                    self.assertEqual(len(actual), len(expected))

                    for index, (actual_row, expected_row) in enumerate(
                        zip(actual, expected)
                    ):
                        self.assertEqual(
                            actual_row["time"],
                            expected_row["time"],
                            f"time differs at bar {index}",
                        )
                        for field in FLOAT_FIELDS:
                            assert_optional_float_close(
                                self,
                                field,
                                index,
                                actual_row[field],
                                expected_row[field],
                            )
                        for field in BOOL_FIELDS:
                            self.assertEqual(
                                actual_row[field],
                                expected_row[field],
                                f"{field} differs at bar {index}",
                            )
                    buy_count += sum(row["buy"] for row in actual)
                    sell_count += sum(row["sell"] for row in actual)

        self.assertGreater(buy_count, 0, "generated data should exercise Buy")
        self.assertGreater(sell_count, 0, "generated data should exercise Sell")


def flat_price_candles(prices):
    return [
        {"high": price, "low": price, "close": price}
        for price in prices
    ]


FLOAT_FIELDS = (
    "basis",
    "upper_band",
    "lower_band",
    "fast_ema",
    "squeeze_upper",
    "squeeze_lower",
    "squeeze_pct",
)
BOOL_FIELDS = ("squeeze_active", "buy", "sell")
PINE_FORMULAS = (
    "bb_source = input(close, title=\"Bollinger Source\")",
    "fast_ma_len = input(3, title=\"Fast EMA length\", minval=2)",
    "sqz_length = input(100, \"BB Relative Squeeze Length\", minval=5)",
    "sqz_threshold = input(50, \"BB Squeeze Threshold %\", maxval=99, step=5)",
    "bb_basis = bb_use_ema ? ema_1 : sma_1",
    "bb_dev = bb_mult * dev",
    "dev = stdev(bb_source, bb_length)",
    "bb_upper = bb_basis + bb_dev",
    "bb_lower = bb_basis - bb_dev",
    "xSMA1_hl2 = sma(hl2, nLengthFast)",
    "xSMA2_hl2 = sma(hl2, nLengthSlow)",
    "xSMA1_SMA2 = xSMA1_hl2 - xSMA2_hl2",
    "AO = xSMA1_SMA2 >= 0 ? xSMA1_SMA2 > xSMA1_SMA2[1] ? 1 : 2 :",
    "spread = bb_upper - bb_lower",
    "avgspread = sma(spread, sqz_length)",
    "bb_squeeze = spread / avgspread * 100",
    "bb_offset = atr(14) * 0.5",
    "bb_sqz_upper = bb_upper + bb_offset",
    "bb_sqz_lower = bb_lower - bb_offset",
    "crossunder(fast_ma, bb_basis)",
    "crossover(fast_ma, bb_basis)",
    "close < bb_basis and abs(AO) == 2",
    "close > bb_basis and abs(AO) == 1",
    "not bb_filter or close > bb_lower",
    "not bb_filter or close < bb_upper",
    "not sqz_filter or bb_squeeze > sqz_threshold",
)
FLOAT_TOLERANCE = 2e-10


def assert_optional_float_close(test_case, field, index, actual, expected):
    if actual is None or expected is None:
        test_case.assertIs(
            actual,
            expected,
            f"{field} warmup differs at bar {index}: {actual!r} != {expected!r}",
        )
        return
    tolerance = FLOAT_TOLERANCE * max(abs(expected), 1.0)
    test_case.assertLessEqual(
        abs(actual - expected),
        tolerance,
        f"{field} differs at bar {index}: {actual:.16g} != {expected:.16g}",
    )


def pine_reference(candles, config):
    """Direct-window reference for the formulas and conditions in wave.pine."""
    closes = [float(candle["close"]) for candle in candles]
    highs = [float(candle["high"]) for candle in candles]
    lows = [float(candle["low"]) for candle in candles]
    hl2 = [(high + low) * 0.5 for high, low in zip(highs, lows)]

    bb_sma = pine_sma(closes, config["bb_length"])
    bb_ema = pine_ema(closes, config["bb_length"])
    basis = bb_ema if config["use_ema_for_bb"] else bb_sma
    fast_ema = pine_ema(closes, config["fast_ema_length"])
    deviation = pine_stdev(closes, config["bb_length"])

    upper_band = [
        None if center is None or dev is None
        else center + config["bb_multiplier"] * dev
        for center, dev in zip(basis, deviation)
    ]
    lower_band = [
        None if center is None or dev is None
        else center - config["bb_multiplier"] * dev
        for center, dev in zip(basis, deviation)
    ]
    spread = [
        None if upper is None or lower is None else upper - lower
        for upper, lower in zip(upper_band, lower_band)
    ]
    average_spread = pine_sma(spread, config["squeeze_length"])
    squeeze_pct = [
        current / average * 100.0
        if current is not None and average is not None and average > 0.0
        else None
        for current, average in zip(spread, average_spread)
    ]

    ao_fast = pine_sma(hl2, config["ao_fast_length"])
    ao_slow = pine_sma(hl2, config["ao_slow_length"])
    ao = [
        fast - slow if fast is not None and slow is not None else None
        for fast, slow in zip(ao_fast, ao_slow)
    ]
    ao_direction = pine_ao_direction(ao)

    true_range = []
    for index, (high, low) in enumerate(zip(highs, lows)):
        high_low = high - low
        if index == 0:
            true_range.append(high_low)
        else:
            previous_close = closes[index - 1]
            true_range.append(
                max(
                    high_low,
                    abs(high - previous_close),
                    abs(low - previous_close),
                )
            )
    atr = pine_rma(true_range, 14)

    rows = []
    for index, candle in enumerate(candles):
        close = closes[index]
        squeeze_active = (
            squeeze_pct[index] is not None
            and squeeze_pct[index] > config["squeeze_threshold"]
        )
        buy = (
            index > 0
            and pine_crosses_up(
                fast_ema[index - 1],
                fast_ema[index],
                basis[index - 1],
                basis[index],
            )
            and basis[index] is not None
            and close > basis[index]
            and ao_direction[index] is not None
            and abs(ao_direction[index]) == 1
            and (
                not config["bb_filter"]
                or (
                    upper_band[index] is not None
                    and close < upper_band[index]
                )
            )
            and (
                not config["squeeze_filter"]
                or (
                    squeeze_pct[index] is not None
                    and squeeze_pct[index] > config["squeeze_threshold"]
                )
            )
        )
        sell = (
            index > 0
            and pine_crosses_down(
                fast_ema[index - 1],
                fast_ema[index],
                basis[index - 1],
                basis[index],
            )
            and basis[index] is not None
            and close < basis[index]
            and ao_direction[index] is not None
            and abs(ao_direction[index]) == 2
            and (
                not config["bb_filter"]
                or (
                    lower_band[index] is not None
                    and close > lower_band[index]
                )
            )
            and (
                not config["squeeze_filter"]
                or (
                    squeeze_pct[index] is not None
                    and squeeze_pct[index] > config["squeeze_threshold"]
                )
            )
        )
        rows.append(
            {
                "time": candle.get(
                    "timestamp_ms",
                    candle.get("time", candle.get("timestamp", index)),
                )
                / (1_000.0 if "timestamp_ms" in candle else 1.0),
                "basis": basis[index],
                "upper_band": upper_band[index],
                "lower_band": lower_band[index],
                "fast_ema": fast_ema[index],
                "squeeze_upper": (
                    upper_band[index] + atr[index] * 0.5
                    if upper_band[index] is not None and atr[index] is not None
                    else None
                ),
                "squeeze_lower": (
                    lower_band[index] - atr[index] * 0.5
                    if lower_band[index] is not None and atr[index] is not None
                    else None
                ),
                "squeeze_pct": squeeze_pct[index],
                "squeeze_active": squeeze_active,
                "buy": bool(buy),
                "sell": bool(sell),
            }
        )
    return rows


def pine_sma(values, length):
    """SMA using Pine's last `length` non-na samples, via direct scans."""
    result = [None] * len(values)
    for index in range(len(values)):
        samples = [
            value
            for value in reversed(values[: index + 1])
            if value is not None
        ][:length]
        if len(samples) == length:
            result[index] = math.fsum(samples) / length
    return result


def pine_stdev(values, length):
    """Biased/population standard deviation used by Pine's stdev()."""
    result = [None] * len(values)
    for index in range(len(values)):
        samples = [
            value
            for value in reversed(values[: index + 1])
            if value is not None
        ][:length]
        if len(samples) == length:
            mean = math.fsum(samples) / length
            result[index] = math.sqrt(
                math.fsum((value - mean) ** 2 for value in samples) / length
            )
    return result


def pine_ema(values, length):
    """EMA seeded from the first non-na source value, as in Pine."""
    result = [None] * len(values)
    alpha = 2.0 / (length + 1.0)
    previous = None
    for index, value in enumerate(values):
        if value is not None:
            previous = (
                value
                if previous is None
                else alpha * value + (1.0 - alpha) * previous
            )
            result[index] = previous
    return result


def pine_rma(values, length):
    """Wilder RMA seeded with the first full-period SMA."""
    result = [None] * len(values)
    seed = []
    previous = None
    for index, value in enumerate(values):
        if value is None:
            continue
        if previous is None:
            seed.append(value)
            if len(seed) == length:
                previous = math.fsum(seed) / length
                result[index] = previous
        else:
            previous = ((length - 1) * previous + value) / length
            result[index] = previous
    return result


def pine_ao_direction(ao):
    result = [None] * len(ao)
    previous = None
    for index, value in enumerate(ao):
        if value is None:
            result[index] = -2
            continue
        rising = previous is not None and value > previous
        if value >= 0.0:
            result[index] = 1 if rising else 2
        else:
            result[index] = -1 if rising else -2
        previous = value
    return result


def pine_crosses_up(previous_left, left, previous_right, right):
    return (
        None not in (previous_left, left, previous_right, right)
        and left > right
        and previous_left <= previous_right
    )


def pine_crosses_down(previous_left, left, previous_right, right):
    return (
        None not in (previous_left, left, previous_right, right)
        and left < right
        and previous_left >= previous_right
    )


def generated_ohlc(seed, count):
    rng = random.Random(seed)
    close = 100.0 + seed % 37
    candles = []
    for index in range(count):
        drift = (0.28, -0.31, 0.08, -0.04)[(index // 72 + seed % 4) % 4]
        noise = (rng.random() - 0.5) * 1.3
        close = max(
            5.0,
            close + drift + noise + math.sin(index * 0.17) * 0.12,
        )
        high = close + rng.random() * 1.4 + 0.05
        low = close - rng.random() * 1.4 - 0.05
        candles.append(
            {
                "timestamp_ms": index * 60_000,
                "high": high,
                "low": low,
                "close": close,
            }
        )
    return candles


if __name__ == "__main__":
    unittest.main()
