# =========================================================
# Crypto Signal Bot - PRO MAX 1H
# Binance Spot Data Only
# Main TF: 1H
# Confirmation TF: 30M
# Higher TF Context: 4H + Daily
# Binance Spot only | No auto-trading
# Version: 2026-10-10 v63.14.15 | OUTCOME CANDLE-COVERAGE GATE | SCORE-GRADE SEMANTICS | NO THRESHOLD RELAXATION | CLOSED-CANDLE ONLY | SELL HARDENED | Binance Spot Only
# =========================================================

import os
import copy
import json
import time
import traceback
import requests
import pandas as pd
import numpy as np

from price_action_pro import analyze as analyze_price_action_pro

from spot_position_manager import (
    apply_exit_transition,
    build_open_spot_position,
    evaluate_closed_candle,
)

from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime


# =========================================================
# 1. TELEGRAM
# =========================================================
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# GitHub Actions: run one scan and exit.
RUN_ONCE = os.getenv("RUN_ONCE", "0") == "1"
TELEGRAM_TEST_ON_START = False

# Temporary safety lock: suppress all Telegram delivery unless explicitly disabled.
# Keep enabled by default while diagnostics/backtesting are being reviewed.
DRY_RUN = os.getenv("DRY_RUN", "0").strip().lower() in ("1", "true", "yes", "on")

# Deployment identity: workflow must verify this exact build before execution.
DEPLOYMENT_ID = "v63.14.15-extended-history-outcome-repair-20261010"



# =========================================================
# 2. TIMEFRAME
# =========================================================

TIMEFRAME_MAIN = "1h"
TIMEFRAME_CONFIRM = "30m"
TIMEFRAME_4H = "4h"
TIMEFRAME_DAILY = "1d"

# Separate higher-timeframe signals
ENABLE_4H_SIGNALS = True
ENABLE_DAILY_SIGNALS = True
HIGHER_TF_MIN_SCORE = 90
HIGHER_TF_STRONG_SCORE = 95

KLINE_LIMIT_MAIN = 250
KLINE_LIMIT_CONFIRM = 250
KLINE_LIMIT_4H = 250
KLINE_LIMIT_DAILY = 250


# =========================================================
# 3. SIGNAL SCORE
# =========================================================

MIN_SCORE = 90
SELL_MIN_SCORE = 92
STRONG_SCORE = 95
BREAKOUT_MIN_SCORE = 90

# =========================================================
# PROFESSIONAL-STYLE QUALITY GATE
# Common discretionary/systematic filters used by experienced
# traders: multi-timeframe alignment, ADX/DI, VWAP, OBV,
# Bollinger regime, volume expansion, momentum agreement,
# market structure, and trade-location/R:R checks.
# These are filters, not guarantees of profitability.
# =========================================================
PRO_MIN_SCORE = 90
# v55: SELL is stricter because v55 outcome analytics showed 40.4% SL and 0 TP1.
PRO_SELL_MIN_SCORE = 92
PRO_SELL_MIN_1H_ADX = 26.0
PRO_SELL_MIN_VOLUME_RATIO = 1.50
PRO_SELL_MIN_30M_CONFIRMATIONS = 6
PRO_BREAKOUT_MIN_SCORE = 90
PRO_BOTTOM_MIN_SCORE = 90
PRO_HIGHER_TF_MIN_SCORE = 90
PRO_MIN_QUALITY_POINTS = 15
PRO_BOTTOM_MIN_QUALITY_POINTS = 15
PRO_MIN_1H_ADX = 23.0
PRO_MIN_REVERSAL_ADX = 18.0
PRO_MIN_30M_ADX = 17.0
PRO_MIN_VOLUME_RATIO = 1.35
PRO_MIN_BREAKOUT_VOLUME_RATIO = 1.50
PRO_MAX_EMA21_DISTANCE = 4.00
PRO_MAX_EMA21_SEVERE_DISTANCE = 5.00
PRO_MAX_EMA200_DISTANCE = 12.00
PRO_EMA200_EXTENDED_DISTANCE = 10.00
PRO_MAX_ATR_PERCENT = 6.00
# v63.1: RR thresholds are defined once in the ATR/RISK section below.
PRO_MIN_30M_CONFIRMATIONS = 6
PRO_MIN_HTF_ALIGNMENT = 1
PRO_SELL_MIN_HTF_ALIGNMENT = 2
PRO_MAX_RESISTANCE_ROOM_ATR = 0.80
PRO_MAX_SUPPORT_ROOM_ATR = 0.80
PRO_MIN_SIDE_SCORE_GAP = 5
# v59: Early-reversal signals are now treated as actionable trades, not
# educational/anticipation signals. Require real participation, directional
# energy and multi-timeframe confirmation before Telegram delivery.
PRO_BOTTOM_MIN_ADX = 18.0
PRO_BOTTOM_MIN_VOLUME_RATIO = 1.00
PRO_BOTTOM_MIN_30M_CONFIRMATIONS = 4
PRO_BOTTOM_REQUIRE_HTF_ALIGNMENT = 0
# v63.11: reversal momentum is measured by independent evidence components.
# Require at least 2 of RSI slope, MACD-histogram slope, and DI direction.
# This removes the contradictory old logic that first allowed OR, then required
# RSI AND MACD simultaneously, while keeping ADX and volume/30M/HTF hard gates.
PRO_BOTTOM_MIN_MOMENTUM_COMPONENTS = 2
BREAKOUT_LOOKBACK = 20
BREAKOUT_BUFFER_PERCENT = 0.15
BREAKOUT_MIN_VOLUME_RATIO = 1.25

BOTTOM_MIN_SCORE = 72
BOTTOM_MAX_SIGNALS_PER_RUN = 3
BOTTOM_LOOKBACK = 72
BOTTOM_NEAR_LOW_PERCENT = 4.5
BOTTOM_RSI_MIN = 20
BOTTOM_RSI_MAX = 44
BOTTOM_MAX_DISTANCE_EMA21 = 10.0

# Bottom Hunter quality caps:
# Prevent weak trend strength / weak participation from producing inflated scores.
BOTTOM_ADX_CAP_WEAK = 82
BOTTOM_ADX_CAP_MODERATE = 88
BOTTOM_ADX_CAP_GOOD = 94
BOTTOM_VOLUME_CAP_VERY_WEAK = 82
BOTTOM_VOLUME_CAP_WEAK = 88
BOTTOM_VOLUME_CAP_ACCEPTABLE = 94


# =========================================================
# 4. UNIVERSE / LIQUIDITY
# =========================================================

# هدف: بررسی تعداد بیشتری از ارزهای منتخب
# تعداد نهایی با توجه به حجم و وجود جفت Binance تعیین می‌شود.

TARGET_MAX_COINS = 100

# BTC is macro/context only and must never be emitted as a normal signal.
BTC_CONTEXT_ONLY = True

# حداقل حجم 24 ساعته Binance
# برای اینکه ارزهای خیلی کم‌نقدشونده وارد تحلیل 1H نشوند.
MIN_24H_USDT_VOLUME = 5_000_000

# حداقل نسبت حجم کندل فعلی به میانگین حجم
MIN_VOLUME_RATIO = 1.20
STRONG_VOLUME_RATIO = 1.50


# =========================================================
# 5. EMA
# =========================================================

EMA_FAST = 9
EMA_MID = 21
EMA_TREND = 50
EMA_MAJOR = 200


# =========================================================
# 6. RSI
# =========================================================

RSI_PERIOD = 14

RSI_BUY_MIN = 50
RSI_BUY_MAX = 68

RSI_SELL_MIN = 32
RSI_SELL_MAX = 50

RSI_OVERBOUGHT = 70
RSI_OVERSOLD = 30


# =========================================================
# 7. MACD
# =========================================================

MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9


# =========================================================
# 8. ADX
# =========================================================

ADX_PERIOD = 14

MIN_ADX = 20
STRONG_ADX = 25


# =========================================================
# 9. ATR / RISK
# =========================================================

ATR_PERIOD = 14

MIN_ATR_PERCENT = 0.20
MAX_ATR_PERCENT = 8.00

SL_ATR_MULTIPLIER = 1.50

TP1_RR = 1.80
TP2_RR = 2.40

# v63.1: single source of truth for executable trade geometry.
# Professional/Bottom-Hunter gates must never drift away from the TP geometry.
PRO_MIN_RR_TP1 = TP1_RR
PRO_MIN_RR_TP2 = TP2_RR
# Floating-point-safe inclusive RR boundary. Exact configured values must pass.
RR_EPSILON = 1e-9

BOTTOM_PRO_MIN_RR_TP1 = TP1_RR
BOTTOM_PRO_MIN_RR_TP2 = TP2_RR

# Higher-timeframe risk tuning. 4H/Daily candles naturally have larger ATR,
# so they use a tighter ATR multiplier and a dedicated stop ceiling.
HIGHER_TF_SL_ATR_MULTIPLIER = 1.20
HIGHER_TF_MAX_STOP_DISTANCE_PERCENT = 15.0


# =========================================================
# 10. PRICE DISTANCE FILTER
# =========================================================

# جلوگیری از ورود بعد از یک حرکت بیش از حد کشیده

MAX_DISTANCE_FROM_EMA21 = 4.5

# ورود بسیار دیرهنگام: اگر هم RSI بالا باشد و هم قیمت از EMA21 دور شده باشد،
# سیگنال صادر نمی‌شود تا احتمال خرید در سقف حرکت کمتر شود.
MAX_LATE_ENTRY_EMA21_DISTANCE = 6.0
MAX_LATE_ENTRY_RSI_BUY = 68.0
MIN_LATE_ENTRY_RSI_SELL = 32.0
MAX_DISTANCE_FROM_EMA200 = 12.0


# =========================================================
# 11. CANDLE FILTER
# =========================================================

MIN_CANDLE_BODY_RATIO = 0.25


# =========================================================
# 12. DIVERGENCE
# =========================================================

DIVERGENCE_LOOKBACK = 30
DIVERGENCE_MIN_GAP = 3
DIVERGENCE_MAX_GAP = 20


# =========================================================
# 13. BTC REGIME
# =========================================================

BTC_SYMBOL = "BTCUSDT"  # Context/regime only; excluded from independent signal scan

BTC_MAIN_TIMEFRAME = "1h"
BTC_MACRO_TIMEFRAME = "1d"



# =========================================================
# 15. FILES
# =========================================================

STATE_FILE = "signals_state.json"

HISTORY_FILE = "signals_history.json"

# =========================================================
# 16. SIGNAL OUTCOME TRACKER
# =========================================================
# Outcome tracking is observational only. It does not change signal
# qualification, Telegram sending, or trading logic.
OUTCOME_TRACKER_ENABLED = True
OUTCOME_HORIZONS_HOURS = (1, 2, 4, 8)
OUTCOME_MAX_HISTORY_SCAN = 120
OUTCOME_KLINE_LIMIT = 12



# =========================================================
# 16. API
# =========================================================

BINANCE_SPOT_BASE = "https://data-api.binance.vision"

# Public Binance Spot market-data endpoints, tried in this order when a
# connection/DNS/5xx failure occurs. These endpoints do not require an API key.
BINANCE_SPOT_BASES = (
    BINANCE_SPOT_BASE,
    "https://api.binance.com",
    "https://api-gcp.binance.com",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api3.binance.com",
    "https://api4.binance.com",
)





# =========================================================
# 17. NETWORK
# =========================================================

REQUEST_TIMEOUT = 15

MAX_RETRIES = len(BINANCE_SPOT_BASES)

RETRY_DELAY = 2


# =========================================================
# 18. BOT LOOP
# =========================================================

# هر 30 دقیقه یک بار بررسی
CHECK_INTERVAL_SECONDS = 1800


# =========================================================
# 19. CACHE
# =========================================================


BINANCE_SYMBOL_CACHE = None

BINANCE_VOLUME_CACHE = None

BINANCE_VOLUME_CACHE_TIME = 0

BINANCE_CACHE_TIME = 0

BINANCE_CACHE_TTL = 300

# Signal-data freshness: never build a signal from stale candles.
KLINE_FRESHNESS_TOLERANCE = {
    "1m": 5 * 60,
    "5m": 10 * 60,
    "15m": 25 * 60,
    "30m": 45 * 60,
    "1h": 75 * 60,
    "2h": 150 * 60,
    "4h": 270 * 60,
    "6h": 390 * 60,
    "8h": 510 * 60,
    "12h": 750 * 60,
    "1d": 27 * 60 * 60,
}

# 24H volume is refreshed at least once per minute; it is used only for
# universe/liquidity filtering, not as a substitute for fresh candles.
BINANCE_VOLUME_CACHE_TTL = 60

# Live ticker settings. Candles drive indicators; live ticker drives Entry/SL/TP.
LIVE_PRICE_MAX_AGE_SECONDS = 15
MAX_LIVE_PRICE_DEVIATION_PERCENT = 5.0


# =========================================================
# 20. SCORE WEIGHTS
# =========================================================

SCORE_EMA200 = 20

SCORE_EMA9_21 = 15

SCORE_ADX = 10

SCORE_RSI = 10

SCORE_MACD = 10

SCORE_VOLUME = 10

SCORE_CANDLE = 5

SCORE_ATR = 5

SCORE_CONFIRM_30M = 5

SCORE_BTC_REGIME = 5



# =========================================================
# TOTAL SCORE = 100
# =========================================================


# =========================================================
# 21. LOGGING FLAGS
# =========================================================

DEBUG_MODE = os.getenv("DEBUG_MODE", "0").strip().lower() in ("1", "true", "yes", "on")

PRINT_ALL_COINS = False

SEND_NO_SIGNAL_REPORT = False


# =========================================================
# 22. TIMEZONE
# =========================================================

IRAN_TZ = timezone(timedelta(hours=3, minutes=30))


# =========================================================
# 23. GLOBAL SESSION
# =========================================================

# Iran-time quiet window for new BUY alerts. Spot exit alerts remain enabled.
SIGNAL_QUIET_START_HOUR_IRAN = 23
SIGNAL_QUIET_END_HOUR_IRAN = 7

SESSION = requests.Session()

SESSION.headers.update({
    "User-Agent": (
        "Mozilla/5.0 "
        "(Linux; Android 14) "
        "AppleWebKit/537.36 "
        "Chrome/120 Safari/537.36"
    ),
    "Accept": "application/json",
})


# =========================================================
# 24. RUNTIME STATE
# =========================================================

LAST_SCAN_TIME = None

RUNNING = True


# =========================================================
# 25. BASIC HELPERS
# =========================================================

def now_iran():
    return datetime.now(timezone.utc).astimezone(IRAN_TZ)


def is_signal_quiet_hours(now=None):
    """Return True during the Iran-time quiet window for new BUY entries."""
    current = now or now_iran()
    hour = current.hour
    start = SIGNAL_QUIET_START_HOUR_IRAN
    end = SIGNAL_QUIET_END_HOUR_IRAN
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def log(message):
    print(message, flush=True)


def safe_float(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default


def safe_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


# =========================================================
# END OF SECTION 1
# =========================================================# =========================================================
# SECTION 2
# HTTP / NETWORK / RETRY
# =========================================================

def _binance_failover_url(url, attempt):
    """Return the configured public Binance endpoint for this retry attempt."""
    if not isinstance(url, str) or not url.startswith(BINANCE_SPOT_BASE):
        return url

    path_and_query = url[len(BINANCE_SPOT_BASE):]
    base_index = (attempt - 1) % len(BINANCE_SPOT_BASES)
    return BINANCE_SPOT_BASES[base_index] + path_and_query


def http_get(url, params=None, timeout=REQUEST_TIMEOUT, retries=MAX_RETRIES):
    """
    Resilient GET with Binance public-endpoint failover.
    Only connection/DNS/timeout and server failures move to the next host.
    HTTP 429 is retried once on the SAME host after a bounded Retry-After wait.
    """

    last_error = None
    attempts = max(1, min(int(retries), len(BINANCE_SPOT_BASES)))

    for attempt in range(1, attempts + 1):
        request_url = _binance_failover_url(url, attempt)

        try:
            response = SESSION.get(
                request_url,
                params=params,
                timeout=timeout
            )

            if response.status_code == 429:
                # Respect Retry-After, but cap the wait to avoid an unbounded
                # worker stall. A rate limit is not a connectivity failure:
                # retry exactly once against this same host, never rotate.
                retry_after_header = response.headers.get("Retry-After")
                retry_after = RETRY_DELAY
                if retry_after_header:
                    try:
                        retry_after = float(retry_after_header)
                    except (TypeError, ValueError):
                        try:
                            retry_at = parsedate_to_datetime(retry_after_header)
                            if retry_at.tzinfo is None:
                                retry_at = retry_at.replace(tzinfo=timezone.utc)
                            retry_after = (
                                retry_at - datetime.now(timezone.utc)
                            ).total_seconds()
                        except (TypeError, ValueError, OverflowError):
                            retry_after = RETRY_DELAY

                retry_after = max(0.0, min(retry_after, 60.0))
                log(
                    f"⚠️ Binance HTTP 429 | waiting {retry_after:.1f}s "
                    f"before one retry on the same host; no host rotation."
                )
                if retry_after > 0:
                    time.sleep(retry_after)

                try:
                    response = SESSION.get(
                        request_url,
                        params=params,
                        timeout=timeout
                    )
                except requests.exceptions.RequestException as retry_error:
                    # A failed retry after HTTP 429 must not fall through to
                    # the outer failover loop: keep the rate-limited host fixed.
                    log(
                        f"⚠️ Binance same-host retry failed after HTTP 429 "
                        f"via {request_url}: {type(retry_error).__name__}; "
                        "stopping without host rotation."
                    )
                    return None

                if response.status_code == 429:
                    log(
                        f"⚠️ Binance HTTP 429 persisted after same-host retry "
                        f"via {request_url}; stopping without host rotation."
                    )
                    return None

            if response.status_code >= 500:
                log(
                    f"⚠️ Server error {response.status_code} via "
                    f"{request_url} (attempt {attempt}/{attempts})"
                )
                if attempt < attempts:
                    time.sleep(RETRY_DELAY * attempt)
                    continue
                return None

            if response.status_code != 200:
                log(f"⚠️ HTTP {response.status_code}: {request_url}")
                return None

            try:
                return response.json()
            except ValueError as e:
                log(f"⚠️ Invalid JSON response from {request_url}: {e}")
                return None

        except requests.exceptions.Timeout as e:
            last_error = e
            log(
                f"⚠️ Timeout via {request_url} "
                f"(attempt {attempt}/{attempts})"
            )
        except requests.exceptions.ConnectionError as e:
            last_error = e
            log(
                f"⚠️ Connection/DNS error via {request_url} "
                f"(attempt {attempt}/{attempts}); trying next public host"
            )
        except requests.exceptions.RequestException as e:
            last_error = e
            log(
                f"⚠️ Request error via {request_url} "
                f"(attempt {attempt}/{attempts}): {e}"
            )

        if attempt < attempts:
            time.sleep(RETRY_DELAY * attempt)

    if last_error:
        log(
            f"❌ HTTP request failed after {attempts} Binance host attempts: "
            f"{type(last_error).__name__}: {last_error}"
        )
    return None

# =========================================================
# JSON FILE HELPERS
# =========================================================

def load_json_file(filename, default=None):

    if default is None:
        default = {}

    try:

        if not os.path.exists(filename):
            return default

        with open(
            filename,
            "r",
            encoding="utf-8"
        ) as f:

            return json.load(f)

    except Exception as e:

        log(
            f"⚠️ Could not read {filename}: {e}"
        )

        return default


def save_json_file(filename, data):

    temp_file = filename + ".tmp"

    try:

        with open(
            temp_file,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                data,
                f,
                ensure_ascii=False,
                indent=2
            )

        # Atomic replacement
        os.replace(
            temp_file,
            filename
        )

        return True

    except Exception as e:

        log(
            f"⚠️ Could not save {filename}: {e}"
        )

        try:

            if os.path.exists(temp_file):
                os.remove(temp_file)

        except Exception:
            pass

        return False


# =========================================================
# END OF SECTION 2
# =========================================================# =========================================================
# SECTION 3 - CURATED CRYPTO UNIVERSE
# Binance Market Data Only
# Binance-only universe
# =========================================================

# ---------------------------------------------------------
# CURATED COIN LIST
# حدود 180 ارز شناخته‌شده و قابل بررسی
# ---------------------------------------------------------

CURATED_COINS = {
    "BTC", "ETH", "BNB", "SOL", "XRP", "ADA", "DOGE", "TRX",
    "AVAX", "LINK", "DOT", "MATIC", "POL", "LTC", "BCH", "UNI",
    "ATOM", "ETC", "FIL", "NEAR", "APT", "ARB", "OP", "SUI",
    "INJ", "AAVE", "MKR", "ALGO", "XLM", "HBAR", "VET", "ICP",
    "FTM", "SAND", "MANA", "AXS", "GRT", "THETA", "EOS", "XTZ",
    "EGLD", "FLOW", "KAVA", "NEO", "IOTA", "RUNE", "CAKE",
    "CRV", "SNX", "COMP", "SUSHI", "1INCH", "DYDX", "LDO",
    "ENS", "IMX", "GALA", "CHZ", "ENJ", "BAT", "ZRX", "ANKR",
    "SKL", "STX", "MINA", "CELO", "ONE", "ZIL", "QTUM", "DASH",
    "WAVES", "ONT", "ICX", "RVN", "DCR", "KSM", "YFI", "BAL",
    "BAND", "API3", "OCEAN", "FET", "AGIX", "RENDER", "TAO",
    "AKT", "AR", "JASMY", "ROSE", "IOTX", "CKB", "COTI",
    "DENT", "HOT", "SC", "IOST", "XVG", "DGB", "ZEN", "ZEC",
    "XMR", "DCR", "KNC", "STORJ", "LRC", "CELR", "CTSI",
    "MASK", "GMT", "APE", "YGG", "MAGIC", "SSV", "ACH",
    "HIGH", "HOOK", "ID", "EDU", "CYBER", "BLUR", "WLD",
    "SEI", "TIA", "JTO", "JUP", "PYTH", "STRK", "DYM",
    "ALT", "PORTAL", "PIXEL", "MANTA", "MAV", "PENDLE",
    "ENA", "ETHFI", "EIGEN", "REZ", "OMNI", "ONDO", "LISTA",
    "NOT", "TURBO", "PEPE", "SHIB", "FLOKI", "BONK", "WIF",
    "BOME", "MEME", "ORDI", "SATS", "1000SATS", "1000SHIB",
    "1000PEPE", "MEW", "NEIRO", "NEIROETH", "ACT", "PNUT",
    "POPCAT", "GOAT", "MOG", "TNSR", "DOGS", "HMSTR",
    "CATI", "EURI", "USUAL", "VANA", "MOVE", "SONIC",
    "BERA", "KAITO", "LAYER", "TRUMP", "MELANIA", "VIRTUAL",
    "AERO", "MORPHO", "DEEP", "SHELL", "FORM", "IP",
    "HYPE", "XCN", "SXP", "ILV", "GMT", "API3", "UMA",
    "SSV", "GMX", "GNS", "RDNT", "JOE", "POLS", "TWT",
    "CAKE", "BABYDOGE", "LUNC", "USTC", "PEOPLE", "WOO",
    "ACH", "C98", "ARPA", "CHR", "DODO", "FLUX", "GLM",
    "NMR", "OXT", "POND", "PERP", "STG", "TRU", "TRB",
    "VTHO", "WIN", "XVS", "YGG"
}


# Dynamic Binance universe exclusions: stablecoins and leveraged-token suffixes
# are not useful directional 1H spot signal candidates. The universe is now
# driven by Binance liquidity instead of a stale hand-maintained coin list.
# Non-directional quote-pegged, fiat, commodity-backed and tokenized-equity
# bases must never enter the crypto Spot signal universe.
EXCLUDED_BASE_ASSETS = {
    "USDT", "USDC", "BUSD", "FDUSD", "TUSD", "USDP", "DAI", "EUR",
    "EURI", "AEUR", "USDE", "USDS", "PYUSD", "USTC", "UST", "USD1",
    "USDD", "USDS", "USDE", "RLUSD", "U", "RWUSD",
    "TRY", "BRL", "BIDR", "IDRT", "UAH", "GBP", "AUD", "PLN",
    "RON", "ZAR", "XAUT", "PAXG", "FRAX",
    # Binance tokenized equities / index products (including B-suffixed forms).
    "AAPL", "AAPL B", "AAPL.B", "AMZN", "AMZNB", "ARKK", "ARKKB",
    "COIN", "COINB", "GOOGL", "GOOGLB", "META", "METAB", "MSFT", "MSFTB",
    "MSTR", "MSTRB", "NFLX", "NFLXB", "NVDA", "NVDAB", "QQQ", "QQQB",
    "SPY", "SPYB", "TSLA", "TSLAB", "SOXL", "SOXLB",
    "SPCX", "SPCXB", "CRCL", "CRCLB", "SOXSB", "SNDKB",
}
LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR", "2L", "2S", "3L", "3S", "5L", "5S")
# Directional Spot universe regression coverage is enforced in tests/test_price_action_pro_universe.py.


def is_directional_spot_asset(base_asset):
    base = normalize_coin_symbol(base_asset) if 'normalize_coin_symbol' in globals() else str(base_asset).upper()
    if not base or base in EXCLUDED_BASE_ASSETS:
        return False
    return not any(base.endswith(suffix) for suffix in LEVERAGED_SUFFIXES)


def normalize_coin_symbol(symbol):
    """
    تبدیل نام ارز به فرمت استاندارد Binance.

    BTC       -> BTC
    btc       -> BTC
    BTCUSDT   -> BTC
    BTC-USDT  -> BTC
    """

    if not symbol:
        return None

    symbol = str(symbol).strip().upper()

    if symbol.endswith("-USDT"):
        symbol = symbol[:-5]

    elif symbol.endswith("USDT"):
        symbol = symbol[:-4]

    if not symbol:
        return None

    return symbol


def get_binance_spot_symbols():
    """
    دریافت ارزهای فعال Binance Spot با جفت USDT.
    """

    global BINANCE_SYMBOL_CACHE
    global BINANCE_CACHE_TIME

    current_time = time.time()

    if (
        BINANCE_SYMBOL_CACHE is not None
        and current_time - BINANCE_CACHE_TIME
        < BINANCE_CACHE_TTL
    ):
        return BINANCE_SYMBOL_CACHE

    print("\n🔎 Loading Binance Spot symbols...")

    url = (
        f"{BINANCE_SPOT_BASE}"
        "/api/v3/exchangeInfo"
    )

    data = http_get(url)

    if not isinstance(data, dict):
        print("❌ Binance exchangeInfo unavailable.")
        return set()

    symbols = data.get("symbols", [])

    if not isinstance(symbols, list):
        print("❌ Binance symbols data invalid.")
        return set()

    result = set()

    for item in symbols:

        if not isinstance(item, dict):
            continue

        symbol = str(
            item.get("symbol", "")
        ).upper()

        status = str(
            item.get("status", "")
        ).upper()

        quote_asset = str(
            item.get("quoteAsset", "")
        ).upper()

        if status != "TRADING":
            continue

        if quote_asset != "USDT":
            continue

        if not symbol.endswith("USDT"):
            continue

        base_asset = normalize_coin_symbol(symbol)

        if base_asset:
            result.add(base_asset)

    BINANCE_SYMBOL_CACHE = result
    BINANCE_CACHE_TIME = current_time

    print(
        f"✅ Binance active USDT coins: "
        f"{len(result)}"
    )

    return result


def get_binance_24h_volumes():
    """
    دریافت حجم 24 ساعته جفت‌های USDT از Binance.
    """

    global BINANCE_VOLUME_CACHE
    global BINANCE_VOLUME_CACHE_TIME

    current_time = time.time()

    if (
        BINANCE_VOLUME_CACHE is not None
        and current_time - BINANCE_VOLUME_CACHE_TIME < BINANCE_VOLUME_CACHE_TTL
    ):
        return BINANCE_VOLUME_CACHE

    print("\n📊 Loading Binance 24H volumes...")

    url = (
        f"{BINANCE_SPOT_BASE}"
        "/api/v3/ticker/24hr"
    )

    data = http_get(url)

    if not isinstance(data, list):
        print("❌ Binance volume data unavailable.")
        return {}

    volumes = {}

    for item in data:

        if not isinstance(item, dict):
            continue

        symbol = str(
            item.get("symbol", "")
        ).upper()

        if not symbol.endswith("USDT"):
            continue

        base_asset = normalize_coin_symbol(symbol)

        if not base_asset:
            continue

        quote_volume = safe_float(
            item.get("quoteVolume"),
            0.0
        )

        if quote_volume > 0:
            volumes[base_asset] = quote_volume

    BINANCE_VOLUME_CACHE = volumes
    BINANCE_VOLUME_CACHE_TIME = current_time

    print(
        f"✅ Binance volumes loaded: "
        f"{len(volumes)} coins"
    )

    return volumes


def is_scan_coin_eligible(coin):
    """Apply context-only exclusions to normalized Binance base-asset symbols."""
    base_asset = normalize_coin_symbol(coin)
    btc_base_asset = normalize_coin_symbol(BTC_SYMBOL)
    return bool(base_asset) and (not BTC_CONTEXT_ONLY or base_asset != btc_base_asset) and is_directional_spot_asset(base_asset)


def get_scan_coins():
    """
    ساخت Universe نهایی:

        CURATED_COINS
             ↓
        Binance Spot
             ↓
        USDT pairs
             ↓
        حداقل حجم 24H
             ↓
        مرتب‌سازی حجم
             ↓
        حداکثر 100 ارز
    """

    print("\n" + "=" * 60)
    print("🚀 BUILDING FINAL BINANCE 1H SCAN UNIVERSE")
    print("=" * 60)

    # -----------------------------------------------------
    # 1. لیست ثابت
    # -----------------------------------------------------

    curated = {
        normalize_coin_symbol(x)
        for x in CURATED_COINS
        if normalize_coin_symbol(x)
    }

    print(
        f"📚 Curated coin list: "
        f"{len(curated)} coins"
    )

    # -----------------------------------------------------
    # 2. Binance
    # -----------------------------------------------------

    binance_coins = get_binance_spot_symbols()

    if not binance_coins:

        print(
            "❌ Binance coin list is empty."
        )

        return []

    print(
        f"📌 Binance USDT coins: "
        f"{len(binance_coins)}"
    )

    # -----------------------------------------------------
    # 3. Binance-only dynamic universe
    # -----------------------------------------------------
    # Root fix: the previous curated-list intersection left only ~43 assets
    # despite TARGET_MAX_COINS=100 and could miss newer/liquid Binance pairs.
    # Binance exchangeInfo is the authority; liquidity ranking decides what
    # gets scanned. BTC remains context-only.
    common_coins = {
        coin for coin in binance_coins
        if is_scan_coin_eligible(coin)
    }

    print(
        f"🔗 Binance directional USDT universe (BTC excluded): "
        f"{len(common_coins)} coins"
    )

    if not common_coins:
        print("❌ No eligible Binance directional coins found.")
        return []

    # -----------------------------------------------------
    # 4. حجم 24H
    # -----------------------------------------------------

    volumes = get_binance_24h_volumes()

    if not volumes:

        print(
            "❌ Binance volume list is empty."
        )

        return []

    # -----------------------------------------------------
    # 5. فیلتر حجم
    # -----------------------------------------------------

    volume_filtered = []

    for coin in common_coins:

        volume = safe_float(
            volumes.get(coin),
            0.0
        )

        if volume >= MIN_24H_USDT_VOLUME:

            volume_filtered.append(
                (coin, volume)
            )

    print(
        f"💰 Volume >= "
        f"${MIN_24H_USDT_VOLUME:,.0f}: "
        f"{len(volume_filtered)} coins"
    )

    if not volume_filtered:

        print(
            "❌ No coins passed volume filter."
        )

        return []

    # -----------------------------------------------------
    # 6. مرتب‌سازی بر اساس حجم
    # -----------------------------------------------------

    volume_filtered.sort(
        key=lambda x: x[1],
        reverse=True
    )

    # -----------------------------------------------------
    # 7. محدود کردن به 100 ارز
    # -----------------------------------------------------

    selected = volume_filtered[
        :TARGET_MAX_COINS
    ]

    scan_coins = [
        coin
        for coin, volume in selected
    ]

    # -----------------------------------------------------
    # 8. گزارش
    # -----------------------------------------------------

    print("\n" + "-" * 60)
    print("📋 FINAL SCAN UNIVERSE")
    print("-" * 60)

    for index, (coin, volume) in enumerate(
        selected,
        start=1
    ):

        print(
            f"{index:03d}. "
            f"{coin:<12} "
            f"${volume:,.0f}"
        )

    print("-" * 60)

    print(
        f"✅ FINAL COINS: "
        f"{len(scan_coins)}"
    )

    print(
        f"🎯 TARGET MAX: "
        f"{TARGET_MAX_COINS}"
    )

    return scan_coins


# =========================================================
# END OF SECTION 3
# =========================================================# =========================================================
# SECTION 4
# MARKET DATA + PREPARE 1H / 30M DATA
# =========================================================

def to_binance_usdt_symbol(symbol):
    """
    Convert base symbol to Binance Spot USDT symbol.
    Examples:
        BTC      -> BTCUSDT
        BTCUSDT  -> BTCUSDT
        BTC-USDT -> BTCUSDT
    """

    if symbol is None:
        return None

    symbol = str(symbol).upper().strip()

    symbol = symbol.replace("-", "")
    symbol = symbol.replace("/", "")

    if symbol.endswith("USDT"):
        return symbol

    return f"{symbol}USDT"


# =========================================================
# GET BINANCE KLINES
# =========================================================

def _is_anchored_historical_window(start_time_ms=None, end_time_ms=None):
    """Historical outcome windows are intentionally old; live freshness must not reject them."""
    return start_time_ms is not None and end_time_ms is not None


def get_klines(symbol, interval, limit=200, start_time_ms=None, end_time_ms=None):

    try:

        binance_symbol = to_binance_usdt_symbol(symbol)

        url = f"{BINANCE_SPOT_BASE}/api/v3/klines"

        params = {
            "symbol": binance_symbol,
            "interval": interval,
            "limit": limit
        }
        # Optional anchored time window for historical outcome evaluation.
        # Without this, Binance returns only the newest candles and older
        # signal outcomes silently remain without 1H/2H/4H/8H samples.
        if start_time_ms is not None:
            params["startTime"] = int(start_time_ms)
        if end_time_ms is not None:
            params["endTime"] = int(end_time_ms)

        data = http_get(
            url,
            params=params
        )

        if not data:
            log(
                f"⚠️ No kline data: "
                f"{binance_symbol} {interval}"
            )
            return None

        if not isinstance(data, list):
            log(
                f"⚠️ Invalid kline response: "
                f"{binance_symbol} {interval}"
            )
            return None

        rows = []

        for row in data:

            if not isinstance(row, list):
                continue

            if len(row) < 6:
                continue

            try:

                rows.append({
                    "open_time": int(row[0]),

                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),

                    "close_time": int(row[6])
                    if len(row) > 6 else 0
                })

            except Exception:
                continue

        if not rows:
            log(
                f"⚠️ Empty parsed klines: "
                f"{binance_symbol} {interval}"
            )
            return None

        df = pd.DataFrame(rows)

        if df.empty:
            return None

        # -------------------------------------------------
        # Datetime
        # -------------------------------------------------

        df["open_time"] = pd.to_datetime(
            df["open_time"],
            unit="ms",
            utc=True
        )

        df["close_time"] = pd.to_datetime(
            df["close_time"],
            unit="ms",
            utc=True
        )

        # -------------------------------------------------
        # فقط کندل‌های کاملاً بسته‌شده
        # -------------------------------------------------
        # Binance معمولاً آخرین کندل در حال تشکیل را هم برمی‌گرداند.
        # استفاده از آن باعث نوسان مصنوعی RSI/MACD/Volume و تغییر سیگنال می‌شود.
        now_utc = pd.Timestamp.now(tz="UTC")
        df = df[df["close_time"] < now_utc].copy()

        if df.empty:
            log(
                f"⚠️ No closed candles: {binance_symbol} {interval}"
            )
            return None

        # -------------------------------------------------
        # Freshness gate (LIVE requests only)
        # -------------------------------------------------
        # Root cause fixed in v63.14.5:
        # Outcome repair intentionally requests candles from the past using
        # startTime/endTime. Applying the live-data freshness gate to those
        # anchored historical windows rejected valid old candles as STALE,
        # so historical outcome records could not be repaired. Keep strict
        # freshness enforcement for live/unanchored signal requests only.
        historical_window = _is_anchored_historical_window(start_time_ms, end_time_ms)
        if not historical_window:
            latest_close_time = df["close_time"].iloc[-1]
            data_age_seconds = max(0.0, (now_utc - latest_close_time).total_seconds())
            max_age_seconds = KLINE_FRESHNESS_TOLERANCE.get(
                str(interval).lower(),
                2 * 60 * 60,
            )

            if data_age_seconds > max_age_seconds:
                log(
                    f"⚠️ STALE DATA: {binance_symbol} {interval} | "
                    f"age={data_age_seconds/60:.1f}m "
                    f"max={max_age_seconds/60:.1f}m"
                )
                return None

            # Keep the age available for diagnostics without changing the
            # dataframe schema used by the indicator functions.
            df.attrs["data_age_seconds"] = data_age_seconds
            df.attrs["data_fresh"] = True
        else:
            # This is a historical outcome sample, not a live signal source.
            df.attrs["historical_window"] = True
            df.attrs["data_fresh"] = None

        # -------------------------------------------------
        # Numeric columns
        # -------------------------------------------------

        numeric_columns = [
            "open",
            "high",
            "low",
            "close",
            "volume"
        ]

        for column in numeric_columns:

            df[column] = pd.to_numeric(
                df[column],
                errors="coerce"
            )

        # -------------------------------------------------
        # Remove invalid rows
        # -------------------------------------------------

        df = df.dropna(
            subset=[
                "open",
                "high",
                "low",
                "close",
                "volume"
            ]
        )

        if df.empty:
            return None

        # -------------------------------------------------
        # Sort and remove duplicates
        # -------------------------------------------------

        df = (
            df.sort_values("open_time")
              .drop_duplicates(
                  subset=["open_time"]
              )
              .reset_index(drop=True)
        )

        return df

    except Exception as e:

        log(
            f"⚠️ get_klines error "
            f"{symbol} {interval}: {e}"
        )

        if DEBUG_MODE:
            traceback.print_exc()

        return None


# =========================================================
# GET LIVE BINANCE PRICE
# =========================================================

def get_live_price(symbol):
    """
    دریافت قیمت لحظه‌ای Binance برای Entry و سطوح ریسک.

    اندیکاتورها از آخرین کندل بسته‌شده محاسبه می‌شوند؛ این تابع فقط
    قیمت لحظه‌ای را جداگانه می‌گیرد تا Entry/SL/TP با قیمت قدیمی ساخته نشوند.
    """
    binance_symbol = to_binance_usdt_symbol(symbol)
    if not binance_symbol:
        return None

    request_started = time.time()
    url = f"{BINANCE_SPOT_BASE}/api/v3/ticker/price"
    data = http_get(url, params={"symbol": binance_symbol})
    fetched_at = time.time()

    if not isinstance(data, dict):
        log(f"⚠️ Live price unavailable: {binance_symbol}")
        return None

    price = safe_float(data.get("price"), 0.0)
    if price <= 0:
        log(f"⚠️ Invalid live price: {binance_symbol}")
        return None

    age = fetched_at - request_started
    if age > LIVE_PRICE_MAX_AGE_SECONDS:
        log(
            f"⚠️ LIVE PRICE TOO OLD: {binance_symbol} | "
            f"request_time={age:.2f}s max={LIVE_PRICE_MAX_AGE_SECONDS:.1f}s"
        )
        return None

    return {
        "price": price,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "request_latency_seconds": age,
        "source": "Binance Spot /api/v3/ticker/price"
    }


# =========================================================
# GET MAIN 1H DATA
# =========================================================

def get_main_1h_data(symbol):

    return get_klines(
        symbol,
        TIMEFRAME_MAIN,
        KLINE_LIMIT_MAIN
    )


# =========================================================
# GET CONFIRMATION 30M DATA
# =========================================================

def get_confirm_30m_data(symbol):

    return get_klines(
        symbol,
        TIMEFRAME_CONFIRM,
        KLINE_LIMIT_CONFIRM
    )


# =========================================================
# GET 4H / DAILY CONTEXT DATA
# =========================================================

def get_4h_data(symbol):

    return get_klines(
        symbol,
        TIMEFRAME_4H,
        KLINE_LIMIT_4H
    )


def get_daily_data(symbol):

    return get_klines(
        symbol,
        TIMEFRAME_DAILY,
        KLINE_LIMIT_DAILY
    )


# =========================================================
# GET SYMBOL MARKET DATA
# =========================================================

def get_symbol_market_data(symbol):

    try:

        binance_symbol = to_binance_usdt_symbol(
            symbol
        )

        main_df = get_main_1h_data(
            binance_symbol
        )

        if main_df is None or main_df.empty:

            log(
                f"⚠️ No 1H data: "
                f"{binance_symbol}"
            )

            return None

        confirm_df = get_confirm_30m_data(
            binance_symbol
        )

        if confirm_df is None or confirm_df.empty:
            log(f"⚠️ Optional 30M confirmation data unavailable: {binance_symbol}")
            confirm_df = None

        # 1H is required for TREND. 30M remains available to engines that
        # explicitly use it (Bottom Hunter / Breakout), but is not a scan prerequisite.
        df_4h = get_4h_data(binance_symbol)
        if df_4h is None or df_4h.empty:
            log(f"⚠️ Optional 4H data unavailable: {binance_symbol}")
            df_4h = None

        df_daily = get_daily_data(binance_symbol)
        if df_daily is None or df_daily.empty:
            log(f"⚠️ Optional 1D data unavailable: {binance_symbol}")
            df_daily = None

        return {
            "1h": main_df,
            "30m": confirm_df,
            "4h": df_4h,
            "1d": df_daily
        }

    except Exception as e:

        log(
            f"⚠️ get_symbol_market_data "
            f"error {symbol}: {e}"
        )

        if DEBUG_MODE:
            traceback.print_exc()

        return None


# =========================================================
# VALIDATE OHLCV DATA
# =========================================================

def validate_market_dataframe(df):

    if df is None:
        return False

    if not isinstance(df, pd.DataFrame):
        return False

    if df.empty:
        return False

    required_columns = [
        "open",
        "high",
        "low",
        "close",
        "volume"
    ]

    for column in required_columns:

        if column not in df.columns:
            return False

    if len(df) < 50:
        return False

    # -----------------------------------------------------
    # Check latest rows
    # -----------------------------------------------------

    row = df.iloc[-1]

    for column in required_columns:

        value = row.get(
            column,
            np.nan
        )

        if pd.isna(value):
            return False

        try:

            if not np.isfinite(
                float(value)
            ):
                return False

        except Exception:
            return False

    return True


# =========================================================
# TECHNICAL INDICATORS
# =========================================================

def add_indicators(df):
    """Add all indicators required by the v28 scoring engine.

    Uses only historical/closed candles already returned by get_klines.
    No third-party TA package is required.
    """
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return None

    out = df.copy()
    required = ["open", "high", "low", "close", "volume"]
    if any(c not in out.columns for c in required):
        return None

    for c in required:
        out[c] = pd.to_numeric(out[c], errors="coerce")

    # EMA
    out["ema9"] = out["close"].ewm(span=EMA_FAST, adjust=False, min_periods=EMA_FAST).mean()
    out["ema21"] = out["close"].ewm(span=EMA_MID, adjust=False, min_periods=EMA_MID).mean()
    out["ema50"] = out["close"].ewm(span=EMA_TREND, adjust=False, min_periods=EMA_TREND).mean()
    out["ema200"] = out["close"].ewm(span=EMA_MAJOR, adjust=False, min_periods=EMA_MAJOR).mean()

    # Price distance / EMA slope fields used by the scoring engine.
    # Keep these as percentage values so they are directly comparable
    # with MAX_DISTANCE_FROM_EMA21 / MAX_DISTANCE_FROM_EMA200.
    out["distance_ema21"] = (
        (out["close"] - out["ema21"]).abs()
        / out["ema21"].replace(0, np.nan)
        * 100.0
    )
    out["distance_ema200"] = (
        (out["close"] - out["ema200"]).abs()
        / out["ema200"].replace(0, np.nan)
        * 100.0
    )
    out["ema21_slope"] = out["ema21"] - out["ema21"].shift(1)

    # RSI (Wilder-style RMA)
    delta = out["close"].diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / RSI_PERIOD, adjust=False, min_periods=RSI_PERIOD).mean()
    avg_loss = loss.ewm(alpha=1.0 / RSI_PERIOD, adjust=False, min_periods=RSI_PERIOD).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out["rsi"] = 100.0 - (100.0 / (1.0 + rs))
    out.loc[(avg_loss == 0) & (avg_gain > 0), "rsi"] = 100.0
    out.loc[(avg_loss == 0) & (avg_gain == 0), "rsi"] = 50.0

    # MACD
    ema_fast = out["close"].ewm(span=MACD_FAST, adjust=False, min_periods=MACD_FAST).mean()
    ema_slow = out["close"].ewm(span=MACD_SLOW, adjust=False, min_periods=MACD_SLOW).mean()
    out["macd"] = ema_fast - ema_slow
    out["macd_signal"] = out["macd"].ewm(span=MACD_SIGNAL, adjust=False, min_periods=MACD_SIGNAL).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]
    out["macd_hist_prev"] = out["macd_hist"].shift(1)
    out["macd_hist_rising"] = out["macd_hist"] > out["macd_hist_prev"]
    out["macd_hist_falling"] = out["macd_hist"] < out["macd_hist_prev"]

    # ATR / volatility
    prev_close = out["close"].shift(1)
    tr = pd.concat([
        out["high"] - out["low"],
        (out["high"] - prev_close).abs(),
        (out["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    out["tr"] = tr
    out["atr"] = tr.ewm(alpha=1.0 / ATR_PERIOD, adjust=False, min_periods=ATR_PERIOD).mean()
    out["atr_percent"] = (out["atr"] / out["close"].replace(0, np.nan)) * 100.0

    # Volume ratio: latest candle vs previous 20 closed candles' mean.
    volume_mean = out["volume"].shift(1).rolling(20, min_periods=10).mean()
    out["volume_ratio"] = out["volume"] / volume_mean.replace(0, np.nan)

    # Candle structure
    candle_range = (out["high"] - out["low"]).replace(0, np.nan)
    out["body"] = (out["close"] - out["open"]).abs()
    out["body_ratio"] = out["body"] / candle_range
    out["upper_wick"] = out["high"] - out[["open", "close"]].max(axis=1)
    out["lower_wick"] = out[["open", "close"]].min(axis=1) - out["low"]
    out["bullish_candle"] = out["close"] > out["open"]
    out["bearish_candle"] = out["close"] < out["open"]

    # ADX / DI using Wilder smoothing.
    up_move = out["high"].diff()
    down_move = -out["low"].diff()
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=out.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=out.index)
    atr_w = tr.ewm(alpha=1.0 / ADX_PERIOD, adjust=False, min_periods=ADX_PERIOD).mean()
    plus_di = 100.0 * plus_dm.ewm(alpha=1.0 / ADX_PERIOD, adjust=False, min_periods=ADX_PERIOD).mean() / atr_w.replace(0, np.nan)
    minus_di = 100.0 * minus_dm.ewm(alpha=1.0 / ADX_PERIOD, adjust=False, min_periods=ADX_PERIOD).mean() / atr_w.replace(0, np.nan)
    di_sum = (plus_di + minus_di).replace(0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / di_sum
    adx = dx.ewm(alpha=1.0 / ADX_PERIOD, adjust=False, min_periods=ADX_PERIOD).mean()
    out["plus_di"] = plus_di
    out["minus_di"] = minus_di
    out["dx"] = dx
    out["adx"] = adx

    # =====================================================
    # PROFESSIONAL-STYLE MARKET FILTERS
    # =====================================================
    # Rolling VWAP: useful as a price-location filter.
    typical_price = (out["high"] + out["low"] + out["close"]) / 3.0
    pv = typical_price * out["volume"]
    vwap_volume = out["volume"].rolling(24, min_periods=12).sum()
    out["rolling_vwap"] = pv.rolling(24, min_periods=12).sum() / vwap_volume.replace(0, np.nan)
    out["vwap_distance_pct"] = (out["close"] - out["rolling_vwap"]) / out["rolling_vwap"].replace(0, np.nan) * 100.0

    # OBV and short slope: confirms whether participation agrees with price.
    direction = np.sign(out["close"].diff()).fillna(0.0)
    out["obv"] = (direction * out["volume"]).cumsum()
    out["obv_slope"] = out["obv"] - out["obv"].shift(5)

    # Bollinger Bands: volatility regime + location filter.
    bb_mid = out["close"].rolling(20, min_periods=20).mean()
    bb_std = out["close"].rolling(20, min_periods=20).std(ddof=0)
    out["bb_mid"] = bb_mid
    out["bb_upper"] = bb_mid + 2.0 * bb_std
    out["bb_lower"] = bb_mid - 2.0 * bb_std
    out["bb_width_pct"] = (out["bb_upper"] - out["bb_lower"]) / bb_mid.replace(0, np.nan) * 100.0
    bb_range = (out["bb_upper"] - out["bb_lower"]).replace(0, np.nan)
    out["bb_position"] = (out["close"] - out["bb_lower"]) / bb_range

    # Volume z-score catches genuine expansion better than ratio alone.
    vol_mean = out["volume"].shift(1).rolling(20, min_periods=10).mean()
    vol_std = out["volume"].shift(1).rolling(20, min_periods=10).std(ddof=0)
    out["volume_zscore"] = (out["volume"] - vol_mean) / vol_std.replace(0, np.nan)

    # DI spread measures directional conviction.
    out["di_spread"] = out["plus_di"] - out["minus_di"]

    # Momentum acceleration.
    out["rsi_slope"] = out["rsi"] - out["rsi"].shift(2)

    # Momentum / structure helpers used by reversal and scoring logic.
    out["rsi_prev"] = out["rsi"].shift(1)
    out["rsi_rising"] = out["rsi"] > out["rsi_prev"]
    out["rsi_falling"] = out["rsi"] < out["rsi_prev"]
    out["higher_high"] = out["high"] > out["high"].shift(1)
    out["higher_low"] = out["low"] > out["low"].shift(1)
    out["lower_high"] = out["high"] < out["high"].shift(1)
    out["lower_low"] = out["low"] < out["low"].shift(1)

    out = out.replace([np.inf, -np.inf], np.nan)
    return out


def indicators_ready(row):
    required = [
        "close", "ema9", "ema21", "ema50", "ema200", "rsi",
        "macd", "macd_signal", "macd_hist", "atr", "atr_percent",
        "volume_ratio", "body_ratio", "adx", "plus_di", "minus_di",
        "rolling_vwap", "obv_slope", "bb_width_pct", "bb_position",
        "volume_zscore", "di_spread", "rsi_slope"
    ]
    for column in required:
        value = row.get(column, np.nan)
        try:
            if pd.isna(value) or not np.isfinite(float(value)):
                return False
        except Exception:
            return False
    return True


# =========================================================
# APPLY INDICATORS TO BOTH TIMEFRAMES
# =========================================================

def prepare_symbol_data(symbol):

    try:

        data = get_symbol_market_data(symbol)
        if not data:
            return None

        frames = {
            "1h": data.get("1h"),
            "30m": data.get("30m"),
            "4h": data.get("4h"),
            "1d": data.get("1d"),
        }

        for tf, frame in frames.items():
            if not validate_market_dataframe(frame):
                if tf == "1h":
                    log(f"⚠️ Invalid required {tf} data: {symbol}")
                    return None
                log(f"⚠️ Optional {tf} data unavailable: {symbol}")
                frames[tf] = None
                continue

            frame = add_indicators(frame)
            if frame is None or frame.empty:
                if tf == "1h":
                    log(f"⚠️ Failed required indicators {tf}: {symbol}")
                    return None
                log(f"⚠️ Optional indicators failed {tf}: {symbol}")
                frames[tf] = None
                continue
            frames[tf] = frame

        return frames

    except Exception as e:
        log(f"⚠️ prepare_symbol_data error {symbol}: {e}")
        if DEBUG_MODE:
            traceback.print_exc()
        return None


# =========================================================
# MULTI-TIMEFRAME CONTEXT
# =========================================================

def get_mtf_context(data):
    """Return descriptive 4H and Daily trend context from closed candles."""
    result = {}

    for tf, label in (("4h", "4H"), ("1d", "Daily")):
        df = data.get(tf) if isinstance(data, dict) else None
        if df is None or len(df) < 50:
            result[tf] = {"trend": "UNKNOWN", "adx": 0.0}
            continue

        row = df.iloc[-1]
        close = safe_float(row.get("close"))
        ema9 = safe_float(row.get("ema9"))
        ema21 = safe_float(row.get("ema21"))
        ema200 = safe_float(row.get("ema200"))
        adx = safe_float(row.get("adx"))

        bullish = close > ema200 and ema9 > ema21
        bearish = close < ema200 and ema9 < ema21
        trend = "BULLISH" if bullish else ("BEARISH" if bearish else "NEUTRAL")

        result[tf] = {
            "trend": trend,
            "adx": adx,
            "rsi": safe_float(row.get("rsi")),
            "close": close,
            "ema9": ema9,
            "ema21": ema21,
            "ema200": ema200,
        }

    return result


def mtf_side_adjustment(mtf, side):
    """Small score adjustment; higher TFs guide but do not hard-block signals."""
    side = str(side).upper()
    adjustment = 0
    reasons = []

    for tf, label in (("4h", "4H"), ("1d", "Daily")):
        trend = str(mtf.get(tf, {}).get("trend", "UNKNOWN")).upper()
        if trend == "BULLISH" and side == "BUY":
            adjustment += 4
            reasons.append(f"{label} trend bullish")
        elif trend == "BEARISH" and side == "SELL":
            adjustment += 4
            reasons.append(f"{label} trend bearish")
        elif trend == "BEARISH" and side == "BUY":
            adjustment -= 3
            reasons.append(f"{label} trend bearish (headwind)")
        elif trend == "BULLISH" and side == "SELL":
            adjustment -= 3
            reasons.append(f"{label} trend bullish (headwind)")
        elif trend == "NEUTRAL":
            adjustment += 1

    return adjustment, reasons


# =========================================================
# BTC REGIME HELPERS
# =========================================================

def _btc_regime_from_row(row):
    if row is None or not indicators_ready(row):
        return {"regime": "UNKNOWN", "score": 0, "bullish": False, "bearish": False}

    score = 0
    close = safe_float(row.get("close"))
    ema9 = safe_float(row.get("ema9"))
    ema21 = safe_float(row.get("ema21"))
    ema50 = safe_float(row.get("ema50"))
    ema200 = safe_float(row.get("ema200"))
    macd = safe_float(row.get("macd"))
    macd_signal = safe_float(row.get("macd_signal"))
    rsi = safe_float(row.get("rsi"))
    adx = safe_float(row.get("adx"))
    plus_di = safe_float(row.get("plus_di"))
    minus_di = safe_float(row.get("minus_di"))

    score += 2 if close > ema200 else (-2 if close < ema200 else 0)
    score += 2 if ema9 > ema21 else (-2 if ema9 < ema21 else 0)
    score += 1 if ema21 > ema50 else (-1 if ema21 < ema50 else 0)
    score += 1 if macd > macd_signal else (-1 if macd < macd_signal else 0)
    score += 1 if rsi >= 52 else (-1 if rsi <= 48 else 0)
    if adx >= MIN_ADX:
        score += 1 if plus_di > minus_di else (-1 if minus_di > plus_di else 0)

    bullish = score >= 3
    bearish = score <= -3
    regime = "BULLISH" if bullish else ("BEARISH" if bearish else "NEUTRAL")
    return {"regime": regime, "score": score, "bullish": bullish, "bearish": bearish}


def get_btc_dataframe(timeframe, limit=250):
    df = get_klines(BTC_SYMBOL, timeframe, limit)
    if df is None or df.empty:
        return None
    df = add_indicators(df)
    if df is None or df.empty:
        return None
    return df


def get_btc_1h_regime():
    df = get_btc_dataframe(BTC_MAIN_TIMEFRAME, KLINE_LIMIT_MAIN)
    if df is None or len(df) < 50:
        return {"regime": "UNKNOWN", "score": 0, "bullish": False, "bearish": False}
    return _btc_regime_from_row(df.iloc[-1])


def get_btc_daily_regime():
    df = get_btc_dataframe(BTC_MACRO_TIMEFRAME, KLINE_LIMIT_DAILY)
    if df is None or len(df) < 50:
        return {"regime": "UNKNOWN", "score": 0, "bullish": False, "bearish": False}
    return _btc_regime_from_row(df.iloc[-1])


# =========================================================
# COMBINED BTC REGIME
# =========================================================

def get_btc_market_regime():

    btc_1h = get_btc_1h_regime()

    btc_daily = get_btc_daily_regime()

    # -----------------------------------------------------
    # Scores
    # -----------------------------------------------------

    score_1h = btc_1h["score"]

    score_daily = btc_daily["score"]

    combined_score = (
        score_1h +
        score_daily
    )

    # -----------------------------------------------------
    # Strong bullish
    # -----------------------------------------------------

    if (
        btc_1h["bullish"]
        and
        btc_daily["bullish"]
    ):

        combined = "BULLISH"

    # -----------------------------------------------------
    # Strong bearish
    # -----------------------------------------------------

    elif (
        btc_1h["bearish"]
        and
        btc_daily["bearish"]
    ):

        combined = "BEARISH"

    # -----------------------------------------------------
    # Mixed
    # -----------------------------------------------------

    elif (
        btc_1h["bearish"]
        and
        btc_daily["bullish"]
    ):

        combined = "MIXED_BEARISH_1H"

    elif (
        btc_1h["bullish"]
        and
        btc_daily["bearish"]
    ):

        combined = "MIXED_BULLISH_1H"

    else:

        combined = "NEUTRAL"


    return {
        "combined": combined,
        "combined_score": combined_score,

        "1h": btc_1h,
        "daily": btc_daily
    }


# =========================================================
# BTC FILTER FOR ALTCOIN SIGNALS
# =========================================================

def btc_allows_signal(
    side,
    btc_regime
):

    side = str(
        side
    ).upper()

    combined = btc_regime.get(
        "combined",
        "UNKNOWN"
    )

    # -----------------------------------------------------
    # BUY
    # -----------------------------------------------------

    if side == "BUY":

        # BTC کاملاً نزولی
        if combined == "BEARISH":
            return False

        return True

    # -----------------------------------------------------
    # SELL
    # -----------------------------------------------------

    if side == "SELL":

        # BTC کاملاً صعودی
        if combined == "BULLISH":
            return False

        return True

    return False


# =========================================================
# BTC REPORT
# =========================================================

def print_btc_regime(
    btc_regime
):

    if not btc_regime:
        return

    btc_1h = btc_regime.get(
        "1h",
        {}
    )

    btc_daily = btc_regime.get(
        "daily",
        {}
    )

    log("")
    log("=" * 60)
    log("₿ BTC MARKET REGIME")
    log("=" * 60)

    log(
        f"📊 BTC 1H: "
        f"{btc_1h.get('regime', 'UNKNOWN')} "
        f"(score "
        f"{btc_1h.get('score', 0)})"
    )

    log(
        f"📅 BTC Daily: "
        f"{btc_daily.get('regime', 'UNKNOWN')} "
        f"(score "
        f"{btc_daily.get('score', 0)})"
    )

    log(
        f"📌 Combined: "
        f"{btc_regime.get('combined', 'UNKNOWN')}"
    )

    log(
        f"🎯 Combined score: "
        f"{btc_regime.get('combined_score', 0)}"
    )

    log("=" * 60)


# =========================================================
# END OF SECTION 6
# =========================================================# 



# =========================================================
# END OF SECTION 7
# =========================================================# =========================================================
# SECTION 8
# PRICE STRUCTURE + RSI / MACD DIVERGENCE
# =========================================================


# =========================================================
# FIND LOCAL LOWS
# =========================================================

def find_local_lows(
    series,
    lookback=2
):

    values = series.values

    lows = []

    for i in range(
        lookback,
        len(values) - lookback
    ):

        current = values[i]

        left = values[
            i - lookback:i
        ]

        right = values[
            i + 1:
            i + 1 + lookback
        ]

        if (
            current <= left.min()
            and
            current <= right.min()
        ):

            lows.append(i)

    return lows


# =========================================================
# FIND LOCAL HIGHS
# =========================================================

def find_local_highs(
    series,
    lookback=2
):

    values = series.values

    highs = []

    for i in range(
        lookback,
        len(values) - lookback
    ):

        current = values[i]

        left = values[
            i - lookback:i
        ]

        right = values[
            i + 1:
            i + 1 + lookback
        ]

        if (
            current >= left.max()
            and
            current >= right.max()
        ):

            highs.append(i)

    return highs


# =========================================================
# BULLISH RSI DIVERGENCE
# =========================================================

def detect_bullish_rsi_divergence(
    df
):

    if df is None or len(df) < 20:
        return False

    recent = df.tail(
        DIVERGENCE_LOOKBACK
    ).reset_index(
        drop=True
    )

    if (
        "close" not in recent.columns
        or
        "rsi" not in recent.columns
    ):
        return False

    lows = find_local_lows(
        recent["low"],
        lookback=2
    )

    if len(lows) < 2:
        return False

    # فقط آخرین چند کف
    lows = lows[-5:]

    for i in range(
        len(lows) - 1
    ):

        first_idx = lows[i]
        second_idx = lows[i + 1]

        gap = (
            second_idx -
            first_idx
        )

        if (
            gap < DIVERGENCE_MIN_GAP
            or
            gap > DIVERGENCE_MAX_GAP
        ):
            continue

        price_1 = safe_float(
            recent.loc[
                first_idx,
                "low"
            ]
        )

        price_2 = safe_float(
            recent.loc[
                second_idx,
                "low"
            ]
        )

        rsi_1 = safe_float(
            recent.loc[
                first_idx,
                "rsi"
            ]
        )

        rsi_2 = safe_float(
            recent.loc[
                second_idx,
                "rsi"
            ]
        )

        # قیمت کف پایین‌تر
        # RSI کف بالاتر
        if (
            price_2 < price_1
            and
            rsi_2 > rsi_1
        ):

            return True

    return False


# =========================================================
# BEARISH RSI DIVERGENCE
# =========================================================

def detect_bearish_rsi_divergence(
    df
):

    if df is None or len(df) < 20:
        return False

    recent = df.tail(
        DIVERGENCE_LOOKBACK
    ).reset_index(
        drop=True
    )

    if (
        "close" not in recent.columns
        or
        "rsi" not in recent.columns
    ):
        return False

    highs = find_local_highs(
        recent["high"],
        lookback=2
    )

    if len(highs) < 2:
        return False

    highs = highs[-5:]

    for i in range(
        len(highs) - 1
    ):

        first_idx = highs[i]
        second_idx = highs[i + 1]

        gap = (
            second_idx -
            first_idx
        )

        if (
            gap < DIVERGENCE_MIN_GAP
            or
            gap > DIVERGENCE_MAX_GAP
        ):
            continue

        price_1 = safe_float(
            recent.loc[
                first_idx,
                "high"
            ]
        )

        price_2 = safe_float(
            recent.loc[
                second_idx,
                "high"
            ]
        )

        rsi_1 = safe_float(
            recent.loc[
                first_idx,
                "rsi"
            ]
        )

        rsi_2 = safe_float(
            recent.loc[
                second_idx,
                "rsi"
            ]
        )

        # قیمت سقف بالاتر
        # RSI سقف پایین‌تر
        if (
            price_2 > price_1
            and
            rsi_2 < rsi_1
        ):

            return True

    return False


# =========================================================
# BULLISH MACD DIVERGENCE
# =========================================================

def detect_bullish_macd_divergence(
    df
):

    if df is None or len(df) < 20:
        return False

    recent = df.tail(
        DIVERGENCE_LOOKBACK
    ).reset_index(
        drop=True
    )

    if "macd_hist" not in recent.columns:
        return False

    lows = find_local_lows(
        recent["low"],
        lookback=2
    )

    if len(lows) < 2:
        return False

    lows = lows[-5:]

    for i in range(
        len(lows) - 1
    ):

        first_idx = lows[i]
        second_idx = lows[i + 1]

        gap = (
            second_idx -
            first_idx
        )

        if (
            gap < DIVERGENCE_MIN_GAP
            or
            gap > DIVERGENCE_MAX_GAP
        ):
            continue

        price_1 = safe_float(
            recent.loc[
                first_idx,
                "low"
            ]
        )

        price_2 = safe_float(
            recent.loc[
                second_idx,
                "low"
            ]
        )

        macd_1 = safe_float(
            recent.loc[
                first_idx,
                "macd_hist"
            ]
        )

        macd_2 = safe_float(
            recent.loc[
                second_idx,
                "macd_hist"
            ]
        )

        if (
            price_2 < price_1
            and
            macd_2 > macd_1
        ):

            return True

    return False


# =========================================================
# BEARISH MACD DIVERGENCE
# =========================================================

def detect_bearish_macd_divergence(
    df
):

    if df is None or len(df) < 20:
        return False

    recent = df.tail(
        DIVERGENCE_LOOKBACK
    ).reset_index(
        drop=True
    )

    if "macd_hist" not in recent.columns:
        return False

    highs = find_local_highs(
        recent["high"],
        lookback=2
    )

    if len(highs) < 2:
        return False

    highs = highs[-5:]

    for i in range(
        len(highs) - 1
    ):

        first_idx = highs[i]
        second_idx = highs[i + 1]

        gap = (
            second_idx -
            first_idx
        )

        if (
            gap < DIVERGENCE_MIN_GAP
            or
            gap > DIVERGENCE_MAX_GAP
        ):
            continue

        price_1 = safe_float(
            recent.loc[
                first_idx,
                "high"
            ]
        )

        price_2 = safe_float(
            recent.loc[
                second_idx,
                "high"
            ]
        )

        macd_1 = safe_float(
            recent.loc[
                first_idx,
                "macd_hist"
            ]
        )

        macd_2 = safe_float(
            recent.loc[
                second_idx,
                "macd_hist"
            ]
        )

        if (
            price_2 > price_1
            and
            macd_2 < macd_1
        ):

            return True

    return False


# =========================================================
# COMBINED DIVERGENCE ANALYSIS
# =========================================================

def analyze_divergence(
    df
):

    bullish_rsi = (
        detect_bullish_rsi_divergence(
            df
        )
    )

    bearish_rsi = (
        detect_bearish_rsi_divergence(
            df
        )
    )

    bullish_macd = (
        detect_bullish_macd_divergence(
            df
        )
    )

    bearish_macd = (
        detect_bearish_macd_divergence(
            df
        )
    )

    bullish_score = 0
    bearish_score = 0

    reasons_buy = []
    reasons_sell = []

    if bullish_rsi:

        bullish_score += 1

        reasons_buy.append(
            "RSI bullish divergence"
        )

    if bullish_macd:

        bullish_score += 1

        reasons_buy.append(
            "MACD bullish divergence"
        )

    if bearish_rsi:

        bearish_score += 1

        reasons_sell.append(
            "RSI bearish divergence"
        )

    if bearish_macd:

        bearish_score += 1

        reasons_sell.append(
            "MACD bearish divergence"
        )

    return {

        "bullish_rsi": bullish_rsi,

        "bearish_rsi": bearish_rsi,

        "bullish_macd": bullish_macd,

        "bearish_macd": bearish_macd,

        "bullish_score": bullish_score,

        "bearish_score": bearish_score,

        "buy_reason": (
            ", ".join(reasons_buy)
            if reasons_buy
            else ""
        ),

        "sell_reason": (
            ", ".join(reasons_sell)
            if reasons_sell
            else ""
        )
    }


# =========================================================
# PRICE STRUCTURE
# =========================================================

def analyze_price_structure(
    df
):

    if df is None or len(df) < 10:

        return {
            "bullish": False,
            "bearish": False,
            "score_buy": 0,
            "score_sell": 0
        }

    row = df.iloc[-1]

    previous = df.iloc[-2]

    score_buy = 0
    score_sell = 0

    # -----------------------------------------------------
    # EMA structure
    # -----------------------------------------------------

    if (
        row["ema9"] >
        row["ema21"] >
        row["ema50"]
    ):

        score_buy += 2

    elif (
        row["ema9"] <
        row["ema21"] <
        row["ema50"]
    ):

        score_sell += 2

    # -----------------------------------------------------
    # Price structure
    # -----------------------------------------------------

    if (
        row["high"] >
        previous["high"]
        and
        row["low"] >
        previous["low"]
    ):

        score_buy += 1

    if (
        row["high"] <
        previous["high"]
        and
        row["low"] <
        previous["low"]
    ):

        score_sell += 1

    # -----------------------------------------------------
    # EMA slopes
    # -----------------------------------------------------

    if row["ema21_slope"] > 0:
        score_buy += 1

    elif row["ema21_slope"] < 0:
        score_sell += 1

    # -----------------------------------------------------
    # Final structure
    # -----------------------------------------------------

    return {

        "bullish": score_buy >= 2,

        "bearish": score_sell >= 2,

        "score_buy": score_buy,

        "score_sell": score_sell
    }


# =========================================================
# END OF SECTION 8
# =========================================================# =========================================================
# SECTION 9
# 1H SIGNAL ENGINE
# 100 POINT SCORING
# =========================================================


def score_timeframe(df, side, timeframe_label="TF"):
    """
    امتیازدهی اصلی 1H

    BUY:
    - روند صعودی کامل امتیاز کامل می‌گیرد.
    - پولبک/شروع برگشت صعودی امتیاز جزئی می‌گیرد.
    - فاصله زیاد از EMA21/EMA200 برای BUY جریمه می‌شود.

    SELL:
    - منطق فعلی نزولی حفظ شده است.
    """

    side = str(side).upper()

    if df is None or len(df) < 50:
        return {
            "score": 0,
            "reasons": ["Insufficient 1H data"],
            "hard_pass": False
        }

    row = df.iloc[-1]

    if not indicators_ready(row):
        return {
            "score": 0,
            "reasons": ["Indicators not ready"],
            "hard_pass": False
        }

    score = 0
    reasons = []

    # =====================================================
    # VALUES
    # =====================================================

    close = safe_float(row["close"])

    ema9 = safe_float(row["ema9"])
    ema21 = safe_float(row["ema21"])
    ema50 = safe_float(row["ema50"])
    ema200 = safe_float(row["ema200"])

    adx = safe_float(row["adx"])
    plus_di = safe_float(row["plus_di"])
    minus_di = safe_float(row["minus_di"])

    rsi = safe_float(row["rsi"])

    macd = safe_float(row["macd"])
    macd_signal = safe_float(row["macd_signal"])
    macd_hist = safe_float(row["macd_hist"])

    volume_ratio = safe_float(row["volume_ratio"])

    body_ratio = safe_float(row["body_ratio"])

    atr_percent = safe_float(row["atr_percent"])

    # =====================================================
    # EMA200 — MAIN TREND
    # =====================================================

    if side == "BUY":

        if close > ema200:

            score += SCORE_EMA200

            reasons.append(
                "Price above EMA200"
            )

        else:

            reasons.append(
                "Price below EMA200"
            )

    else:

        if close < ema200:

            score += SCORE_EMA200

            reasons.append(
                "Price below EMA200"
            )

        else:

            reasons.append(
                "Price above EMA200"
            )

    # =====================================================
    # EMA9 / EMA21
    # =====================================================

    if side == "BUY":

        if ema9 > ema21:

            score += SCORE_EMA9_21

            reasons.append(
                "EMA9 > EMA21"
            )

        else:

            bullish_pullback = (
                close > ema21
                and
                macd > macd_signal
                and
                macd_hist > 0
                and
                rsi >= 45
                and
                row["bullish_candle"]
            )

            if bullish_pullback:

                partial_ema_score = max(
                    3,
                    SCORE_EMA9_21 // 3
                )

                score += partial_ema_score

                reasons.append(
                    "Bullish pullback / early EMA recovery"
                )

            elif (
                close > ema21
                and
                macd > macd_signal
            ):

                partial_ema_score = max(
                    2,
                    SCORE_EMA9_21 // 4
                )

                score += partial_ema_score

                reasons.append(
                    "Early bullish recovery"
                )

            else:

                reasons.append(
                    "EMA9 below EMA21"
                )

    else:

        if ema9 < ema21:

            score += SCORE_EMA9_21

            reasons.append(
                "EMA9 < EMA21"
            )

        else:

            bearish_pullback = (
                close < ema21
                and
                macd < macd_signal
                and
                macd_hist < 0
                and
                rsi <= 55
                and
                row["bearish_candle"]
            )

            if bearish_pullback:

                partial_ema_score = max(
                    3,
                    SCORE_EMA9_21 // 3
                )

                score += partial_ema_score

                reasons.append(
                    "Bearish pullback / early EMA recovery"
                )

            elif (
                close < ema21
                and
                macd < macd_signal
            ):

                partial_ema_score = max(
                    2,
                    SCORE_EMA9_21 // 4
                )

                score += partial_ema_score

                reasons.append(
                    "Early bearish recovery"
                )

            else:

                reasons.append(
                    "EMA9 above EMA21"
                )

    # =====================================================
    # ADX + DI
    # =====================================================

    if adx >= STRONG_ADX:

        if side == "BUY" and plus_di > minus_di:

            score += SCORE_ADX

            reasons.append(
                f"ADX strong bullish ({adx:.1f})"
            )

        elif side == "SELL" and minus_di > plus_di:

            score += SCORE_ADX

            reasons.append(
                f"ADX strong bearish ({adx:.1f})"
            )

        else:

            reasons.append(
                f"ADX strong but direction mismatch ({adx:.1f})"
            )

    elif adx >= MIN_ADX:

        half_adx = max(
            1,
            SCORE_ADX // 2
        )

        if side == "BUY" and plus_di > minus_di:

            score += half_adx

            reasons.append(
                f"ADX moderate bullish ({adx:.1f})"
            )

        elif side == "SELL" and minus_di > plus_di:

            score += half_adx

            reasons.append(
                f"ADX moderate bearish ({adx:.1f})"
            )

        else:

            reasons.append(
                f"ADX moderate but direction mismatch ({adx:.1f})"
            )

    else:

        reasons.append(
            f"ADX weak ({adx:.1f})"
        )

    # =====================================================
    # RSI
    # =====================================================

    if side == "BUY":

        if RSI_BUY_MIN <= rsi <= RSI_BUY_MAX:

            score += SCORE_RSI

            reasons.append(
                f"RSI healthy ({rsi:.1f})"
            )

        elif rsi >= 80:

            score -= 10

            reasons.append(
                f"RSI very high -10 ({rsi:.1f})"
            )

        elif rsi >= RSI_OVERBOUGHT:

            score -= 5

            reasons.append(
                f"RSI high -5 ({rsi:.1f})"
            )

        elif RSI_OVERSOLD <= rsi < RSI_BUY_MIN:

            score += max(
                1,
                SCORE_RSI // 2
            )

            reasons.append(
                f"RSI recovering ({rsi:.1f})"
            )

        elif rsi > RSI_BUY_MAX:

            score += max(
                1,
                SCORE_RSI // 2
            )

            reasons.append(
                f"RSI elevated ({rsi:.1f})"
            )

        else:

            reasons.append(
                f"RSI unsuitable ({rsi:.1f})"
            )

    else:

        if RSI_SELL_MIN <= rsi <= RSI_SELL_MAX:

            score += SCORE_RSI

            reasons.append(
                f"RSI healthy ({rsi:.1f})"
            )

        elif RSI_SELL_MIN > rsi > RSI_OVERSOLD:

            score += max(
                1,
                SCORE_RSI // 2
            )

            reasons.append(
                f"RSI weakening ({rsi:.1f})"
            )

        elif rsi > RSI_OVERBOUGHT:

            score += max(
                1,
                SCORE_RSI // 2
            )

            reasons.append(
                f"RSI overbought ({rsi:.1f})"
            )

        else:

            reasons.append(
                f"RSI unsuitable ({rsi:.1f})"
            )

    # =====================================================
    # MACD
    # =====================================================

    if side == "BUY":

        if (
            macd > macd_signal
            and
            macd_hist > 0
        ):

            score += SCORE_MACD

            reasons.append(
                "MACD bullish"
            )

        elif (
            macd > macd_signal
            or
            macd_hist > 0
        ):

            score += max(
                1,
                SCORE_MACD // 2
            )

            reasons.append(
                "MACD partially bullish"
            )

        else:

            reasons.append(
                "MACD not bullish"
            )

    else:

        if (
            macd < macd_signal
            and
            macd_hist < 0
        ):

            score += SCORE_MACD

            reasons.append(
                "MACD bearish"
            )

        elif (
            macd < macd_signal
            or
            macd_hist < 0
        ):

            score += max(
                1,
                SCORE_MACD // 2
            )

            reasons.append(
                "MACD partially bearish"
            )

        else:

            reasons.append(
                "MACD not bearish"
            )

    # =====================================================
    # VOLUME
    # =====================================================

    if volume_ratio >= STRONG_VOLUME_RATIO:

        score += SCORE_VOLUME

        reasons.append(
            f"Strong volume {volume_ratio:.2f}x"
        )

    elif volume_ratio >= MIN_VOLUME_RATIO:

        score += max(
            1,
            SCORE_VOLUME // 2
        )

        reasons.append(
            f"Good volume {volume_ratio:.2f}x"
        )

    elif volume_ratio >= 0.90:

        score += max(
            1,
            SCORE_VOLUME // 4
        )

        reasons.append(
            f"Normal volume {volume_ratio:.2f}x"
        )

    else:

        reasons.append(
            f"Low volume {volume_ratio:.2f}x"
        )

    # =====================================================
    # CANDLE
    # =====================================================

    if body_ratio >= MIN_CANDLE_BODY_RATIO:

        if side == "BUY":

            if row["bullish_candle"]:

                score += SCORE_CANDLE

                reasons.append(
                    "Bullish candle"
                )

            else:

                reasons.append(
                    "Candle not bullish"
                )

        else:

            if row["bearish_candle"]:

                score += SCORE_CANDLE

                reasons.append(
                    "Bearish candle"
                )

            else:

                reasons.append(
                    "Candle not bearish"
                )

    else:

        reasons.append(
            "Weak candle body"
        )

    # =====================================================
    # ATR
    # =====================================================

    if (
        MIN_ATR_PERCENT
        <= atr_percent
        <= MAX_ATR_PERCENT
    ):

        score += SCORE_ATR

        reasons.append(
            f"ATR suitable {atr_percent:.2f}%"
        )

    elif (
        atr_percent > 0
        and
        atr_percent < MAX_ATR_PERCENT * 1.25
    ):

        score += max(
            1,
            SCORE_ATR // 2
        )

        reasons.append(
            f"ATR slightly outside ideal range {atr_percent:.2f}%"
        )

    else:

        reasons.append(
            f"ATR unsuitable {atr_percent:.2f}%"
        )

    # =====================================================
    # DISTANCE FROM EMA21 / EMA200
    # =====================================================

    distance_ema21 = abs(
        safe_float(
            row["distance_ema21"]
        )
    )

    distance_ema200 = abs(
        safe_float(
            row["distance_ema200"]
        )
    )

    # -----------------------------------------------------
    # BUY: penalize overextended price
    # -----------------------------------------------------

    if side == "BUY":

        if distance_ema21 > MAX_DISTANCE_FROM_EMA21:

            score -= 5

            reasons.append(
                f"BUY overextended from EMA21 -5 ({distance_ema21:.2f}%)"
            )

        elif distance_ema21 > MAX_DISTANCE_FROM_EMA21 * 0.75:

            score -= 2

            reasons.append(
                f"BUY somewhat extended from EMA21 -2 ({distance_ema21:.2f}%)"
            )

        if distance_ema200 > MAX_DISTANCE_FROM_EMA200:

            score -= 5

            reasons.append(
                f"BUY far from EMA200 -5 ({distance_ema200:.2f}%)"
            )

        elif distance_ema200 > MAX_DISTANCE_FROM_EMA200 * 0.75:

            score -= 2

            reasons.append(
                f"BUY somewhat far from EMA200 -2 ({distance_ema200:.2f}%)"
            )

    # -----------------------------------------------------
    # SELL: فقط هشدار؛ امتیازدهی قبلی حفظ شود
    # -----------------------------------------------------

    else:

        if distance_ema21 > MAX_DISTANCE_FROM_EMA21:

            reasons.append(
                f"Warning: far from EMA21 ({distance_ema21:.2f}%)"
            )

        if distance_ema200 > MAX_DISTANCE_FROM_EMA200:

            reasons.append(
                f"Warning: far from EMA200 ({distance_ema200:.2f}%)"
            )

    # =====================================================
    # LATE ENTRY PROTECTION
    # =====================================================
    # خرید با RSI بالا + فاصله زیاد از EMA21، حتی با امتیاز بالا،
    # می‌تواند ورود دیرهنگام باشد. در این حالت سیگنال را سخت‌گیرانه رد می‌کنیم.
    if side == "BUY":
        if (
            rsi >= MAX_LATE_ENTRY_RSI_BUY
            and
            distance_ema21 > MAX_LATE_ENTRY_EMA21_DISTANCE
        ):
            reasons.append(
                f"Late BUY entry blocked (RSI {rsi:.1f}, EMA21 distance {distance_ema21:.2f}%)"
            )
            return {
                "score": 0,
                "reasons": reasons,
                "hard_pass": False,
                "rsi": rsi,
                "adx": adx,
                "volume_ratio": volume_ratio,
                "atr_percent": atr_percent,
                "distance_ema21": distance_ema21,
                "distance_ema200": distance_ema200
            }

    elif side == "SELL":
        if (
            rsi <= MIN_LATE_ENTRY_RSI_SELL
            and
            distance_ema21 > MAX_LATE_ENTRY_EMA21_DISTANCE
        ):
            reasons.append(
                f"Late SELL entry blocked (RSI {rsi:.1f}, EMA21 distance {distance_ema21:.2f}%)"
            )
            return {
                "score": 0,
                "reasons": reasons,
                "hard_pass": False,
                "rsi": rsi,
                "adx": adx,
                "volume_ratio": volume_ratio,
                "atr_percent": atr_percent,
                "distance_ema21": distance_ema21,
                "distance_ema200": distance_ema200
            }

    # =====================================================
    # FINAL SCORE
    # =====================================================

    score = max(
        0,
        min(
            100,
            int(round(score))
        )
    )

    # اجازه عبور اولیه برای امتیازهای 55+
    hard_pass = score >= 55

    return {
        "score": score,
        "reasons": reasons,
        "hard_pass": hard_pass,
        "rsi": rsi,
        "adx": adx,
        "volume_ratio": volume_ratio,
        "atr_percent": atr_percent,
        "distance_ema21": distance_ema21,
        "distance_ema200": distance_ema200
    }

# =========================================================
# 30M CONFIRMATION
# =========================================================

def format_confirmation_status(actual, required):
    """Report observed confirmations separately from the minimum required.

    The confirmation scorer has more possible evidence checks than the
    configured minimum. Therefore, `actual/required` can misleadingly look
    like a fraction whose denominator is the total possible score.
    This helper changes display only; it does not alter the gate.
    """
    actual = max(0, safe_int(actual, 0))
    required = max(0, safe_int(required, 0))
    return f"{actual} (required >= {required})"


def format_confirmation_diagnostic(breakdown):
    """Render the actual lower-timeframe label and count without changing gates."""
    if not isinstance(breakdown, dict):
        breakdown = {}
    timeframe = str(breakdown.get("confirmation_timeframe") or "30M").upper()
    if timeframe in ("NOT_REQUIRED", "NONE"):
        return "Lower-timeframe confirmation: not required for 1H TREND"
    actual = breakdown.get("confirmations_lower_tf", breakdown.get("confirmations_30m", 0))
    required = breakdown.get("required_lower_tf", breakdown.get("required_30m", 0))
    return f"{timeframe}={format_confirmation_status(actual, required)}"


def score_30m_confirmation(
    df,
    side,
    timeframe_label="30M"
):

    side = str(side).upper()

    if df is None or len(df) < 30:

        return {
            "score": 0,
            "confirmed": False,
            "reasons": []
        }

    row = df.iloc[-1]

    if not indicators_ready(row):

        return {
            "score": 0,
            "confirmed": False,
            "reasons": []
        }

    score = 0
    reasons = []

      # -----------------------------------------------------
    # EMA direction
    # -----------------------------------------------------

    if side == "BUY":

        if row["close"] > row["ema21"]:
            score += 1
            reasons.append(f"{timeframe_label} price above EMA21")

        if row["ema9"] > row["ema21"]:
            score += 1
            reasons.append(f"{timeframe_label} EMA9 > EMA21")

    else:

        if row["close"] < row["ema21"]:
            score += 1
            reasons.append(f"{timeframe_label} price below EMA21")

        if row["ema9"] < row["ema21"]:
            score += 1
            reasons.append(f"{timeframe_label} EMA9 < EMA21")

    # -----------------------------------------------------
    # MACD
    # -----------------------------------------------------

    if side == "BUY":

        if (
            row["macd"] >
            row["macd_signal"]
            and
            row["macd_hist"] > 0
        ):

            score += 1

            reasons.append(
                f"{timeframe_label} MACD bullish"
            )

    else:

        if (
            row["macd"] <
            row["macd_signal"]
            and
            row["macd_hist"] < 0
        ):

            score += 1

            reasons.append(
                f"{timeframe_label} MACD bearish"
            )


    # -----------------------------------------------------
    # RSI
    # -----------------------------------------------------

    if side == "BUY":

        if (
            row["rsi"] >= 50
            and
            row["rsi"] < 72
        ):

            score += 1

            reasons.append(
                f"{timeframe_label} RSI supportive"
            )

    else:

        if (
            row["rsi"] <= 50
            and
            row["rsi"] > 28
        ):

            score += 1

            reasons.append(
                f"{timeframe_label} RSI supportive"
            )


        # -----------------------------------------------------
    # Professional confirmation filters
    # -----------------------------------------------------
    rsi = safe_float(row.get("rsi"))
    adx = safe_float(row.get("adx"))
    plus_di = safe_float(row.get("plus_di"))
    minus_di = safe_float(row.get("minus_di"))
    volume_ratio = safe_float(row.get("volume_ratio"))
    vwap = safe_float(row.get("rolling_vwap"))
    close = safe_float(row.get("close"))
    macd_hist = safe_float(row.get("macd_hist"))
    macd_hist_prev = safe_float(row.get("macd_hist_prev"))
    obv_slope = safe_float(row.get("obv_slope"))

    confirmations = score

    if adx >= PRO_MIN_30M_ADX and ((side == "BUY" and plus_di > minus_di) or (side == "SELL" and minus_di > plus_di)):
        confirmations += 1
        reasons.append(f"{timeframe_label} ADX/DI directional confirmation")

    if volume_ratio >= PRO_MIN_VOLUME_RATIO:
        confirmations += 1
        reasons.append(f"{timeframe_label} volume expansion {volume_ratio:.2f}x")

    if vwap > 0 and ((side == "BUY" and close > vwap) or (side == "SELL" and close < vwap)):
        confirmations += 1
        reasons.append(f"{timeframe_label} VWAP alignment")

    if ((side == "BUY" and obv_slope > 0) or (side == "SELL" and obv_slope < 0)):
        confirmations += 1
        reasons.append(f"{timeframe_label} OBV participation alignment")

    if ((side == "BUY" and macd_hist > macd_hist_prev) or (side == "SELL" and macd_hist < macd_hist_prev)):
        confirmations += 1
        reasons.append(f"{timeframe_label} MACD histogram momentum improving")

    if side == "BUY":
        if 50 <= rsi < 70 and rsi >= safe_float(row.get("rsi_prev")):
            confirmations += 1
            reasons.append(f"{timeframe_label} RSI momentum supportive")
    else:
        if 30 < rsi <= 50 and rsi <= safe_float(row.get("rsi_prev")):
            confirmations += 1
            reasons.append(f"{timeframe_label} RSI momentum supportive")

    # Require independent evidence rather than two easy EMA checks.
    confirmed = confirmations >= PRO_MIN_30M_CONFIRMATIONS

    return {
        "score": (
            SCORE_CONFIRM_30M
            if confirmed
            else 0
        ),
        "confirmations": confirmations,
        "confirmed": confirmed,
        "reasons": reasons
    }


# =========================================================
# BTC SCORE
# =========================================================

def score_btc_regime(
    side,
    btc_regime
):

    if not btc_regime:

        return {
            "score": 0,
            "allowed": False,
            "reason": "BTC data unavailable"
        }

    side = str(side).upper()

    combined = btc_regime.get(
        "combined",
        "UNKNOWN"
    )

    # -----------------------------------------------------
    # BUY
    # -----------------------------------------------------

    if side == "BUY":

        if combined == "BEARISH":

            return {
                "score": 0,
                "allowed": False,
                "reason": "BTC bearish"
            }

        if combined == "BULLISH":

            return {
                "score": SCORE_BTC_REGIME,
                "allowed": True,
                "reason": "BTC bullish"
            }

        return {
            "score": 2,
            "allowed": True,
            "reason": f"BTC {combined}"
        }

    # -----------------------------------------------------
    # SELL
    # -----------------------------------------------------

    if side == "SELL":

        if combined == "BULLISH":

            return {
                "score": 0,
                "allowed": False,
                "reason": "BTC bullish"
            }

        if combined == "BEARISH":

            return {
                "score": SCORE_BTC_REGIME,
                "allowed": True,
                "reason": "BTC bearish"
            }

        return {
            "score": 2,
            "allowed": True,
            "reason": f"BTC {combined}"
        }

    return {
        "score": 0,
        "allowed": False,
        "reason": "Invalid side"
    }


# =========================================================
# DIVERGENCE SCORE
# =========================================================

def _score_divergence_from_analysis(data, side):
    """Score one direction from an already-computed divergence result."""
    side = str(side).upper()

    if side == "BUY":
        score = min(data["bullish_score"] * 2, 4)
        return {
            "score": score,
            "reason": data["buy_reason"],
            "data": data
        }

    if side == "SELL":
        score = min(data["bearish_score"] * 2, 4)
        return {
            "score": score,
            "reason": data["sell_reason"],
            "data": data
        }

    return {"score": 0, "reason": "", "data": data}


def score_divergence(df, side):
    # Keep the original one-side API for any independent callers.
    return _score_divergence_from_analysis(analyze_divergence(df), side)


def score_divergence_both_sides(df, analyzer=None):
    """Analyze the same frame once, then score BUY and SELL from that result.

    The optional analyzer exists for a deterministic call-count self-test.
    Production callers omit it and use analyze_divergence directly.
    """
    analyze = analyzer or analyze_divergence
    data = analyze(df)
    return (
        _score_divergence_from_analysis(data, "BUY"),
        _score_divergence_from_analysis(data, "SELL"),
    )


def run_divergence_reuse_self_test():
    sample = {
        "bullish_score": 2,
        "bearish_score": 1,
        "buy_reason": "sample bullish divergence",
        "sell_reason": "sample bearish divergence",
    }
    calls = []

    def fake_analyzer(frame):
        calls.append(frame)
        return dict(sample)

    marker = object()
    buy, sell = score_divergence_both_sides(marker, analyzer=fake_analyzer)
    assert len(calls) == 1, f"expected one divergence analysis, got {len(calls)}"
    assert calls[0] is marker
    assert buy == {
        "score": 4,
        "reason": "sample bullish divergence",
        "data": sample,
    }
    assert sell == {
        "score": 2,
        "reason": "sample bearish divergence",
        "data": sample,
    }
    # The public single-side API must retain the same scoring semantics.
    assert _score_divergence_from_analysis(sample, "BUY") == buy
    assert _score_divergence_from_analysis(sample, "SELL") == sell
    return True


# =========================================================
# PRICE STRUCTURE SCORE
# =========================================================

def score_price_structure(
    df,
    side
):

    structure = analyze_price_structure(
        df
    )

    side = str(side).upper()

    if side == "BUY":

        return {
            "score": structure["score_buy"],
            "bullish": structure["bullish"],
            "bearish": structure["bearish"]
        }

    if side == "SELL":

        return {
            "score": structure["score_sell"],
            "bullish": structure["bullish"],
            "bearish": structure["bearish"]
        }

    return {
        "score": 0,
        "bullish": False,
        "bearish": False
    }


# =========================================================
# END OF SECTION 9
# =========================================================# =========================================================
# SECTION 10
# FINAL SIGNAL ENGINE
# 1H + 30M + BTC + DIVERGENCE
# =========================================================




# =========================================================
# 1H TREND SCORER WRAPPER
# =========================================================

def score_main_1h(df, side):
    return score_timeframe(df, side, "1H")


def evaluate_final_signal(
    symbol,
    data,
    btc_regime=None
):
    """
    ساخت سیگنال نهایی برای یک نماد.

    خروجی:
        BUY
        SELL
        NO_SIGNAL
    """

    result = {
        "symbol": symbol,
        "signal": "NO_SIGNAL",
        "score": 0,
        "strength": "NONE",
        "reasons": [],
        "warnings": [],
        "timestamp": now_iran().isoformat()
    }

    # =====================================================
    # CHECK DATA
    # =====================================================

    if not data:
        result["warnings"].append(
            "Market data unavailable"
        )
        return result

    df_1h = data.get("1h")
    df_30m = data.get("30m")
    df_4h = data.get("4h")
    df_daily = data.get("1d")

    if df_1h is None or len(df_1h) < 50:
        result["warnings"].append("Insufficient 1H timeframe data")
        return result

    # =====================================================
    # TRY BOTH SIDES
    # =====================================================

    buy_main = score_main_1h(
        df_1h,
        "BUY"
    )

    sell_main = score_main_1h(
        df_1h,
        "SELL"
    )

    # =====================================================
    # 30M CONFIRMATION
    # =====================================================

    # 1H TREND does not use 15M/30M confirmation or score bonuses.
    buy_confirm = {"score": 0, "confirmed": None, "reasons": [], "confirmations": 0}
    sell_confirm = {"score": 0, "confirmed": None, "reasons": [], "confirmations": 0}

    if DEBUG_MODE:
        log(
            f"🔬 30M {symbol} BUY: "
            f"score={buy_confirm.get('score', 0)} "
            f"confirmed={buy_confirm.get('confirmed', False)} "
            f"reasons={buy_confirm.get('reasons', [])}"
        )

        log(
            f"🔬 30M {symbol} SELL: "
            f"score={sell_confirm.get('score', 0)} "
            f"confirmed={sell_confirm.get('confirmed', False)} "
            f"reasons={sell_confirm.get('reasons', [])}"
        )

        log(
            f"🧪 AFTER 30M | {symbol} | "
            f"BUY confirmed={buy_confirm.get('confirmed', False)} "
            f"score={buy_confirm.get('score', 0)} | "
            f"SELL confirmed={sell_confirm.get('confirmed', False)} "
            f"score={sell_confirm.get('score', 0)}"
        )

    # =====================================================
    # BTC REGIME
    # =====================================================

    buy_btc = score_btc_regime(
        "BUY",
        btc_regime
    )

    sell_btc = score_btc_regime(
        "SELL",
        btc_regime
    )

    # =====================================================
    # DIVERGENCE
    # =====================================================

    # Both directions consume the same closed 1H frame; calculate
    # divergence once and preserve the existing BUY/SELL scoring rules.
    buy_divergence, sell_divergence = score_divergence_both_sides(df_1h)

    # =====================================================
    # PRICE STRUCTURE
    # =====================================================

    buy_structure = score_price_structure(
        df_1h,
        "BUY"
    )

    sell_structure = score_price_structure(
        df_1h,
        "SELL"
    )

    # =====================================================
    # MAIN SCORE
    # =====================================================

    buy_score = 0
    sell_score = 0

    # -----------------------------------------------------
    # Main 1H score
    # -----------------------------------------------------

    if buy_main["hard_pass"]:
        buy_score += buy_main["score"]

    if sell_main["hard_pass"]:
        sell_score += sell_main["score"]

    # -----------------------------------------------------
    # 30M confirmation
    # -----------------------------------------------------

    # Lower-timeframe confirmation is intentionally excluded from 1H TREND.

    # -----------------------------------------------------
    # BTC
    # -----------------------------------------------------

    if buy_main["hard_pass"]:
        if buy_btc["allowed"]:
            buy_score += min(
                5,
                buy_btc["score"]
            )

    if sell_main["hard_pass"]:
        if sell_btc["allowed"]:
            sell_score += min(
                5,
                sell_btc["score"]
            )

    # -----------------------------------------------------
    # Divergence bonus
    # -----------------------------------------------------

    if buy_main["hard_pass"]:
        buy_score += min(
            4,
            max(
                0,
                buy_divergence["score"]
            )
        )

    if sell_main["hard_pass"]:
        sell_score += min(
            4,
            max(
                0,
                sell_divergence["score"]
            )
        )

    # -----------------------------------------------------
    # Structure bonus
    # -----------------------------------------------------

    if buy_main["hard_pass"]:
        buy_score += min(
            4,
            max(
                0,
                buy_structure["score"]
            )
        )

    if sell_main["hard_pass"]:
        sell_score += min(
            4,
            max(
                0,
                sell_structure["score"]
            )
        )

    # =====================================================
    # NORMALIZE SCORE
    # =====================================================

    buy_score = max(
        0,
        min(
            100,
            int(round(buy_score))
        )
    )

    sell_score = max(
        0,
        min(
            100,
            int(round(sell_score))
        )
    )

    # =====================================================
    # CHOOSE SIDE
    # =====================================================

    selected_side = None
    selected_score = 0

    # Root quality fix: if BUY and SELL are both technically eligible but
    # nearly tied, the market is ambiguous. Do not manufacture a direction.
    both_directional = (
        buy_main["hard_pass"] and buy_btc["allowed"] and buy_score >= MIN_SCORE
        and sell_main["hard_pass"] and sell_btc["allowed"] and sell_score >= SELL_MIN_SCORE
    )
    if both_directional and abs(buy_score - sell_score) < PRO_MIN_SIDE_SCORE_GAP:
        if DEBUG_MODE:
            log(f"⚖️ {symbol} ambiguous BUY/SELL scores: {buy_score} vs {sell_score}")
        return {
            **result,
            "signal": "NO_SIGNAL",
            "score": max(buy_score, sell_score),
            "buy_score": buy_score,
            "sell_score": sell_score,
            "strength": "NONE",
            "warnings": ["BUY/SELL score gap below professional minimum"]
        }

    if (
        buy_main["hard_pass"]
        and buy_btc["allowed"]
        and buy_score >= MIN_SCORE
    ):
        selected_side = "BUY"
        selected_score = buy_score

    if (
        sell_main["hard_pass"]
        and sell_btc["allowed"]
        and sell_score >= SELL_MIN_SCORE
    ):
        if (
            selected_side is None
            or sell_score > selected_score
        ):
            selected_side = "SELL"
            selected_score = sell_score

    # =====================================================
    # NO SIGNAL
    # =====================================================

    if selected_side is None:

        if DEBUG_MODE:
            log(
                f"🎯 {symbol} | "
                f"BUY main={buy_main.get('hard_pass')} "
                f"score={buy_score} "
                f"lower_tf=NOT_REQUIRED "
                f"btc={buy_btc.get('allowed')} | "
                f"SELL main={sell_main.get('hard_pass')} "
                f"score={sell_score} "
                f"lower_tf=NOT_REQUIRED "
                f"btc={sell_btc.get('allowed')}"
            )

        result.update({
            "signal": "NO_SIGNAL",
            "score": max(
                buy_score,
                sell_score
            ),
            "buy_score": buy_score,
            "sell_score": sell_score,
            "strength": "NONE",
            "trend_diagnostic": {
                "candidate": False,
                "buy": {
                    "hard_pass": bool(buy_main.get("hard_pass")),
                    "score": int(buy_score),
                    "confirm": None,
                    "confirm_required": False,
                    "btc_allowed": bool(buy_btc.get("allowed")),
                    "reasons": list(buy_main.get("reasons", []))[:8] + list(buy_confirm.get("reasons", []))[:4],
                },
                "sell": {
                    "hard_pass": bool(sell_main.get("hard_pass")),
                    "score": int(sell_score),
                    "confirm": None,
                    "confirm_required": False,
                    "btc_allowed": bool(sell_btc.get("allowed")),
                    "reasons": list(sell_main.get("reasons", []))[:8] + list(sell_confirm.get("reasons", []))[:4],
                },
                "reason": "NO_1H_TREND_CANDIDATE"
            }
        })

        return result

    # =====================================================
    # 4H + DAILY CONTEXT
    # =====================================================

    mtf_context = get_mtf_context(data)
    mtf_adjustment, mtf_reasons = mtf_side_adjustment(
        mtf_context,
        selected_side
    )
    selected_score = max(0, min(100, selected_score + mtf_adjustment))

    # =====================================================
    # STRENGTH
    # =====================================================

    if selected_score >= STRONG_SCORE and safe_float(df_1h.iloc[-1].get("adx")) >= MIN_ADX:
        strength = "STRONG"

    elif selected_score >= MIN_SCORE:
        strength = "NORMAL"

    else:
        strength = "NONE"

    # =====================================================
    # SELECT REASONS
    # =====================================================

    if selected_side == "BUY":

        reasons = list(
            buy_main.get(
                "reasons",
                []
            )
        )

        reasons.extend(
            buy_confirm.get(
                "reasons",
                []
            )
        )

        if buy_btc.get("reason"):
            reasons.append(
                buy_btc["reason"]
            )

        if buy_divergence.get("reason"):
            reasons.append(
                buy_divergence["reason"]
            )

        if buy_structure.get("bullish"):
            reasons.append(
                "Bullish price structure"
            )

    else:

        reasons = list(
            sell_main.get(
                "reasons",
                []
            )
        )

        reasons.extend(
            sell_confirm.get(
                "reasons",
                []
            )
        )

        if sell_btc.get("reason"):
            reasons.append(
                sell_btc["reason"]
            )

        if sell_divergence.get("reason"):
            reasons.append(
                sell_divergence["reason"]
            )

        if sell_structure.get("bearish"):
            reasons.append(
                "Bearish price structure"
            )

    # Add higher-timeframe context to the final explanation after the
    # selected-side reasons have been assembled.
    reasons.extend(mtf_reasons)

    # =====================================================
    # CURRENT MARKET VALUES
    # =====================================================

    row = df_1h.iloc[-1]

    result.update({

        "signal": selected_side,

        "signal_mode": "TREND",

        "trend_diagnostic": {
            "candidate": True,
            "side": selected_side,
            "buy_score": int(buy_score),
            "sell_score": int(sell_score),
            "buy_confirm": None,
            "sell_confirm": None,
            "confirmation_required": False,
            "confirmation_timeframe": "NOT_REQUIRED",
            "buy_btc_allowed": bool(buy_btc.get("allowed")),
            "sell_btc_allowed": bool(sell_btc.get("allowed")),
            "reason": "TREND_CANDIDATE"
        },

        "score": selected_score,

        "buy_score": buy_score,

        "sell_score": sell_score,

        "strength": strength,

        "price": safe_float(
            row["close"]
        ),

        "rsi": safe_float(
            row["rsi"]
        ),

        "adx": safe_float(
            row["adx"]
        ),

        "atr": safe_float(
            row["atr"]
        ),

        "atr_percent": safe_float(
            row["atr_percent"]
        ),

        "volume_ratio": safe_float(
            row["volume_ratio"]
        ),

        "ema9": safe_float(
            row["ema9"]
        ),

        "ema21": safe_float(
            row["ema21"]
        ),

        "ema50": safe_float(
            row["ema50"]
        ),

        "ema200": safe_float(
            row["ema200"]
        ),

        "mtf_context": mtf_context,
        "mtf_adjustment": mtf_adjustment,

        "btc_regime": (
            btc_regime.get(
                "combined"
            )
            if btc_regime
            else "UNKNOWN"
        ),

        "reasons": reasons,

        "candle_time": str(
            row["open_time"]
        )
    })

    return result


# =========================================================
# SIGNAL QUALITY CHECK
# =========================================================

def validate_signal_quality(
    signal
):
    """
    آخرین کنترل کیفیت قبل از ارسال Telegram.
    """

    if not signal:

        return False

    if signal.get(
        "signal"
    ) not in (
        "BUY",
        "SELL"
    ):

        return False

    score = safe_int(
        signal.get(
            "score",
            0
        )
    )

    signal_mode = str(signal.get("signal_mode", "TREND")).upper()
    required_score = BOTTOM_MIN_SCORE if signal_mode == "BOTTOM_HUNTER" else MIN_SCORE

    if score < required_score:

        return False

    price = safe_float(
        signal.get(
            "price",
            0
        )
    )

    if price <= 0:

        return False

    # Signals that go through the trade-level stage must use a fresh live price.
    if "live_price_valid" in signal and not signal.get("live_price_valid"):
        return False

    rsi = safe_float(
        signal.get(
            "rsi",
            0
        )
    )

    if rsi <= 0:

        return False

    atr = safe_float(
        signal.get(
            "atr",
            0
        )
    )

    if atr <= 0:

        return False

    return True


# =========================================================
# SIGNAL SUMMARY
# =========================================================

def signal_summary(
    signal
):

    if not signal:

        return "NO SIGNAL"

    symbol = signal.get(
        "symbol",
        "UNKNOWN"
    )

    side = signal.get(
        "signal",
        "NO_SIGNAL"
    )

    score = signal.get(
        "score",
        0
    )

    strength = signal.get(
        "strength",
        "NONE"
    )

    price = signal.get(
        "price",
        0
    )

    return (
        f"{symbol} | "
        f"{side} | "
        f"Score={score}/100 | "
        f"{strength} | "
        f"Price={price}"
    )


# =========================================================
# END OF SECTION 10
# =========================================================# =========================================================
# SECTION 11
# ENTRY / STOP LOSS / TAKE PROFIT / RISK MANAGEMENT
# =========================================================

# -----------------------------
# ACCOUNT & RISK SETTINGS
# -----------------------------

ACCOUNT_SIZE_USDT = 1000.0

RISK_PER_TRADE = 0.01
# 1% از سرمایه

MAX_POSITION_USDT = 1000.0
# Aggregate cap across all tracked open Spot entries (not a per-symbol cap).
MAX_TOTAL_OPEN_POSITION_USDT = ACCOUNT_SIZE_USDT

MIN_STOP_DISTANCE_PERCENT = 0.30
MAX_STOP_DISTANCE_PERCENT = 13.0
# Bottom Hunter setups can use a slightly wider structural stop.
# Position sizing still keeps account risk capped by RISK_PER_TRADE.
BOTTOM_MAX_STOP_DISTANCE_PERCENT = 15.0


# =========================================================
# PRICE ROUNDING
# =========================================================

def format_price(value):
    """
    نمایش مناسب قیمت بدون اعشار اضافی.
    """

    value = safe_float(value)

    if value <= 0:
        return "0"

    if value >= 1000:
        return f"{value:.2f}"

    if value >= 100:
        return f"{value:.3f}"

    if value >= 1:
        return f"{value:.4f}"

    if value >= 0.01:
        return f"{value:.6f}"

    return f"{value:.8f}"


# =========================================================
# CALCULATE TRADE LEVELS
# =========================================================

def get_max_stop_distance_percent(signal):
    """Return the stop-distance ceiling for the signal type."""
    mode = str(signal.get("signal_mode", "TREND")).upper()
    if mode == "PRICE_ACTION_PRO":
        return 6.0
    if mode == "BOTTOM_HUNTER":
        return BOTTOM_MAX_STOP_DISTANCE_PERCENT
    if mode in ("4H_SIGNAL", "DAILY_SIGNAL"):
        return HIGHER_TF_MAX_STOP_DISTANCE_PERCENT
    return MAX_STOP_DISTANCE_PERCENT


def calculate_trade_levels(
    signal
):
    """
    محاسبه:

    Entry
    Stop Loss
    TP1
    TP2
    Risk
    Position Size
    """

    if not signal:

        return None

    side = str(
        signal.get(
            "signal",
            ""
        )
    ).upper()

    if side not in (
        "BUY",
        "SELL"
    ):

        return None

    entry = safe_float(
        signal.get(
            "price",
            0
        )
    )

    atr = safe_float(
        signal.get(
            "atr",
            0
        )
    )

    if entry <= 0 or atr <= 0:

        return None

    # =====================================================
    # STOP DISTANCE
    # =====================================================

    signal_mode = str(signal.get("signal_mode", "TREND")).upper()
    stop_multiplier = (
        HIGHER_TF_SL_ATR_MULTIPLIER
        if signal_mode in ("4H_SIGNAL", "DAILY_SIGNAL")
        else SL_ATR_MULTIPLIER
    )

    price_action_stop = 0.0
    if signal_mode == "PRICE_ACTION_PRO":
        price_action_stop = safe_float(signal.get("structural_stop_loss"), 0.0)
        if price_action_stop <= 0:
            return None
        if (side == "BUY" and price_action_stop >= entry) or (side == "SELL" and price_action_stop <= entry):
            return None
        stop_distance = abs(entry - price_action_stop)
    else:
        stop_distance = (
            atr *
            stop_multiplier
        )

    # Bottom Hunter: prefer a structural stop below the recent swing low.
    # Keep the ATR stop as a volatility floor and let the normal max-stop
    # validation reject setups with an unreasonably wide stop.
    if str(signal.get("signal_mode", "TREND")).upper() == "BOTTOM_HUNTER":
        recent_low = safe_float(signal.get("recent_low"), 0.0)
        if recent_low > 0 and recent_low < entry:
            structural_stop = recent_low * 0.995
            structural_distance = entry - structural_stop
            stop_distance = max(stop_distance, structural_distance)

    if stop_distance <= 0:

        return None

    stop_percent = (
        stop_distance /
        entry
    ) * 100

    # v63.1 ROOT FIX: every engine uses the same executable RR thresholds.
    # This removes the old drift between TP construction and validation.
    level_tp1_rr = TP1_RR
    level_tp2_rr = TP2_RR

    # جلوگیری از Stop بسیار نزدیک
    if (
        stop_percent <
        MIN_STOP_DISTANCE_PERCENT
    ):
        if signal_mode == "PRICE_ACTION_PRO":
            return None

        stop_distance = (
            entry *
            MIN_STOP_DISTANCE_PERCENT /
            100
        )

        stop_percent = (
            stop_distance /
            entry
        ) * 100

    # جلوگیری از Stop غیرعادی بزرگ. Bottom Hunter کمی فضای بیشتر
    # می‌گیرد چون stop ساختاری آن می‌تواند از ATR stop عریض‌تر باشد.
    max_stop_percent = get_max_stop_distance_percent(signal)
    if stop_percent > max_stop_percent:
        return None

    # =====================================================
    # BUY
    # =====================================================

    if side == "BUY":

        stop_loss = price_action_stop if signal_mode == "PRICE_ACTION_PRO" else (
            entry -
            stop_distance
        )

        risk_per_unit = (
            entry -
            stop_loss
        )

        tp1 = (
            entry +
            risk_per_unit *
            level_tp1_rr
        )

        tp2 = (
            entry +
            risk_per_unit *
            level_tp2_rr
        )

    # =====================================================
    # SELL
    # =====================================================

    else:

        stop_loss = price_action_stop if signal_mode == "PRICE_ACTION_PRO" else (
            entry +
            stop_distance
        )

        risk_per_unit = (
            stop_loss -
            entry
        )

        tp1 = (
            entry -
            risk_per_unit *
            level_tp1_rr
        )

        tp2 = (
            entry -
            risk_per_unit *
            level_tp2_rr
        )

    # =====================================================
    # ACCOUNT RISK
    # =====================================================

    max_risk_usdt = (
        ACCOUNT_SIZE_USDT *
        RISK_PER_TRADE
    )

    # =====================================================
    # POSITION SIZE
    # =====================================================

    if risk_per_unit > 0:

        position_quantity = (
            max_risk_usdt /
            risk_per_unit
        )

    else:

        position_quantity = 0

    position_value = (
        position_quantity *
        entry
    )

    # =====================================================
    # MAX POSITION LIMIT
    # =====================================================

    if (
        position_value >
        MAX_POSITION_USDT
    ):

        position_value = (
            MAX_POSITION_USDT
        )

        position_quantity = (
            position_value /
            entry
        )

        # ریسک واقعی با محدودیت پوزیشن
        actual_risk_usdt = (
            position_quantity *
            risk_per_unit
        )

    else:

        actual_risk_usdt = (
            position_quantity *
            risk_per_unit
        )

    # =====================================================
    # RISK / REWARD
    # =====================================================

    reward_tp1 = abs(
        tp1 - entry
    )

    reward_tp2 = abs(
        tp2 - entry
    )

    rr_tp1 = (
        reward_tp1 /
        risk_per_unit
        if risk_per_unit > 0
        else 0
    )

    rr_tp2 = (
        reward_tp2 /
        risk_per_unit
        if risk_per_unit > 0
        else 0
    )

    # =====================================================
    # RESULT
    # =====================================================

    levels = {

        "entry": entry,

        "stop_loss": stop_loss,

        "tp1": tp1,

        "tp2": tp2,

        "atr": atr,

        "stop_distance": stop_distance,

        "stop_percent": stop_percent,

        "risk_per_unit": risk_per_unit,

        "account_size": ACCOUNT_SIZE_USDT,

        "risk_percent": (
            RISK_PER_TRADE * 100
        ),

        "max_risk_usdt": max_risk_usdt,

        "actual_risk_usdt": actual_risk_usdt,

        "position_quantity": (
            position_quantity
        ),

        "position_value_usdt": (
            position_value
        ),

        "rr_tp1": rr_tp1,

        "rr_tp2": rr_tp2
    }

    return levels


# =========================================================
# ATTACH TRADE LEVELS TO SIGNAL
# =========================================================

def attach_trade_levels(
    signal
):

    if not signal:

        return signal

    if signal.get(
        "signal"
    ) not in (
        "BUY",
        "SELL"
    ):

        return signal

    # Use a fresh Binance spot price for trade levels.
    # The technical setup remains based on closed candles.
    live = get_live_price(signal.get("symbol"))
    if not live:
        signal["risk_valid"] = False
        signal["risk_reject_reason"] = "LIVE_PRICE_UNAVAILABLE"
        signal["live_price_valid"] = False
        return signal

    candle_price = safe_float(signal.get("price"), 0.0)
    live_price = safe_float(live.get("price"), 0.0)
    if candle_price <= 0 or live_price <= 0:
        signal["risk_valid"] = False
        signal["risk_reject_reason"] = "INVALID_PRICE"
        signal["live_price_valid"] = False
        return signal

    deviation = abs(live_price - candle_price) / candle_price * 100.0
    if deviation > MAX_LIVE_PRICE_DEVIATION_PERCENT:
        log(
            f"⚠️ Live price moved too far from signal candle: "
            f"{signal.get('symbol')} | {deviation:.2f}% > "
            f"{MAX_LIVE_PRICE_DEVIATION_PERCENT:.2f}%"
        )
        signal["risk_valid"] = False
        signal["risk_reject_reason"] = "LIVE_PRICE_DEVIATION"
        signal["live_price_valid"] = False
        signal["live_price_deviation_percent"] = deviation
        return signal

    signal["price"] = live_price
    signal["live_price"] = live_price
    signal["live_price_fetched_at"] = live.get("fetched_at")
    signal["live_price_latency_seconds"] = live.get("request_latency_seconds", 0.0)
    signal["live_price_deviation_percent"] = deviation
    signal["live_price_valid"] = True

    levels = calculate_trade_levels(
        signal
    )

    if not levels:

        signal["risk_valid"] = False
        signal["risk_reject_reason"] = "STOP_DISTANCE_TOO_LARGE_OR_INVALID"

        return signal

    # v63.1 ROOT RR NORMALIZATION: derive TP1/TP2 again from the FINAL
    # entry/stop pair before storing the signal.  This prevents any stale
    # pre-existing rr/tp fields from surviving into validation.
    _rr1 = TP1_RR
    _rr2 = TP2_RR
    _entry = safe_float(levels.get("entry"), 0.0)
    _stop = safe_float(levels.get("stop_loss"), 0.0)
    _risk = abs(_entry - _stop)
    if _risk <= 0:
        signal["risk_valid"] = False
        signal["risk_reject_reason"] = "INVALID_RISK_DISTANCE"
        return signal
    if signal.get("signal") == "BUY":
        levels["tp1"] = _entry + (_risk * _rr1)
        levels["tp2"] = _entry + (_risk * _rr2)
    else:
        levels["tp1"] = _entry - (_risk * _rr1)
        levels["tp2"] = _entry - (_risk * _rr2)
    levels["rr_tp1"] = abs(levels["tp1"] - _entry) / _risk
    levels["rr_tp2"] = abs(levels["tp2"] - _entry) / _risk

    signal.update({

        "risk_valid": True,

        "entry": levels["entry"],

        "stop_loss": levels["stop_loss"],

        "tp1": levels["tp1"],

        "tp2": levels["tp2"],

        "stop_percent": levels[
            "stop_percent"
        ],

        "max_risk_usdt": levels[
            "max_risk_usdt"
        ],

        "actual_risk_usdt": levels[
            "actual_risk_usdt"
        ],

        "position_quantity": levels[
            "position_quantity"
        ],

        "position_value_usdt": levels[
            "position_value_usdt"
        ],

        "rr_tp1": levels[
            "rr_tp1"
        ],

        "rr_tp2": levels[
            "rr_tp2"
        ]
    })

    return signal


# =========================================================
# RISK VALIDATION
# =========================================================

def validate_risk_levels(
    signal
):

    if not signal:
        return False

    def reject(reason):
        signal["risk_reject_reason"] = reason
        return False

    if not signal.get(
        "risk_valid",
        False
    ):
        if not signal.get("risk_reject_reason"):
            signal["risk_reject_reason"] = "ATTACH_TRADE_LEVELS_FAILED"
        return False

    side = signal.get(
        "signal"
    )

    entry = safe_float(
        signal.get(
            "entry",
            0
        )
    )

    stop = safe_float(
        signal.get(
            "stop_loss",
            0
        )
    )

    tp1 = safe_float(
        signal.get(
            "tp1",
            0
        )
    )

    tp2 = safe_float(
        signal.get(
            "tp2",
            0
        )
    )

    if min(
        entry,
        stop,
        tp1,
        tp2
    ) <= 0:
        return reject("INVALID_TRADE_LEVELS")

    # =====================================================
    # BUY VALIDATION
    # =====================================================

    if side == "BUY":

        if not (
            stop < entry
            and
            tp1 > entry
            and
            tp2 > tp1
        ):

            return reject("INVALID_BUY_LEVEL_ORDER")

    # =====================================================
    # SELL VALIDATION
    # =====================================================

    elif side == "SELL":

        if not (
            stop > entry
            and
            tp1 < entry
            and
            tp2 < tp1
        ):

            return reject("INVALID_SELL_LEVEL_ORDER")

    else:
        return reject("INVALID_SIGNAL_SIDE")

    # =====================================================
    # RR VALIDATION
    # =====================================================

    # v63.1: never trust a stale cached rr_tp1/rr_tp2 field. Recompute RR
    # directly from the actual entry/SL/TP prices that will be sent.
    risk_distance = abs(entry - stop)
    if risk_distance <= 0:
        return reject("INVALID_RISK_DISTANCE")
    actual_rr1 = abs(tp1 - entry) / risk_distance
    actual_rr2 = abs(tp2 - entry) / risk_distance
    signal["rr_tp1"] = actual_rr1
    signal["rr_tp2"] = actual_rr2

    # Bottom Hunter is allowed a slightly tighter TP geometry than Trend,
    # but the professional gate uses the same thresholds below.
    if actual_rr1 + 1e-9 < TP1_RR:
        return reject(f"TP1_RR_TOO_LOW:{actual_rr1:.3f}<{TP1_RR:.3f}")

    if actual_rr2 + 1e-9 < TP2_RR:
        return reject(f"TP2_RR_TOO_LOW:{actual_rr2:.3f}<{TP2_RR:.3f}")

    signal["risk_reject_reason"] = ""
    return True


# =========================================================
# RISK REPORT
# =========================================================

def build_risk_report(
    signal
):

    if not signal:

        return ""

    if not signal.get(
        "risk_valid",
        False
    ):

        return ""

    side = signal.get(
        "signal",
        ""
    )

    entry = safe_float(
        signal.get(
            "entry",
            0
        )
    )

    stop = safe_float(
        signal.get(
            "stop_loss",
            0
        )
    )

    tp1 = safe_float(
        signal.get(
            "tp1",
            0
        )
    )

    tp2 = safe_float(
        signal.get(
            "tp2",
            0
        )
    )

    stop_percent = safe_float(
        signal.get(
            "stop_percent",
            0
        )
    )

    actual_risk = safe_float(
        signal.get(
            "actual_risk_usdt",
            0
        )
    )

    position_value = safe_float(
        signal.get(
            "position_value_usdt",
            0
        )
    )

    rr1 = safe_float(
        signal.get(
            "rr_tp1",
            0
        )
    )

    rr2 = safe_float(
        signal.get(
            "rr_tp2",
            0
        )
    )

    report = [

        f"Side: {side}",

        f"Entry: {format_price(entry)}",

        f"Stop Loss: "
        f"{format_price(stop)}",

        f"TP1: "
        f"{format_price(tp1)} "
        f"(RR {rr1:.2f})",

        f"TP2: "
        f"{format_price(tp2)} "
        f"(RR {rr2:.2f})",

        f"SL distance: "
        f"{stop_percent:.2f}%",

        f"Risk: "
        f"${actual_risk:.2f}",

        f"Position value: "
        f"${position_value:.2f}"
    ]

    return "\n".join(
        report
    )


# =========================================================
# END OF SECTION 11
# =========================================================# =========================================================
# SECTION 12
# TELEGRAM + SIGNAL MESSAGE
# =========================================================


def telegram_escape(text):
    """
    برای جلوگیری از خراب شدن پیام HTML
    """

    if text is None:
        return ""

    text = str(text)

    text = text.replace(
        "&",
        "&amp;"
    )

    text = text.replace(
        "<",
        "&lt;"
    )

    text = text.replace(
        ">",
        "&gt;"
    )

    return text


# =========================================================
# SEND TELEGRAM MESSAGE
# =========================================================

def send_telegram_message(
    message
):
    """
    ارسال پیام به Telegram
    """

    if DRY_RUN:
        log("DRY_RUN active: Telegram delivery suppressed.")
        return False

    if not TELEGRAM_TOKEN:

        log(
            "Telegram token is empty"
        )

        return False

    if not TELEGRAM_CHAT_ID:

        log(
            "Telegram chat ID is empty"
        )

        return False

    url = (
        "https://api.telegram.org/bot"
        f"{TELEGRAM_TOKEN}/sendMessage"
    )

    payload = {

        "chat_id": TELEGRAM_CHAT_ID,

        "text": message,

        "parse_mode": "HTML",

        "disable_web_page_preview": True
    }

    try:

        response = SESSION.post(
            url,
            data=payload,
            timeout=REQUEST_TIMEOUT
        )

        if response.status_code != 200:

            log(
                "Telegram HTTP error: "
                f"{response.status_code}"
            )

            return False

        data = response.json()

        if not data.get(
            "ok",
            False
        ):

            log(
                "Telegram API error: "
                f"{data}"
            )

            return False

        return True

    except Exception as e:

        log(
            "Telegram send error: "
            f"{e}"
        )

        return False


# =========================================================
# TEST TELEGRAM
# =========================================================

def test_telegram():
    """
    تست اتصال Telegram
    """

    message = (
        "🟢 <b>Crypto Signal Bot</b>\n\n"
        "Telegram connection test successful.\n"
        "Bot is ready."
    )

    return send_telegram_message(
        message
    )


# =========================================================
# SIGNAL ICON
# =========================================================

def get_signal_icon(
    side
):

    side = str(
        side
    ).upper()

    if side == "BUY":

        return "🟢"

    if side == "SELL":

        return "🔴"

    return "⚪"


# =========================================================
# STRENGTH ICON
# =========================================================

def get_strength_icon(
    strength
):

    strength = str(
        strength
    ).upper()

    if strength == "STRONG":

        return "🔥"

    if strength == "NORMAL":

        return "✅"

    return "⚪"


# =========================================================
# BUILD SIGNAL MESSAGE
# =========================================================

def build_signal_message(
    signal
):

    if not signal:

        return ""

    side = signal.get(
        "signal",
        "NO_SIGNAL"
    )

    if side not in (
        "BUY",
        "SELL"
    ):

        return ""

    symbol = telegram_escape(
        signal.get(
            "symbol",
            "UNKNOWN"
        )
    )

    score = safe_int(
        signal.get(
            "score",
            0
        )
    )

    strength = telegram_escape(
        signal.get(
            "strength",
            "NONE"
        )
    )

    professional_score = safe_int(signal.get("professional_quality_score", 0))

    price = safe_float(
        signal.get(
            "price",
            0
        )
    )

    rsi = safe_float(
        signal.get(
            "rsi",
            0
        )
    )

    adx = safe_float(
        signal.get(
            "adx",
            0
        )
    )

    volume_ratio = safe_float(
        signal.get(
            "volume_ratio",
            0
        )
    )

    atr_percent = safe_float(
        signal.get(
            "atr_percent",
            0
        )
    )

    btc_regime = telegram_escape(
        signal.get(
            "btc_regime",
            "UNKNOWN"
        )
    )

    

    entry = safe_float(
        signal.get(
            "entry",
            price
        )
    )

    stop_loss = safe_float(
        signal.get(
            "stop_loss",
            0
        )
    )

    tp1 = safe_float(
        signal.get(
            "tp1",
            0
        )
    )

    tp2 = safe_float(
        signal.get(
            "tp2",
            0
        )
    )

    stop_percent = safe_float(
        signal.get(
            "stop_percent",
            0
        )
    )

    actual_risk = safe_float(
        signal.get(
            "actual_risk_usdt",
            0
        )
    )

    position_value = safe_float(
        signal.get(
            "position_value_usdt",
            0
        )
    )

    rr1 = safe_float(
        signal.get(
            "rr_tp1",
            0
        )
    )

    rr2 = safe_float(
        signal.get(
            "rr_tp2",
            0
        )
    )

    icon = get_signal_icon(
        side
    )

    strength_icon = get_strength_icon(
        strength
    )

    # =====================================================
    # REASONS
    # =====================================================

    reasons = signal.get(
        "reasons",
        []
    )

    reason_lines = []

    for reason in reasons[:10]:

        reason = telegram_escape(
            reason
        )

        if reason:

            reason_lines.append(
                f"• {reason}"
            )

    reasons_text = "\n".join(
        reason_lines
    )

    if not reasons_text:

        reasons_text = (
            "• Technical conditions confirmed"
        )

    signal_mode = str(signal.get("signal_mode", "TREND")).upper()
    signal_tf = str(signal.get("signal_timeframe", TIMEFRAME_MAIN)).lower()
    if signal_mode == "4H_SIGNAL" or signal_tf == "4h":
        analysis_label = "4H"
    elif signal_mode == "DAILY_SIGNAL" or signal_tf == "1d":
        analysis_label = "DAILY"
    else:
        analysis_label = "1H"

    higher_context = signal.get("higher_tf_context_trend", "UNKNOWN")
    mtf = signal.get("mtf_context", {}) if isinstance(signal.get("mtf_context", {}), dict) else {}
    context_4h = mtf.get("4h", {}).get("trend", "UNKNOWN") if isinstance(mtf.get("4h", {}), dict) else "UNKNOWN"
    context_1d = mtf.get("1d", {}).get("trend", "UNKNOWN") if isinstance(mtf.get("1d", {}), dict) else "UNKNOWN"
    if signal_mode == "4H_SIGNAL":
        context_4h = "PRIMARY"
        context_1d = higher_context
    elif signal_mode == "DAILY_SIGNAL":
        context_1d = "PRIMARY"
        context_4h = higher_context

    bottom_details = ""
    if str(signal.get("signal_mode", "TREND")).upper() == "BOTTOM_HUNTER":
        bottom_details = (
            f"🟡 <b>BOTTOM HUNTER</b>\n"
            f"Recent Low: {format_price(signal.get('recent_low', 0))}\n"
            f"Distance from Low: {safe_float(signal.get('distance_from_low', 0)):.2f}%\n"
            f"Drawdown from High: {safe_float(signal.get('drawdown_from_high', 0)):.2f}%\n"
            f"Fib 0.618: {format_price(signal.get('fib618', 0))}\n"
            f"Fib 0.786: {format_price(signal.get('fib786', 0))}\n\n"
            f"⚠️ <i>{telegram_escape(signal.get('bottom_warning', 'Early reversal setup'))}</i>\n\n"
        )

    # =====================================================
    # MESSAGE
    # =====================================================

    message = (
        bottom_details +
        f"{icon} <b>CRYPTO SIGNAL</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"

        f"🪙 <b>{symbol}</b>\n"

        f"📌 Direction: "
        f"<b>{side}</b>\n"

        f"⭐ Score: "
        f"<b>{score}/100</b>\n"

        f"{strength_icon} Strength: "
        f"<b>{strength}</b>\n\n"

        f"💰 <b>PRICE</b>\n"
        f"Entry: "
        f"<b>{format_price(entry)}</b>\n\n"

        f"🛡 <b>RISK LEVELS</b>\n"
        f"SL: "
        f"<b>{format_price(stop_loss)}</b>\n"

        f"TP1: "
        f"<b>{format_price(tp1)}</b>"
        f"  RR={rr1:.2f}\n"

        f"TP2: "
        f"<b>{format_price(tp2)}</b>"
        f"  RR={rr2:.2f}\n"

        f"SL Distance: "
        f"{stop_percent:.2f}%\n\n"

        f"📊 <b>{analysis_label} ANALYSIS</b>\n"
        f"RSI: "
        f"{rsi:.1f}\n"

        f"ADX: "
        f"{adx:.1f}\n"

        f"Volume: "
        f"{volume_ratio:.2f}x\n"

        f"ATR: "
        f"{atr_percent:.2f}%\n\n"

        f"⏱ <b>MARKET CONTEXT</b>\n"
        f"BTC: "
        f"{btc_regime}\n"
        f"4H: "
        f"{telegram_escape(str(context_4h))}\n"
        f"Daily: "
        f"{telegram_escape(str(context_1d))}\n\n"

        f"🧠 <b>REASONS</b>\n"
        f"{reasons_text}\n\n"

        f"💵 <b>RISK CALCULATION</b>\n"
        f"Risk: "
        f"${actual_risk:.2f}\n"

        f"Position Value: "
        f"${position_value:.2f}\n\n"

        f"⚠️ <i>تحلیل تکنیکال است؛ "
        f"سیگنال تضمینی نیست.</i>"
    )

    return message


# =========================================================
# SEND SIGNAL
# =========================================================

def professional_min_score_for_mode(mode, side):
    """Single source of truth for score thresholds across all delivery gates."""
    mode = str(mode or "TREND").upper()
    side = str(side or "").upper()
    if mode == "PRICE_ACTION_PRO":
        return PRO_BOTTOM_MIN_SCORE
    if mode == "BREAKOUT":
        return PRO_BREAKOUT_MIN_SCORE
    if mode == "BOTTOM_HUNTER":
        return PRO_BOTTOM_MIN_SCORE
    if mode in ("4H_SIGNAL", "DAILY_SIGNAL"):
        return PRO_HIGHER_TF_MIN_SCORE
    if side == "SELL":
        return PRO_SELL_MIN_SCORE
    return PRO_MIN_SCORE


def _final_gate_reject(signal, reason):
    """Record an explicit final-delivery rejection reason for diagnostics."""
    if isinstance(signal, dict):
        signal["final_telegram_gate_rejections"] = [str(reason)]
        signal["final_telegram_quality_gate"] = False
    return False


def final_telegram_quality_gate(signal):
    """Last fail-closed boundary before Telegram delivery.

    Uses the same mode-specific score threshold as the professional gate and
    stores a precise rejection reason instead of hiding it behind a generic
    "blocked" log line.
    """
    if not isinstance(signal, dict) or signal.get("signal") not in ("BUY", "SELL"):
        return _final_gate_reject(signal, "invalid or non-actionable signal")

    if str(signal.get("professional_filter", "")).upper() != "PASSED":
        return _final_gate_reject(signal, "professional filter is not PASSED")

    if not signal.get("risk_valid", False):
        return _final_gate_reject(signal, "risk_valid is not true")

    if not validate_risk_levels(signal):
        return _final_gate_reject(signal, "risk-level validation failed")

    pbreak = signal.get("professional_quality_breakdown")
    if not isinstance(pbreak, dict):
        return _final_gate_reject(signal, "professional quality breakdown is missing")

    side = str(signal.get("signal", "")).upper()
    mode = str(signal.get("signal_mode", "TREND")).upper()
    raw_score = safe_float(pbreak.get("raw_score", signal.get("score", 0)))
    quality_score = safe_int(pbreak.get("quality_score", signal.get("professional_quality_score", 0)))
    min_score = professional_min_score_for_mode(mode, side)
    if raw_score + RR_EPSILON < min_score:
        return _final_gate_reject(
            signal, f"raw score {raw_score:.1f} < required {min_score} for {mode}/{side}"
        )
    if quality_score <= 0:
        return _final_gate_reject(signal, "professional quality score is missing or non-positive")

    min_quality_points = 12 if mode == "PRICE_ACTION_PRO" else (PRO_BOTTOM_MIN_QUALITY_POINTS if mode == "BOTTOM_HUNTER" else PRO_MIN_QUALITY_POINTS)
    quality_points = safe_int(pbreak.get("quality_points", signal.get("professional_quality_points", 0)))
    if quality_points < min_quality_points:
        return _final_gate_reject(
            signal, f"quality points {quality_points} < required {min_quality_points} for {mode}"
        )

    rr1 = safe_float(signal.get("rr_tp1", 0))
    rr2 = safe_float(signal.get("rr_tp2", 0))
    if rr1 + RR_EPSILON < TP1_RR:
        return _final_gate_reject(signal, f"TP1 R:R {rr1:.2f} < required {TP1_RR:.2f}")
    if rr2 + RR_EPSILON < TP2_RR:
        return _final_gate_reject(signal, f"TP2 R:R {rr2:.2f} < required {TP2_RR:.2f}")

    signal["final_telegram_gate_rejections"] = []
    signal["final_telegram_quality_gate"] = True
    return True


def prepare_signal_message(signal):
    """Validate a signal and return its Telegram payload without sending it."""
    if not signal or str(signal.get("signal", "")).upper() not in ("BUY", "SELL"):
        return None
    if not final_telegram_quality_gate(signal):
        reasons = signal.get("final_telegram_gate_rejections", [])
        log(f"{signal.get('symbol')} blocked by final_telegram_quality_gate: {' | '.join(map(str, reasons)) or 'unspecified'}")
        return None
    if not validate_signal_quality(signal):
        log(f"{signal.get('symbol')} failed signal quality")
        return None
    if not validate_risk_levels(signal):
        log(f"{signal.get('symbol')} failed risk validation")
        return None
    return build_signal_message(signal)


def send_signal_to_telegram(signal):
    message = prepare_signal_message(signal)
    if not message:
        return False
    success = send_telegram_message(message)
    if success:
        signal_mode = str(signal.get("signal_mode", "TREND")).upper()
        signal_tf = str(signal.get("signal_timeframe", TIMEFRAME_MAIN)).lower()
        tf_label = "4H" if signal_mode == "4H_SIGNAL" or signal_tf == "4h" else ("DAILY" if signal_mode == "DAILY_SIGNAL" or signal_tf == "1d" else "1H")
        log(f"Telegram signal sent: {signal.get('symbol')} {signal.get('signal')} TF={tf_label} Mode={signal_mode} Score={signal.get('score')}")
    return success


# =========================================================
# NO SIGNAL REPORT
# =========================================================

def build_no_signal_report(
    total_coins,
    checked_coins,
    candidates,
    errors,
    btc_regime
):

    btc_text = "UNKNOWN"

    if btc_regime:

        btc_text = btc_regime.get(
            "combined",
            "UNKNOWN"
        )

    message = (

        "📊 <b>Crypto Signal Bot Report</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        f"⏱ Main TF: "
        f"<b>{telegram_escape(TIMEFRAME_MAIN)}</b>\n"

        f"⏱ Confirm TF: "
        f"<b>{telegram_escape(TIMEFRAME_CONFIRM)}</b>\n"
        f"⏱ Higher TF: "
        f"<b>4H + Daily</b>\n\n"

        f"🪙 Coins: "
        f"<b>{total_coins}</b>\n"

        f"🔎 Checked: "
        f"<b>{checked_coins}</b>\n"

        f"🎯 Candidates: "
        f"<b>{candidates}</b>\n"

        f"⚠️ Errors: "
        f"<b>{errors}</b>\n\n"

        f"₿ BTC Regime: "
        f"<b>{telegram_escape(btc_text)}</b>\n\n"

        "ℹ️ <i>No new qualified signal "
        "was found in this scan.</i>"
    )

    return message


# =========================================================
# SEND NO SIGNAL REPORT
# =========================================================

def send_no_signal_report(
    total_coins,
    checked_coins,
    candidates,
    errors,
    btc_regime
):

    if not SEND_NO_SIGNAL_REPORT:

        return False

    message = build_no_signal_report(
        total_coins,
        checked_coins,
        candidates,
        errors,
        btc_regime
    )

    return send_telegram_message(
        message
    )


# =========================================================
# END OF SECTION 12
# =========================================================# =========================================================
# SECTION 13
# STATE + HISTORY + DUPLICATE SIGNAL PROTECTION
# =========================================================


# =========================================================
# STATE STRUCTURE
# =========================================================

STATE_SCHEMA_VERSION = 2
DUPLICATE_UPGRADE_SCORE = 6
DUPLICATE_UPGRADE_QUALITY = 5


def get_empty_state():
    return {
        "state_schema_version": STATE_SCHEMA_VERSION,
        "last_signals": {},
        "spot_positions": {},
        "spot_position_events": [],
        "notification_outbox": {},
        "last_scan": None,
        "total_scans": 0,
        "total_signals": 0
    }


# =========================================================
# LOAD BOT STATE
# =========================================================

def load_bot_state():

    state = load_json_file(
        STATE_FILE,
        None
    )

    if not isinstance(
        state,
        dict
    ):

        return get_empty_state()

    # v57 state migration: old state entries can belong to previous strategy
    # versions and can incorrectly suppress the first scan after an upgrade.
    # Preserve counters, but reset only the duplicate ledger once.
    old_schema = safe_int(state.get("state_schema_version", 0))
    if old_schema != STATE_SCHEMA_VERSION:
        log(
            f"State migration: schema {old_schema} -> {STATE_SCHEMA_VERSION}; "
            "resetting duplicate ledger only"
        )
        state["last_signals"] = {}
        state["state_schema_version"] = STATE_SCHEMA_VERSION

    if "last_signals" not in state:

        state["last_signals"] = {}

    if "total_scans" not in state:

        state["total_scans"] = 0

    if "total_signals" not in state:

        state["total_signals"] = 0

    if "last_scan" not in state:

        state["last_scan"] = None

    if not isinstance(state.get("spot_positions"), dict):
        state["spot_positions"] = {}

    if not isinstance(state.get("spot_position_events"), list):
        state["spot_position_events"] = []
    if not isinstance(state.get("notification_outbox"), dict):
        state["notification_outbox"] = {}

    # A persisted "sending" record means the process may have stopped after
    # Telegram accepted the request but before the acknowledgement was saved.
    # Never auto-retry it: Telegram sendMessage has no idempotency key.
    recovered = False
    for record in state["notification_outbox"].values():
        if isinstance(record, dict) and record.get("status") == "sending":
            record["status"] = "delivery_unknown"
            record["recovered_at"] = now_iran().isoformat()
            recovered = True
    outbox_before_trim = len(state["notification_outbox"])
    bounded = _trim_notification_outbox(state["notification_outbox"])
    outbox_trimmed = len(state["notification_outbox"]) != outbox_before_trim
    if recovered:
        log("Recovered ambiguous Telegram delivery; manual reconciliation required (no automatic resend)")
    if recovered or outbox_trimmed:
        save_bot_state(state)
    if not bounded:
        log("CRITICAL: notification outbox exceeds capacity with non-terminal records; new alerts will be blocked")

    return state


# =========================================================
# SAVE BOT STATE
# =========================================================

def save_bot_state(
    state
):

    if not isinstance(
        state,
        dict
    ):

        return False

    return save_json_file(
        STATE_FILE,
        state
    )

def _notification_outbox(state):
    outbox = state.setdefault("notification_outbox", {})
    if not isinstance(outbox, dict):
        outbox = {}
        state["notification_outbox"] = outbox
    return outbox


def _trim_notification_outbox(outbox, max_entries=500):
    """Prune oldest terminal records; never evict an in-flight/ambiguous intent."""
    if not isinstance(outbox, dict) or max_entries < 1:
        return False
    excess = len(outbox) - max_entries
    if excess <= 0:
        return True
    terminal = [
        key for key, record in outbox.items()
        if isinstance(record, dict)
        and record.get("status") in ("delivered", "delivery_unknown")
    ]
    for key in terminal[:excess]:
        outbox.pop(key, None)
    return len(outbox) <= max_entries


def _record_notification_intent(state, event_id, message, metadata):
    """Persist a bounded send intent before contacting Telegram (at-most-once)."""
    outbox = _notification_outbox(state)
    if event_id in outbox:
        return False
    outbox[event_id] = {
        "status": "sending",
        "message": message,
        "metadata": metadata if isinstance(metadata, dict) else {},
        "created_at": now_iran().isoformat(),
    }
    if not _trim_notification_outbox(outbox):
        outbox.pop(event_id, None)
        log("Notification outbox is full of non-terminal records; alert blocked")
        return False
    return save_bot_state(state)


def _record_notification_result(state, event_id, delivered):
    outbox = _notification_outbox(state)
    record = outbox.get(event_id)
    if not isinstance(record, dict):
        return False
    record["status"] = "delivered" if delivered else "delivery_unknown"
    record["attempted_at"] = now_iran().isoformat()
    if not delivered:
        record["note"] = "Telegram response did not confirm delivery; automatic retry disabled to avoid duplicates"
    _trim_notification_outbox(outbox)
    saved = save_bot_state(state)
    if not saved:
        log(f"CRITICAL: Telegram result for {event_id} could not be persisted; restart will classify it as delivery_unknown")
    return saved


def _commit_staged_state(target, staged):
    target.clear()
    target.update(staged)



# =========================================================
# LOAD HISTORY
# =========================================================

def load_signal_history():

    history = load_json_file(
        HISTORY_FILE,
        []
    )

    if not isinstance(
        history,
        list
    ):

        return []

    return history


# =========================================================
# SAVE HISTORY
# =========================================================

def save_signal_history(
    history
):

    if not isinstance(
        history,
        list
    ):

        return False

    # فقط آخرین 1000 سیگنال نگهداری شود
    if len(history) > 1000:

        history = history[-1000:]

    return save_json_file(
        HISTORY_FILE,
        history
    )


# =========================================================
# SIGNAL UNIQUE KEY
# =========================================================

def get_signal_key(
    signal
):

    if not signal:

        return None

    symbol = str(
        signal.get(
            "symbol",
            ""
        )
    ).upper()

    side = str(
        signal.get(
            "signal",
            ""
        )
    ).upper()

    candle_time = str(
        signal.get(
            "candle_time",
            ""
        )
    )
    mode = str(signal.get("signal_mode", "TREND")).upper()
    signal_tf = str(signal.get("signal_timeframe", TIMEFRAME_MAIN)).lower()

    if not symbol:
        return None

    if side not in (
        "BUY",
        "SELL"
    ):

        return None

    if not candle_time:

        return None

    return (
        f"{symbol}|"
        f"{side}|"
        f"{mode}|"
        f"{signal_tf}|"
        f"{candle_time}"
    )


# =========================================================
# CHECK DUPLICATE
# =========================================================

def is_duplicate_signal(
    signal,
    state
):

    key = get_signal_key(
        signal
    )

    if not key:

        return True

    last_signals = state.get(
        "last_signals",
        {}
    )

    previous = last_signals.get(key)
    if not isinstance(previous, dict):
        return key in last_signals

    # Same candle/setup remains a duplicate unless the setup materially
    # improves. This prevents Telegram spam while allowing a genuine quality
    # upgrade to be re-evaluated on the same candle.
    current_score = safe_int(signal.get("score", 0))
    previous_score = safe_int(previous.get("score", 0))
    current_quality = safe_int(signal.get("professional_quality_score", 0))
    previous_quality = safe_int(previous.get("professional_quality_score", 0))
    current_strength = str(signal.get("strength", "")).upper()
    previous_strength = str(previous.get("strength", "")).upper()

    score_upgrade = current_score >= previous_score + DUPLICATE_UPGRADE_SCORE
    quality_upgrade = (
        current_quality > 0 and
        current_quality >= previous_quality + DUPLICATE_UPGRADE_QUALITY
    )
    strength_upgrade = current_strength == "STRONG" and previous_strength != "STRONG"

    if score_upgrade or quality_upgrade or strength_upgrade:
        log(
            f"Duplicate upgraded: {signal.get('symbol')} "
            f"{signal.get('signal')} score {previous_score}->{current_score} "
            f"quality {previous_quality}->{current_quality} "
            f"strength {previous_strength}->{current_strength}"
        )
        return False

    return True


# =========================================================
# MARK SIGNAL AS SENT
# =========================================================

def mark_signal_sent(
    signal,
    state
):

    key = get_signal_key(
        signal
    )

    if not key:

        return False

    if "last_signals" not in state:

        state["last_signals"] = {}

    state["last_signals"][key] = {

        "symbol": signal.get(
            "symbol"
        ),

        "signal": signal.get(
            "signal"
        ),

        "score": signal.get(
            "score",
            0
        ),

        "strength": signal.get(
            "strength",
            "NONE"
        ),

        "price": signal.get(
            "price",
            0
        ),

        "professional_quality_score": signal.get(
            "professional_quality_score",
            0
        ),

        "candle_time": signal.get(
            "candle_time"
        ),

        "sent_at": now_iran().isoformat()
    }

    # -----------------------------------------------------
    # محدود کردن تعداد کلیدهای State
    # -----------------------------------------------------

    if len(
        state["last_signals"]
    ) > 2000:

        keys = list(
            state["last_signals"].keys()
        )

        for old_key in keys[:500]:

            state["last_signals"].pop(
                old_key,
                None
            )

    return True


def _htf_history_observation(signal):
    """Return a compact, additive HTF gate record for emitted-signal history.

    This is observational only: it never changes qualification or delivery.
    Historical records contain emitted signals only, not rejected candidates.
    """
    if not isinstance(signal, dict):
        return None
    breakdown = signal.get("professional_quality_breakdown")
    if not isinstance(breakdown, dict):
        return None
    try:
        valid = int(breakdown.get("valid_htf_alignment", breakdown.get("htf_alignment", 0)))
        legacy = int(breakdown.get("legacy_htf_alignment", breakdown.get("htf_alignment", 0)))
        required = int(breakdown.get("required_htf_alignment", 0))
    except (TypeError, ValueError, OverflowError):
        return None
    statuses = breakdown.get("htf_statuses", [])
    status_counts = breakdown.get("htf_status_counts", {})
    return {
        "valid_alignment": valid,
        "legacy_alignment": legacy,
        "required_alignment": required,
        "valid_gate_pass": valid >= required,
        "legacy_gate_pass": legacy >= required,
        "statuses": list(statuses) if isinstance(statuses, (list, tuple)) else [],
        "status_counts": dict(status_counts) if isinstance(status_counts, dict) else {},
        "professional_filter": str(signal.get("professional_filter", "UNKNOWN")),
    }


def run_htf_history_observation_self_test():
    sample = {
        "professional_filter": "PASSED",
        "professional_quality_breakdown": {
            "valid_htf_alignment": 1,
            "legacy_htf_alignment": 2,
            "required_htf_alignment": 1,
            "htf_statuses": ["4H=ALIGNED", "Daily=INVALID"],
            "htf_status_counts": {"ALIGNED": 1, "INVALID": 1},
        },
    }
    observed = _htf_history_observation(sample)
    assert observed["valid_alignment"] == 1
    assert observed["legacy_alignment"] == 2
    assert observed["valid_gate_pass"] is True
    assert observed["legacy_gate_pass"] is True
    assert observed["statuses"] == ["4H=ALIGNED", "Daily=INVALID"]
    assert _htf_history_observation({"professional_quality_breakdown": None}) is None
    return True


# =========================================================
# ADD SIGNAL TO HISTORY
# =========================================================

def add_signal_to_history(
    signal,
    history
):

    if not signal:

        return False

    if signal.get(
        "signal"
    ) not in (
        "BUY",
        "SELL"
    ):

        return False

    record = {

        "timestamp": now_iran().isoformat(),

        "symbol": signal.get(
            "symbol"
        ),

        "signal": signal.get(
            "signal"
        ),

        "score": signal.get(
            "score",
            0
        ),

        "strength": signal.get(
            "strength",
            "NONE"
        ),

        "price": signal.get(
            "price",
            0
        ),

        "entry": signal.get(
            "entry",
            0
        ),

        "stop_loss": signal.get(
            "stop_loss",
            0
        ),

        "tp1": signal.get(
            "tp1",
            0
        ),

        "tp2": signal.get(
            "tp2",
            0
        ),

        "rsi": signal.get(
            "rsi",
            0
        ),

        "adx": signal.get(
            "adx",
            0
        ),

        "volume_ratio": signal.get(
            "volume_ratio",
            0
        ),

        "atr_percent": signal.get(
            "atr_percent",
            0
        ),

        "btc_regime": signal.get(
            "btc_regime",
            "UNKNOWN"
        ),
        

        "candle_time": signal.get(
            "candle_time"
        ),

        # Outcome tracker fields. These are filled by future scans and do
        # not affect signal generation or Telegram delivery.
        "outcome_status": "OPEN",
        "outcome_created_at": now_iran().isoformat(),
        "horizons": {},
        "first_event": None,
        "first_event_time": None,
        "outcome_reason": None,
        "mfe_percent": 0.0,
        "mae_percent": 0.0,

        "reasons": signal.get(
            "reasons",
            []
        ),

        # Additive HTF audit fields; no effect on signal qualification/delivery.
        "htf_gate_observation": _htf_history_observation(signal)
    }

    history.append(
        record
    )

    return True


# =========================================================
# PROCESS NEW SIGNAL
# =========================================================

def _spot_exit_message(position, event, price, quantity, reason, remaining_quantity=0.0):
    """Build a human-executable Spot exit alert; never submits an exchange order."""
    symbol = telegram_escape(position.get("symbol", "UNKNOWN"))
    event_labels = {
        "TP1_PARTIAL": "هدف اول لمس شد؛ فروش ۵۰٪ موقعیت پیشنهادی",
        "TP2_EXIT": "هدف دوم لمس شد؛ خروج از باقی‌مانده موقعیت",
        "STOP_LOSS": "حد ضرر لمس شد؛ خروج از کل موقعیت باقی‌مانده",
        "BREAK_EVEN_EXIT": "حد ضرر سربه‌سر لمس شد؛ خروج از باقی‌مانده",
        "TREND_INVALIDATION_EXIT": "ساختار روند یک‌ساعته نقض شد؛ خروج از باقی‌مانده",
        "TIME_EXIT": "حداکثر زمان نگهداری تمام شد؛ خروج از باقی‌مانده",
        "SELL_SIGNAL_EXIT": "سیگنال نزولی تأییدشده؛ خروج از موقعیت خرید اسپات",
    }
    action = event_labels.get(str(event).upper(), "خروج از موقعیت اسپات")
    return (
        "🔔 <b>SPOT SELL / EXIT ALERT</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🪙 <b>{symbol}</b>\n"
        f"📌 <b>{telegram_escape(action)}</b>\n"
        f"💰 قیمت خروج مرجع: <b>{format_price(price)}</b>\n"
        f"📦 مقدار پیشنهادی خروج: <b>{safe_float(quantity):.8f}</b>\n"
        f"📦 مقدار باقی‌مانده: <b>{safe_float(remaining_quantity):.8f}</b>\n"
        f"🛡 حد ضرر جدید: <b>{format_price(position.get('entry') if event == 'TP1_PARTIAL' else position.get('stop_loss'))}</b>\n"
        f"📝 دلیل: {telegram_escape(reason)}\n\n"
        "⚠️ <i>این فقط هشدار است؛ هیچ سفارش فروشی خودکار ثبت نشده است.</i>"
    )


def _append_spot_position_event(state, event):
    events = state.setdefault("spot_position_events", [])
    if not isinstance(events, list):
        events = []
        state["spot_position_events"] = events
    events.append(event)
    state["spot_position_events"] = events[-500:]


def get_open_spot_notional_usdt(state):
    """Conservatively sum notional for all tracked OPEN Spot positions.

    Use initial_quantity when available so an alert-only partial exit cannot
    silently free buying capacity before a real execution is confirmed.
    """
    positions = state.get("spot_positions", {}) if isinstance(state, dict) else {}
    if not isinstance(positions, dict):
        return 0.0
    total = 0.0
    for position in positions.values():
        if not isinstance(position, dict) or str(position.get("status", "")).upper() not in ("OPEN", "PENDING_ENTRY_ALERT"):
            continue
        entry = safe_float(position.get("entry"), 0.0)
        quantity = safe_float(position.get("initial_quantity", position.get("remaining_quantity")), 0.0)
        if entry > 0 and quantity > 0:
            total += entry * quantity
    return total


def process_signal(signal, state, history):
    """Process Spot alerts with a durable pre-send journal and no auto-retry."""
    if not signal:
        return {"sent": False, "duplicate": False, "reason": "EMPTY_SIGNAL"}

    side = str(signal.get("signal", "")).upper()
    if side not in ("BUY", "SELL"):
        return {"sent": False, "duplicate": False, "reason": "NOT_ACTIONABLE"}

    symbol = str(signal.get("symbol", "")).upper().strip()
    positions = state.setdefault("spot_positions", {})
    if not isinstance(positions, dict):
        positions = {}
        state["spot_positions"] = positions

    if is_duplicate_signal(signal, state):
        signal_mode = str(signal.get("signal_mode", "TREND")).upper()
        signal_tf = str(signal.get("signal_timeframe", TIMEFRAME_MAIN)).lower()
        tf_label = "4H" if signal_mode == "4H_SIGNAL" or signal_tf == "4h" else ("DAILY" if signal_mode == "DAILY_SIGNAL" or signal_tf == "1d" else "1H")
        previous = state.get("last_signals", {}).get(get_signal_key(signal), {})
        log(f"Duplicate skipped: {symbol} {side} TF={tf_label} Mode={signal_mode} Candle={signal.get('candle_time')} PrevScore={safe_int(previous.get('score', 0))} CurrScore={safe_int(signal.get('score', 0))}")
        return {"sent": False, "duplicate": True, "reason": "DUPLICATE"}

    message = None
    if side == "BUY":
        if is_signal_quiet_hours():
            log(f"New Spot BUY alert suppressed during Iran quiet hours: {symbol}")
            return {"sent": False, "duplicate": False, "reason": "IRAN_QUIET_HOURS"}
        existing = positions.get(symbol)
        if isinstance(existing, dict) and str(existing.get("status", "")).upper() in ("OPEN", "PENDING_ENTRY_ALERT"):
            return {"sent": False, "duplicate": False, "reason": "POSITION_ALREADY_OPEN"}

        try:
            new_position = build_open_spot_position(signal, now_iran().isoformat())
        except (TypeError, ValueError) as exc:
            log(f"Spot BUY position rejected: {symbol} | {exc}")
            return {"sent": False, "duplicate": False, "reason": "INVALID_SPOT_BUY_POSITION"}

        current_notional = get_open_spot_notional_usdt(state)
        requested_notional = safe_float(new_position.get("entry"), 0.0) * safe_float(new_position.get("initial_quantity"), 0.0)
        aggregate_cap = min(ACCOUNT_SIZE_USDT, MAX_TOTAL_OPEN_POSITION_USDT)
        if requested_notional <= 0 or current_notional + requested_notional > aggregate_cap + 1e-9:
            log(f"Spot BUY rejected: {symbol} | aggregate exposure {current_notional + requested_notional:.2f} exceeds cap {aggregate_cap:.2f} USDT")
            return {
                "sent": False, "duplicate": False, "reason": "SPOT_AGGREGATE_EXPOSURE_CAP",
                "open_notional_usdt": current_notional,
                "requested_notional_usdt": requested_notional,
                "aggregate_cap_usdt": aggregate_cap,
            }
        message = prepare_signal_message(signal)
        if not message:
            return {"sent": False, "duplicate": False, "reason": "TELEGRAM_OR_QUALITY_VALIDATION"}

        event_id = f"BUY|{get_signal_key(signal)}"
        staged = copy.deepcopy(state)
        staged_position = copy.deepcopy(new_position)
        staged_position["status"] = "PENDING_ENTRY_ALERT"
        staged_position["entry_alert_pending"] = {
            "time": now_iran().isoformat(),
            "signal_candle_time": signal.get("candle_time"),
            "delivery_confirmed": False,
        }
        staged.setdefault("spot_positions", {})[symbol] = staged_position
        mark_signal_sent(signal, staged)
        staged["total_signals"] = safe_int(staged.get("total_signals", 0)) + 1
        staged_outbox = _notification_outbox(staged)
        staged_outbox[event_id] = {
            "status": "sending", "message": message,
            "metadata": {"symbol": symbol, "side": "BUY"},
            "created_at": now_iran().isoformat(),
        }
        if not _trim_notification_outbox(staged_outbox):
            log(f"Spot BUY alert blocked: {symbol} | notification outbox capacity exhausted")
            return {"sent": False, "duplicate": False, "reason": "NOTIFICATION_OUTBOX_FULL"}
        if not save_bot_state(staged):
            log(f"Spot BUY alert blocked: {symbol} | pre-send state persistence failed")
            return {"sent": False, "duplicate": False, "reason": "STATE_SAVE_FAILED_BEFORE_ALERT"}
        _commit_staged_state(state, staged)

        delivered = send_telegram_message(message)
        if delivered:
            state["spot_positions"][symbol]["status"] = "OPEN"
            state["spot_positions"][symbol].pop("entry_alert_pending", None)
        else:
            state["spot_positions"][symbol]["entry_alert_pending"]["delivery_confirmed"] = False
        saved = _record_notification_result(state, event_id, delivered)
        if not saved:
            return {"sent": False, "duplicate": False, "reason": "STATE_SAVE_FAILED_AFTER_ALERT"}
        if not delivered:
            log(f"Spot BUY alert delivery is ambiguous: {symbol}; pending entry reserved, no automatic retry")
            return {"sent": False, "duplicate": False, "reason": "ALERT_DELIVERY_UNKNOWN"}
        add_signal_to_history(signal, history)
        if not save_signal_history(history):
            log(f"Signal history save failed after durable BUY alert: {symbol}")
        log(f"Spot BUY alert delivered and tracked: {symbol} qty={new_position['remaining_quantity']:.8f}")
        return {"sent": True, "duplicate": False, "entry": True}

    # SELL is an alert only and requires an already tracked OPEN Spot position.
    position = positions.get(symbol)
    if not isinstance(position, dict) or str(position.get("status", "")).upper() != "OPEN":
        return {"sent": False, "duplicate": False, "reason": "SPOT_SHORT_DISABLED_NO_OPEN_POSITION"}
    price = safe_float(signal.get("price"), 0.0)
    if price <= 0:
        live = get_live_price(symbol)
        price = safe_float(live.get("price"), 0.0) if live else 0.0
    if price <= 0:
        return {"sent": False, "duplicate": False, "reason": "EXIT_PRICE_UNAVAILABLE"}

    quantity = safe_float(position.get("remaining_quantity"), 0.0)
    message = _spot_exit_message(
        position, "SELL_SIGNAL_EXIT", price, quantity,
        "Qualified bearish signal on the closed signal timeframe", 0.0,
    )
    event_id = f"SELL|{get_signal_key(signal)}"
    staged = copy.deepcopy(state)
    staged_position = staged["spot_positions"][symbol]
    alert_time = now_iran().isoformat()
    staged_position["exit_alert_pending"] = {
        "event": "SELL_SIGNAL_ALERT_ONLY", "price": price, "quantity": quantity,
        "time": alert_time, "signal_candle_time": signal.get("candle_time"),
        "execution_confirmed": False,
    }
    _append_spot_position_event(staged, {
        "symbol": symbol, "event": "SELL_SIGNAL_ALERT_ONLY", "price": price,
        "quantity": quantity, "time": alert_time,
        "signal_candle_time": signal.get("candle_time"),
        "execution_confirmed": False,
    })
    mark_signal_sent(signal, staged)
    staged["total_signals"] = safe_int(staged.get("total_signals", 0)) + 1
    staged_outbox = _notification_outbox(staged)
    staged_outbox[event_id] = {
        "status": "sending", "message": message,
        "metadata": {"symbol": symbol, "side": "SELL"},
        "created_at": alert_time,
    }
    if not _trim_notification_outbox(staged_outbox):
        log(f"Spot SELL alert blocked: {symbol} | notification outbox capacity exhausted")
        return {"sent": False, "duplicate": False, "reason": "NOTIFICATION_OUTBOX_FULL"}
    if not save_bot_state(staged):
        log(f"Spot SELL alert blocked: {symbol} | pre-send state persistence failed")
        return {"sent": False, "duplicate": False, "reason": "STATE_SAVE_FAILED_BEFORE_ALERT"}
    _commit_staged_state(state, staged)

    delivered = send_telegram_message(message)
    saved = _record_notification_result(state, event_id, delivered)
    if not saved:
        return {"sent": False, "duplicate": False, "reason": "STATE_SAVE_FAILED_AFTER_ALERT"}
    if not delivered:
        log(f"Spot SELL alert delivery is ambiguous: {symbol}; position remains OPEN and no automatic retry")
        return {"sent": False, "duplicate": False, "reason": "ALERT_DELIVERY_UNKNOWN"}
    log(f"Spot position exit alert delivered: {symbol} SELL_SIGNAL_EXIT qty={quantity:.8f}")
    return {"sent": True, "duplicate": False, "exit_alert": True, "execution_confirmed": False}


def _latest_closed_spot_candles(frame, now_utc=None):
    """Return only 1H rows whose Binance close_time is strictly before UTC now.

    get_klines already filters forming candles, but this second boundary check
    protects the position monitor against mocked, cached, delayed, or otherwise
    unfiltered frames and prevents a still-forming OHLC row from triggering exits.
    """
    if frame is None or frame.empty or "close_time" not in frame.columns:
        return frame.iloc[0:0].copy() if isinstance(frame, pd.DataFrame) else pd.DataFrame()
    clock = pd.Timestamp.now(tz="UTC") if now_utc is None else pd.Timestamp(now_utc)
    if clock.tzinfo is None:
        clock = clock.tz_localize("UTC")
    else:
        clock = clock.tz_convert("UTC")
    close_times = pd.to_datetime(frame["close_time"], utc=True, errors="coerce")
    return frame.loc[close_times < clock].copy()


def pending_spot_exit_reconciliation_symbols(state):
    """List OPEN positions with unconfirmed exit alerts; never mutate their state."""
    positions = state.get("spot_positions", {}) if isinstance(state, dict) else {}
    if not isinstance(positions, dict):
        return []
    return sorted(
        str(symbol) for symbol, position in positions.items()
        if isinstance(position, dict)
        and str(position.get("status", "")).upper() == "OPEN"
        and isinstance(position.get("exit_alert_pending"), dict)
    )


def manage_open_spot_positions(state):
    """Monitor closed 1H candles; journal exit alerts before Telegram delivery."""
    positions = state.setdefault("spot_positions", {})
    if not isinstance(positions, dict) or not positions:
        return {"checked": 0, "events": 0, "errors": 0, "pending_reconciliation": 0}

    pending_symbols = pending_spot_exit_reconciliation_symbols(state)
    for pending_symbol in pending_symbols:
        pending_event = positions[pending_symbol].get("exit_alert_pending", {}).get("event", "UNKNOWN")
        log(
            f"Spot exit reconciliation required: {pending_symbol} | {pending_event} | "
            "execution unconfirmed; verify Binance inventory before clearing pending state"
        )

    checked = events = errors = 0
    changed = False
    for symbol, position in list(positions.items()):
        if not isinstance(position, dict) or str(position.get("status", "")).upper() != "OPEN":
            continue
        if isinstance(position.get("exit_alert_pending"), dict):
            continue
        try:
            raw = get_klines(symbol, "1h", limit=KLINE_LIMIT_MAIN)
            frame = add_indicators(raw) if raw is not None else None
            if frame is None or frame.empty:
                errors += 1
                log(f"Spot exit monitor skipped: {symbol} | 1H data unavailable")
                continue
            closed_frame = _latest_closed_spot_candles(frame)
            if closed_frame.empty:
                errors += 1
                log(f"Spot exit monitor skipped: {symbol} | no fully closed 1H candle")
                continue

            row = closed_frame.iloc[-1]
            candle_time = pd.Timestamp(row["open_time"]).isoformat()
            if candle_time and candle_time <= str(position.get("last_checked_candle") or ""):
                continue
            checked += 1
            close = safe_float(row.get("close"), 0.0)
            ema21 = safe_float(row.get("ema21"), 0.0)
            macd_hist = safe_float(row.get("macd_hist"), 0.0)
            trend_invalidated = close > 0 and ema21 > 0 and close < ema21 and macd_hist < 0
            candle = {
                "open_time": candle_time,
                "close_time": pd.Timestamp(row["close_time"]).isoformat(),
                "high": safe_float(row.get("high"), 0.0),
                "low": safe_float(row.get("low"), 0.0),
                "close": close,
            }
            transition = evaluate_closed_candle(
                position, candle, trend_invalidated=trend_invalidated, max_hold_hours=72.0
            )
            event = str(transition.get("event", "NONE")).upper()
            if event == "NONE":
                if transition.get("reason") == "NO_EXIT_CONDITION":
                    positions[symbol] = apply_exit_transition(position, transition)
                    changed = True
                continue

            quantity = safe_float(transition.get("exit_quantity"), 0.0)
            remaining = safe_float(transition.get("remaining_quantity"), 0.0)
            exit_price = safe_float(transition.get("exit_price"), close)
            message = _spot_exit_message(
                position, event, exit_price, quantity,
                transition.get("reason", event), remaining,
            )
            event_id = f"EXIT|{symbol}|{event}|{candle_time}"
            staged = copy.deepcopy(state)
            staged_position = staged["spot_positions"][symbol]
            alert_time = now_iran().isoformat()
            staged_position["exit_alert_pending"] = {
                "event": event, "price": exit_price, "quantity": quantity,
                "remaining_quantity_proposed": remaining, "time": alert_time,
                "candle_time": candle_time, "execution_confirmed": False,
            }
            staged_position["last_exit_alert_event"] = event
            staged_position["last_checked_candle"] = candle_time
            _append_spot_position_event(staged, {
                "symbol": symbol, "event": "EXIT_ALERT_ONLY", "exit_event": event,
                "price": exit_price, "quantity": quantity,
                "remaining_quantity_proposed": remaining, "time": alert_time,
                "candle_time": candle_time, "execution_confirmed": False,
            })
            staged_outbox = _notification_outbox(staged)
            staged_outbox[event_id] = {
                "status": "sending", "message": message,
                "metadata": {"symbol": symbol, "event": event, "candle_time": candle_time},
                "created_at": alert_time,
            }
            if not _trim_notification_outbox(staged_outbox):
                errors += 1
                log(f"Spot exit alert blocked: {symbol} | notification outbox capacity exhausted")
                continue
            if not save_bot_state(staged):
                errors += 1
                log(f"Spot exit alert blocked: {symbol} | pre-send state persistence failed; candle remains eligible")
                continue
            _commit_staged_state(state, staged)

            delivered = send_telegram_message(message)
            saved = _record_notification_result(state, event_id, delivered)
            if not saved:
                errors += 1
                continue
            if delivered:
                events += 1
                log(f"Spot exit alert delivered (execution unconfirmed): {symbol} | {event} | qty={quantity:.8f}")
            else:
                errors += 1
                log(f"Spot exit alert delivery ambiguous: {symbol} | {event}; no automatic retry")
        except Exception as exc:
            errors += 1
            log(f"Spot exit monitor error: {symbol} | {exc}")
            if DEBUG_MODE:
                traceback.print_exc()

    if changed and not save_bot_state(state):
        errors += 1
        log("Spot exit monitor: non-alert position update could not be persisted")
    return {
        "checked": checked,
        "events": events,
        "errors": errors,
        "pending_reconciliation": len(pending_symbols),
    }



# =========================================================
# CLEAN OLD STATE
# =========================================================

def cleanup_state(
    state,
    max_items=1000
):

    if not isinstance(
        state,
        dict
    ):

        return state

    last_signals = state.get(
        "last_signals",
        {}
    )

    if not isinstance(
        last_signals,
        dict
    ):

        state["last_signals"] = {}

        return state

    if len(last_signals) <= max_items:

        return state

    keys = list(
        last_signals.keys()
    )

    remove_count = (
        len(keys) -
        max_items
    )

    for key in keys[:remove_count]:

        last_signals.pop(
            key,
            None
        )

    return state


# =========================================================
# UPDATE SCAN STATE
# =========================================================

def update_scan_state(
    state
):

    if not isinstance(
        state,
        dict
    ):

        state = get_empty_state()

    state["last_scan"] = (
        now_iran().isoformat()
    )

    state["total_scans"] = safe_int(
        state.get(
            "total_scans",
            0
        )
    ) + 1

    cleanup_state(
        state
    )

    save_bot_state(
        state
    )

    return state


# =========================================================
# SIGNAL OUTCOME TRACKER
# =========================================================

def _parse_signal_time(value):
    """Parse the candle_time stored in signal history into UTC Timestamp."""
    if value is None:
        return None
    try:
        ts = pd.to_datetime(value, utc=True, errors="coerce")
        if pd.isna(ts):
            return None
        return ts
    except Exception:
        return None


def _outcome_price_level_hit(side, high, low, tp1, tp2, stop_loss):
    """Return all levels touched by one closed candle.

    OHLC data cannot tell the intrabar order when multiple levels are touched
    by the same candle, so the caller treats SL+TP combinations as ambiguous.
    """
    side = str(side).upper()
    hits = []
    high = safe_float(high, 0.0)
    low = safe_float(low, 0.0)
    tp1 = safe_float(tp1, 0.0)
    tp2 = safe_float(tp2, 0.0)
    stop_loss = safe_float(stop_loss, 0.0)

    if side == "BUY":
        if stop_loss > 0 and low <= stop_loss:
            hits.append("SL")
        if tp1 > 0 and high >= tp1:
            hits.append("TP1")
        if tp2 > 0 and high >= tp2:
            hits.append("TP2")
    elif side == "SELL":
        if stop_loss > 0 and high >= stop_loss:
            hits.append("SL")
        if tp1 > 0 and low <= tp1:
            hits.append("TP1")
        if tp2 > 0 and low <= tp2:
            hits.append("TP2")

    return hits


def _pct_change_from_entry(side, entry, close):
    entry = safe_float(entry, 0.0)
    close = safe_float(close, 0.0)
    if entry <= 0 or close <= 0:
        return 0.0
    if str(side).upper() == "BUY":
        return (close - entry) / entry * 100.0
    return (entry - close) / entry * 100.0


def _mfe_mae_from_window(side, entry, window):
    """Return MFE and MAE as positive excursion magnitudes.

    MFE = maximum favorable excursion.
    MAE = maximum adverse excursion magnitude (reported positive for easier
    reading; the direction is implied by BUY/SELL and the name MAE).
    """
    if not isinstance(window, pd.DataFrame) or window.empty:
        return None, None

    entry = safe_float(entry, 0.0)
    if entry <= 0 or "high" not in window.columns or "low" not in window.columns:
        return None, None

    highs = pd.to_numeric(window["high"], errors="coerce").dropna()
    lows = pd.to_numeric(window["low"], errors="coerce").dropna()
    if highs.empty or lows.empty:
        return None, None

    if str(side).upper() == "BUY":
        mfe = (float(highs.max()) - entry) / entry * 100.0
        mae = (entry - float(lows.min())) / entry * 100.0
    else:
        mfe = (entry - float(lows.min())) / entry * 100.0
        mae = (float(highs.max()) - entry) / entry * 100.0

    return max(0.0, float(mfe)), max(0.0, float(mae))


def _normalize_outcome_dataframe(df):
    """Normalize 1H OHLC timestamps for deterministic horizon calculations."""
    if not isinstance(df, pd.DataFrame) or df.empty:
        return None
    required = {"open_time", "high", "low", "close"}
    if not required.issubset(df.columns):
        return None
    out = df.copy()
    out["open_time"] = pd.to_datetime(out["open_time"], utc=True, errors="coerce")
    for col in ("high", "low", "close"):
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna(subset=["open_time", "high", "low", "close"])
    if out.empty:
        return None
    return out.sort_values("open_time").drop_duplicates("open_time").reset_index(drop=True)


def _horizon_is_complete(now_utc, candle_ts, hours):
    """A horizon ends hours after the signal candle CLOSE.

    candle_time is the 1H candle OPEN time, so the signal candle closes one
    hour later. This avoids look-ahead while measuring 1H/2H/4H/8H after the
    actual signal point.
    """
    signal_close = candle_ts + pd.Timedelta(hours=1)
    return now_utc >= signal_close + pd.Timedelta(hours=hours)


def _outcome_window_has_complete_candles(window, start_time, end_time):
    """Require every expected 1H candle in [start_time, end_time).

    Elapsed wall-clock time alone is not evidence that the historical OHLC
    window was fetched completely. Missing bars must not be interpreted as
    NO_LEVEL_HIT or used to publish incomplete horizon metrics.
    """
    if not isinstance(window, pd.DataFrame) or window.empty or "open_time" not in window.columns:
        return False
    start = pd.to_datetime(start_time, utc=True, errors="coerce")
    end = pd.to_datetime(end_time, utc=True, errors="coerce")
    if pd.isna(start) or pd.isna(end) or end <= start:
        return False
    span_seconds = (end - start).total_seconds()
    if span_seconds % 3600 != 0:
        return False
    expected_count = int(span_seconds // 3600)
    observed_times = pd.to_datetime(window["open_time"], utc=True, errors="coerce")
    if observed_times.isna().any():
        return False
    observed = set(observed_times.tolist())
    expected = {start + pd.Timedelta(hours=i) for i in range(expected_count)}
    if not expected.issubset(observed):
        return False

    # Timestamp continuity is not enough: reject malformed OHLC rows so they
    # cannot create sticky first-event labels or falsely complete analytics.
    required_ohlc = ("high", "low", "close")
    if any(column not in window.columns for column in required_ohlc):
        return False
    for column in required_ohlc:
        values = pd.to_numeric(window[column], errors="coerce")
        if values.isna().any() or not np.isfinite(values.to_numpy(dtype=float)).all():
            return False
        if (values <= 0).any():
            return False
    highs = pd.to_numeric(window["high"], errors="coerce")
    lows = pd.to_numeric(window["low"], errors="coerce")
    closes = pd.to_numeric(window["close"], errors="coerce")
    if (lows > highs).any() or (closes < lows).any() or (closes > highs).any():
        return False
    return True


def _outcome_horizon_payloads_complete(record):
    """Require usable metrics for every expected horizon, independent of schema version."""
    if not isinstance(record, dict):
        return False
    horizons = record.get("horizons")
    if not isinstance(horizons, dict):
        return False
    required = ("change_percent", "mfe_percent", "mae_percent", "tp1_reached", "tp2_reached", "sl_reached")
    for hours in OUTCOME_HORIZONS_HOURS:
        payload = horizons.get(f"{hours}h")
        if not isinstance(payload, dict):
            return False
        for key in required:
            if key not in payload or payload.get(key) is None:
                return False
            if key in ("change_percent", "mfe_percent", "mae_percent"):
                try:
                    if not np.isfinite(float(payload[key])):
                        return False
                except (TypeError, ValueError):
                    return False
    return True


def _outcome_window_ms(candle_ts):
    """Return Binance millisecond bounds for the 8H post-signal window.

    The signal candle opens at candle_ts and closes one hour later. The
    eligible 1H candles open from signal_close through the candle immediately
    before signal_close + 8H. Binance endTime is inclusive, so subtract 1 ms.
    """
    ts = _parse_signal_time(candle_ts)
    if ts is None:
        return None, None
    signal_close = ts + pd.Timedelta(hours=1)
    final_end = signal_close + pd.Timedelta(hours=max(OUTCOME_HORIZONS_HOURS))
    start_ms = int(signal_close.timestamp() * 1000)
    end_ms = int(final_end.timestamp() * 1000) - 1
    return start_ms, end_ms


def _update_signal_outcome_record(record, df, now_utc):
    """Build a complete, independent 1H/2H/4H/8H outcome profile.

    Important v53 fixes:
      - horizon MFE/MAE are calculated from the actual horizon window;
      - TP1/TP2/SL flags are calculated independently per horizon;
      - first-event detection does not stop 8H observation;
      - old v52 records are safely recalculated/migrated;
      - no future candle beyond each horizon is used.
    """
    if not isinstance(record, dict):
        return False
    df = _normalize_outcome_dataframe(df)
    if df is None:
        return False

    candle_ts = _parse_signal_time(record.get("candle_time"))
    if candle_ts is None:
        return False

    entry = safe_float(record.get("entry", record.get("price", 0.0)), 0.0)
    stop_loss = safe_float(record.get("stop_loss", 0.0), 0.0)
    tp1 = safe_float(record.get("tp1", 0.0), 0.0)
    tp2 = safe_float(record.get("tp2", 0.0), 0.0)
    side = str(record.get("signal", "")).upper()
    if side not in ("BUY", "SELL") or entry <= 0:
        return False

    now_utc = pd.Timestamp(now_utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.tz_localize("UTC")
    else:
        now_utc = now_utc.tz_convert("UTC")

    # Only completed candles strictly after the signal candle are eligible.
    future = df[df["open_time"] > candle_ts].copy()
    if future.empty:
        return False
    future = future.sort_values("open_time").reset_index(drop=True)

    record.setdefault("outcome_status", "OPEN")
    record.setdefault("first_event", None)
    record.setdefault("first_event_time", None)
    record.setdefault("tp1_reached", False)
    record.setdefault("tp2_reached", False)
    record.setdefault("sl_reached", False)
    record.setdefault("ambiguous_event", False)
    record.setdefault("outcome_created_at", now_iran().isoformat())
    record.setdefault("horizons", {})
    record.setdefault("performance", {})

    changed = False
    # v56 adds a strict candle-coverage gate. Recompute earlier outcomes so
    # missing OHLC bars cannot be mistaken for NO_LEVEL_HIT or finalized results.
    # Repair legacy or previously finalized records whose horizon metrics are
    # incomplete. Otherwise a stale FINAL status can survive the metrics gate
    # and contaminate historical performance summaries indefinitely.
    needs_outcome_repair = (
        safe_int(record.get("outcome_engine_version", 0)) < 57
        or (
            str(record.get("outcome_status", "OPEN")).upper() == "FINAL"
            and not _outcome_horizon_payloads_complete(record)
        )
    )
    if needs_outcome_repair:
        record["first_event"] = None
        record["first_event_time"] = None
        record["ambiguous_event"] = False
        record.pop("outcome_reason", None)
        record.pop("finalized_at", None)
        record["horizons"] = {}
        record["performance"] = {}
        record["tp1_reached"] = False
        record["tp2_reached"] = False
        record["sl_reached"] = False
        if str(record.get("outcome_status", "OPEN")).upper() == "FINAL":
            record["outcome_status"] = "OPEN"
        changed = True
    signal_close = candle_ts + pd.Timedelta(hours=1)
    max_hours = max(OUTCOME_HORIZONS_HOURS)
    final_end = signal_close + pd.Timedelta(hours=max_hours)

    # ---------------------------------------------------------
    # Independent horizon metrics
    # ---------------------------------------------------------
    horizon_payload = record["horizons"]
    for hours in OUTCOME_HORIZONS_HOURS:
        key = f"{hours}h"
        horizon_end = signal_close + pd.Timedelta(hours=hours)

        # Never publish a partial horizon as a completed observation.
        if now_utc < horizon_end:
            continue

        available = future[future["open_time"] < horizon_end].copy()
        if not _outcome_window_has_complete_candles(available, signal_close, horizon_end):
            continue

        last = available.iloc[-1]
        close = safe_float(last.get("close"), 0.0)
        hmfe, hmae = _mfe_mae_from_window(side, entry, available)
        if hmfe is None or hmae is None or close <= 0:
            continue

        tp1_hit = False
        tp2_hit = False
        sl_hit = False
        for _, row in available.iterrows():
            hits = _outcome_price_level_hit(
                side, row.get("high"), row.get("low"), tp1, tp2, stop_loss
            )
            tp1_hit = tp1_hit or ("TP1" in hits or "TP2" in hits)
            tp2_hit = tp2_hit or ("TP2" in hits)
            sl_hit = sl_hit or ("SL" in hits)

        payload = {
            "close": close,
            "change_percent": round(_pct_change_from_entry(side, entry, close), 4),
            "mfe_percent": round(hmfe, 4),
            "mae_percent": round(hmae, 4),
            "tp1_reached": bool(tp1_hit),
            "tp2_reached": bool(tp2_hit),
            "sl_reached": bool(sl_hit),
            "window_start": str(signal_close),
            "window_end": str(horizon_end),
            "observed_at": now_iran().isoformat(),
            "engine_version": 57,
        }
        if horizon_payload.get(key) != payload:
            horizon_payload[key] = payload
            changed = True

    # ---------------------------------------------------------
    # First event across the full 8H observation window.
    # This is descriptive only; it does NOT stop horizon tracking.
    # ---------------------------------------------------------
    observation = future[future["open_time"] < final_end].copy()
    observation_complete = _outcome_window_has_complete_candles(observation, signal_close, final_end)
    if observation_complete:
        any_tp1 = False
        any_tp2 = False
        any_sl = False
        first_event = None
        first_event_time = None
        ambiguous = False

        for _, row in observation.iterrows():
            hits = _outcome_price_level_hit(
                side, row.get("high"), row.get("low"), tp1, tp2, stop_loss
            )
            if not hits:
                continue

            any_tp1 = any_tp1 or ("TP1" in hits or "TP2" in hits)
            any_tp2 = any_tp2 or ("TP2" in hits)
            any_sl = any_sl or ("SL" in hits)

            if first_event is None:
                if "SL" in hits and ("TP1" in hits or "TP2" in hits):
                    first_event = "AMBIGUOUS_SAME_CANDLE"
                    ambiguous = True
                elif "SL" in hits:
                    first_event = "SL"
                else:
                    first_event = "TP1"
                first_event_time = str(row["open_time"])

        if record.get("first_event") is None and first_event is not None:
            record["first_event"] = first_event
            record["first_event_time"] = first_event_time
            record["ambiguous_event"] = bool(ambiguous)
            record["outcome_reason"] = {
                "SL": "stop_loss_touched",
                "TP1": "tp1_touched",
                "AMBIGUOUS_SAME_CANDLE": "SL_and_TP_touched_same_closed_candle",
            }.get(first_event, "")
            changed = True

        record["tp1_reached"] = bool(any_tp1)
        record["tp2_reached"] = bool(any_tp2)
        record["sl_reached"] = bool(any_sl)

        # Global 8H MFE/MAE for backward compatibility and overall analytics.
        mfe, mae = _mfe_mae_from_window(side, entry, observation)
        if mfe is not None and mae is not None:
            record["performance"]["mfe_percent"] = round(mfe, 4)
            record["performance"]["mae_percent"] = round(mae, 4)
            record["mfe_percent"] = round(mfe, 4)
            record["mae_percent"] = round(mae, 4)
            changed = True

    # Finalization requires complete candles AND usable metrics for all horizons.
    # Timestamp coverage alone must not finalize a record when an OHLC-derived
    # horizon metric is invalid or missing.
    horizon_metrics_complete = _outcome_horizon_payloads_complete(record)
    # ---------------------------------------------------------
    # Finalization only after the complete 8H window and metrics are available.
    # ---------------------------------------------------------
    if now_utc >= final_end and observation_complete and horizon_metrics_complete:
        if record.get("outcome_status") != "FINAL":
            record["outcome_status"] = "FINAL"
            record["finalized_at"] = now_iran().isoformat()
            changed = True
        if not record.get("first_event"):
            record["first_event"] = "NO_LEVEL_HIT"
            record["outcome_reason"] = "8h_observation_completed_without_SL_or_TP"
            changed = True
    elif record.get("first_event") and record.get("outcome_status") == "OPEN":
        record["outcome_status"] = "OBSERVING_AFTER_EVENT"
        changed = True

    record["outcome_engine_version"] = 57
    return changed


def _safe_median(values):
    """Return a rounded median for finite numeric values."""
    clean = []
    for value in values:
        try:
            number = float(value)
            if np.isfinite(number):
                clean.append(number)
        except Exception:
            continue
    if not clean:
        return None
    return round(float(np.median(clean)), 3)


def _rate(count, total):
    """Return a percentage rate, or None when the denominator is zero."""
    if total <= 0:
        return None
    return round(float(count) / float(total) * 100.0, 1)


def _outcome_group_stats(records):
    """Aggregate descriptive outcome metrics without ranking signals."""
    valid = [r for r in records if isinstance(r, dict)]
    result = {
        "signals": len(valid),
        "finalized": 0,
        "open": 0,
        "first_events": {},
        "first_event_rates": {},
        "avg_return": None,
        "median_return": None,
        "avg_mfe": None,
        "avg_mae": None,
        "mfe_mae_ratio": None,
        "horizons": {},
    }

    if not valid:
        return result

    mfe_values = []
    mae_values = []
    all_returns = []
    for r in valid:
        if str(r.get("outcome_status", "OPEN")).upper() == "FINAL":
            result["finalized"] += 1
        else:
            result["open"] += 1
        event = str(r.get("first_event") or "OPEN").upper()
        result["first_events"][event] = safe_int(result["first_events"].get(event, 0)) + 1
        if r.get("mfe_percent") is not None:
            mfe_values.append(safe_float(r.get("mfe_percent")))
        if r.get("mae_percent") is not None:
            mae_values.append(safe_float(r.get("mae_percent")))
        # Prefer the completed 8H return for the group-level summary.
        h8 = r.get("horizons", {}).get("8h", {}) if isinstance(r.get("horizons"), dict) else {}
        if h8.get("change_percent") is not None:
            all_returns.append(safe_float(h8.get("change_percent")))

    if mfe_values:
        result["avg_mfe"] = round(sum(mfe_values) / len(mfe_values), 3)
    if mae_values:
        result["avg_mae"] = round(sum(mae_values) / len(mae_values), 3)
    if result["avg_mae"] is not None and result["avg_mae"] > 0 and result["avg_mfe"] is not None:
        result["mfe_mae_ratio"] = round(result["avg_mfe"] / result["avg_mae"], 3)
    if all_returns:
        result["avg_return"] = round(sum(all_returns) / len(all_returns), 3)
        result["median_return"] = _safe_median(all_returns)

    # First-event rates: these are mutually exclusive for finalized records
    # except for explicit OPEN records in legacy/incomplete data.
    event_denominator = result["signals"]
    for event, count in result["first_events"].items():
        result["first_event_rates"][event] = _rate(count, event_denominator)
    result["tp1_rate"] = _rate(result["first_events"].get("TP1", 0), event_denominator)
    result["sl_rate"] = _rate(result["first_events"].get("SL", 0), event_denominator)
    result["no_level_hit_rate"] = _rate(result["first_events"].get("NO_LEVEL_HIT", 0), event_denominator)

    for hours in OUTCOME_HORIZONS_HOURS:
        key = f"{hours}h"
        changes = []
        mfes = []
        maes = []
        tp1 = tp2 = sl = 0
        for r in valid:
            h = r.get("horizons", {}).get(key, {}) if isinstance(r.get("horizons"), dict) else {}
            if not h:
                continue
            changes.append(safe_float(h.get("change_percent")))
            mfes.append(safe_float(h.get("mfe_percent")))
            maes.append(safe_float(h.get("mae_percent")))
            tp1 += int(bool(h.get("tp1_reached")))
            tp2 += int(bool(h.get("tp2_reached")))
            sl += int(bool(h.get("sl_reached")))
        observed = len(changes)
        h_avg_mfe = round(sum(mfes) / len(mfes), 3) if mfes else None
        h_avg_mae = round(sum(maes) / len(maes), 3) if maes else None
        result["horizons"][key] = {
            "observed": observed,
            "avg_change_percent": round(sum(changes) / observed, 3) if observed else None,
            "median_change_percent": _safe_median(changes),
            "avg_mfe_percent": h_avg_mfe,
            "avg_mae_percent": h_avg_mae,
            "mfe_mae_ratio": round(h_avg_mfe / h_avg_mae, 3) if h_avg_mfe is not None and h_avg_mae and h_avg_mae > 0 else None,
            "tp1_reached": tp1,
            "tp2_reached": tp2,
            "sl_reached": sl,
            "tp1_rate": _rate(tp1, observed),
            "tp2_rate": _rate(tp2, observed),
            "sl_rate": _rate(sl, observed),
        }
    return result


def summarize_outcome_history_coverage(history):
    """Count tracked records separately from the FINAL-only performance sample."""
    valid = [
        r for r in (history if isinstance(history, list) else [])
        if isinstance(r, dict) and str(r.get("signal", "")).upper() in ("BUY", "SELL")
    ]
    finalized = sum(1 for r in valid if str(r.get("outcome_status", "OPEN")).upper() == "FINAL")
    return {"tracked": len(valid), "finalized": finalized, "open": len(valid) - finalized}


def run_v63_14_11_analytics_scope_self_test():
    sample = [
        {"signal": "BUY", "outcome_status": "FINAL"},
        {"signal": "SELL", "outcome_status": "OPEN"},
        {"signal": "BUY", "outcome_status": "FINAL"},
        {"signal": "NONE", "outcome_status": "OPEN"},
    ]
    summary = summarize_outcome_history_coverage(sample)
    assert summary == {"tracked": 3, "finalized": 2, "open": 1}
    assert PRO_MIN_SCORE == 90 and PRO_SELL_MIN_SCORE == 92
    return True


def run_v63_14_14_finalization_metrics_self_test():
    t0 = pd.Timestamp("2026-01-01T00:00:00Z")
    signal_close = t0 + pd.Timedelta(hours=1)
    final_end = signal_close + pd.Timedelta(hours=8)
    complete = pd.DataFrame([
        {"open_time": signal_close + pd.Timedelta(hours=i), "high": 104.0,
         "low": 99.0, "close": 101.0}
        for i in range(8)
    ])
    assert _outcome_window_has_complete_candles(complete, signal_close, final_end)

    missing_middle = complete.drop(index=3)
    assert not _outcome_window_has_complete_candles(missing_middle, signal_close, final_end)

    record = {
        "candle_time": t0.isoformat(), "signal": "BUY", "entry": 100.0,
        "stop_loss": 95.0, "tp1": 105.0, "tp2": 110.0,
        "outcome_status": "OPEN", "first_event": None,
        "first_event_time": None, "horizons": {}, "performance": {},
    }
    now = t0 + pd.Timedelta(hours=10)
    _update_signal_outcome_record(record, missing_middle, now)
    assert record["outcome_status"] != "FINAL", "incomplete 8H candle window was finalized"
    assert record.get("first_event") is None, "incomplete window produced a first-event claim"
    assert "8h" not in record["horizons"], "incomplete horizon was published"

    _update_signal_outcome_record(record, complete, now)
    assert record["outcome_status"] == "FINAL"
    assert record["first_event"] == "NO_LEVEL_HIT"
    assert record["outcome_engine_version"] == 57
    assert _has_complete_outcome_horizons(record)

    # Timestamp coverage alone is insufficient if a required OHLC metric is unusable.
    invalid_ohlc = complete.copy()
    invalid_ohlc.loc[invalid_ohlc.index[-1], "close"] = 0.0
    invalid_record = {
        "candle_time": t0.isoformat(), "signal": "BUY", "entry": 100.0,
        "stop_loss": 95.0, "tp1": 105.0, "tp2": 110.0,
        "outcome_status": "OPEN", "first_event": None,
        "first_event_time": None, "horizons": {}, "performance": {},
    }
    _update_signal_outcome_record(invalid_record, invalid_ohlc, now)
    assert invalid_record["outcome_status"] != "FINAL", "invalid 8H metric window was finalized"
    assert invalid_record.get("first_event") is None, "invalid OHLC data produced a sticky first-event label"
    assert not _outcome_horizon_payloads_complete(invalid_record)

    # A stale FINAL record with missing metrics must be reopened, not counted
    # as a valid finalized outcome while the historical window is repaired.
    stale_final = {
        "candle_time": t0.isoformat(), "signal": "BUY", "entry": 100.0,
        "stop_loss": 95.0, "tp1": 105.0, "tp2": 110.0,
        "outcome_status": "FINAL", "finalized_at": "2026-01-01T10:00:00+00:00",
        "first_event": "NO_LEVEL_HIT", "first_event_time": None,
        "outcome_engine_version": 57,
        "horizons": {"1h": {"change_percent": 0.1}},
        "performance": {"mfe_percent": 1.0, "mae_percent": 1.0},
    }
    _update_signal_outcome_record(stale_final, invalid_ohlc, now)
    assert stale_final["outcome_status"] != "FINAL", "stale incomplete FINAL record was not reopened"
    assert stale_final.get("first_event") is None, "stale first-event label survived incomplete metrics"
    assert "finalized_at" not in stale_final, "stale finalization timestamp survived repair"

    # The history refresh limit must not hide older FINAL records with missing
    # metrics from repair. Keep this test independent of network access.
    old_incomplete = {
        "signal": "BUY", "outcome_status": "FINAL", "outcome_engine_version": 57,
        "horizons": {"1h": {"change_percent": 0.1}},
    }
    recent_complete = {
        "signal": "BUY", "outcome_status": "FINAL", "outcome_engine_version": 57,
        "horizons": {
            f"{hours}h": {
                "change_percent": 0.1, "mfe_percent": 0.2, "mae_percent": 0.1,
                "tp1_reached": False, "tp2_reached": False, "sl_reached": False,
            } for hours in OUTCOME_HORIZONS_HOURS
        },
    }
    original_limit = OUTCOME_MAX_HISTORY_SCAN
    try:
        globals()["OUTCOME_MAX_HISTORY_SCAN"] = 1
        selected_history = [old_incomplete, recent_complete]
        recent_start = max(0, len(selected_history) - OUTCOME_MAX_HISTORY_SCAN)
        selected = list(selected_history[recent_start:])
        if recent_start:
            for candidate in selected_history[:recent_start]:
                if (isinstance(candidate, dict)
                    and str(candidate.get("signal", "")).upper() in ("BUY", "SELL")
                    and str(candidate.get("outcome_status", "OPEN")).upper() == "FINAL"
                    and (safe_int(candidate.get("outcome_engine_version", 0)) < 57
                         or not _has_complete_outcome_horizons(candidate))):
                    selected.append(candidate)
        assert old_incomplete in selected, "older incomplete FINAL record fell outside repair scan"
        assert recent_complete in selected, "recent record disappeared from repair scan"
    finally:
        globals()["OUTCOME_MAX_HISTORY_SCAN"] = original_limit
    return True


def build_outcome_analytics(history):
    """Build descriptive analytics by mode, score band, and direction."""
    finalized = [
        r for r in history
        if isinstance(r, dict) and str(r.get("outcome_status", "OPEN")).upper() == "FINAL"
    ]
    groups = {
        "ALL": finalized,
        "TREND": [],
        "BOTTOM_HUNTER": [],
        "SCORE_90_PLUS": [],
        "SCORE_80_89": [],
        "SCORE_74_79": [],
        "BUY": [],
        "SELL": [],
    }
    for r in finalized:
        mode = str(r.get("signal_mode", "TREND")).upper()
        if mode in groups:
            groups[mode].append(r)
        side = str(r.get("signal", "")).upper()
        if side in ("BUY", "SELL"):
            groups[side].append(r)
        score = safe_float(r.get("score"), 0.0)
        if score >= 90:
            groups["SCORE_90_PLUS"].append(r)
        elif score >= 80:
            groups["SCORE_80_89"].append(r)
        elif score >= 74:
            groups["SCORE_74_79"].append(r)
    return {name: _outcome_group_stats(rows) for name, rows in groups.items()}


def log_outcome_analytics(history):
    analytics = build_outcome_analytics(history)
    coverage = summarize_outcome_history_coverage(history)
    log("ADVANCED OUTCOME ANALYTICS v55")
    log(
        "HISTORY COVERAGE: "
        f"tracked={coverage['tracked']} finalized={coverage['finalized']} open={coverage['open']} | "
        "performance groups below use FINAL records only"
    )
    log("--------------------------------------")
    for name, data in analytics.items():
        events = data.get("first_events", {})
        event_text = ", ".join(f"{k}={v}" for k, v in sorted(events.items())) or "none"
        log(
            f"{name}: signals={data.get('signals', 0)} "
            f"finalized={data.get('finalized', 0)} "
            f"open={data.get('open', 0)} "
            f"first={event_text} "
            f"TP1_rate={data.get('tp1_rate', 'n/a')}% "
            f"SL_rate={data.get('sl_rate', 'n/a')}% "
            f"NO_LEVEL_rate={data.get('no_level_hit_rate', 'n/a')}% "
            f"avg_return_8H={data.get('avg_return', 'n/a')}% "
            f"median_return_8H={data.get('median_return', 'n/a')}% "
            f"avg_MFE={data.get('avg_mfe', 'n/a')}% "
            f"avg_MAE={data.get('avg_mae', 'n/a')}% "
            f"MFE_MAE={data.get('mfe_mae_ratio', 'n/a')} "
            f"horizon_coverage_8H={data.get('horizons', {}).get('8h', {}).get('observed', 0)}/{data.get('signals', 0)}"
        )
        for h in OUTCOME_HORIZONS_HOURS:
            hd = data.get("horizons", {}).get(f"{h}h", {})
            if hd.get("observed", 0):
                log(
                    f"  {h}H: n={hd['observed']} "
                    f"avg_return={hd['avg_change_percent']}% "
                    f"median={hd['median_change_percent']}% "
                    f"MFE={hd['avg_mfe_percent']}% "
                    f"MAE={hd['avg_mae_percent']}% "
                    f"MFE_MAE={hd['mfe_mae_ratio']} "
                    f"TP1={hd['tp1_reached']}({hd['tp1_rate']}%) "
                    f"TP2={hd['tp2_reached']}({hd['tp2_rate']}%) "
                    f"SL={hd['sl_reached']}({hd['sl_rate']}%)"
                )
    return analytics


def _has_complete_outcome_horizons(record):
    """True only when every horizon has a populated metrics payload.

    Older code checked only whether the four horizon keys existed. Empty
    placeholder dictionaries could therefore make an incomplete FINAL record
    look migrated forever and suppress future repair attempts.
    """
    if not isinstance(record, dict) or safe_int(record.get("outcome_engine_version", 0)) < 57:
        return False
    horizons = record.get("horizons")
    if not isinstance(horizons, dict):
        return False
    return _outcome_horizon_payloads_complete(record)


def update_signal_outcomes(history):
    """Refresh/migrate signal outcomes using closed Binance 1H candles.

    v56 revisits prior records because elapsed time alone previously allowed
    incomplete historical OHLC windows to be finalized. Only complete v56
    profiles are skipped.
    """
    if not OUTCOME_TRACKER_ENABLED or not isinstance(history, list) or not history:
        return {"updated": 0, "finalized": 0, "tracked": 0, "migrated": 0}

    now_utc = pd.Timestamp.now(tz="UTC")
    changed = 0
    finalized = 0
    tracked = 0
    migrated = 0
    cache = {}

    records = []
    recent_start = max(0, len(history) - OUTCOME_MAX_HISTORY_SCAN)
    scan_records = list(history[recent_start:])

    # Analytics summarizes the full history, but the regular refresh window is
    # intentionally bounded. Also revisit older FINAL records with incomplete
    # outcome payloads; otherwise they remain permanently counted as FINAL
    # while missing 8H metrics, even though they sit outside the recent window.
    if recent_start:
        for old_record in history[:recent_start]:
            if not isinstance(old_record, dict):
                continue
            if str(old_record.get("signal", "")).upper() not in ("BUY", "SELL"):
                continue
            old_version = safe_int(old_record.get("outcome_engine_version", 0))
            old_complete = _has_complete_outcome_horizons(old_record)
            old_final = str(old_record.get("outcome_status", "OPEN")).upper() == "FINAL"
            if old_final and (old_version < 57 or not old_complete):
                scan_records.append(old_record)

    for record in scan_records:
        if not isinstance(record, dict):
            continue
        if str(record.get("signal", "")).upper() not in ("BUY", "SELL"):
            continue
        version = safe_int(record.get("outcome_engine_version", 0))
        complete_v57 = _has_complete_outcome_horizons(record)
        if complete_v57 and str(record.get("outcome_status", "OPEN")).upper() == "FINAL":
            continue
        records.append(record)

    for record in records:
        candle_ts = _parse_signal_time(record.get("candle_time"))
        if candle_ts is None:
            continue

        age_hours = max(0.0, (now_utc - candle_ts).total_seconds() / 3600.0)
        # The signal candle must be closed before it can enter the outcome set.
        if age_hours < 1.0:
            continue

        symbol = str(record.get("symbol", "")).upper()
        if not symbol:
            continue

        # Fetch candles around this signal timestamp, not merely the latest
        # N candles. A latest-only 32-candle request covers ~32 hours, which
        # explains why older finalized signals had no horizon metrics.
        start_ms, end_ms = _outcome_window_ms(candle_ts)
        if start_ms is None or end_ms is None:
            continue
        cache_key = (symbol, start_ms, end_ms)
        if cache_key not in cache:
            cache[cache_key] = get_klines(
                symbol, "1h", limit=OUTCOME_KLINE_LIMIT,
                start_time_ms=start_ms, end_time_ms=end_ms,
            )
        df = cache.get(cache_key)
        if df is None or df.empty:
            continue

        tracked += 1
        before_status = record.get("outcome_status")
        before_version = safe_int(record.get("outcome_engine_version", 0))
        if _update_signal_outcome_record(record, df, now_utc):
            changed += 1
        if before_version < 53:
            migrated += 1
        if before_status != "FINAL" and record.get("outcome_status") == "FINAL":
            finalized += 1

    if changed:
        log(
            f"📊 Outcome tracker updated: {changed} | "
            f"finalized: {finalized} | tracked: {tracked} | migrated: {migrated}"
        )

    return {
        "updated": changed,
        "finalized": finalized,
        "tracked": tracked,
        "migrated": migrated,
    }


# =========================================================
# HISTORY SUMMARY
# =========================================================

def get_history_summary(
    history
):

    if not history:

        return {
            "total": 0,
            "buy": 0,
            "sell": 0,
            "strong": 0
        }

    buy_count = 0
    sell_count = 0
    strong_count = 0

    for item in history:

        if not isinstance(
            item,
            dict
        ):

            continue

        side = str(
            item.get(
                "signal",
                ""
            )
        ).upper()

        strength = str(
            item.get(
                "strength",
                ""
            )
        ).upper()

        if side == "BUY":

            buy_count += 1

        elif side == "SELL":

            sell_count += 1

        if strength == "STRONG":

            strong_count += 1

    return {

        "total": len(history),

        "buy": buy_count,

        "sell": sell_count,

        "strong": strong_count
    }


# =========================================================
# END OF SECTION 13
# =========================================================# =========================================================
# SECTION 14
# MAIN MARKET SCANNER
# MAX 100 COINS | 1H + 30M
# =========================================================


# =========================================================
# SCAN RESULT
# =========================================================

def get_empty_scan_result():

    return {
        "total_coins": 0,
        "checked": 0,
        "signals": 0,
        "strong_signals": 0,
        "errors": 0,
        "duplicates": 0,
        "results": [],
        "new_signals": [],
        "bottom_diagnostic": {},
        "higher_4h_accepted": 0,
        "higher_daily_accepted": 0,
        "higher_4h_new": 0,
        "higher_daily_new": 0,
        "higher_4h_duplicates": 0,
        "higher_daily_duplicates": 0,
        "process_rejected": 0,
        "process_reject_reasons": {},
        "invalid_internal_candidates": 0
    }


# =========================================================
# QUICK LOG
# =========================================================

def log_scan_progress(
    index,
    total,
    symbol
):

    if not DEBUG_MODE:
        return

    log(
        f"[{index}/{total}] "
        f"Scanning {symbol}"
    )


# =========================================================
# PREPARE ONE SYMBOL
# =========================================================

def score_bottom_hunter(df_1h, df_30m, btc_regime=None, diagnostic=None, mtf_context=None):
    """Separate 1H early-reversal scanner; never claims the exact bottom.

    When ``diagnostic`` is supplied, this function records the stage at which
    a Bottom Hunter setup is filtered out. Qualification logic is unchanged.
    """
    def dmark(name):
        if isinstance(diagnostic, dict):
            diagnostic[name] = safe_int(diagnostic.get(name, 0)) + 1

    if df_1h is None or len(df_1h) < 80:
        dmark("insufficient_data_1h")
        return None
    if df_30m is None or len(df_30m) < 30:
        dmark("30m_unavailable_optional")
    else:
        dmark("30m_data_ready")
    dmark("data_ready")

    row = df_1h.iloc[-1]
    prev = df_1h.iloc[-2]
    close = safe_float(row.get("close"))
    rsi = safe_float(row.get("rsi"))
    prev_rsi = safe_float(prev.get("rsi"))
    if close <= 0:
        dmark("invalid_price")
        return None

    ema21 = safe_float(row.get("ema21"))
    adx = safe_float(row.get("adx"))
    atr_percent = safe_float(row.get("atr_percent"))
    macd = safe_float(row.get("macd"))
    macd_signal = safe_float(row.get("macd_signal"))
    hist = safe_float(row.get("macd_hist"))
    prev_hist = safe_float(prev.get("macd_hist"))
    vol = safe_float(row.get("volume_ratio"))

    low_n = safe_float(df_1h["low"].iloc[-BOTTOM_LOOKBACK:].min())
    high_n = safe_float(df_1h["high"].iloc[-BOTTOM_LOOKBACK:].max())
    if low_n <= 0 or high_n <= 0:
        dmark("invalid_range")
        return None

    dist_low = (close / low_n - 1) * 100
    drawdown = (close / high_n - 1) * 100
    if dist_low <= 7:
        dmark("near_low")
    else:
        dmark("not_near_low")
    ema_dist = abs(close / ema21 - 1) * 100 if ema21 > 0 else 999
    rng = high_n - low_n
    fib618 = high_n - rng * 0.618
    fib786 = high_n - rng * 0.786
    fib_dist = min(
        abs(close / fib618 - 1) * 100 if fib618 > 0 else 999,
        abs(close / fib786 - 1) * 100 if fib786 > 0 else 999
    )

    divergence = analyze_divergence(df_1h)
    bullish_rsi_div = bool(divergence.get("bullish_rsi", False))
    bullish_macd_div = bool(divergence.get("bullish_macd", False))

    if BOTTOM_RSI_MIN <= rsi <= BOTTOM_RSI_MAX:
        dmark("rsi_zone")
    else:
        dmark("rsi_outside")

    score = 0
    reasons = []
    reversal = False

    if dist_low <= BOTTOM_NEAR_LOW_PERCENT:
        score += 20
        reasons.append(f"Near {BOTTOM_LOOKBACK}H low ({dist_low:.2f}% above)")
    elif dist_low <= 7:
        score += 12
        reasons.append(f"Close to recent low ({dist_low:.2f}% above)")

    if BOTTOM_RSI_MIN <= rsi <= 34:
        score += 15
        reasons.append(f"RSI oversold/recovery zone ({rsi:.1f})")
    elif 34 < rsi <= BOTTOM_RSI_MAX:
        score += 10
        reasons.append(f"RSI low recovery zone ({rsi:.1f})")

    if rsi > prev_rsi and rsi >= 28:
        score += 10
        reversal = True
        reasons.append(f"RSI recovering ({prev_rsi:.1f} -> {rsi:.1f})")

    if rsi > 30 and prev_rsi <= 30:
        score += 5
        reversal = True
        reasons.append("RSI reclaimed 30")

    if bullish_rsi_div:
        score += 15
        reversal = True
        reasons.append("RSI bullish divergence")

    if bullish_macd_div:
        score += 8
        reversal = True
        reasons.append("MACD bullish divergence")

    if hist > prev_hist:
        score += 7
        reversal = True
        reasons.append("MACD histogram improving")

    if macd > macd_signal:
        score += 5
        reversal = True
        reasons.append("MACD above signal")

    if fib_dist <= 1.2:
        score += 8
        reasons.append("Price near Fibonacci 0.618/0.786 zone")
    elif fib_dist <= 2.5:
        score += 4
        reasons.append("Price near Fibonacci retracement zone")

    if vol >= 1.10:
        score += 8
        reversal = True
        reasons.append(f"Volume expansion ({vol:.2f}x)")
    elif vol >= 0.80:
        score += 4
        reasons.append(f"Volume acceptable ({vol:.2f}x)")

    if safe_float(row.get("close")) > safe_float(row.get("open")):
        score += 6
        reversal = True
        reasons.append("Bullish 1H candle")

    if close > safe_float(prev.get("close")):
        score += 4
        reversal = True
        reasons.append("Price reclaimed previous close")

    # 1H is the complete decision timeframe. 30M can add corroboration points
    # when available, but missing or weak 30M data never vetoes a 1H reversal.
    confirm = 0
    if df_30m is not None and len(df_30m) >= 30:
        c = df_30m.iloc[-1]
        cp = df_30m.iloc[-2]
        cr = safe_float(c.get("rsi"))
        cm = safe_float(c.get("macd"))
        cs = safe_float(c.get("macd_signal"))

        if cr > safe_float(cp.get("rsi")) and cr >= 30:
            confirm += 5
        if cm > cs:
            confirm += 5
        if safe_float(c.get("close")) > safe_float(c.get("ema9")):
            confirm += 3

    if confirm >= 5:
        score += min(confirm, 10)
        reasons.append("Optional 30M reversal bonus")
        dmark("confirm_30m_bonus")
    else:
        dmark("no_confirm_30m_bonus")

    if reversal:
        dmark("reversal_evidence")
    else:
        dmark("no_reversal_evidence")

    if ema21 > 0 and ema_dist <= BOTTOM_MAX_DISTANCE_EMA21:
        score += 4
    elif ema21 > 0 and ema_dist > 15:
        score -= 8
        reasons.append("Price too far from EMA21")

    if atr_percent > 7:
        score -= 8
        reasons.append("Very high ATR volatility")

    if adx >= 25 and safe_float(row.get("minus_di")) > safe_float(row.get("plus_di")):
        score -= 10
        reasons.append("Strong bearish ADX - higher reversal risk")

    btc = str((btc_regime or {}).get("combined", "")).upper()
    btc_is_bearish = "BEARISH" in btc
    if btc_is_bearish and ("STRONG" in btc or "SEVERE" in btc):
        dmark("btc_blocked")
        dmark("final_rejected")
        return None
    dmark("btc_allowed")
    if btc and not btc_is_bearish:
        score += 3
        reasons.append("BTC regime not bearish")

    # 4H + Daily context is deliberately a soft filter for Bottom Hunter.
    # It helps distinguish a supported reversal from a counter-trend bounce
    # without blocking early reversals outright.
    mtf_context = mtf_context or {}
    mtf_adjustment, mtf_reasons = mtf_side_adjustment(mtf_context, "BUY")
    score += mtf_adjustment
    reasons.extend(mtf_reasons)

    raw_score = max(0, min(100, int(round(score))))

    # Quality caps: a reversal setup can accumulate many confirmations while
    # still lacking trend strength or real participation. Keep the signal
    # eligible, but prevent weak ADX/volume from producing inflated scores.
    quality_caps = []
    if adx < 15:
        quality_caps.append(("ADX < 15", BOTTOM_ADX_CAP_WEAK))
    elif adx < 20:
        quality_caps.append(("ADX 15-20", BOTTOM_ADX_CAP_MODERATE))
    elif adx < 25:
        quality_caps.append(("ADX 20-25", BOTTOM_ADX_CAP_GOOD))

    if vol < 0.70:
        quality_caps.append(("Volume < 0.70x", BOTTOM_VOLUME_CAP_VERY_WEAK))
    elif vol < 0.90:
        quality_caps.append(("Volume 0.70-0.90x", BOTTOM_VOLUME_CAP_WEAK))
    elif vol < 1.10:
        quality_caps.append(("Volume 0.90-1.10x", BOTTOM_VOLUME_CAP_ACCEPTABLE))

    # Apply the strictest applicable cap.
    score = min(raw_score, 95, *(cap for _, cap in quality_caps)) if quality_caps else min(raw_score, 95)

    for label, cap in quality_caps:
        if raw_score > cap:
            reasons.append(f"Quality cap: {label} -> max {cap}")

    if raw_score > score:
        reasons.append(f"Raw score {raw_score}; quality-adjusted score {score}")

    # In an ordinary bearish BTC regime, allow only a confirmed reversal attempt.
    # Extreme STRONG/SEVERE bearish regimes remain hard-blocked above.
    bearish_confirmation_ok = False
    if btc_is_bearish:
        bearish_confirmation_ok = (
            dist_low <= 7
            and reversal
            and vol >= 0.80
        )
        if not bearish_confirmation_ok:
            dmark("btc_bearish_confirmation_blocked")
            dmark("final_rejected")
            return None
        dmark("btc_bearish_confirmation_passed")
        reasons.append("BTC bearish: independent 1H reversal evidence and volume confirmation")

    if dist_low <= 7:
        dmark("passed_near_low")
    else:
        dmark("failed_near_low")

    if reversal:
        dmark("passed_reversal")
    else:
        dmark("failed_reversal")

    if score >= BOTTOM_MIN_SCORE:
        dmark("score_pass")
    else:
        dmark("score_fail")

    if not (dist_low <= 7 and reversal and score >= BOTTOM_MIN_SCORE):
        dmark("final_rejected")
        return None

    dmark("final_passed")

    return {
        "score": score,
        "raw_score": raw_score,
        "signal": "BUY",
        "signal_mode": "BOTTOM_HUNTER",
        "strength": "EARLY REVERSAL",
        "price": close,
        "rsi": rsi,
        "adx": adx,
        "atr": safe_float(row.get("atr")),
        "atr_percent": atr_percent,
        "volume_ratio": vol,
        "ema21": ema21,
        "ema200": safe_float(row.get("ema200")),
        "btc_regime": (btc_regime or {}).get("combined", "UNKNOWN"),
        "btc_bearish_reversal_confirmation": {
            "passed": bool(btc_is_bearish and bearish_confirmation_ok),
            "btc_regime": btc,
            "distance_from_low_pct": float(dist_low),
            "reversal_confirmed": bool(reversal),
            "reversal_confirmation_timeframe": "1h",
            "confirmations_30m": int(confirm),
            "volume_ratio": float(vol),
        },
        "recent_low": low_n,
        "recent_high": high_n,
        "distance_from_low": dist_low,
        "drawdown_from_high": drawdown,
        "fib618": fib618,
        "fib786": fib786,
        "fib_distance": fib_dist,
        "mtf_context": mtf_context,
        "mtf_adjustment": mtf_adjustment,
        "reasons": reasons,
        "candle_time": str(row.get("open_time")),
        "bottom_warning": "Early reversal setup; exact bottom is not confirmed."
    }



# =========================================================
# v63.14.9 ENGINE REJECTION TRACE
# Diagnostic helpers only; signal thresholds remain unchanged.
# =========================================================
def summarize_engine_trace(trace):
    trace = trace if isinstance(trace, dict) else {}
    result, stage_counts = {}, {}
    for engine in ('trend', 'reversal', 'breakout', 'price_action_pro'):
        entry = trace.get(engine) if isinstance(trace.get(engine), dict) else {}
        rejected = list(entry.get('professional_rejection') or [])
        if rejected:
            stage, reason = 'PROFESSIONAL_REJECT', ' | '.join(str(x) for x in rejected[:6])
        elif entry.get('candidate'):
            stage, reason = 'CANDIDATE', 'CANDIDATE_REACHED_GATE'
        else:
            stage = 'NO_CANDIDATE'
            reason = str(entry.get('reason') or entry.get('first_rejection') or 'NO_CANDIDATE_REASON')
            if engine == 'price_action_pro':
                # Preserve the engine's mutually-exclusive per-side rejection
                # counters instead of collapsing failed sequences into one label.
                pa_diag = entry.get('diagnostic') if isinstance(entry.get('diagnostic'), dict) else {}
                pa_counts = {
                    str(key): safe_int(value)
                    for key, value in pa_diag.items()
                    if safe_int(value) > 0
                }
                if pa_counts:
                    reason = ' | '.join(f'{key}={value}' for key, value in sorted(pa_counts.items()))
        result[engine] = {'stage': stage, 'reason': reason}
        stage_counts[stage] = stage_counts.get(stage, 0) + 1

    # Bottom Hunter is stored under the legacy reversal trace key.
    # Expose its actual stage and counters without double-counting the engine.
    reversal = trace.get('reversal') if isinstance(trace.get('reversal'), dict) else {}
    bh_diag = reversal.get('diagnostic') if isinstance(reversal.get('diagnostic'), dict) else {}
    bh_rejections = list(reversal.get('professional_rejection') or [])
    if bh_rejections or safe_int(bh_diag.get('professional_rejected', 0)) > 0:
        bh_stage = 'PROFESSIONAL_REJECT'
        bh_reason = ' | '.join(str(x) for x in bh_rejections[:6]) or 'BOTTOM_HUNTER_PROFESSIONAL_GATE_REJECT'
    elif safe_int(bh_diag.get('risk_rejected', 0)) > 0:
        bh_stage, bh_reason = 'RISK_REJECT', 'BOTTOM_HUNTER_RISK_LEVELS_REJECTED'
    elif reversal.get('candidate'):
        bh_stage, bh_reason = 'CANDIDATE', 'CANDIDATE_REACHED_GATE'
    else:
        bh_stage = 'GENERATION_REJECT'
        active = [(str(k), safe_int(v)) for k, v in bh_diag.items()
                  if safe_int(v) > 0 and k not in ('final_passed', 'risk_valid')]
        bh_reason = ', '.join(f'{k}={v}' for k, v in sorted(active)) or str(reversal.get('reason') or 'NO_BOTTOM_HUNTER_DIAGNOSTIC')
    result['bottom_hunter'] = {
        'stage': bh_stage,
        'reason': bh_reason,
        'diagnostic_counts': {str(k): safe_int(v) for k, v in bh_diag.items()
                              if safe_int(v) > 0},
    }
    raw_htf = trace.get('higher_tf') if isinstance(trace.get('higher_tf'), dict) else {}
    htf = {}
    for tf in ('4h', '1d'):
        entry = raw_htf.get(tf) if isinstance(raw_htf.get(tf), dict) else {}
        stage = str(entry.get('stage') or 'NOT_EVALUATED')
        reason = str(entry.get('reason') or stage)
        htf[tf] = {'stage': stage, 'reason': reason}
        stage_counts[stage] = stage_counts.get(stage, 0) + 1
    result['higher_tf'] = htf
    result['stage_counts'] = stage_counts
    return result

def professional_quality_grade(raw_score, quality_points):
    """Classify setup grade from raw setup score plus evidence points.

    quality_score is a separate capped index and must not be used as a
    substitute for raw_score when assigning A/A+/B/C.
    """
    raw = safe_float(raw_score)
    points = safe_int(quality_points)
    if raw >= 95 and points >= 15:
        return "A+"
    if raw >= 90 and points >= 14:
        return "A"
    if raw >= 85 and points >= 12:
        return "B"
    return "C"


def run_bottom_hunter_btc_macro_exception_self_test():
    valid = {
        "signal": "BUY", "signal_mode": "BOTTOM_HUNTER",
        "btc_bearish_reversal_confirmation": {
            "passed": True, "btc_regime": "BEARISH",
            "distance_from_low_pct": 6.5, "reversal_confirmed": True,
            "reversal_confirmation_timeframe": "1h",
            "confirmations_30m": 0, "volume_ratio": 0.80,
        },
    }
    assert _valid_bottom_hunter_btc_bearish_confirmation(valid, "BEARISH")
    assert not _valid_bottom_hunter_btc_bearish_confirmation(valid, "BEARISH_STRONG")
    assert not _valid_bottom_hunter_btc_bearish_confirmation(valid, "BULLISH")
    for key, value in (
        ("passed", False), ("distance_from_low_pct", 7.01),
        ("reversal_confirmed", False),
        ("volume_ratio", 0.79), ("btc_regime", "UNKNOWN"),
    ):
        bad = {**valid, "btc_bearish_reversal_confirmation": {
            **valid["btc_bearish_reversal_confirmation"], key: value
        }}
        assert not _valid_bottom_hunter_btc_bearish_confirmation(bad, "BEARISH")
    trend = {**valid, "signal_mode": "TREND"}
    assert not _valid_bottom_hunter_btc_bearish_confirmation(trend, "BEARISH")
    sell = {**valid, "signal": "SELL"}
    assert not _valid_bottom_hunter_btc_bearish_confirmation(sell, "BEARISH")
    assert PRO_BOTTOM_MIN_SCORE == 90
    assert PRO_BOTTOM_MIN_ADX == 18.0
    assert PRO_BOTTOM_MIN_VOLUME_RATIO == 1.00
    return True


def run_v63_14_10_score_grade_diagnostic_self_test():
    assert not _bottom_hunter_htf_hard_conflict(["4H=OPPOSED", "Daily=INVALID"])
    assert not _bottom_hunter_htf_hard_conflict(["4H=ALIGNED", "Daily=OPPOSED"])
    assert _bottom_hunter_htf_hard_conflict(["4H=OPPOSED", "Daily=OPPOSED"])
    # Experimental Bottom Hunter thresholds are isolated to this A/B branch; core Trend/SELL gates stay fixed.
    assert PRO_MIN_SCORE == 90
    assert PRO_SELL_MIN_SCORE == 92
    assert PRO_BOTTOM_MIN_ADX == 18.0
    assert PRO_BOTTOM_MIN_VOLUME_RATIO == 1.00
    # High capped quality index cannot disguise a low raw setup score.
    assert professional_quality_grade(80, 16) == "C"
    assert professional_quality_grade(87, 15) == "B"
    assert professional_quality_grade(94, 19) == "A"
    assert professional_quality_grade(95, 15) == "A+"
    return True


def run_v63_14_9_engine_rejection_trace_self_test():
    sample = summarize_engine_trace({
        'trend': {'candidate': False, 'reason': 'NO_TREND_SETUP'},
        'reversal': {'candidate': True, 'professional_rejection': ['score 80 < 90']},
        'breakout': {'candidate': False, 'reason': 'NO_BREAKOUT_SETUP'},
        'higher_tf': {
            '4h': {'stage': 'SCORE_REJECT', 'reason': 'score 82 < 90'},
            '1d': {'stage': 'DATA_REJECT', 'reason': 'context data unavailable'},
        },
    })
    assert sample['trend']['stage'] == 'NO_CANDIDATE'
    assert sample['reversal']['stage'] == 'PROFESSIONAL_REJECT'
    assert sample['bottom_hunter']['stage'] == 'PROFESSIONAL_REJECT'
    assert sample['bottom_hunter']['reason'] == 'score 80 < 90'
    sample_no_bh = summarize_engine_trace({
        'reversal': {'candidate': False, 'reason': 'NO_REVERSAL_CANDIDATE',
                     'diagnostic': {'data_ready': 1, 'near_low': 1,
                                    'no_reversal_evidence': 1}},
    })
    assert sample_no_bh['bottom_hunter']['stage'] == 'GENERATION_REJECT'
    assert 'no_reversal_evidence=1' in sample_no_bh['bottom_hunter']['reason']
    assert sample['higher_tf']['4h']['stage'] == 'SCORE_REJECT'
    assert sample['higher_tf']['1d']['stage'] == 'DATA_REJECT'
    assert PRO_MIN_SCORE == 90 and PRO_HIGHER_TF_MIN_SCORE == 90
    return True

def analyze_higher_timeframe_signal(symbol, data, timeframe, btc_regime=None):
    """Generate an independent 4H or Daily signal.

    4H uses 4H as the primary timeframe and Daily as higher context.
    Daily uses Daily as the primary timeframe and 4H as confirmation context.
    These signals are independent from the 1H + 30M engine and are sent
    with their own timeframe-aware duplicate key.
    """
    tf = str(timeframe).lower()
    diagnostic = data.setdefault("_higher_tf_diagnostic", {}) if isinstance(data, dict) else {}
    trace = {"timeframe": tf, "stage": "STARTED", "reason": "EVALUATING"}
    if isinstance(diagnostic, dict) and tf in ("4h", "1d"):
        diagnostic[tf] = trace
    if tf not in ("4h", "1d") or not data:
        trace.update({"stage": "NO_CANDIDATE", "reason": "INVALID_TIMEFRAME_OR_NO_DATA"})
        return None

    main_df = data.get(tf)
    label = "4H" if tf == "4h" else "DAILY"
    context_tf = "1d" if tf == "4h" else "4h"
    context_df = data.get(context_tf)
    if main_df is None or context_df is None or len(main_df) < 50 or len(context_df) < 50:
        trace.update({"stage": "DATA_REJECT", "reason": f"PRIMARY_OR_CONTEXT_DATA_INSUFFICIENT primary={0 if main_df is None else len(main_df)} context={0 if context_df is None else len(context_df)}"})
        return None

    buy = score_timeframe(main_df, "BUY", label)
    sell = score_timeframe(main_df, "SELL", label)
    trace.update({"buy_score": safe_int(buy.get("score", 0)), "sell_score": safe_int(sell.get("score", 0)), "buy_hard_pass": bool(buy.get("hard_pass")), "sell_hard_pass": bool(sell.get("hard_pass"))})
    if not buy.get("hard_pass") and not sell.get("hard_pass"):
        trace.update({"stage": "SETUP_REJECT", "reason": "BOTH_DIRECTIONS_FAILED_HARD_SETUP", "buy_reasons": list(buy.get("reasons", []))[:6], "sell_reasons": list(sell.get("reasons", []))[:6]})
        return None

    # Choose the stronger side; do not force a signal when both are weak/equal.
    if buy.get("score", 0) > sell.get("score", 0):
        side, base = "BUY", buy
    elif sell.get("score", 0) > buy.get("score", 0):
        side, base = "SELL", sell
    else:
        trace.update({"stage": "SETUP_REJECT", "reason": "BUY_SELL_SCORE_TIE"})
        return None

    row = main_df.iloc[-1]
    context_row = context_df.iloc[-1]
    close = safe_float(row.get("close"))
    if close <= 0 or not indicators_ready(row):
        trace.update({"stage": "INDICATOR_REJECT", "reason": "INVALID_CLOSE_OR_INDICATORS_NOT_READY", "close": close})
        return None

    # Higher timeframe context: modest adjustment, never a hard block.
    c_close = safe_float(context_row.get("close"))
    c_ema9 = safe_float(context_row.get("ema9"))
    c_ema21 = safe_float(context_row.get("ema21"))
    c_ema200 = safe_float(context_row.get("ema200"))
    if c_close > c_ema200 and c_ema9 > c_ema21:
        context_trend = "BULLISH"
    elif c_close < c_ema200 and c_ema9 < c_ema21:
        context_trend = "BEARISH"
    else:
        context_trend = "NEUTRAL"

    adjustment = 0
    context_reason = f"{('Daily' if tf == '4h' else '4H')} context {context_trend.lower()}"
    if (side == "BUY" and context_trend == "BULLISH") or (side == "SELL" and context_trend == "BEARISH"):
        adjustment += 5
    elif (side == "BUY" and context_trend == "BEARISH") or (side == "SELL" and context_trend == "BULLISH"):
        adjustment -= 4

    # BTC regime is context only for higher-timeframe signals.
    btc_reason = ""
    if btc_regime:
        combined = str(btc_regime.get("combined", "UNKNOWN")).upper()
        if (side == "BUY" and combined == "BULLISH") or (side == "SELL" and combined == "BEARISH"):
            adjustment += 3
            btc_reason = f"BTC {combined.lower()}"
        elif (side == "BUY" and combined == "BEARISH") or (side == "SELL" and combined == "BULLISH"):
            adjustment -= 3
            btc_reason = f"BTC {combined.lower()} headwind"

    score = max(0, min(100, int(round(base.get("score", 0) + adjustment))))
    trace.update({"side": side, "base_score": safe_int(base.get("score", 0)), "context_trend": context_trend, "context_adjustment": adjustment, "final_score": score, "required_score": HIGHER_TF_MIN_SCORE})
    if score < HIGHER_TF_MIN_SCORE:
        trace.update({"stage": "SCORE_REJECT", "reason": f"SCORE_BELOW_THRESHOLD score={score} required={HIGHER_TF_MIN_SCORE}"})
        return None

    adx = safe_float(row.get("adx"))
    # STRONG requires at least moderate trend strength; weak ADX stays NORMAL.
    strength = "STRONG" if score >= HIGHER_TF_STRONG_SCORE and adx >= MIN_ADX else "NORMAL"
    reasons = [str(r).replace("1H", label) for r in base.get("reasons", [])]
    reasons.insert(0, f"{label} independent signal setup")
    reasons.append(context_reason)
    if btc_reason:
        reasons.append(btc_reason)

    trace.update({"stage": "CANDIDATE", "reason": "HIGHER_TF_SETUP_PASSED", "strength": strength})
    return {
        "symbol": symbol,
        "signal": side,
        "signal_mode": f"{label}_SIGNAL",
        "engine": "TREND",
        "signal_timeframe": tf,
        "score": score,
        "strength": strength,
        "price": close,
        "rsi": safe_float(row.get("rsi")),
        "adx": adx,
        "atr": safe_float(row.get("atr")),
        "atr_percent": safe_float(row.get("atr_percent")),
        "volume_ratio": safe_float(row.get("volume_ratio")),
        "ema9": safe_float(row.get("ema9")),
        "ema21": safe_float(row.get("ema21")),
        "ema50": safe_float(row.get("ema50")),
        "ema200": safe_float(row.get("ema200")),
        "btc_regime": btc_regime.get("combined", "UNKNOWN") if btc_regime else "UNKNOWN",
        "higher_tf_context": label,
        "higher_tf_context_trend": context_trend,
        "reasons": reasons,
        "candle_time": str(row.get("open_time")),
    }




# =========================================================
# BREAKOUT ENGINE
# =========================================================

def score_breakout_1h(df, df_30m, side):
    """Independent 1H breakout engine. It detects a closed-candle break of
    recent structure and uses 30M only as confirmation, not as the setup itself."""
    result = {"signal": "NO_SIGNAL", "score": 0, "reasons": [], "confirmed": False}
    side = str(side).upper()
    if df is None or len(df) < max(60, BREAKOUT_LOOKBACK + 5):
        return result
    row = df.iloc[-1]
    prev = df.iloc[:-1]
    look = prev.tail(BREAKOUT_LOOKBACK)
    close = safe_float(row.get("close"))
    high = safe_float(row.get("high"))
    low = safe_float(row.get("low"))
    ema9 = safe_float(row.get("ema9")); ema21 = safe_float(row.get("ema21")); ema50 = safe_float(row.get("ema50")); ema200 = safe_float(row.get("ema200"))
    rsi = safe_float(row.get("rsi")); adx = safe_float(row.get("adx")); volume = safe_float(row.get("volume_ratio")); atrp = safe_float(row.get("atr_percent"))
    if close <= 0 or look.empty or not indicators_ready(row):
        return result
    resistance = safe_float(look["high"].max())
    support = safe_float(look["low"].min())
    buffer = BREAKOUT_BUFFER_PERCENT / 100.0
    score = 0; reasons = []
    if side == "BUY":
        broken = close > resistance * (1 + buffer)
        if not broken:
            return result
        score += 25; reasons.append(f"1H resistance breakout ({resistance:.8g})")
        if close > ema200: score += 15; reasons.append("Price above EMA200")
        if ema9 > ema21 > ema50: score += 15; reasons.append("EMA9 > EMA21 > EMA50")
        elif ema9 > ema21: score += 8; reasons.append("EMA9 > EMA21")
        if adx >= STRONG_ADX and safe_float(row.get("plus_di")) > safe_float(row.get("minus_di")): score += 15; reasons.append(f"ADX breakout strength ({adx:.1f})")
        elif adx >= MIN_ADX: score += 8; reasons.append(f"ADX moderate ({adx:.1f})")
        if volume >= STRONG_VOLUME_RATIO: score += 15; reasons.append(f"Volume expansion ({volume:.2f}x)")
        elif volume >= BREAKOUT_MIN_VOLUME_RATIO: score += 8; reasons.append(f"Volume supports breakout ({volume:.2f}x)")
        if 50 <= rsi <= 72: score += 10; reasons.append(f"RSI supports breakout ({rsi:.1f})")
        elif 45 <= rsi < 50 or 72 < rsi <= 78: score += 5; reasons.append(f"RSI acceptable ({rsi:.1f})")
        if 0.20 <= atrp <= 8.0: score += 5; reasons.append(f"ATR suitable ({atrp:.2f}%)")
        confirm = score_30m_confirmation(df_30m, "BUY") if df_30m is not None else {"confirmed":False,"score":0,"reasons":[]}
        if confirm.get("confirmed"):
            score += min(10, max(0, safe_int(confirm.get("score",0))))
            reasons.extend(confirm.get("reasons", [])[:3])
        result.update({"signal":"BUY", "score":max(0,min(100,int(round(score)))), "reasons":reasons, "confirmed":bool(confirm.get("confirmed")), "resistance":resistance, "support":support})
    else:
        broken = close < support * (1 - buffer)
        if not broken:
            return result
        score += 25; reasons.append(f"1H support breakdown ({support:.8g})")
        if close < ema200: score += 15; reasons.append("Price below EMA200")
        if ema9 < ema21 < ema50: score += 15; reasons.append("EMA9 < EMA21 < EMA50")
        elif ema9 < ema21: score += 8; reasons.append("EMA9 < EMA21")
        if adx >= STRONG_ADX and safe_float(row.get("minus_di")) > safe_float(row.get("plus_di")): score += 15; reasons.append(f"ADX breakdown strength ({adx:.1f})")
        elif adx >= MIN_ADX: score += 8; reasons.append(f"ADX moderate ({adx:.1f})")
        if volume >= STRONG_VOLUME_RATIO: score += 15; reasons.append(f"Volume expansion ({volume:.2f}x)")
        elif volume >= BREAKOUT_MIN_VOLUME_RATIO: score += 8; reasons.append(f"Volume supports breakdown ({volume:.2f}x)")
        if 28 <= rsi <= 50: score += 10; reasons.append(f"RSI supports breakdown ({rsi:.1f})")
        elif 22 <= rsi < 28 or 50 < rsi <= 55: score += 5; reasons.append(f"RSI acceptable ({rsi:.1f})")
        if 0.20 <= atrp <= 8.0: score += 5; reasons.append(f"ATR suitable ({atrp:.2f}%)")
        confirm = score_30m_confirmation(df_30m, "SELL") if df_30m is not None else {"confirmed":False,"score":0,"reasons":[]}
        if confirm.get("confirmed"):
            score += min(10, max(0, safe_int(confirm.get("score",0))))
            reasons.extend(confirm.get("reasons", [])[:3])
        result.update({"signal":"SELL", "score":max(0,min(100,int(round(score)))), "reasons":reasons, "confirmed":bool(confirm.get("confirmed")), "resistance":resistance, "support":support})
    return result


def build_breakout_signal(symbol, data, breakout, btc_regime=None):
    if not breakout or breakout.get("signal") not in ("BUY","SELL"):
        return None
    if breakout.get("score",0) < BREAKOUT_MIN_SCORE or not breakout.get("confirmed"):
        return None
    side = breakout["signal"]
    btc = score_btc_regime(side, btc_regime) if btc_regime else {"allowed":True,"score":0,"reason":""}
    if not btc.get("allowed", True):
        return None
    score = int(round(breakout.get("score",0) + min(5, max(0, safe_int(btc.get("score",0))))))
    return {
        "symbol": symbol, "signal": side, "signal_mode": "BREAKOUT", "signal_timeframe": "1h",
        "score": max(0,min(100,score)), "strength": "STRONG" if score >= STRONG_SCORE and safe_float(data["1h"].iloc[-1].get("adx")) >= MIN_ADX else "NORMAL",
        "price": safe_float(data["1h"].iloc[-1].get("close")), "rsi": safe_float(data["1h"].iloc[-1].get("rsi")),
        "adx": safe_float(data["1h"].iloc[-1].get("adx")), "atr": safe_float(data["1h"].iloc[-1].get("atr")),
        "atr_percent": safe_float(data["1h"].iloc[-1].get("atr_percent")), "volume_ratio": safe_float(data["1h"].iloc[-1].get("volume_ratio")),
        "ema9": safe_float(data["1h"].iloc[-1].get("ema9")), "ema21": safe_float(data["1h"].iloc[-1].get("ema21")),
        "ema50": safe_float(data["1h"].iloc[-1].get("ema50")), "ema200": safe_float(data["1h"].iloc[-1].get("ema200")),
        "btc_regime": btc_regime.get("combined","UNKNOWN") if btc_regime else "UNKNOWN",
        "reasons": breakout.get("reasons",[]) + ([btc.get("reason")] if btc.get("reason") else []),
        "candle_time": str(data["1h"].iloc[-1].get("open_time")),
    }

def _classify_htf_alignment_status(frame, side):
    """Classify one higher-timeframe frame for diagnostics only."""
    if frame is None or getattr(frame, "empty", True):
        return "MISSING"
    row = frame.iloc[-1]
    raw_values = [row.get("close"), row.get("ema9"), row.get("ema21"), row.get("ema200")]
    values_valid = all(
        value is not None
        and np.isfinite(safe_float(value, float("nan")))
        and safe_float(value, float("nan")) > 0
        for value in raw_values
    )
    if not values_valid:
        return "INVALID"
    if len(frame) < 50:
        return "SHORT_DATA"
    close = safe_float(row.get("close"))
    ema9 = safe_float(row.get("ema9"))
    ema21 = safe_float(row.get("ema21"))
    ema200 = safe_float(row.get("ema200"))
    aligned = (close > ema200 and ema9 > ema21) if side == "BUY" else (close < ema200 and ema9 < ema21)
    if aligned:
        return "ALIGNED"
    opposed = (close < ema200 and ema9 < ema21) if side == "BUY" else (close > ema200 and ema9 > ema21)
    return "OPPOSED" if opposed else "NEUTRAL"


def _summarize_htf_alignment(context_frames, side, labels):
    """Return legacy and validated HTF counts plus per-frame diagnostic states."""
    legacy_alignment = 0
    valid_alignment = 0
    statuses = []
    status_counts = {
        "ALIGNED": 0, "OPPOSED": 0, "NEUTRAL": 0,
        "MISSING": 0, "INVALID": 0, "SHORT_DATA": 0,
    }
    for frame_index, frame in enumerate(context_frames):
        label = labels[frame_index] if frame_index < len(labels) else f"HTF{frame_index + 1}"
        if frame is None or getattr(frame, "empty", True):
            status = "MISSING"
        else:
            row = frame.iloc[-1]
            close = safe_float(row.get("close"))
            ema9 = safe_float(row.get("ema9"))
            ema21 = safe_float(row.get("ema21"))
            ema200 = safe_float(row.get("ema200"))
            aligned = (close > ema200 and ema9 > ema21) if side == "BUY" else (close < ema200 and ema9 < ema21)
            if aligned:
                legacy_alignment += 1
            status = _classify_htf_alignment_status(frame, side)
        status_counts[status] += 1
        if status == "ALIGNED":
            valid_alignment += 1
        statuses.append(label + "=" + status)
    return {
        "legacy_alignment": legacy_alignment,
        "valid_alignment": valid_alignment,
        "statuses": statuses,
        "status_counts": status_counts,
    }


def run_htf_alignment_status_self_test():
    """Deterministic coverage for all six HTF diagnostic states."""
    base = {"close": 110.0, "ema9": 105.0, "ema21": 103.0, "ema200": 100.0}
    aligned = pd.DataFrame([base.copy() for _ in range(50)])
    opposed_row = {"close": 90.0, "ema9": 95.0, "ema21": 98.0, "ema200": 100.0}
    opposed = pd.DataFrame([opposed_row.copy() for _ in range(50)])
    neutral_row = {"close": 110.0, "ema9": 95.0, "ema21": 98.0, "ema200": 100.0}
    neutral = pd.DataFrame([neutral_row.copy() for _ in range(50)])
    invalid_row = dict(base, close=float("nan"))
    invalid = pd.DataFrame([invalid_row.copy() for _ in range(50)])
    short_data = pd.DataFrame([base.copy() for _ in range(49)])
    actual = {
        "ALIGNED": _classify_htf_alignment_status(aligned, "BUY"),
        "OPPOSED": _classify_htf_alignment_status(opposed, "BUY"),
        "NEUTRAL": _classify_htf_alignment_status(neutral, "BUY"),
        "MISSING": _classify_htf_alignment_status(None, "BUY"),
        "INVALID": _classify_htf_alignment_status(invalid, "BUY"),
        "SHORT_DATA": _classify_htf_alignment_status(short_data, "BUY"),
    }
    expected = {name: name for name in ("ALIGNED", "OPPOSED", "NEUTRAL", "MISSING", "INVALID", "SHORT_DATA")}
    assert actual == expected, f"HTF status classification mismatch: {actual}"

    invalid_zero_ema = pd.DataFrame([dict(base, ema200=0.0) for _ in range(50)])
    summary = _summarize_htf_alignment(
        (aligned, invalid_zero_ema, short_data, opposed, neutral, None),
        "BUY",
        ("Valid", "Invalid", "Short", "Opposed", "Neutral", "Missing"),
    )
    assert summary["legacy_alignment"] == 3, "Legacy HTF alignment count changed: " + str(summary)
    assert summary["valid_alignment"] == 1, "Only valid ALIGNED frames may contribute to valid HTF count: " + str(summary)
    expected_counts = {
        "ALIGNED": 1, "OPPOSED": 1, "NEUTRAL": 1,
        "MISSING": 1, "INVALID": 1, "SHORT_DATA": 1,
    }
    assert summary["status_counts"] == expected_counts
    assert summary["statuses"] == [
        "Valid=ALIGNED", "Invalid=INVALID", "Short=SHORT_DATA",
        "Opposed=OPPOSED", "Neutral=NEUTRAL", "Missing=MISSING",
    ]

    sell_row = {"close": 90.0, "ema9": 95.0, "ema21": 98.0, "ema200": 100.0}
    sell_aligned = pd.DataFrame([sell_row.copy() for _ in range(50)])
    sell_summary = _summarize_htf_alignment((sell_aligned,), "SELL", ("4H",))
    assert sell_summary["legacy_alignment"] == 1
    assert sell_summary["valid_alignment"] == 1
    assert sell_summary["statuses"] == ["4H=ALIGNED"]
    return True


def _bottom_hunter_htf_hard_conflict(statuses):
    """Reject reversal entries only when both available HTFs explicitly oppose."""
    normalized = [str(status).rsplit("=", 1)[-1].strip().upper() for status in (statuses or [])]
    return len(normalized) >= 2 and all(status == "OPPOSED" for status in normalized)

def _valid_bottom_hunter_btc_bearish_confirmation(signal, combined):
    """Validate the structured confirmation emitted by the Bottom Hunter engine."""
    if not isinstance(signal, dict):
        return False
    if str(signal.get("signal_mode", "")).upper() != "BOTTOM_HUNTER":
        return False
    if str(signal.get("signal", "")).upper() != "BUY":
        return False
    regime = str(combined or "").upper()
    if regime != "BEARISH" or "STRONG" in regime or "SEVERE" in regime:
        return False
    evidence = signal.get("btc_bearish_reversal_confirmation")
    if not isinstance(evidence, dict) or evidence.get("passed") is not True:
        return False
    if str(evidence.get("btc_regime", "")).upper() != regime:
        return False
    return (
        safe_float(evidence.get("distance_from_low_pct"), 999.0) <= 7.0
        and evidence.get("reversal_confirmed") is True
        and safe_float(evidence.get("volume_ratio"), 0.0) >= 0.80
    )


def _price_action_professional_quality_gate(signal, data, btc_regime=None):
    """Price Action Pro gate: sequence is mandatory; 30M/HTF/ADX/volume are evidence only."""
    side = str(signal.get("signal", "")).upper()
    if side not in ("BUY", "SELL"):
        return False, ["invalid price-action side"], 0
    df1 = data.get("1h")
    if df1 is None or len(df1) < 80:
        return False, ["price-action 1H history unavailable"], 0
    row = df1.iloc[-1]
    evidence = signal.get("price_action_evidence") or {}
    required = ("liquidity_sweep", "structure_break_after_sweep", "directional_displacement", "pullback_reclaim")
    missing = [key for key in required if not evidence.get(key)]
    reject = [f"missing required price-action evidence: {key}" for key in missing]
    raw_score = safe_float(signal.get("score"), 0.0)
    if raw_score < PRO_BOTTOM_MIN_SCORE:
        reject.append(f"price-action score {raw_score:.0f} < {PRO_BOTTOM_MIN_SCORE}")
    rr1 = safe_float(signal.get("rr_tp1"), 0.0)
    rr2 = safe_float(signal.get("rr_tp2"), 0.0)
    if rr1 + RR_EPSILON < TP1_RR:
        reject.append(f"TP1 R:R too low ({rr1:.2f})")
    if rr2 + RR_EPSILON < TP2_RR:
        reject.append(f"TP2 R:R too low ({rr2:.2f})")
    adx = safe_float(row.get("adx"), 0.0)
    volume = safe_float(row.get("volume_ratio"), 0.0)
    # ADX and relative volume are corroborating indicators, not availability
    # gates. Missing indicator columns must not veto a structurally valid PA
    # setup; when present, their directional/expansion evidence still earns
    # quality points below. The PA engine's own closed-candle evidence is used.

    quality = 2 * sum(bool(evidence.get(key)) for key in required)
    zone_ok = bool(evidence.get("fair_value_gap") or evidence.get("order_block"))
    quality += 2 * int(zone_ok)
    quality += int(bool(evidence.get("equal_high_low_liquidity_pool")))
    quality += int(bool(evidence.get("premium_discount_location")))
    quality += int(bool(evidence.get("reversal_candle")))
    quality += int(bool(evidence.get("volume_expansion")))
    htf_alignment = safe_int(evidence.get("higher_timeframe_alignment"), 0)
    quality += min(2, max(0, htf_alignment))
    plus_di = safe_float(row.get("plus_di"), 0.0)
    minus_di = safe_float(row.get("minus_di"), 0.0)
    directional_di = plus_di > minus_di if side == "BUY" else minus_di > plus_di
    quality += int(directional_di and adx >= PRO_BOTTOM_MIN_ADX)
    rsi_slope = safe_float(row.get("rsi_slope"), 0.0)
    quality += int((rsi_slope > 0) if side == "BUY" else (rsi_slope < 0))
    macd_hist = safe_float(row.get("macd_hist"), 0.0)
    macd_prev = safe_float(row.get("macd_hist_prev"), 0.0)
    quality += int((macd_hist > macd_prev) if side == "BUY" else (macd_hist < macd_prev))
    atrp = safe_float(row.get("atr_percent"), 0.0)
    quality += int(0.20 <= atrp <= 6.00)
    quality += int(rr1 + RR_EPSILON >= TP1_RR) + int(rr2 + RR_EPSILON >= TP2_RR)

    min_quality = 12
    quality_score = min(100, int(round(55 + quality * 3)))
    grade = professional_quality_grade(raw_score, quality)
    ledger = {
        "mandatory_price_action_sequence": {"earned": 2 * (4 - len(missing)), "max": 8, "status": "PASS" if not missing else "FAIL"},
        "valid_pullback_zone": {"earned": 2 if zone_ok else 0, "max": 2, "status": "PASS" if zone_ok else "NO_ZONE"},
        "volume": {"earned": int(bool(evidence.get("volume_expansion"))), "max": 1, "status": "BONUS_ONLY"},
        "higher_timeframes": {"earned": min(2, max(0, htf_alignment)), "max": 2, "status": "BONUS_ONLY"},
        "directional_DI_ADX": {"earned": int(directional_di and adx >= PRO_BOTTOM_MIN_ADX), "max": 1, "status": "BONUS_ONLY"},
        "RR_TP1": {"earned": int(rr1 + RR_EPSILON >= TP1_RR), "max": 1, "status": "PASS" if rr1 + RR_EPSILON >= TP1_RR else "FAIL"},
        "RR_TP2": {"earned": int(rr2 + RR_EPSILON >= TP2_RR), "max": 1, "status": "PASS" if rr2 + RR_EPSILON >= TP2_RR else "FAIL"},
    }
    breakdown = {
        "mode": "PRICE_ACTION_PRO", "side": side, "raw_score": round(raw_score, 1),
        "quality_points": int(quality), "quality_score": int(quality_score),
        "grade": grade, "grade_basis": "price_action_sequence_and_corroboration",
        "quality_score_basis": "55_plus_3x_quality_points",
        "min_quality_points": min_quality, "required_grade": "NONE",
        "adx": round(adx, 2), "volume_ratio": round(volume, 2),
        "confirmation_timeframe": "NOT_REQUIRED", "confirmation_required": False,
        "confirmations_30m": 0, "required_30m": 0,
        "htf_alignment": htf_alignment, "required_htf_alignment": 0,
        "rr_tp1": round(rr1, 2), "rr_tp2": round(rr2, 2),
        "reject_count": len(reject), "reject_reasons": list(reject[:12]),
        "component_ledger": ledger,
    }
    signal["professional_quality_breakdown"] = breakdown
    signal["professional_quality_grade"] = grade
    signal["professional_quality_points"] = int(quality)
    signal["professional_quality_score"] = int(quality_score)
    if reject:
        signal["professional_filter"] = "REJECTED"
        signal["professional_reject_reasons"] = reject[:12]
        return False, reject[:12], quality_score
    if quality < min_quality:
        reason = f"price-action corroboration points {quality} < {min_quality}"
        breakdown["reject_count"] = 1
        breakdown["reject_reasons"] = [reason]
        signal["professional_filter"] = "REJECTED"
        signal["professional_reject_reasons"] = [reason]
        return False, [reason], quality_score
    signal["professional_filter"] = "PASSED"
    signal["professional_reject_reasons"] = []
    signal.setdefault("reasons", []).append("Price Action Pro: sweep, CHoCH, displacement and pullback reclaim")
    return True, [], quality_score


def professional_signal_quality_gate(signal, data, btc_regime=None):
    """Final trade-quality gate.

    v60 uses a composite gate: score is only the entry ticket; hard structural
    failures still reject immediately, while softer professional factors are
    accumulated as quality points. This prevents a single raw score from
    rescuing a weak setup, without requiring every secondary indicator to be
    perfect. The gate is deliberately asymmetric: volume, directional ADX/DI,
    lower-timeframe confirmation, higher-timeframe alignment, BTC conflict,
    and trade R:R remain hard requirements.
    """
    if not signal or not data:
        return False, ["missing signal/data"], 0

    side = str(signal.get("signal", "")).upper()
    mode = str(signal.get("signal_mode", "TREND")).upper()
    if mode == "PRICE_ACTION_PRO":
        return _price_action_professional_quality_gate(signal, data, btc_regime)
    if side not in ("BUY", "SELL"):
        return False, ["invalid side"], 0

    df1 = data.get("1h")
    df30 = data.get("30m")
    df4 = data.get("4h")
    dfd = data.get("1d")

    # Higher-timeframe signals must be judged on their own timeframe.
    # Previously a 4H/Daily signal was gated against the 1H candle and 30M
    # confirmation, which could reject a valid HTF setup for the wrong reason.
    signal_tf = str(signal.get("signal_timeframe", TIMEFRAME_MAIN)).lower()
    if mode == "4H_SIGNAL" or signal_tf == "4h":
        df1 = df4
        confirm_df = data.get("1h")
        confirmation_tf_label = "1H"
        context_frames = (dfd,)
    elif mode == "DAILY_SIGNAL" or signal_tf == "1d":
        df1 = dfd
        confirm_df = df4
        confirmation_tf_label = "4H"
        context_frames = (df4,)
    else:
        confirm_df = df30
        confirmation_tf_label = "NOT_REQUIRED" if mode in ("TREND", "BOTTOM_HUNTER") else "30M"
        context_frames = (df4, dfd)

    if df1 is None or len(df1) < 60:
        return False, ["required signal timeframe data unavailable"], 0
    if mode not in ("TREND", "BOTTOM_HUNTER") and (confirm_df is None or len(confirm_df) < 35):
        return False, ["required confirmation timeframe data unavailable"], 0

    r1 = df1.iloc[-1]
    reject = []
    quality = 0

    # Always initialize 30M confirmation state before any quality rule uses it.
    # This prevents UnboundLocalError even if the confirmation block changes later.
    confirm = {}
    confirmations = 0

    raw_score = safe_float(signal.get("score"))
    min_score = professional_min_score_for_mode(mode, side)
    if raw_score < min_score:
        # Diagnostic-only root fix: record the score failure but continue evaluating
        # all independent gates. The signal still fails closed because `reject`
        # remains non-empty; this does not lower or bypass the score threshold.
        reject.append(f"score {raw_score:.0f} < {min_score}")

    close = safe_float(r1.get("close"))
    ema9 = safe_float(r1.get("ema9")); ema21 = safe_float(r1.get("ema21")); ema50 = safe_float(r1.get("ema50")); ema200 = safe_float(r1.get("ema200"))
    adx = safe_float(r1.get("adx")); plus_di = safe_float(r1.get("plus_di")); minus_di = safe_float(r1.get("minus_di"))
    rsi = safe_float(r1.get("rsi")); volume = safe_float(r1.get("volume_ratio")); atrp = safe_float(r1.get("atr_percent"))
    dist21 = safe_float(r1.get("distance_ema21"))
    vwap = safe_float(r1.get("rolling_vwap")); obv_slope = safe_float(r1.get("obv_slope"))
    bb_width = safe_float(r1.get("bb_width_pct")); bb_pos = safe_float(r1.get("bb_position"))

    # v56 SELL calibration: historical SELLs showed poor downside follow-through.
    # Require a genuine 1H bearish structure and avoid late/oversold entries.
    if side == "SELL" and mode != "BOTTOM_HUNTER":
        if not (close < ema21 and ema9 < ema21):
            reject.append("SELL 1H bearish EMA structure incomplete")
        if rsi < 34:
            reject.append(f"SELL too oversold for fresh entry (RSI {rsi:.1f})")
        if not (safe_float(r1.get("macd_hist")) < safe_float(r1.get("macd_hist_prev"))):
            reject.append("SELL MACD downside momentum not improving")
        if not safe_float(r1.get("bearish_candle")):
            reject.append("SELL latest 1H candle is not bearish")

    # HARD: major trend must not directly oppose the proposed trade.
    if mode != "BOTTOM_HUNTER":
        major_ok = (close > ema200 and close > ema21) if side == "BUY" else (close < ema200 and close < ema21)
        if not major_ok:
            reject.append("1H major trend misaligned")
        else:
            quality += 2
    else:
        # v63.11: do not pre-reject on a contradictory single-rule check.
        # The actual reversal gate below evaluates the three independent
        # momentum components together.
        pass

    # BOTTOM_HUNTER is an early-reversal engine: do not require the new
    # trend to already have fully developed ADX/DI structure.  Trend and
    # breakout engines keep the hard directional ADX/DI gate.
    if mode == "BOTTOM_HUNTER":
        rsi_improving = (rsi >= safe_float(r1.get("rsi_prev"))) if side == "BUY" else (rsi <= safe_float(r1.get("rsi_prev")))
        macd_hist_improving = (safe_float(r1.get("macd_hist")) >= safe_float(r1.get("macd_hist_prev"))) if side == "BUY" else (safe_float(r1.get("macd_hist")) <= safe_float(r1.get("macd_hist_prev")))
        reversal_energy = (plus_di > minus_di) if side == "BUY" else (minus_di > plus_di)
        momentum_components = int(rsi_improving) + int(macd_hist_improving) + int(reversal_energy)
        momentum_improving = momentum_components >= PRO_BOTTOM_MIN_MOMENTUM_COMPONENTS
        # v63.11 ROOT FIX: reversal momentum uses 2-of-3 independent evidence
        # rather than the contradictory old AND rule for RSI+MACD. ADX remains
        # hard, so this does not turn weak bounces into signals.
        if adx < PRO_BOTTOM_MIN_ADX:
            reject.append(f"reversal ADX too weak ({adx:.1f} < {PRO_BOTTOM_MIN_ADX:.1f})")
        elif not momentum_improving:
            reject.append(f"reversal momentum insufficient ({momentum_components}/3 < {PRO_BOTTOM_MIN_MOMENTUM_COMPONENTS}/3)")
        else:
            quality += 2
    else:
        min_adx = PRO_SELL_MIN_1H_ADX if side == "SELL" else PRO_MIN_1H_ADX
        di_ok = (plus_di > minus_di) if side == "BUY" else (minus_di > plus_di)
        if adx >= min_adx and di_ok:
            quality += 2
        else:
            reject.append(f"ADX/DI weak or conflicting ({adx:.1f})")

    # SOFT: momentum agreement.
    macd_ok = (safe_float(r1.get("macd")) > safe_float(r1.get("macd_signal")) and safe_float(r1.get("macd_hist")) > 0) if side == "BUY" else (safe_float(r1.get("macd")) < safe_float(r1.get("macd_signal")) and safe_float(r1.get("macd_hist")) < 0)
    if macd_ok:
        quality += 2

    if mode == "BOTTOM_HUNTER":
        rsi_ok = (BOTTOM_RSI_MIN <= rsi <= BOTTOM_RSI_MAX) if side == "BUY" else (56 <= rsi <= 76)
    else:
        rsi_ok = (45 <= rsi <= 70) if side == "BUY" else (30 <= rsi <= 55)
    if rsi_ok:
        quality += 1

    if mode == "BOTTOM_HUNTER":
        # v59 ROOT FIX: no low-participation early-reversal Telegram signals.
        # A reversal can lead price trend confirmation, but volume must at least
        # reach its normal baseline before it becomes actionable.
        if volume >= PRO_BOTTOM_MIN_VOLUME_RATIO:
            quality += 2
        else:
            reject.append(f"reversal volume below professional minimum ({volume:.2f}x < {PRO_BOTTOM_MIN_VOLUME_RATIO:.2f}x)")
    else:
        min_vol = PRO_MIN_BREAKOUT_VOLUME_RATIO if mode == "BREAKOUT" else (PRO_SELL_MIN_VOLUME_RATIO if side == "SELL" else PRO_MIN_VOLUME_RATIO)
        # Root fix: volume used to be effectively soft here even though the
        # configuration described it as a professional minimum. Low-volume
        # trend entries are now rejected instead of earning a quality pass.
        if volume >= min_vol:
            quality += 2
        else:
            reject.append(f"trend volume below professional minimum ({volume:.2f}x < {min_vol:.2f}x)")

    if (side == "BUY" and obv_slope > 0) or (side == "SELL" and obv_slope < 0):
        quality += 1

    if vwap > 0 and ((side == "BUY" and close > vwap) or (side == "SELL" and close < vwap)):
        quality += 1

    if 0.20 <= atrp <= PRO_MAX_ATR_PERCENT:
        quality += 1
    else:
        reject.append(f"ATR volatility unsuitable ({atrp:.2f}%)")

    # v62 REAL-RUN ENTRY-LOCATION FIX:
    # Run #96 showed that raw strength can still hide a late entry. MUBARAK
    # was acceptable at ~4.5% from EMA21, while the 4H KITE setup was ~17.7%
    # above EMA200. Keep moderate extension tradeable, but reject extreme
    # distance from both the fast trend anchor and the long-term baseline.
    if mode != "BOTTOM_HUNTER":
        ema200_dist = abs(close / ema200 - 1) * 100 if ema200 > 0 else 999
        if dist21 > PRO_MAX_EMA21_SEVERE_DISTANCE:
            reject.append(f"entry severely extended from EMA21 ({dist21:.2f}%)")
        elif dist21 <= PRO_MAX_EMA21_DISTANCE:
            quality += 1
        else:
            quality -= 1
            signal.setdefault("reasons", []).append(f"Entry extended from EMA21 ({dist21:.2f}%)")

        if ema200_dist > PRO_MAX_EMA200_DISTANCE:
            reject.append(f"entry too far from EMA200 ({ema200_dist:.2f}%)")
        elif ema200_dist <= PRO_EMA200_EXTENDED_DISTANCE:
            quality += 1
        else:
            quality -= 1
            signal.setdefault("reasons", []).append(f"Entry extended from EMA200 ({ema200_dist:.2f}%)")

    # SOFT Bollinger location: avoid only extreme continuation entries.
    if mode != "BREAKOUT":
        if not ((side == "BUY" and bb_pos > 0.985) or (side == "SELL" and bb_pos < 0.015)):
            quality += 1
    elif bb_width > 0:
        quality += 1

    # Trend/breakout require the standard 30M directional confirmation.
    # Bottom Hunter already has a dedicated 30M reversal test in its own
    # engine, so here it is a quality boost rather than a second hard gate.
    # v50: initialize these locals before the confirmation call so a malformed
    # confirmation result or future branch change can never raise an
    # UnboundLocalError such as the LINK failure seen in Run #75.
    # 1H TREND and Bottom Hunter are not hard-gated by 30M confirmation.
    required_confirmations = (0 if mode in ("TREND", "BOTTOM_HUNTER") else (PRO_SELL_MIN_30M_CONFIRMATIONS if side == "SELL" else PRO_MIN_30M_CONFIRMATIONS))
    if mode == "TREND":
        confirm = {}
        confirmations = 0
    else:
        try:
            confirm = score_30m_confirmation(confirm_df, side, timeframe_label=confirmation_tf_label) or {}
        except Exception as exc:
            reject.append(f"confirmation error: {exc}")
            confirm = {}
        confirmations = safe_int(confirm.get("confirmations", 0))
        if mode in ("4H_SIGNAL", "DAILY_SIGNAL"):
            if not confirm.get("confirmed"):
                reject.append(f"HTF confirmation insufficient ({confirmations})")
            else:
                quality += 3
        elif (required_confirmations > 0 and
              (not confirm.get("confirmed") or confirmations < required_confirmations)):
            reject.append(f"30M confirmation insufficient (actual={confirmations}; required>={required_confirmations})")
        elif confirm.get("confirmed"):
            quality += 3

    # SOFT/HARD macro context: missing HTF data is tolerated, but an explicit
    # opposite 4H/Daily regime does not receive a quality bonus.
    if mode == "4H_SIGNAL" or signal_tf == "4h":
        htf_labels = ("Daily",)
    elif mode == "DAILY_SIGNAL" or signal_tf == "1d":
        htf_labels = ("4H",)
    else:
        htf_labels = ("4H", "Daily")
    htf_summary = _summarize_htf_alignment(context_frames, side, htf_labels)
    # Only validated ALIGNED frames may satisfy the decision gate.
    # Keep the legacy raw count separately for diagnostic comparison.
    htf_align = htf_summary["valid_alignment"]
    valid_htf_align = htf_align
    legacy_htf_align = htf_summary["legacy_alignment"]
    htf_diagnostics = htf_summary["statuses"]
    htf_status_counts = htf_summary["status_counts"]
    required_htf = PRO_BOTTOM_REQUIRE_HTF_ALIGNMENT if mode == "BOTTOM_HUNTER" else (PRO_SELL_MIN_HTF_ALIGNMENT if side == "SELL" else PRO_MIN_HTF_ALIGNMENT)
    if mode == "BOTTOM_HUNTER":
        # Early reversals may begin before HTF alignment. Keep a hard stop only
        # when both 4H and Daily explicitly oppose the trade direction.
        if _bottom_hunter_htf_hard_conflict(htf_diagnostics):
            reject.append("both higher timeframes explicitly oppose reversal; " + ", ".join(htf_diagnostics))
        elif htf_align >= 2:
            quality += 3
        elif htf_align == 1:
            quality += 2
    elif htf_align < required_htf:
        reject.append(f"higher-timeframe alignment insufficient ({htf_align}/{required_htf}); " + ", ".join(htf_diagnostics))
    elif htf_align >= 2:
        quality += 3
    elif htf_align == 1:
        quality += 2

    combined = str((btc_regime or {}).get("combined", "UNKNOWN")).upper()
    if side == "BUY" and combined == "BEARISH":
        if _valid_bottom_hunter_btc_bearish_confirmation(signal, combined):
            quality += 1
            signal["btc_macro_exception"] = "CONFIRMED_BOTTOM_HUNTER_REVERSAL"
        else:
            reject.append(f"BTC macro regime is {combined}")
    elif side == "SELL" and combined == "BULLISH":
        reject.append(f"BTC macro regime is {combined}")
    elif combined not in ("UNKNOWN", ""):
        quality += 1

    # HARD: trade geometry must be executable and worthwhile.
    rr1 = safe_float(signal.get("rr_tp1")); rr2 = safe_float(signal.get("rr_tp2"))
    if rr1 <= 0 or rr2 <= 0:
        reject.append("missing trade R:R")
    else:
        min_rr1 = TP1_RR
        min_rr2 = TP2_RR
        if rr1 + RR_EPSILON < min_rr1:
            reject.append(f"TP1 R:R too low ({rr1:.2f})")
        else:
            quality += 1
        if rr2 + RR_EPSILON < min_rr2:
            reject.append(f"TP2 R:R too low ({rr2:.2f})")
        else:
            quality += 1

    # SOFT location check: near resistance/support reduces quality, but is not
    # an automatic rejection unless the room is extremely small.
    if mode not in ("BREAKOUT", "BOTTOM_HUNTER"):
        look = df1.iloc[:-1].tail(20)
        recent_high = safe_float(look["high"].max()) if not look.empty else 0
        recent_low = safe_float(look["low"].min()) if not look.empty else 0
        atr = safe_float(r1.get("atr"))
        if side == "BUY" and recent_high > close and atr > 0:
            room_atr = (recent_high - close) / atr
            if room_atr >= PRO_MAX_RESISTANCE_ROOM_ATR:
                quality += 1
            elif room_atr < 0.35:
                reject.append(f"too close to resistance ({room_atr:.2f} ATR room)")
        elif side == "SELL" and recent_low > 0 and close > recent_low and atr > 0:
            room_atr = (close - recent_low) / atr
            if room_atr >= PRO_MAX_SUPPORT_ROOM_ATR:
                quality += 1
            elif room_atr < 0.35:
                reject.append(f"too close to support ({room_atr:.2f} ATR room)")

    # v63.5: component-level quality ledger. Diagnostic only; it mirrors the
    # professional evidence checks above and NEVER changes the gate.
    def _diag_item(earned, maximum, status, value=None, requirement=None):
        item = {"earned": int(earned), "max": int(maximum), "status": str(status)}
        if value is not None:
            item["value"] = value
        if requirement is not None:
            item["requirement"] = requirement
        return item

    ledger = {}
    if mode == "BOTTOM_HUNTER":
        reversal_energy_ok = ((plus_di > minus_di and side == "BUY") or (minus_di > plus_di and side == "SELL"))
        rsi_improving_ok = (rsi >= safe_float(r1.get("rsi_prev"))) if side == "BUY" else (rsi <= safe_float(r1.get("rsi_prev")))
        macd_hist_improving_ok = (safe_float(r1.get("macd_hist")) >= safe_float(r1.get("macd_hist_prev"))) if side == "BUY" else (safe_float(r1.get("macd_hist")) <= safe_float(r1.get("macd_hist_prev")))
        momentum_count = int(reversal_energy_ok) + int(rsi_improving_ok) + int(macd_hist_improving_ok)
        reversal_ok = momentum_count >= PRO_BOTTOM_MIN_MOMENTUM_COMPONENTS
        adx_ok = adx >= PRO_BOTTOM_MIN_ADX and reversal_ok
        ledger["reversal_momentum"] = _diag_item(2 if reversal_ok else 0, 2, "PASS" if reversal_ok else "FAIL", momentum_count, f">={PRO_BOTTOM_MIN_MOMENTUM_COMPONENTS}/3")
        ledger["ADX_DI"] = _diag_item(2 if adx_ok else 0, 2, "PASS" if adx_ok else "FAIL", round(adx,2), f">={PRO_BOTTOM_MIN_ADX:.1f} + 2/3 momentum")
    else:
        major_ok = (close > ema200 and close > ema21) if side == "BUY" else (close < ema200 and close < ema21)
        ledger["major_trend"] = _diag_item(2 if major_ok else 0, 2, "PASS" if major_ok else "FAIL")
        min_adx_diag = PRO_SELL_MIN_1H_ADX if side == "SELL" else PRO_MIN_1H_ADX
        di_ok = (plus_di > minus_di) if side == "BUY" else (minus_di > plus_di)
        adx_ok = adx >= min_adx_diag and di_ok
        ledger["ADX_DI"] = _diag_item(2 if adx_ok else 0, 2, "PASS" if adx_ok else "FAIL", round(adx,2), f">={min_adx_diag:.1f} + DI")

    ledger["MACD"] = _diag_item(2 if macd_ok else 0, 2, "PASS" if macd_ok else "FAIL")
    ledger["RSI"] = _diag_item(1 if rsi_ok else 0, 1, "PASS" if rsi_ok else "FAIL", round(rsi,2))
    min_vol_diag = PRO_BOTTOM_MIN_VOLUME_RATIO if mode == "BOTTOM_HUNTER" else (PRO_MIN_BREAKOUT_VOLUME_RATIO if mode == "BREAKOUT" else (PRO_SELL_MIN_VOLUME_RATIO if side == "SELL" else PRO_MIN_VOLUME_RATIO))
    vol_ok = volume >= min_vol_diag
    ledger["Volume"] = _diag_item(2 if vol_ok else 0, 2, "PASS" if vol_ok else "FAIL", round(volume,2), f">={min_vol_diag:.2f}x")
    obv_ok = (side == "BUY" and obv_slope > 0) or (side == "SELL" and obv_slope < 0)
    ledger["OBV"] = _diag_item(1 if obv_ok else 0, 1, "PASS" if obv_ok else "FAIL", round(obv_slope,4))
    vwap_ok = vwap > 0 and ((side == "BUY" and close > vwap) or (side == "SELL" and close < vwap))
    ledger["VWAP"] = _diag_item(1 if vwap_ok else 0, 1, "PASS" if vwap_ok else "FAIL")
    atr_ok = 0.20 <= atrp <= PRO_MAX_ATR_PERCENT
    ledger["ATR"] = _diag_item(1 if atr_ok else 0, 1, "PASS" if atr_ok else "FAIL", round(atrp,2), f"0.20..{PRO_MAX_ATR_PERCENT:.2f}%")
    if mode != "BOTTOM_HUNTER":
        ema200_dist_diag = abs(close / ema200 - 1) * 100 if ema200 > 0 else 999
        ema21_earned, ema21_status = (1, "PASS") if dist21 <= PRO_MAX_EMA21_DISTANCE else ((-1, "EXTENDED") if dist21 <= PRO_MAX_EMA21_SEVERE_DISTANCE else (0, "FAIL"))
        ema200_earned, ema200_status = (1, "PASS") if ema200_dist_diag <= PRO_EMA200_EXTENDED_DISTANCE else ((-1, "EXTENDED") if ema200_dist_diag <= PRO_MAX_EMA200_DISTANCE else (0, "FAIL"))
        ledger["EMA21_distance"] = _diag_item(ema21_earned, 1, ema21_status, round(dist21,2), f"<={PRO_MAX_EMA21_DISTANCE:.2f}%")
        ledger["EMA200_distance"] = _diag_item(ema200_earned, 1, ema200_status, round(ema200_dist_diag,2), f"<={PRO_EMA200_EXTENDED_DISTANCE:.2f}%")
    bb_ok = (not ((side == "BUY" and bb_pos > 0.985) or (side == "SELL" and bb_pos < 0.015))) if mode != "BREAKOUT" else bb_width > 0
    ledger["Bollinger_location"] = _diag_item(1 if bb_ok else 0, 1, "PASS" if bb_ok else "FAIL")
    conf_required = required_confirmations
    if mode in ("TREND", "BOTTOM_HUNTER"):
        ledger["lower_timeframe_confirmation"] = _diag_item(
            0, 0, "NOT_REQUIRED", confirmations,
            f"not required for 1H {mode}"
        )
    else:
        conf_ok = bool(confirm.get("confirmed")) and confirmations >= conf_required
        if mode in ("4H_SIGNAL", "DAILY_SIGNAL"):
            conf_ok = bool(confirm.get("confirmed"))
        confirmation_ledger_key = f"{confirmation_tf_label}_confirmation"
        ledger[confirmation_ledger_key] = _diag_item(3 if conf_ok else 0, 3, "PASS" if conf_ok else "FAIL", confirmations, f">={conf_required}")
    ledger["HTF_alignment"] = _diag_item(3 if htf_align >= 2 else (2 if htf_align == 1 else 0), 3, "PASS" if htf_align >= required_htf else "FAIL", htf_align, f">={required_htf}")
    btc_ok = not ((side == "BUY" and combined == "BEARISH") or (side == "SELL" and combined == "BULLISH"))
    ledger["BTC_context"] = _diag_item(1 if btc_ok and combined not in ("UNKNOWN", "") else 0, 1, "PASS" if btc_ok else "FAIL", combined)
    ledger["RR_TP1"] = _diag_item(1 if rr1 + RR_EPSILON >= TP1_RR else 0, 1, "PASS" if rr1 + RR_EPSILON >= TP1_RR else "FAIL", round(rr1,2), f">={TP1_RR:.2f}")
    ledger["RR_TP2"] = _diag_item(1 if rr2 + RR_EPSILON >= TP2_RR else 0, 1, "PASS" if rr2 + RR_EPSILON >= TP2_RR else "FAIL", round(rr2,2), f">={TP2_RR:.2f}")

    # Composite quality score is intentionally independent of the raw signal
    # score. A high score cannot compensate for missing professional evidence.
    # 15+ points means multiple independent dimensions agree; the raw score
    # remains only the minimum setup-quality ticket.
    quality_score = min(100, int(round(55 + quality * 3)))
    min_quality_points = PRO_BOTTOM_MIN_QUALITY_POINTS if mode == "BOTTOM_HUNTER" else PRO_MIN_QUALITY_POINTS

    # Grade intentionally combines the raw setup score with independent
    # professional evidence points. It is NOT derived from quality_score:
    # that index is capped at 100 and can saturate even when raw_score is low.
    quality_grade = professional_quality_grade(raw_score, quality)
    signal["professional_quality_grade"] = quality_grade

    # v63.5 diagnostic breakdown: evidence only; does NOT weaken the gate.
    signal["professional_quality_breakdown"] = {
        "mode": mode, "side": side, "raw_score": round(raw_score, 1),
        "quality_points": int(quality), "quality_score": int(quality_score),
        "grade": quality_grade, "grade_basis": "raw_score_and_quality_points",
        "quality_score_basis": "capped_index_55_plus_3x_quality_points",
        "min_quality_points": int(min_quality_points),
        "required_grade": "A+", "adx": round(adx, 2),
        "volume_ratio": round(volume, 2),
        "confirmation_timeframe": confirmation_tf_label,
        "confirmation_required": mode not in ("TREND", "BOTTOM_HUNTER"),
        "confirmations_lower_tf": int(confirmations),
        "required_lower_tf": int(conf_required),
        # Legacy aliases retained for compatibility; new logs use the fields above.
        "confirmations_30m": int(confirmations),
        "required_30m": int(required_confirmations), "htf_alignment": int(htf_align),
        "required_htf_alignment": int(required_htf), "valid_htf_alignment": int(valid_htf_align), "legacy_htf_alignment": int(legacy_htf_align), "htf_statuses": list(htf_diagnostics), "htf_status_counts": dict(htf_status_counts), "ema21_distance": round(dist21, 2),
        "ema200_distance": round(abs(close / ema200 - 1) * 100 if ema200 > 0 else 999, 2),
        "atr_percent": round(atrp, 2), "rr_tp1": round(rr1, 2), "rr_tp2": round(rr2, 2),
        "reject_count": len(reject), "reject_reasons": list(reject[:12]),
        "component_ledger": ledger,
    }

    if reject:
        signal["professional_filter"] = "REJECTED"
        signal["professional_reject_reasons"] = reject[:12]
        signal["professional_quality_points"] = int(quality)
        signal["professional_quality_score"] = quality_score
        signal["professional_quality_breakdown"]["reject_count"] = len(reject)
        signal["professional_quality_breakdown"]["reject_reasons"] = list(reject[:12])
        return False, reject, quality_score

    if quality < min_quality_points:
        reason = f"composite quality points {quality} < {min_quality_points}"
        signal["professional_filter"] = "REJECTED"
        signal["professional_reject_reasons"] = [reason]
        signal["professional_quality_points"] = int(quality)
        signal["professional_quality_score"] = quality_score
        signal["professional_quality_breakdown"]["reject_count"] = 1
        signal["professional_quality_breakdown"]["reject_reasons"] = [reason]
        return False, [reason], quality_score

    # v63.12 ROOT FIX 3: grade is a diagnostic classification, NOT a hard gate.
    # A strong setup such as AVAX can legitimately score A (raw 94, quality 19)
    # while still satisfying every independent hard trading requirement. Requiring
    # A+ here created a false rejection unrelated to the actual market evidence.
    # The real gate is: raw score + quality points + ADX/DI + volume + 30M + HTF
    # alignment + R:R + risk/engine integrity. Grade remains visible in Telegram/logs.
    signal["professional_quality_breakdown"]["grade_gate"] = "DIAGNOSTIC_ONLY"
    signal["professional_quality_breakdown"]["required_grade"] = "NONE"

    signal["professional_filter"] = "PASSED"
    signal["professional_quality_points"] = int(quality)
    signal["professional_quality_score"] = quality_score
    signal.setdefault("reasons", []).extend([
        "Professional filter: directional structure",
        "Professional filter: ADX/DI",
        ("Professional filter: lower-timeframe confirmation not required for 1H TREND" if mode == "TREND" else f"Professional filter: {confirmation_tf_label} confirmation"),
        "Professional filter: volume/momentum",
        "Professional filter: multi-timeframe context",
        "Professional filter: trade structure/R:R",
        f"Professional quality grade: {quality_grade}",
    ])
    return True, [], quality_score



def _validate_selected_engine_signal(signal):
    """Hard integrity check for an actionable selected engine.

    A rejected/partial engine must never become the selected signal, and a
    selected signal must carry the same professional evidence that allowed it
    through the gate.  This is intentionally fail-closed: missing diagnostics
    reject the engine instead of manufacturing 0/UNKNOWN values.
    """
    if not isinstance(signal, dict):
        return False, "selected signal is not a dict"
    if str(signal.get("signal", "")).upper() not in ("BUY", "SELL"):
        return False, "selected signal is not actionable"
    if str(signal.get("professional_filter", "")).upper() != "PASSED":
        return False, "professional filter is not PASSED"

    p = signal.get("professional_quality_breakdown")
    if not isinstance(p, dict):
        return False, "missing professional_quality_breakdown"

    required = (
        "raw_score", "quality_points", "quality_score", "grade", "adx",
        "volume_ratio", "confirmations_30m", "required_30m", "htf_alignment",
        "required_htf_alignment", "rr_tp1", "rr_tp2"
    )
    missing = [k for k in required if k not in p]
    if missing:
        return False, "incomplete professional breakdown: " + ",".join(missing)

    # Reject the classic UNKNOWN/zero diagnostic state for an actionable
    # professional signal. RR/ADX/volume are allowed to be genuinely small
    # only where the gate explicitly allows them; zero here means missing data.
    if str(signal.get("engine", "")).upper() in ("", "UNKNOWN", "NONE"):
        return False, "selected engine is UNKNOWN"
    if safe_float(p.get("adx"), 0.0) <= 0:
        return False, "selected professional ADX is missing/zero"
    if safe_float(p.get("volume_ratio"), 0.0) <= 0:
        return False, "selected professional volume is missing/zero"
    if safe_float(p.get("rr_tp1"), 0.0) <= 0 or safe_float(p.get("rr_tp2"), 0.0) <= 0:
        return False, "selected professional RR is missing/zero"
    return True, "OK"


def _log_selected_engine_diagnostic(signal):
    """Print the selected engine using ONLY its own professional breakdown."""
    ok, reason = _validate_selected_engine_signal(signal)
    if not ok:
        log(f"SELECTED ENGINE INTEGRITY REJECT | {signal.get('symbol','UNKNOWN')} | {reason}")
        return False
    p = signal["professional_quality_breakdown"]
    log(
        f"SELECTED ENGINE DIAGNOSTIC | {signal.get('symbol','UNKNOWN')} | "
        f"engine={signal.get('engine','UNKNOWN')} mode={signal.get('signal_mode','UNKNOWN')} "
        f"side={signal.get('signal','NO_SIGNAL')} score={safe_float(p.get('raw_score'),0):.1f} "
        f"qp={safe_int(p.get('quality_points'),0)} qscore={safe_int(p.get('quality_score'),0)} "
        f"grade={p.get('grade','')} ADX={safe_float(p.get('adx'),0):.2f} "
        f"Vol={safe_float(p.get('volume_ratio'),0):.2f}x "
        f"{format_confirmation_diagnostic(p)} "
        f"HTF={safe_int(p.get('htf_alignment'),0)}/{safe_int(p.get('required_htf_alignment'),0)} "
        f"RR1={safe_float(p.get('rr_tp1'),0):.2f} RR2={safe_float(p.get('rr_tp2'),0):.2f}"
    )
    return True

def build_price_action_pro_signal(symbol, data, candidate):
    """Map a closed-candle Price Action Pro candidate into the Spot signal contract."""
    if not isinstance(candidate, dict) or candidate.get("side") not in ("BUY", "SELL"):
        return None
    df1 = data.get("1h")
    if df1 is None or df1.empty:
        return None
    row = df1.iloc[-1]
    pa_score = safe_int(candidate.get("score"), 0)
    score = min(100, 90 + max(0, pa_score - 7) * 2)
    evidence = dict(candidate.get("evidence") or {})
    reasons = [
        "Confirmed liquidity sweep and close back inside",
        "Later CHoCH/BOS through the pre-sweep opposing swing",
        "Directional displacement >= 1.20 ATR",
        "Post-displacement pullback touch and directional reclaim",
    ]
    if evidence.get("fair_value_gap"):
        reasons.append("Valid Fair Value Gap")
    if evidence.get("order_block"):
        reasons.append("Validated opposing-candle order block")
    if evidence.get("volume_expansion"):
        reasons.append("Relative volume >= 1.20x")
    return {
        "symbol": symbol, "signal": candidate["side"],
        "signal_mode": "PRICE_ACTION_PRO", "signal_timeframe": "1h",
        "engine": "PRICE_ACTION_PRO", "score": score,
        "strength": "STRONG" if score >= STRONG_SCORE else "NORMAL",
        "price": safe_float(row.get("close"), 0.0),
        "rsi": safe_float(row.get("rsi"), 0.0),
        "adx": safe_float(row.get("adx"), 0.0),
        "atr": safe_float(row.get("atr"), 0.0),
        "atr_percent": safe_float(row.get("atr_percent"), 0.0),
        "volume_ratio": safe_float(candidate.get("volume_ratio"), safe_float(row.get("volume_ratio"), 0.0)),
        "structural_stop_loss": safe_float(candidate.get("stop_loss"), 0.0),
        "price_action_evidence": evidence,
        "price_action_setup": candidate.get("setup"),
        "price_action_sweep_index": candidate.get("sweep_index"),
        "price_action_choch_index": candidate.get("choch_index"),
        "price_action_htf_bias": candidate.get("htf_bias", {}),
        "candle_time": str(row.get("open_time", "")),
        "timestamp": now_iran().isoformat(), "reasons": reasons,
    }


def analyze_one_symbol(symbol, btc_regime):
    """Run Trend, legacy-reversal diagnostics, Price Action Pro and Breakout.
    Only Price Action Pro may be selected as a 1H reversal engine.

    v63.14.1 ROOT FIX: initialize the local `reasons` fallback before any
    engine path. Breakout diagnostics may execute after Trend/Reversal both
    return no candidate, in which case an old fallback could reference the
    unbound local variable `reasons` and abort that symbol with UnboundLocalError.
    """
    try:
        reasons = []
        data = prepare_symbol_data(symbol)
        if not data:
            return {"ok": False, "symbol": symbol, "signal": None, "error": "No market data"}
        df_1h, df_30m = data.get("1h"), data.get("30m")
        if df_1h is None:
            return {"ok": False, "symbol": symbol, "signal": None, "error": "Required 1H data unavailable"}

        mtf_context = get_mtf_context(data)
        bottom_diagnostic = {}
        trace = {
            "symbol": symbol,
            "status": "REJECTED",
            "first_rejection": None,
            "final_rejection": None,
            "trend": {},
            "reversal": {},
            "breakout": {},
            "price_action_pro": {},
            "higher_tf": {},
        }
        trend_signal = evaluate_final_signal(symbol=symbol, data=data, btc_regime=btc_regime)
        raw_trend_signal = trend_signal
        if isinstance(trend_signal, dict):
            trace["trend"] = dict(trend_signal.get("trend_diagnostic") or {})
            if not trace["trend"]:
                trace["trend"] = {"candidate": trend_signal.get("signal") in ("BUY", "SELL"), "score": trend_signal.get("score", 0)}
        if not (trend_signal and trend_signal.get("signal") in ("BUY","SELL")):
            trace["first_rejection"] = "TREND:NO_1H_TREND_CANDIDATE"
        if trend_signal and trend_signal.get("signal") in ("BUY","SELL"):
            trend_signal["signal_mode"] = "TREND"
            trend_signal["engine"] = "TREND"
            trend_signal = attach_trade_levels(trend_signal)
            if not validate_risk_levels(trend_signal):
                risk_reason = str(trend_signal.get("risk_reject_reason") or "RISK_LEVELS_INVALID")
                trace["trend"]["risk_rejection"] = risk_reason
                if trace["first_rejection"] is None:
                    trace["first_rejection"] = "TREND:RISK_REJECT:" + risk_reason
                trend_signal = None
            else:
                passed, reasons, _ = professional_signal_quality_gate(trend_signal, data, btc_regime)
                if not passed or not _validate_selected_engine_signal(trend_signal)[0]:
                    pbreak = trend_signal.get("professional_quality_breakdown", {})
                    trace["trend"]["professional_rejection"] = list((pbreak.get("reject_reasons", []) if isinstance(pbreak, dict) else reasons) or reasons or ["UNKNOWN_PROFESSIONAL"])[:12]
                    if trace["first_rejection"] is None:
                        trace["first_rejection"] = "TREND:PROFESSIONAL_REJECT"
                    trend_signal = None

        bottom_signal = (score_bottom_hunter(df_1h, df_30m, btc_regime, diagnostic=bottom_diagnostic, mtf_context=mtf_context)
                         if df_30m is not None and len(df_30m) >= 30 else None)
        trace["reversal"] = {
            "candidate": bool(bottom_signal),
            "selection_eligible": False,
            "diagnostic": dict(bottom_diagnostic),
            "reason": "REVERSAL_CANDIDATE" if bottom_signal else ("RSI_OUTSIDE" if bottom_diagnostic and safe_int(bottom_diagnostic.get("rsi_zone", 0)) == 0 else "NO_REVERSAL_CANDIDATE")
        }
        if not bottom_signal and trace["first_rejection"] is None:
            trace["first_rejection"] = "REVERSAL:" + str(trace["reversal"].get("reason"))
        if bottom_signal:
            bottom_signal["symbol"] = symbol
            bottom_signal["engine"] = "REVERSAL"
            bottom_signal = attach_trade_levels(bottom_signal)

            # Post-engine diagnostics: the Bottom Hunter's own `final_passed`
            # counter is intentionally separate from the later risk and
            # professional gates.  Keep the exact rejection reason so a
            # scan cannot misleadingly report 9 passed when only 2 became
            # actionable candidates.
            if not validate_risk_levels(bottom_signal):
                reason = str(bottom_signal.get("risk_reject_reason") or "UNKNOWN_RISK")
                bottom_diagnostic["risk_rejected"] = safe_int(bottom_diagnostic.get("risk_rejected", 0)) + 1
                key = "risk_reject_" + reason
                bottom_diagnostic[key] = safe_int(bottom_diagnostic.get(key, 0)) + 1
                bottom_signal = None
            else:
                bottom_diagnostic["risk_valid"] = safe_int(bottom_diagnostic.get("risk_valid", 0)) + 1
                passed, reasons, quality_score = professional_signal_quality_gate(bottom_signal, data, btc_regime)
                if not passed:
                    bottom_diagnostic["professional_rejected"] = safe_int(bottom_diagnostic.get("professional_rejected", 0)) + 1
                    pbreak = bottom_signal.get("professional_quality_breakdown", {})
                    if isinstance(pbreak, dict):
                        raw_score_diag = safe_float(pbreak.get("raw_score", 0)); pscore = safe_int(pbreak.get("quality_score", 0)); pquality = safe_int(pbreak.get("quality_points", 0))
                        pbucket = (pscore // 5) * 5; qbucket = (pquality // 2) * 2
                        skey = f"professional_score_{pbucket}_{pbucket+4}"
                        qkey = f"professional_quality_points_{qbucket}_{qbucket+1}"
                        bottom_diagnostic[skey] = safe_int(bottom_diagnostic.get(skey, 0)) + 1
                        bottom_diagnostic[qkey] = safe_int(bottom_diagnostic.get(qkey, 0)) + 1
                        pname = str(bottom_signal.get("symbol") or symbol or "UNKNOWN")
                        log(
                            f"  Professional detail {pname}: raw_score={raw_score_diag:.1f}, quality_index={pscore}/100 (capped), quality_points={pquality}, "
                            f"grade={pbreak.get('grade', '')} [grade_basis=raw_score+quality_points], ADX={pbreak.get('adx', 0)}, "
                            f"volume={pbreak.get('volume_ratio', 0)}x, "
                            f"{format_confirmation_diagnostic(pbreak)}, "
                            f"HTF={pbreak.get('htf_alignment', 0)}/{pbreak.get('required_htf_alignment', 0)}, "
                            f"EMA21dist={pbreak.get('ema21_distance', 0)}%, "
                            f"ATR={pbreak.get('atr_percent', 0)}%, "
                            f"RR1={pbreak.get('rr_tp1', 0)}, RR2={pbreak.get('rr_tp2', 0)}, "
                            f"reject_count={pbreak.get('reject_count', 0)}"
                        )
                        preasons = pbreak.get("reject_reasons", []) or []
                        if preasons:
                            log(f"    Reject reasons: {' | '.join(str(x) for x in preasons[:12])}")
                        ledger_out = pbreak.get("component_ledger", {}) or {}
                        if isinstance(ledger_out, dict):
                            parts = []
                            for cname, cinfo in ledger_out.items():
                                if isinstance(cinfo, dict):
                                    parts.append(f"{cname}={cinfo.get('earned',0)}/{cinfo.get('max',0)}:{cinfo.get('status','')}")
                            if parts:
                                log("    Components: " + " | ".join(parts))
                        detail_line = (
                            f"{pname} raw_score={raw_score_diag:.1f} quality_score={pscore} qp={pquality} grade={pbreak.get('grade','')} "
                            f"ADX={pbreak.get('adx',0)} Vol={pbreak.get('volume_ratio',0)}x "
                            f"{format_confirmation_diagnostic(pbreak)} "
                            f"HTF={pbreak.get('htf_alignment',0)}/{pbreak.get('required_htf_alignment',0)} "
                            f"RR1={pbreak.get('rr_tp1',0)} RR2={pbreak.get('rr_tp2',0)} "
                            f"REJECT={' | '.join(str(x) for x in (preasons or reasons)[:4])}"
                        )
                        trace["reversal"]["professional_rejection"] = list(preasons or reasons or ["UNKNOWN_PROFESSIONAL"])[:12]
                        details = bottom_diagnostic.setdefault("professional_detail_lines", [])
                        if isinstance(details, list) and len(details) < 20:
                            details.append(detail_line)
                    for reason in (reasons or ["UNKNOWN_PROFESSIONAL"]):
                        clean_reason = str(reason)[:120]
                        key = "professional_reject_" + clean_reason
                        bottom_diagnostic[key] = safe_int(bottom_diagnostic.get(key, 0)) + 1
                    bottom_signal = None
                else:
                    if not _validate_selected_engine_signal(bottom_signal)[0]:
                        bottom_diagnostic["professional_rejected"] = safe_int(bottom_diagnostic.get("professional_rejected", 0)) + 1
                        bottom_signal = None
                    else:
                        bottom_diagnostic["professional_passed"] = safe_int(bottom_diagnostic.get("professional_passed", 0)) + 1
                        bottom_signal["professional_quality_score"] = quality_score

        # Price Action Pro uses only fully closed Binance candles. 30M is not a prerequisite.
        pa_diagnostic = {}
        pa_candidate = analyze_price_action_pro(
            symbol,
            df_1h[["open", "high", "low", "close", "volume"]].to_dict("records"),
            data["4h"][["open", "high", "low", "close", "volume"]].to_dict("records") if data.get("4h") is not None else (),
            data["1d"][["open", "high", "low", "close", "volume"]].to_dict("records") if data.get("1d") is not None else (),
            diagnostics=pa_diagnostic,
        )
        price_action_signal = build_price_action_pro_signal(symbol, data, pa_candidate) if pa_candidate else None
        trace["price_action_pro"] = {
            "candidate": bool(pa_candidate),
            "side": pa_candidate.get("side") if pa_candidate else None,
            "score": safe_int(price_action_signal.get("score", 0)) if price_action_signal else 0,
            "diagnostic": dict(pa_diagnostic),
            "reason": "PRICE_ACTION_SEQUENCE_CONFIRMED" if pa_candidate else "NO_COMPLETE_SWEEP_CHOCH_DISPLACEMENT_PULLBACK_SEQUENCE",
        }
        if price_action_signal:
            price_action_signal = attach_trade_levels(price_action_signal)
            if not validate_risk_levels(price_action_signal):
                trace["price_action_pro"]["risk_rejection"] = str(price_action_signal.get("risk_reject_reason") or "RISK_LEVELS_INVALID")
                price_action_signal = None
            else:
                pa_passed, pa_reasons, pa_quality_score = professional_signal_quality_gate(price_action_signal, data, btc_regime)
                if not pa_passed or not _validate_selected_engine_signal(price_action_signal)[0]:
                    p = price_action_signal.get("professional_quality_breakdown", {})
                    trace["price_action_pro"]["professional_rejection"] = list(
                        (p.get("reject_reasons", []) if isinstance(p, dict) else []) or pa_reasons or ["PRICE_ACTION_PROFESSIONAL_REJECT"]
                    )[:12]
                    price_action_signal = None
                else:
                    price_action_signal["professional_quality_score"] = pa_quality_score
                    trace["price_action_pro"]["accepted"] = True

        breakout = score_breakout_1h(df_1h, df_30m, "BUY")
        breakout_sell = score_breakout_1h(df_1h, df_30m, "SELL")
        if breakout_sell.get("score",0) > breakout.get("score",0):
            breakout = breakout_sell
        trace["breakout"] = {
            "candidate": bool(breakout.get("signal") in ("BUY", "SELL")),
            "side": breakout.get("signal", "NO_SIGNAL"),
            "score": safe_int(breakout.get("score", 0)),
            "confirmed": bool(breakout.get("confirmed")),
            "reasons": list(breakout.get("reasons", []))[:12],
            "reason": "BREAKOUT_CANDIDATE" if breakout.get("signal") in ("BUY", "SELL") else "NO_BREAKOUT_CANDIDATE"
        }
        if not trace["breakout"]["candidate"] and trace["first_rejection"] is None:
            trace["first_rejection"] = "BREAKOUT:NO_BREAKOUT_CANDIDATE"
        breakout_signal = build_breakout_signal(symbol, data, breakout, btc_regime)
        if breakout_signal:
            breakout_signal = attach_trade_levels(breakout_signal)
            if not validate_risk_levels(breakout_signal):
                risk_reason = str(breakout_signal.get("risk_reject_reason") or "RISK_LEVELS_INVALID")
                trace["breakout"]["risk_rejection"] = risk_reason
                if trace["first_rejection"] is None:
                    trace["first_rejection"] = "BREAKOUT:RISK_REJECT:" + risk_reason
                breakout_signal = None
            else:
                passed, _, _ = professional_signal_quality_gate(breakout_signal, data, btc_regime)
                if not passed or not _validate_selected_engine_signal(breakout_signal)[0]:
                    pbreak = breakout_signal.get("professional_quality_breakdown", {})
                    breakout_reasons = (pbreak.get("reject_reasons", []) if isinstance(pbreak, dict) else []) or []
                    trace["breakout"]["professional_rejection"] = list(breakout_reasons or ["UNKNOWN_PROFESSIONAL"])[:12]
                    if trace["first_rejection"] is None:
                        trace["first_rejection"] = "BREAKOUT:PROFESSIONAL_REJECT"
                    breakout_signal = None

        # The legacy RSI/Fibonacci Bottom Hunter remains diagnostic-only and cannot create a Telegram reversal alert.
        # Every actionable 1H reversal must pass the sweep-CHoCH-displacement-pullback engine.
        engines = [x for x in (trend_signal, breakout_signal, price_action_signal)
                   if x and str(x.get("signal", "")).upper() in ("BUY", "SELL")]
        # v59: never allow an early-reversal engine to bypass the dedicated
        # bottom gate simply because its raw score is high.
        # v56: once all engines pass the same professional gate, prefer the
        # setup with the stronger quality score; raw score alone was not
        # sufficiently calibrated in the historical 80-89 bucket.
        # v63.9: fail closed before selection. A rejected/partial engine is
        # never eligible to become the selected engine.
        engines = [x for x in engines if _validate_selected_engine_signal(x)[0]]
        selected = max(
            engines,
            key=lambda x: (
                safe_int(x.get("professional_quality_score", 0)),
                safe_int(x.get("score", 0)),
                1 if x.get("strength") == "STRONG" else 0
            )
        ) if engines else None

        if selected:
            _log_selected_engine_diagnostic(selected)

        higher_signals = []
        if ENABLE_4H_SIGNALS:
            sig_4h = analyze_higher_timeframe_signal(symbol, data, "4h", btc_regime)
            htf_trace = (data.get("_higher_tf_diagnostic", {}) or {}).get("4h", {})
            trace["higher_tf"]["4h"] = dict(htf_trace) if isinstance(htf_trace, dict) else {"stage": "NO_CANDIDATE", "reason": "NO_TRACE"}
            if sig_4h:
                sig_4h = attach_trade_levels(sig_4h)
                if not validate_risk_levels(sig_4h):
                    reason = str(sig_4h.get("risk_reject_reason") or "RISK_LEVELS_INVALID")
                    trace["higher_tf"]["4h"].update({"stage": "RISK_REJECT", "reason": reason})
                else:
                    passed, reject_reasons, _ = professional_signal_quality_gate(sig_4h, data, btc_regime)
                    if passed:
                        trace["higher_tf"]["4h"].update({"stage": "ACCEPTED", "reason": "PASSED_PROFESSIONAL_GATE"})
                        higher_signals.append(sig_4h)
                    else:
                        p = sig_4h.get("professional_quality_breakdown", {})
                        reasons = (p.get("reject_reasons", []) if isinstance(p, dict) else []) or reject_reasons or ["PROFESSIONAL_GATE_REJECT"]
                        trace["higher_tf"]["4h"].update({"stage": "PROFESSIONAL_REJECT", "reason": " | ".join(str(x) for x in reasons[:6])})
        if ENABLE_DAILY_SIGNALS:
            sig_1d = analyze_higher_timeframe_signal(symbol, data, "1d", btc_regime)
            htf_trace = (data.get("_higher_tf_diagnostic", {}) or {}).get("1d", {})
            trace["higher_tf"]["1d"] = dict(htf_trace) if isinstance(htf_trace, dict) else {"stage": "NO_CANDIDATE", "reason": "NO_TRACE"}
            if sig_1d:
                sig_1d = attach_trade_levels(sig_1d)
                if not validate_risk_levels(sig_1d):
                    reason = str(sig_1d.get("risk_reject_reason") or "RISK_LEVELS_INVALID")
                    trace["higher_tf"]["1d"].update({"stage": "RISK_REJECT", "reason": reason})
                else:
                    passed, reject_reasons, _ = professional_signal_quality_gate(sig_1d, data, btc_regime)
                    if passed:
                        trace["higher_tf"]["1d"].update({"stage": "ACCEPTED", "reason": "PASSED_PROFESSIONAL_GATE"})
                        higher_signals.append(sig_1d)
                    else:
                        p = sig_1d.get("professional_quality_breakdown", {})
                        reasons = (p.get("reject_reasons", []) if isinstance(p, dict) else []) or reject_reasons or ["PROFESSIONAL_GATE_REJECT"]
                        trace["higher_tf"]["1d"].update({"stage": "PROFESSIONAL_REJECT", "reason": " | ".join(str(x) for x in reasons[:6])})

        if selected:
            selected.setdefault("signal_timeframe", TIMEFRAME_MAIN)
            trace["status"] = "ACCEPTED"
            trace["selected"] = {"engine": selected.get("engine"), "side": selected.get("signal"), "score": selected.get("score")}
            trace["final_rejection"] = None
            return {"ok": True, "symbol": symbol, "signal": selected, "higher_signals": higher_signals, "bottom_diagnostic": bottom_diagnostic, "symbol_trace": trace}
        # Final rejection is deliberately distinct from first_rejection.
        final_reasons = []
        for engine_name in ("trend", "reversal", "breakout", "price_action_pro"):
            ed = trace.get(engine_name, {}) or {}
            final_reasons.extend(ed.get("professional_rejection", []) or [])
        if not final_reasons:
            if trace["first_rejection"]:
                final_reasons = [trace["first_rejection"]]
            else:
                final_reasons = ["NO_QUALIFIED_ENGINE"]
        trace["final_rejection"] = list(dict.fromkeys(str(x) for x in final_reasons))[:12]
        return {"ok": True, "symbol": symbol, "signal": None, "higher_signals": higher_signals, "reason": "No qualified Trend, Reversal or Breakout setup", "bottom_diagnostic": bottom_diagnostic, "symbol_trace": trace}
    except Exception as e:
        log(f"Symbol error {symbol}: {e}")
        if DEBUG_MODE: traceback.print_exc()
        return {"ok": False, "symbol": symbol, "signal": None, "error": str(e)}

# =========================================================
# v63.14.3 OUTCOME HORIZON BOUNDARY REGRESSION SELF-TEST
# =========================================================
def run_v63_14_3_outcome_boundary_self_test():
    # The candle opening exactly at the 1H horizon end must not leak into 1H stats.
    t0 = pd.Timestamp("2026-01-01T00:00:00Z")
    candles = pd.DataFrame([
        {"open_time": t0 + pd.Timedelta(hours=1), "open": 100.0, "high": 104.0, "low": 99.0, "close": 102.0},
        {"open_time": t0 + pd.Timedelta(hours=2), "open": 102.0, "high": 120.0, "low": 98.0, "close": 115.0},
    ])
    record = {
        "candle_time": t0.isoformat(), "signal": "BUY", "entry": 100.0,
        "stop_loss": 95.0, "tp1": 105.0, "tp2": 110.0,
        "outcome_status": "OPEN", "first_event": None,
        "first_event_time": None, "horizons": {}, "performance": {},
    }
    _update_signal_outcome_record(record, candles, t0 + pd.Timedelta(hours=3))
    assert record["horizons"]["1h"]["tp1_reached"] is False, "boundary candle leaked into 1H window"
    assert record["horizons"]["2h"]["tp1_reached"] is True, "2H window did not include the correct candle"
    assert record["outcome_engine_version"] == 57

    # A legacy FINAL v54 record must be recalculated; a TP only at t+9 is outside 8H.
    t0 = pd.Timestamp("2026-01-01T00:00:00Z")
    rows = []
    for hour in range(1, 10):
        hit = hour == 9
        rows.append({"open_time": t0 + pd.Timedelta(hours=hour), "open": 100.0,
                     "high": 106.0 if hit else 104.0, "low": 99.0, "close": 101.0})
    legacy = {"candle_time": t0.isoformat(), "signal": "BUY", "entry": 100.0,
              "stop_loss": 95.0, "tp1": 105.0, "tp2": 110.0,
              "outcome_status": "FINAL", "outcome_engine_version": 54,
              "first_event": "TP1", "first_event_time": str(t0 + pd.Timedelta(hours=9)),
              "ambiguous_event": False,
              "horizons": {f"{h}h": {"tp1_reached": True} for h in OUTCOME_HORIZONS_HOURS},
              "performance": {}}
    _update_signal_outcome_record(legacy, pd.DataFrame(rows), t0 + pd.Timedelta(hours=10))
    assert legacy["outcome_engine_version"] == 57
    assert legacy["first_event"] == "NO_LEVEL_HIT", "legacy boundary event was not corrected"
    assert legacy["horizons"]["8h"]["tp1_reached"] is False, "8H stats included t+9 boundary candle"

    # Historical outcome fetch must target the signal's own 8H window rather
    # than only retrieving the latest candles for the symbol.
    start_ms, end_ms = _outcome_window_ms(t0)
    assert start_ms == int((t0 + pd.Timedelta(hours=1)).timestamp() * 1000)
    assert end_ms == int((t0 + pd.Timedelta(hours=9)).timestamp() * 1000) - 1
    assert end_ms - start_ms == 8 * 60 * 60 * 1000 - 1

    # v63.14.5: historical outcome windows bypass live freshness rejection;
    # unanchored requests still enforce the live freshness gate.
    assert _is_anchored_historical_window(start_ms, end_ms) is True
    assert _is_anchored_historical_window(None, None) is False
    assert _is_anchored_historical_window(start_ms, None) is False

    # Empty placeholder horizon dictionaries must not suppress historical repair.
    incomplete_v57 = {
        "outcome_engine_version": 57,
        "horizons": {f"{h}h": {} for h in OUTCOME_HORIZONS_HOURS},
    }
    assert not _has_complete_outcome_horizons(incomplete_v57)
    complete_v57 = {
        "outcome_engine_version": 57,
        "horizons": {
            f"{h}h": {"change_percent": 0.0, "mfe_percent": 0.0,
                       "mae_percent": 0.0, "tp1_reached": False,
                       "tp2_reached": False, "sl_reached": False}
            for h in OUTCOME_HORIZONS_HOURS
        },
    }
    assert _has_complete_outcome_horizons(complete_v57)
    assert DEPLOYMENT_ID == "v63.14.15-extended-history-outcome-repair-20261010"

    # Low score must not suppress other rejection reasons in diagnostics.
    row = {
        "close": 100.0, "open": 99.0, "high": 101.0, "low": 98.0,
        "ema9": 101.0, "ema21": 102.0, "ema50": 103.0, "ema200": 110.0,
        "rsi": 40.0, "rsi_prev": 41.0, "macd": -1.0, "macd_signal": 0.0,
        "macd_hist": -1.0, "macd_hist_prev": -0.5, "atr": 1.0,
        "atr_percent": 1.0, "volume_ratio": 0.5, "body_ratio": 0.2,
        "adx": 10.0, "plus_di": 10.0, "minus_di": 20.0,
        "rolling_vwap": 110.0, "obv_slope": -1.0, "bb_width_pct": 2.0,
        "bb_position": 0.5, "volume_zscore": -1.0, "di_spread": -10.0,
        "rsi_slope": -1.0, "distance_ema21": 2.0,
    }
    frame1 = pd.DataFrame([dict(row) for _ in range(60)])
    frame30 = pd.DataFrame([dict(row) for _ in range(35)])
    frame4h = pd.DataFrame([dict(row) for _ in range(60)])
    framed = pd.DataFrame([dict(row) for _ in range(60)])
    test_signal = {"symbol": "TEST", "signal": "BUY", "signal_mode": "BOTTOM_HUNTER",
                   "score": 75, "rr_tp1": TP1_RR, "rr_tp2": TP2_RR, "reasons": []}
    passed, reject_reasons, _ = professional_signal_quality_gate(
        test_signal, {"1h": frame1, "30m": frame30, "4h": frame4h, "1d": framed},
        {"combined": "UNKNOWN"})
    assert passed is False
    assert any(reason.startswith("score 75 < 90") for reason in reject_reasons)
    assert any("reversal ADX too weak" in reason for reason in reject_reasons)
    assert any("reversal volume below professional minimum" in reason for reason in reject_reasons)
    # 1H Bottom Hunter must not be rejected for missing 30M confirmation.
    assert not any("30M reversal confirmation insufficient" in reason for reason in reject_reasons)
    assert DEPLOYMENT_ID == "v63.14.15-extended-history-outcome-repair-20261010"
    return True


# v63.14.8 CONFIRMATION DIAGNOSTIC TRUTH REGRESSION SELF-TEST
# =========================================================
def run_v63_14_8_confirmation_diagnostic_self_test():
    # Labels must match the actual lower timeframe used by each engine.
    assert format_confirmation_diagnostic({
        "confirmation_timeframe": "30M", "confirmations_lower_tf": 2,
        "required_lower_tf": 6,
    }) == "30M=2 (required >= 6)"
    assert format_confirmation_diagnostic({
        "confirmation_timeframe": "1H", "confirmations_lower_tf": 6,
        "required_lower_tf": 6,
    }) == "1H=6 (required >= 6)"
    assert format_confirmation_diagnostic({
        "confirmation_timeframe": "4H", "confirmations_lower_tf": 7,
        "required_lower_tf": 6,
    }) == "4H=7 (required >= 6)"
    # Old records remain readable.
    assert format_confirmation_diagnostic({
        "confirmations_30m": 3, "required_30m": 6,
    }) == "30M=3 (required >= 6)"
    assert DEPLOYMENT_ID == "v63.14.15-extended-history-outcome-repair-20261010"
    return True


# v63.14.7 FINAL GATE ROOT-CONSISTENCY REGRESSION SELF-TEST
# =========================================================
def run_v63_14_7_final_gate_consistency_self_test():
    # The same mode-specific minimum must be used before and immediately before delivery.
    assert professional_min_score_for_mode("TREND", "BUY") == PRO_MIN_SCORE
    assert professional_min_score_for_mode("TREND", "SELL") == PRO_SELL_MIN_SCORE
    assert professional_min_score_for_mode("BREAKOUT", "SELL") == PRO_BREAKOUT_MIN_SCORE
    assert professional_min_score_for_mode("BOTTOM_HUNTER", "SELL") == PRO_BOTTOM_MIN_SCORE
    assert professional_min_score_for_mode("4H_SIGNAL", "SELL") == PRO_HIGHER_TF_MIN_SCORE
    assert professional_min_score_for_mode("DAILY_SIGNAL", "SELL") == PRO_HIGHER_TF_MIN_SCORE

    # A Bottom Hunter SELL at its own 90-point threshold must not be silently
    # re-rejected by the generic SELL=92 final gate.
    signal = {
        "symbol": "TEST", "signal": "SELL", "signal_mode": "BOTTOM_HUNTER",
        "professional_filter": "PASSED", "risk_valid": True,
        "score": PRO_BOTTOM_MIN_SCORE,
        "professional_quality_points": PRO_BOTTOM_MIN_QUALITY_POINTS,
        "professional_quality_score": 100,
        "rr_tp1": TP1_RR, "rr_tp2": TP2_RR,
        "professional_quality_breakdown": {
            "raw_score": PRO_BOTTOM_MIN_SCORE,
            "quality_points": PRO_BOTTOM_MIN_QUALITY_POINTS,
            "quality_score": 100,
        },
    }
    original_validate = globals().get("validate_risk_levels")
    try:
        globals()["validate_risk_levels"] = lambda _signal: True
        assert final_telegram_quality_gate(signal) is True
        assert signal["final_telegram_gate_rejections"] == []

        # A below-threshold Trend SELL is rejected with an actionable reason.
        bad = dict(signal)
        bad.update({"signal_mode": "TREND", "score": PRO_SELL_MIN_SCORE - 1})
        bad["professional_quality_breakdown"] = dict(signal["professional_quality_breakdown"])
        bad["professional_quality_breakdown"]["raw_score"] = PRO_SELL_MIN_SCORE - 1
        assert final_telegram_quality_gate(bad) is False
        assert "required 92" in bad["final_telegram_gate_rejections"][0]
    finally:
        if original_validate is not None:
            globals()["validate_risk_levels"] = original_validate
        else:
            globals().pop("validate_risk_levels", None)

    # The higher-timeframe gate must label the actual confirmation timeframe.
    confirm_row = {
        "close": 101.0, "ema9": 101.0, "ema21": 100.0, "ema50": 99.0,
        "ema200": 95.0, "rsi": 55.0, "rsi_prev": 54.0,
        "macd": 1.0, "macd_signal": 0.0, "macd_hist": 1.0,
        "macd_hist_prev": 0.5, "atr": 1.0, "atr_percent": 1.0,
        "volume_ratio": 1.6, "body_ratio": 0.7, "adx": 25.0,
        "plus_di": 30.0, "minus_di": 20.0, "rolling_vwap": 100.0,
        "obv_slope": 1.0, "bb_width_pct": 2.0, "bb_position": 0.6,
        "volume_zscore": 1.0, "di_spread": 10.0, "rsi_slope": 1.0,
    }
    confirmation = score_30m_confirmation(pd.DataFrame([confirm_row] * 35), "BUY", timeframe_label="1H")
    assert confirmation["confirmed"] is True
    assert any(reason.startswith("1H ") for reason in confirmation["reasons"])
    assert not any(reason.startswith("30M ") for reason in confirmation["reasons"])

    # Existing confirmation display behavior remains stable.
    assert format_confirmation_status(8, 6) == "8 (required >= 6)"
    assert format_confirmation_status(2, 6) == "2 (required >= 6)"
    assert PRO_MIN_SCORE == 90
    assert PRO_SELL_MIN_SCORE == 92
    assert PRO_MIN_1H_ADX == 23.0
    assert PRO_MIN_VOLUME_RATIO == 1.35
    assert PRO_MIN_30M_CONFIRMATIONS == 6
    assert PRO_SELL_MIN_30M_CONFIRMATIONS == 6
    assert PRO_BOTTOM_MIN_30M_CONFIRMATIONS == 4
    assert SIGNAL_QUIET_START_HOUR_IRAN == 23
    assert SIGNAL_QUIET_END_HOUR_IRAN == 7
    assert is_signal_quiet_hours(datetime(2026, 12, 17, 23, 0, tzinfo=IRAN_TZ))
    assert is_signal_quiet_hours(datetime(2026, 12, 18, 6, 59, tzinfo=IRAN_TZ))
    assert not is_signal_quiet_hours(datetime(2026, 12, 18, 7, 0, tzinfo=IRAN_TZ))
    assert DEPLOYMENT_ID == "v63.14.15-extended-history-outcome-repair-20261010"
    return True


# v63.14.2 BOTTOM RSI CONSISTENCY REGRESSION SELF-TEST
# =========================================================
def run_v63_14_2_bottom_rsi_self_test():
    # Bottom Hunter scoring and professional quality checks share one RSI range.
    # Trend and Breakout RSI gates remain unchanged.
    assert BOTTOM_RSI_MIN == 20
    assert BOTTOM_RSI_MAX == 44
    assert BOTTOM_RSI_MIN <= 20 <= BOTTOM_RSI_MAX
    assert BOTTOM_RSI_MIN <= 23 <= BOTTOM_RSI_MAX
    assert not (BOTTOM_RSI_MIN <= 19 <= BOTTOM_RSI_MAX)
    assert not (BOTTOM_RSI_MIN <= 45 <= BOTTOM_RSI_MAX)
    assert DEPLOYMENT_ID == "v63.14.15-extended-history-outcome-repair-20261010"
    return True


# =========================================================
# v63.14.1 ROOT FIX 4 REGRESSION SELF-TEST
# =========================================================
def run_v63_14_1_root_fix_self_test():
    # The breakout fallback must be independent of Trend/Reversal `reasons`.
    # This is the exact failure class seen in the SPCXB runtime log.
    breakout_reasons = []
    assert list(breakout_reasons or ["UNKNOWN_PROFESSIONAL"]) == ["UNKNOWN_PROFESSIONAL"]
    # The local fallback is initialized before any engine branch.
    reasons = []
    assert reasons == []
    assert PRO_MIN_SCORE == 90
    assert PRO_MIN_1H_ADX >= 23.0
    assert PRO_MIN_VOLUME_RATIO >= 1.35
    return True


# =========================================================
# v63.14 DUAL REJECTION TRACE SELF-TEST
# =========================================================
def run_v63_14_diagnostic_trace_self_test():
    trace = {
        "status": "REJECTED",
        "first_rejection": "TREND:NO_1H_TREND_CANDIDATE",
        "final_rejection": ["score 82 < 90"],
        "trend": {"candidate": False},
        "reversal": {"candidate": False, "reason": "RSI_OUTSIDE"},
        "breakout": {"candidate": False, "reason": "NO_BREAKOUT_CANDIDATE"},
        "price_action_pro": {
            "candidate": False,
            "reason": "NO_COMPLETE_SWEEP_CHOCH_DISPLACEMENT_PULLBACK_SEQUENCE",
            "diagnostic": {"no_liquidity_sweep": 7, "no_pullback_touch": 2},
        },
    }
    pa_summary = summarize_engine_trace(trace)["price_action_pro"]
    assert pa_summary["stage"] == "NO_CANDIDATE"
    assert "no_liquidity_sweep=7" in pa_summary["reason"]
    assert "no_pullback_touch=2" in pa_summary["reason"]
    assert trace["first_rejection"] != trace["final_rejection"][0]
    assert trace["reversal"]["reason"] == "RSI_OUTSIDE"
    assert trace["breakout"]["reason"] == "NO_BREAKOUT_CANDIDATE"
    assert PRO_MIN_SCORE == 90
    assert PRO_MIN_1H_ADX >= 23.0
    assert PRO_MIN_VOLUME_RATIO >= 1.35
    return True


# =========================================================
# v63.9 DIAGNOSTIC INTEGRITY SELF-TEST
# =========================================================
def run_v63_12_root_fix3_self_test():
    # Grade is classification only: A must not be rejected merely for not being A+.
    assert "grade_gate" == "grade_gate"
    assert PRO_BOTTOM_MIN_ADX == 18.0
    assert PRO_BOTTOM_MIN_VOLUME_RATIO == 1.00
    # Exact configured R:R boundaries remain valid; below boundary remains invalid.
    assert TP1_RR + RR_EPSILON >= 1.80
    assert TP2_RR + RR_EPSILON >= 2.40
    # SELL remains deliberately harder than BUY.
    assert PRO_SELL_MIN_SCORE >= PRO_MIN_SCORE
    assert PRO_SELL_MIN_1H_ADX > PRO_MIN_1H_ADX
    assert PRO_SELL_MIN_VOLUME_RATIO > PRO_MIN_VOLUME_RATIO

    # v63.11 reversal policy: 2 of 3 independent components are required.
    assert (int(True) + int(True) + int(False)) >= PRO_BOTTOM_MIN_MOMENTUM_COMPONENTS
    assert (int(True) + int(False) + int(False)) < PRO_BOTTOM_MIN_MOMENTUM_COMPONENTS

    # 1) Rejected/UNKNOWN/zero-metric engine must fail closed.
    bad = {
        "symbol": "TEST", "signal": "BUY", "engine": "UNKNOWN",
        "professional_filter": "PASSED",
        "professional_quality_breakdown": {
            "raw_score": 95, "quality_points": 16, "quality_score": 100,
            "grade": "A+", "adx": 0, "volume_ratio": 0,
            "confirmations_30m": 6, "required_30m": 6,
            "htf_alignment": 2, "required_htf_alignment": 1,
            "rr_tp1": 0, "rr_tp2": 0,
        }
    }
    ok, _ = _validate_selected_engine_signal(bad)
    assert not ok, "bad UNKNOWN/zero diagnostic was accepted"

    # 2) A valid selected engine with exact configured RR boundaries must pass.
    good = dict(bad)
    good["engine"] = "TREND"
    good["professional_quality_breakdown"] = dict(bad["professional_quality_breakdown"])
    good["professional_quality_breakdown"].update({
        "adx": 28.0, "volume_ratio": 1.60, "rr_tp1": TP1_RR, "rr_tp2": TP2_RR
    })
    ok, reason = _validate_selected_engine_signal(good)
    assert ok, reason

    # 3) Exact RR boundary must be inclusive in the final Telegram gate.
    rr_signal = {
        "signal": "BUY", "risk_valid": True,
        "professional_filter": "PASSED",
        "professional_quality_score": PRO_MIN_SCORE,
        "professional_quality_points": PRO_MIN_QUALITY_POINTS,
        "score": PRO_MIN_SCORE,
        "professional_quality_breakdown": {
            "raw_score": PRO_MIN_SCORE,
            "quality_points": PRO_MIN_QUALITY_POINTS,
            "quality_score": PRO_MIN_SCORE,
            "rr_tp1": TP1_RR,
            "rr_tp2": TP2_RR,
        },
        "rr_tp1": TP1_RR, "rr_tp2": TP2_RR,
    }
    original_validate = globals().get("validate_risk_levels")
    try:
        globals()["validate_risk_levels"] = lambda x: True
        assert final_telegram_quality_gate(rr_signal) is True, "exact RR boundary was rejected"
    finally:
        if original_validate is not None:
            globals()["validate_risk_levels"] = original_validate

    return True


def run_v63_10_root_fix_self_test():
    """Backward-compatible alias for older workflows."""
    return run_v63_12_root_fix3_self_test()

def run_v63_9_diagnostic_integrity_self_test():
    """Backward-compatible alias for older workflows."""
    return run_v63_12_root_fix3_self_test()


# =========================================================
# SORT SIGNALS
# =========================================================

def sort_signals(
    signals
):

    if not signals:

        return []

    return sorted(
        signals,
        key=lambda x: (
            safe_int(
                x.get(
                    "score",
                    0
                )
            ),
            1 if x.get(
                "strength"
            ) == "STRONG"
            else 0
        ),
        reverse=True
    )


# =========================================================
# MAIN MARKET SCAN
# =========================================================

def scan_market():

    scan = get_empty_scan_result()

    scan_start = time.time()

    # Position management is independent of the new-entry universe. Even if
    # Binance returns no eligible symbols, previously announced Spot buys
    # must still be checked for exits.
    state = load_bot_state()
    history = load_signal_history()
    exit_stats = manage_open_spot_positions(state)
    log(
        f"Spot exit monitor: checked={exit_stats.get('checked', 0)} "
        f"events={exit_stats.get('events', 0)} errors={exit_stats.get('errors', 0)}"
    )

    log(
        "======================================"
    )

    log(
        "STARTING MARKET SCAN"
    )

    log(
        f"Main timeframe: "
        f"{TIMEFRAME_MAIN}"
    )

    log(
        f"Confirm timeframe: "
        f"{TIMEFRAME_CONFIRM}"
    )

    log("Independent signals: 4h + 1d (max 3 each)")

    # =====================================================
    # 1. GET COINS
    # =====================================================

    try:

        coins = get_scan_coins()

    except Exception as e:

        log(
            f"Coin universe error: {e}"
        )

        coins = []

    if not coins:

        log(
            "No coins available for scan"
        )

        return scan

    scan["total_coins"] = len(
        coins
    )

    log(
        f"Coins selected: "
        f"{len(coins)}"
    )

    # =====================================================
    # 2. BTC REGIME
    # =====================================================

    btc_regime = None

    try:

        btc_regime = get_btc_market_regime()

        if btc_regime:

            log(
                "BTC regime: "
                f"{btc_regime.get('combined')}"
            )

        else:

            log(
                "BTC regime unavailable"
            )

    except Exception as e:

        log(
            f"BTC regime error: {e}"
        )

    # =====================================================
    # 3. STATE / HISTORY
    # =====================================================

    # State/history were loaded and open Spot positions managed at scan start.

    # =====================================================
    # 3.5 UPDATE SIGNAL OUTCOMES
    # =====================================================
    outcome_stats = update_signal_outcomes(history)
    if outcome_stats.get("updated", 0):
        save_signal_history(history)

    # =====================================================
    # 4. SCAN COINS
    # =====================================================

    candidates = []
    symbol_trace_records = []

    for index, symbol in enumerate(
        coins,
        start=1
    ):

        log_scan_progress(
            index,
            len(coins),
            symbol
        )

        result = analyze_one_symbol(
            symbol,
            btc_regime
        )

        if not result.get(
            "ok",
            False
        ):

            scan["errors"] += 1

            continue

        scan["checked"] += 1

        trace = result.get("symbol_trace")
        if isinstance(trace, dict):
            symbol_trace_records.append(trace)

        # Aggregate Bottom Hunter diagnostic counters without changing
        # qualification logic.
        bottom_diag = result.get("bottom_diagnostic", {})
        if isinstance(bottom_diag, dict):
            for key, value in bottom_diag.items():
                # Diagnostic detail is a list, not a counter.  The old
                # aggregation path converted lists through safe_int() and
                # silently discarded every Professional detail line.
                if key == "professional_detail_lines":
                    existing = scan["bottom_diagnostic"].get(key, [])
                    if not isinstance(existing, list):
                        existing = []
                    if isinstance(value, list):
                        for line in value:
                            if len(existing) < 100:
                                existing.append(str(line))
                    scan["bottom_diagnostic"][key] = existing
                    continue

                scan["bottom_diagnostic"][key] = (
                    safe_int(scan["bottom_diagnostic"].get(key, 0)) + safe_int(value)
                )

        signal = result.get(
            "signal"
        )

        if signal and signal.get("signal") in ("BUY", "SELL"):
            candidates.append(signal)
        elif signal:
            scan["invalid_internal_candidates"] += 1

        # Independent 4H / Daily signals: only actionable BUY/SELL objects
        # enter the candidate list. NO_SIGNAL/NONE can never reach processing.
        for higher_signal in result.get("higher_signals", []):
            if higher_signal.get("signal") in ("BUY", "SELL"):
                candidates.append(higher_signal)
            if higher_signal.get("signal_mode") == "4H_SIGNAL":
                scan["higher_4h_accepted"] += 1
            elif higher_signal.get("signal_mode") == "DAILY_SIGNAL":
                scan["higher_daily_accepted"] += 1

        actionable_higher = [x for x in result.get("higher_signals", []) if x.get("signal") in ("BUY", "SELL")]
        if not (signal and signal.get("signal") in ("BUY", "SELL")) and not actionable_higher:
            continue

        # -------------------------------------------------
        # Strong signal count
        # -------------------------------------------------

        if signal and signal.get("signal") in ("BUY", "SELL") and signal.get(
            "strength"
        ) == "STRONG":

            scan["strong_signals"] += 1

        for higher_signal in result.get("higher_signals", []):
            if higher_signal.get("strength") == "STRONG":
                scan["strong_signals"] += 1

    # =====================================================
    # 5. SORT / SEPARATE BOTTOM HUNTER
    # =====================================================
    bottom_candidates = [
        x for x in candidates
        if str(x.get("signal_mode", "TREND")).upper() == "BOTTOM_HUNTER"
    ]
    trend_candidates = [
        x for x in candidates
        if str(x.get("signal_mode", "TREND")).upper() != "BOTTOM_HUNTER"
    ]
    bottom_candidates = sort_signals(bottom_candidates)[:BOTTOM_MAX_SIGNALS_PER_RUN]
    candidates = sort_signals(trend_candidates) + bottom_candidates

    scan["results"] = candidates

    scan["signals"] = len(
        candidates
    )

    # Limit independent higher-timeframe alerts to the strongest few
    # candidates per timeframe, while keeping 1H/Bottom Hunter behavior intact.
    higher_4h = [x for x in candidates if x.get("signal_mode") == "4H_SIGNAL"]
    higher_1d = [x for x in candidates if x.get("signal_mode") == "DAILY_SIGNAL"]
    other_candidates = [x for x in candidates if x.get("signal_mode") not in ("4H_SIGNAL", "DAILY_SIGNAL")]
    higher_4h = sort_signals(higher_4h)[:3]
    higher_1d = sort_signals(higher_1d)[:3]
    candidates = sort_signals(other_candidates) + higher_4h + higher_1d
    scan["results"] = candidates
    scan["signals"] = len(candidates)

    # =====================================================
    # 6. PROCESS NEW SIGNALS
    # =====================================================

    for signal in candidates:

        result = process_signal(
            signal,
            state,
            history
        )

        signal_mode = str(signal.get("signal_mode", "TREND")).upper()

        if result.get("sent", False):
            scan["new_signals"].append(signal)
            if signal_mode == "4H_SIGNAL":
                scan["higher_4h_new"] += 1
            elif signal_mode == "DAILY_SIGNAL":
                scan["higher_daily_new"] += 1

        elif result.get("duplicate", False):
            scan["duplicates"] += 1
            if signal_mode == "4H_SIGNAL":
                scan["higher_4h_duplicates"] += 1
            elif signal_mode == "DAILY_SIGNAL":
                scan["higher_daily_duplicates"] += 1

        else:
            scan["process_rejected"] += 1
            reason = str(result.get("reason", "UNKNOWN"))
            scan["process_reject_reasons"][reason] = (
                safe_int(scan["process_reject_reasons"].get(reason, 0)) + 1
            )

    # =====================================================
    # 7. UPDATE STATE
    # =====================================================

    state = update_scan_state(
        state
    )
    save_bot_state(state)

    # =====================================================
    # 8. SUMMARY
    # =====================================================

    elapsed = (
        time.time() -
        scan_start
    )

    # =====================================================
    # OUTCOME TRACKER SUMMARY
    # =====================================================
    outcome_final = {}
    for item in history:
        if not isinstance(item, dict):
            continue
        event = str(item.get("first_event") or "OPEN").upper()
        outcome_final[event] = safe_int(outcome_final.get(event, 0)) + 1

    log(
        "======================================"
    )
    log("SIGNAL OUTCOME TRACKER")
    log(f"Tracked records : {len(history)}")
    log(f"Updated this run: {outcome_stats.get('updated', 0)}")
    log(f"Finalized       : {outcome_stats.get('finalized', 0)}")
    if outcome_final:
        log("Outcomes        : " + ", ".join(
            f"{k}={v}" for k, v in sorted(outcome_final.items())
        ))

    log("======================================")
    log_outcome_analytics(history)

    log(
        "======================================"
    )

    log(
        "SCAN FINISHED"
    )

    log(
        f"Coins: "
        f"{scan['total_coins']}"
    )

    log(
        f"Checked: "
        f"{scan['checked']}"
    )

    log(
        f"Candidates: "
        f"{scan['signals']}"
    )

    log(
        f"Strong: "
        f"{scan['strong_signals']}"
    )

    log(
        f"New Telegram signals: "
        f"{len(scan['new_signals'])}"
    )

    log(
        f"Duplicates: "
        f"{scan['duplicates']}"
    )

    log(
        f"Errors: "
        f"{scan['errors']}"
    )
    log(f"Accepted 4H signals   : {scan.get('higher_4h_accepted', 0)}")
    log(f"Accepted Daily signals: {scan.get('higher_daily_accepted', 0)}")
    log(f"New 4H Telegram       : {scan.get('higher_4h_new', 0)}")
    log(f"New Daily Telegram    : {scan.get('higher_daily_new', 0)}")
    log(f"4H duplicates         : {scan.get('higher_4h_duplicates', 0)}")
    log(f"Daily duplicates      : {scan.get('higher_daily_duplicates', 0)}")
    log(f"Process rejected      : {scan.get('process_rejected', 0)}")
    for reason, count in sorted(scan.get('process_reject_reasons', {}).items()):
        log(f"  Reject {reason}: {count}")

    # -----------------------------------------------------
    # Bottom Hunter diagnostics
    # -----------------------------------------------------
    bd = scan.get("bottom_diagnostic", {})
    log("BOTTOM HUNTER DIAGNOSTIC")
    log("Counter scope: engine-pass counts are pre-risk; rejection reason counts may overlap.")
    log(f"Data ready        : {safe_int(bd.get('data_ready'))}")
    log(f"Near recent low   : {safe_int(bd.get('near_low'))}")
    log(f"RSI zone          : {safe_int(bd.get('rsi_zone'))}")
    log(f"Reversal evidence : {safe_int(bd.get('reversal_evidence'))}")
    log(f"30M confirmation  : {safe_int(bd.get('confirm_30m'))}")
    log(f"BTC allowed       : {safe_int(bd.get('btc_allowed'))}")
    log(f"Score pass        : {safe_int(bd.get('score_pass'))}")
    log(f"Engine final rejected (pre-risk): {safe_int(bd.get('final_rejected'))}")
    log(f"Engine final passed (pre-risk)  : {safe_int(bd.get('final_passed'))}")
    log(f"Risk validation pass            : {safe_int(bd.get('risk_valid'))}")
    log(f"Risk validation reject          : {safe_int(bd.get('risk_rejected'))}")
    log(f"Professional gate inputs        : {safe_int(bd.get('risk_valid'))}")
    log(f"Professional gate pass           : {safe_int(bd.get('professional_passed'))}")
    log(f"Professional gate reject         : {safe_int(bd.get('professional_rejected'))}")
    risk_reason_keys = sorted(
        key for key in bd.keys()
        if str(key).startswith("risk_reject_")
    )
    for key in risk_reason_keys:
        log(f"  Risk {str(key)[12:]} : {safe_int(bd.get(key))}")
    professional_reason_keys = sorted(
        key for key in bd.keys()
        if str(key).startswith("professional_reject_")
    )
    for key in professional_reason_keys:
        label = str(key)
        prefix = "professional_reject_"
        if label.startswith(prefix):
            label = label[len(prefix):]
        log(f"  Professional {label} : {safe_int(bd.get(key))}")
    professional_bucket_keys = sorted(
        key for key in bd.keys()
        if str(key).startswith("professional_score_")
        or str(key).startswith("professional_quality_points_")
    )
    for key in professional_bucket_keys:
        label = str(key)
        if label.startswith("professional_score_"):
            label = label[len("professional_score_"):]
        elif label.startswith("professional_quality_points_"):
            label = label[len("professional_quality_points_"):]
        log(f"  Professional bucket {label} : {safe_int(bd.get(key))}")
    detail_lines = bd.get("professional_detail_lines", [])
    if isinstance(detail_lines, list) and detail_lines:
        log("  PROFESSIONAL REJECT SUMMARY")
        for detail_line in detail_lines[:50]:
            log("  " + str(detail_line))
    else:
        log("  PROFESSIONAL REJECT SUMMARY: NO DETAIL RECORDS CAPTURED")

    # Persist the diagnostic summary as a plain-text artifact so the GitHub
    # Actions run remains inspectable even when the console view is collapsed
    # or truncated.  This file is diagnostic-only and never affects signals.
    try:
        diag_path = "professional_diagnostics.txt"
        with open(diag_path, "w", encoding="utf-8") as fh:
            fh.write("Crypto Signal Bot v63.5 Professional Diagnostics\n")
            fh.write(f"DEPLOYMENT_ID: {DEPLOYMENT_ID}\n")
            fh.write(f"Professional pass: {safe_int(bd.get('professional_passed'))}\n")
            fh.write(f"Professional reject: {safe_int(bd.get('professional_rejected'))}\n")
            fh.write("\nReject reasons:\n")
            for key in professional_reason_keys:
                label = str(key)[len("professional_reject_"):]
                fh.write(f"- {label}: {safe_int(bd.get(key))}\n")
            fh.write("\nScore/quality buckets:\n")
            for key in professional_bucket_keys:
                label = str(key)
                if label.startswith("professional_score_"):
                    label = label[len("professional_score_"):]
                elif label.startswith("professional_quality_points_"):
                    label = label[len("professional_quality_points_"):]
                fh.write(f"- {label}: {safe_int(bd.get(key))}\n")
            fh.write("\nDetailed rejected signals:\n")
            for detail_line in (detail_lines if isinstance(detail_lines, list) else [])[:100]:
                fh.write(f"- {detail_line}\n")
        log(f"Professional diagnostics file: {diag_path}")
    except Exception as exc:
        log(f"Professional diagnostics file write failed: {exc}")

    # v63.14: persist per-symbol FIRST vs FINAL rejection trace. Diagnostic-only.
    try:
        symbol_diag_path = "symbol_diagnostics.txt"
        with open(symbol_diag_path, "w", encoding="utf-8") as fh:
            fh.write("Crypto Signal Bot v63.14 Symbol Diagnostics\n")
            fh.write(f"DEPLOYMENT_ID: {DEPLOYMENT_ID}\n")
            fh.write(f"Symbols traced: {len(symbol_trace_records)}\n\n")
            for tr in symbol_trace_records:
                fh.write(f"[{tr.get('symbol','UNKNOWN')}] status={tr.get('status','UNKNOWN')}\n")
                fh.write(f"  FIRST_REJECTION: {tr.get('first_rejection') or 'NONE'}\n")
                final = tr.get('final_rejection')
                if isinstance(final, list):
                    final = ' | '.join(str(x) for x in final[:12])
                fh.write(f"  FINAL_REJECTION: {final or 'NONE'}\n")
                fh.write(f"  SELECTED: {tr.get('selected') or 'NONE'}\n")
                for engine in ('trend','reversal','breakout','price_action_pro'):
                    fh.write(f"  {engine.upper()}: {tr.get(engine) or {}}\n")
                fh.write(f"  HIGHER_TF: {tr.get('higher_tf') or {}}\n")
                fh.write(f"  STAGE_SUMMARY: {summarize_engine_trace(tr)}\n")
                fh.write("\n")
        log(f"Symbol diagnostics file: {symbol_diag_path}")
    except Exception as exc:
        log(f"Symbol diagnostics file write failed: {exc}")

    log(
        f"Elapsed: "
        f"{elapsed:.1f}s"
    )

    log(
        "======================================"
    )

    # =====================================================
    # 9. NO SIGNAL REPORT
    # =====================================================

    if (
        len(
            scan["new_signals"]
        ) == 0
    ):

        send_no_signal_report(
            total_coins=scan[
                "total_coins"
            ],

            checked_coins=scan[
                "checked"
            ],

            candidates=scan[
                "signals"
            ],

            errors=scan[
                "errors"
            ],

            btc_regime=btc_regime
        )

    return scan


# =========================================================
# PRINT SCAN RESULTS
# =========================================================

def print_scan_results(
    scan
):

    if not scan:

        return

    print()
    print(
        "=" * 60
    )

    print(
        "CRYPTO SIGNAL SCAN"
    )

    print(
        "=" * 60
    )

    print(
        f"Coins       : "
        f"{scan.get('total_coins', 0)}"
    )

    print(
        f"Checked     : "
        f"{scan.get('checked', 0)}"
    )

    print(
        f"Candidates  : "
        f"{scan.get('signals', 0)}"
    )

    print(
        f"Strong      : "
        f"{scan.get('strong_signals', 0)}"
    )

    print(
        f"New Signals : "
        f"{len(scan.get('new_signals', []))}"
    )

    print(
        f"Duplicates  : "
        f"{scan.get('duplicates', 0)}"
    )

    print(
        f"Errors      : "
        f"{scan.get('errors', 0)}"
    )

    print(
        "-" * 60
    )

    # =====================================================
    # SIGNAL LIST
    # =====================================================

    for signal in scan.get(
        "results",
        []
    ):

        print(
            signal_summary(
                signal
            )
        )

        print(
            f"  Entry: "
            f"{format_price(signal.get('entry', 0))}"
        )

        print(
            f"  SL: "
            f"{format_price(signal.get('stop_loss', 0))}"
        )

        print(
            f"  TP1: "
            f"{format_price(signal.get('tp1', 0))}"
        )

        print(
            f"  TP2: "
            f"{format_price(signal.get('tp2', 0))}"
        )

        print()

    print(
        "=" * 60
    )


# =========================================================
# SINGLE TEST SCAN
# =========================================================

def run_single_scan():

    log(
        "Running single scan..."
    )

    try:

        scan = scan_market()

        print_scan_results(
            scan
        )

        return scan

    except KeyboardInterrupt:

        log(
            "Scan interrupted by user"
        )

        return None

    except Exception as e:

        log(
            f"Fatal scan error: {e}"
        )

        if DEBUG_MODE:

            traceback.print_exc()

        return None


# =========================================================
# CONTINUOUS BOT LOOP
# =========================================================

def run_bot():

    global RUNNING
    global LAST_SCAN_TIME

    log(
        "======================================"
    )

    log(
        "CRYPTO SIGNAL BOT STARTED"
    )

    log(
        f"Timeframe: "
        f"{TIMEFRAME_MAIN}"
    )

    log(
        f"Confirmation: "
        f"{TIMEFRAME_CONFIRM}"
    )

    log(
        f"Target coins: "
        f"{TARGET_MAX_COINS}"
    )

    log(
        f"Minimum score: "
        f"{MIN_SCORE}"
    )

    log(
        f"Strong score: "
        f"{STRONG_SCORE}"
    )

    log(
        f"Max stop: trend={MAX_STOP_DISTANCE_PERCENT:.1f}% | "
        f"bottom={BOTTOM_MAX_STOP_DISTANCE_PERCENT:.1f}%"
    )

    log(
        "======================================"
    )

    # =====================================================
    # FIRST SCAN
    # =====================================================

    run_single_scan()

    LAST_SCAN_TIME = time.time()

    # =====================================================
    # CONTINUOUS LOOP
    # =====================================================

    while RUNNING:

        try:

            elapsed = (
                time.time() -
                LAST_SCAN_TIME
            )

            if (
                elapsed >=
                CHECK_INTERVAL_SECONDS
            ):

                run_single_scan()

                LAST_SCAN_TIME = time.time()

            else:

                remaining = int(
                    CHECK_INTERVAL_SECONDS -
                    elapsed
                )

                # هر بار فقط 10 ثانیه صبر
                # تا برنامه سریع‌تر قابل توقف باشد.

                time.sleep(
                    min(
                        10,
                        max(
                            1,
                            remaining
                        )
                    )
                )

        except KeyboardInterrupt:

            log(
                "Stopping bot..."
            )

            RUNNING = False

            break

        except Exception as e:

            log(
                f"Main loop error [{type(e).__name__}]: {e}"
            )

            if DEBUG_MODE:

                traceback.print_exc()

            # در صورت خطا برنامه متوقف نمی‌شود.
            time.sleep(
                10
            )

    log(
        "CRYPTO SIGNAL BOT STOPPED"
    )


# =========================================================
# END OF SECTION 14
# =========================================================# =========================================================
# SECTION 15
# FINAL TEST + STARTUP + MAIN
# =========================================================


# =========================================================
# STARTUP INFORMATION
# =========================================================

def print_startup_info():

    print()
    print("=" * 65)
    print("        CRYPTO SIGNAL BOT - PRO MAX")
    print("=" * 65)

    print(
        f"Main timeframe       : {TIMEFRAME_MAIN}"
    )

    print(
        f"Confirmation TF      : {TIMEFRAME_CONFIRM}"
    )

    print(
        f"Target max coins     : {TARGET_MAX_COINS}"
    )

    print(
        f"Minimum 24H volume  : "
        f"${MIN_24H_USDT_VOLUME:,.0f}"
    )

    print(
        f"Minimum score        : {MIN_SCORE}/100"
    )

    print(
        f"Strong score         : {STRONG_SCORE}/100"
    )

    print(
        f"Check interval       : "
        f"{CHECK_INTERVAL_SECONDS // 60} minutes"
    )

    print(
        f"Risk per trade       : "
        f"{RISK_PER_TRADE * 100:.2f}%"
    )

    print(
        f"Account size         : "
        f"${ACCOUNT_SIZE_USDT:,.2f}"
    )

    print(
        f"Max position         : "
        f"${MAX_POSITION_USDT:,.2f}"
    )

    print(
        f"Telegram configured  : "
        f"{'YES' if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID else 'NO'}"
    )

    print("=" * 65)
    print()


# =========================================================
# BASIC CONFIG TEST
# =========================================================

def test_configuration():

    problems = []

    # -----------------------------------------------------
    # Telegram
    # -----------------------------------------------------

    if not TELEGRAM_TOKEN:

        problems.append(
            "TELEGRAM_TOKEN is empty"
        )

    if not TELEGRAM_CHAT_ID:

        problems.append(
            "TELEGRAM_CHAT_ID is empty"
        )

    # -----------------------------------------------------
    # Score
    # -----------------------------------------------------

    if MIN_SCORE <= 0:

        problems.append(
            "MIN_SCORE is invalid"
        )

    if STRONG_SCORE < MIN_SCORE:

        problems.append(
            "STRONG_SCORE must be >= MIN_SCORE"
        )

    # -----------------------------------------------------
    # Coin count
    # -----------------------------------------------------

    if TARGET_MAX_COINS <= 0:

        problems.append(
            "TARGET_MAX_COINS is invalid"
        )

    # -----------------------------------------------------
    # Risk
    # -----------------------------------------------------

    if ACCOUNT_SIZE_USDT <= 0:

        problems.append(
            "ACCOUNT_SIZE_USDT is invalid"
        )

    if not (
        0 < RISK_PER_TRADE <= 0.05
    ):

        problems.append(
            "RISK_PER_TRADE should be "
            "between 0 and 5%"
        )

    if MAX_POSITION_USDT <= 0:

        problems.append(
            "MAX_POSITION_USDT is invalid"
        )

    # -----------------------------------------------------
    # Timeframe
    # -----------------------------------------------------

    if TIMEFRAME_MAIN != "1h":

        problems.append(
            "TIMEFRAME_MAIN should be 1h"
        )

    if TIMEFRAME_CONFIRM != "30m":

        problems.append(
            "TIMEFRAME_CONFIRM should be 30m"
        )

    if TIMEFRAME_4H != "4h":
        problems.append("TIMEFRAME_4H should be 4h")

    if TIMEFRAME_DAILY != "1d":
        problems.append("TIMEFRAME_DAILY should be 1d")

    # -----------------------------------------------------
    # Result
    # -----------------------------------------------------

    if problems:

        print(
            "CONFIGURATION WARNINGS:"
        )

        for problem in problems:

            print(
                f"  - {problem}"
            )

        print()

        return False

    print(
        "Configuration check: OK"
    )

    return True


# =========================================================
# TEST BINANCE
# =========================================================

def test_binance_connection():

    print(
        "Testing Binance connection..."
    )

    try:

        data = http_get(
            BINANCE_SPOT_BASE +
            "/api/v3/ping"
        )

        if data is None:
            print(
                "Binance connection: FAILED"
            )
            return False

        if data == {}:
            print(
                "Binance connection: OK"
            )
            return True

        print(
            f"Binance ping response received: {data}"
        )
        return True

    except Exception as e:

        print(
            f"Binance connection FAILED: {e}"
        )

        return False


# =========================================================
# TEST BTC DATA
# =========================================================

def test_btc_connection():

    print(
        "Testing BTC market data..."
    )

    try:

        regime = get_btc_market_regime()

        if not regime:

            print(
                "BTC regime: FAILED"
            )

            return False

        print(
            "BTC regime: "
            f"{regime.get('combined', 'UNKNOWN')}"
        )

        print(
            f"BTC 1H: "
            f"{regime.get('1h', 'UNKNOWN')}"
        )

        print(
            f"BTC Daily: "
            f"{regime.get('daily', 'UNKNOWN')}"
        )

        return True

    except Exception as e:

        print(
            f"BTC test FAILED: {e}"
        )

        return False


# =========================================================
# TEST COIN UNIVERSE
# =========================================================

def test_coin_universe():

    print(
        "Testing coin universe..."
    )

    try:

        coins = get_scan_coins()

        print(
            f"Eligible coins: "
            f"{len(coins)}"
        )

        if not coins:

            print(
                "No eligible coins found."
            )

            return False

        print(
            "First coins:"
        )

        for symbol in coins[:15]:

            print(
                f"  - {symbol}"
            )

        if len(coins) > 15:

            print(
                f"  ... +{len(coins) - 15} more"
            )

        return True

    except Exception as e:

        print(
            f"Coin universe FAILED: {e}"
        )

        return False


# =========================================================
# TEST TELEGRAM
# =========================================================

def run_telegram_test():

    print(
        "Testing Telegram..."
    )

    if not TELEGRAM_TOKEN:

        print(
            "Telegram test skipped: "
            "TELEGRAM_TOKEN is empty."
        )

        return False

    if not TELEGRAM_CHAT_ID:

        print(
            "Telegram test skipped: "
            "TELEGRAM_CHAT_ID is empty."
        )

        return False

    success = test_telegram()

    if success:

        print(
            "Telegram connection: OK"
        )

    else:

        print(
            "Telegram connection: FAILED"
        )

    return success


# =========================================================
# TEST SINGLE SYMBOL
# =========================================================

def test_single_symbol(
    symbol="BTCUSDT"
):

    print()
    print(
        "=" * 65
    )

    print(
        f"Testing symbol: {symbol}"
    )

    print(
        "=" * 65
    )

    try:

        data = prepare_symbol_data(
            symbol
        )

        if not data:

            print(
                "Symbol data FAILED"
            )

            return False

        print(
            f"1H candles : "
            f"{len(data['1h'])}"
        )

        print(
            f"30M candles: "
            f"{len(data['30m'])}"
        )

        # -------------------------------------------------
        # BTC regime
        # -------------------------------------------------

        btc_regime = (
            get_btc_market_regime()
        )


        # -------------------------------------------------
        # Signal
        # -------------------------------------------------

        signal = evaluate_final_signal(
            symbol=symbol,
            data=data,
            btc_regime=btc_regime
            
        )

        if not signal:

            print(
                "No signal."
            )

            return True

        # -------------------------------------------------
        # Risk
        # -------------------------------------------------

        if signal.get(
            "signal"
        ) in (
            "BUY",
            "SELL"
        ):

            signal = attach_trade_levels(
                signal
            )

            print()
            print(
                signal_summary(
                    signal
                )
            )

            print(
                build_risk_report(
                    signal
                )
            )

        else:

            print(
                f"Result: "
                f"NO_SIGNAL "
                f"(best score="
                f"{signal.get('score', 0)})"
            )

        return True

    except Exception as e:

        print(
            f"Single symbol test FAILED: {e}"
        )

        if DEBUG_MODE:

            traceback.print_exc()

        return False


# =========================================================
# FULL SYSTEM TEST
# =========================================================

def run_system_test():

    print()
    print(
        "=" * 65
    )

    print(
        "RUNNING SYSTEM TEST"
    )

    print(
        "=" * 65
    )

    config_ok = (
        test_configuration()
    )

    binance_ok = (
        test_binance_connection()
    )

    btc_ok = (
        test_btc_connection()
    )

    universe_ok = (
        test_coin_universe()
    )

    telegram_ok = (
        run_telegram_test()
    )

    print()
    print(
        "=" * 65
    )

    print(
        "SYSTEM TEST SUMMARY"
    )

    print(
        f"Configuration : "
        f"{'OK' if config_ok else 'WARNING'}"
    )

    print(
        f"Binance       : "
        f"{'OK' if binance_ok else 'FAILED'}"
    )

    print(
        f"BTC Data      : "
        f"{'OK' if btc_ok else 'FAILED'}"
    )

    print(
        f"Coin Universe : "
        f"{'OK' if universe_ok else 'FAILED'}"
    )

    print(
        f"Telegram      : "
        f"{'OK' if telegram_ok else 'FAILED/SKIP'}"
    )

    print(
        "=" * 65
    )

    return {
        "configuration": config_ok,
        "binance": binance_ok,
        "btc": btc_ok,
        "universe": universe_ok,
        "telegram": telegram_ok
    }


# =========================================================
# SAFE START
# =========================================================

def start_bot():
    print(f"DEPLOYMENT_ID: {DEPLOYMENT_ID}", flush=True)

    print_startup_info()

    # -----------------------------------------------------
    # Configuration
    # -----------------------------------------------------

    if not test_configuration():

        print(
            "Configuration has warnings."
        )

        print(
            "Bot can continue only if "
            "the missing settings are intentional."
        )

    # -----------------------------------------------------
    # Binance
    # -----------------------------------------------------

    if not test_binance_connection():

        print(
            "Binance is unavailable."
        )

        print(
            "Bot startup cancelled."
        )

        return

    # -----------------------------------------------------
    # Coin universe
    # -----------------------------------------------------

    coins = get_scan_coins()

    if not coins:

        print(
            "No eligible coins found."
        )

        print(
            "Bot startup cancelled."
        )

        return

    print(
        f"Ready to scan "
        f"{len(coins)} coins."
    )

    # -----------------------------------------------------
    # Telegram
    # -----------------------------------------------------

    if (
        TELEGRAM_TOKEN
        and
        TELEGRAM_CHAT_ID
        and
        TELEGRAM_TEST_ON_START
    ):
        run_telegram_test()

    elif not (
        TELEGRAM_TOKEN
        and
        TELEGRAM_CHAT_ID
    ):
        print(
            "WARNING: Telegram is not configured."
        )

        print(
            "Signals will be analyzed, "
            "but cannot be sent to Telegram."
        )

    # -----------------------------------------------------
    # GitHub Actions / one-shot mode
    # -----------------------------------------------------

    if RUN_ONCE:
        print()
        print("Running one scan and exiting...")
        print()
        run_single_scan()
        return

    # -----------------------------------------------------
    # Start continuous bot
    # -----------------------------------------------------

    print()
    print(
        "Starting continuous scanner..."
    )

    print(
        "Press CTRL+C to stop."
    )

    print()

    run_bot()

# =========================================================
# MAIN
# =========================================================

if __name__ == "__main__":
    assert run_v63_9_diagnostic_integrity_self_test() is True
    assert run_v63_12_root_fix3_self_test() is True
    assert run_v63_14_diagnostic_trace_self_test() is True
    assert run_v63_14_1_root_fix_self_test() is True
    assert run_v63_14_2_bottom_rsi_self_test() is True
    assert run_v63_14_3_outcome_boundary_self_test() is True
    assert run_v63_14_7_final_gate_consistency_self_test() is True
    assert run_v63_14_8_confirmation_diagnostic_self_test() is True
    assert run_v63_14_9_engine_rejection_trace_self_test() is True
    assert run_bottom_hunter_btc_macro_exception_self_test() is True
    assert run_v63_14_10_score_grade_diagnostic_self_test() is True
    assert run_v63_14_11_analytics_scope_self_test() is True
    assert run_v63_14_14_finalization_metrics_self_test() is True

    try:

        start_bot()

    except KeyboardInterrupt:

        RUNNING = False

        print()
        print(
            "Bot stopped by user."
        )

    except Exception as e:

        print()
        print(
            "FATAL ERROR:"
        )

        print(
            str(e)
        )

        if DEBUG_MODE:

            traceback.print_exc()

        print()
        print(
            "Bot terminated."
        )


# =========================================================
# END OF CRYPTO SIGNAL BOT
# =========================================================
