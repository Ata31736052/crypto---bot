import pandas as pd

import main


def test_bottom_hunter_can_form_from_1h_without_30m(monkeypatch):
    rows = []
    for i in range(80):
        rows.append({
            "close": 99.5 if i < 79 else 100.0,
            "open": 99.0,
            "high": 105.0,
            "low": 98.0,
            "rsi": 30.0 if i == 78 else (32.0 if i == 79 else 29.0),
            "ema21": 99.0,
            "adx": 22.0,
            "atr_percent": 1.0,
            "macd": 0.2,
            "macd_signal": 0.1,
            "macd_hist": 0.2 if i == 79 else 0.1,
            "volume_ratio": 1.2,
            "plus_di": 24.0,
            "minus_di": 18.0,
            "open_time": i,
        })
    df_1h = pd.DataFrame(rows)
    monkeypatch.setattr(
        main,
        "analyze_divergence",
        lambda _df: {"bullish_rsi": False, "bullish_macd": False},
    )

    signal = main.score_bottom_hunter(
        df_1h=df_1h,
        df_30m=None,
        btc_regime={"combined": "NEUTRAL"},
        mtf_context={},
    )

    assert signal is not None
    assert signal["signal_mode"] == "BOTTOM_HUNTER"
    assert signal["signal"] == "BUY"
    assert main.PRO_BOTTOM_MIN_SCORE == 90
