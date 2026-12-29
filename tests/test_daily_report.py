import copy
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from cryptography.fernet import Fernet
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from ai_providers import AIProviderConfig, ProviderCircuitOpen, load_ai_config
from scripts.validate_public_portfolio import validate as validate_public_portfolio
from daily_report import (
    AI_ANALYSIS_PROMPT_VERSION,
    ATR_MULTIPLIER,
    ATR_WINDOW,
    BUY_THE_DIP_SCORE_THRESHOLD,
    CONFIDENCE_HIGH_SESSIONS,
    CONFIDENCE_MEDIUM_SESSIONS,
    FLOOR_PRICE_CONFIG,
    PEAK_WINDOW,
    REWARD_RISK_RATIO,
    Company,
    COMPANIES,
    Headline,
    DashboardCharts,
    FinancialNewsItem,
    GlobalMarketNews,
    MACRO_FEEDS,
    MAX_MARKET_RADAR_ITEMS,
    MAX_HEADLINES,
    MAX_GEMINI_NEWS_ITEMS,
    MarketEvent,
    MARKET_BENCHMARKS,
    PortfolioAnalysis,
    PortfolioActivity,
    PortfolioAsset,
    PortfolioPosition,
    PortfolioTransaction,
    PORTFOLIO_PERIODS,
    Quote,
    RiskZones,
    StockReport,
    TIMEZONE,
    AI_EXCLUDED_PORTFOLIO_TICKERS,
    _last_good_analysis_for_dashboard,
    _latest_gemini_target,
    _mentions_ai_excluded_position,
    _model_pool_allows_fallback,
    _next_gemini_target,
    _market_session_series,
    _parse_azvalor_nav_xml,
    _portfolio_calendar_returns,
    _read_gemini_cache,
    _write_gemini_cache,
    _write_gemini_failure_cache,
    calculate_portfolio_risk_metrics,
    calculate_rsi14,
    buy_the_dip_candidates,
    collect_fund_lookthrough,
    enrich_inputs,
    extra_quote_fields,
    _analysis_section,
    _apply_payload_profile,
    _cache_telegram_message_ids,
    _format_telegram_analysis,
    _risk_no_data_reason,
    _alerts_today_for_market_data,
    _previous_analysis_memory,
    _analysis_inputs,
    PROMPT_TEMPLATE,
    collect_recent_portfolio_news,
    _telegram_clean_text,
    _telegram_bullets,
    _next_plan_window,
    limit_floor_manual_shots,
    _reduce_analysis_context,
    _triage_portfolio_events,
    _has_urgent_portfolio_trigger,
    _gemini_request_warning,
    _telegram_message_chunks,
    _telegram_html_chunks,
    _telegram_html_is_balanced,
    _replace_tickers_with_names,
    _measure_hydrogen_prompt_tokens,
    analyze_portfolio,
    build_analysis_prompt,
    build_market_data,
    build_floor_statuses,
    build_request_body,
    classify_peg,
    classify_sentiment,
    collect_market_events,
    collect_market_radar,
    collect_financial_news,
    get_previous_fx_rate,
    collect_chart_data,
    calculate_risk_zones,
    external_ideas_html,
    executive_summary,
    fundamental_valuation,
    evaluate_floor_status,
    enrich_reports_with_rsi14,
    parse_external_ideas,
    post_gemini,
    send_telegram_alert,
    score_buy_the_dip,
    fetch_portfolio,
    fetch_headlines,
    fetch_financial_news,
    _fetch_macro_feed,
    fetch_quote,
    fetch_vix_data,
    gemini_endpoint,
    _uses_interactions_api,
    _gemini_synthesis_candidates,
    load_portfolio_transactions,
    load_portfolio_activity,
    portfolio_assets_from_transactions,
    portfolio_transactions_from_activity,
    portfolio_history_from_transactions,
    _portfolio_transaction_chart_data,
    _portfolio_position_activity_details,
    portfolio_rotation_signal,
    portfolio_sell_signals,
    public_market_data,
    _consume_fifo_lots,
    collect_web_verification,
    collect_reports,
    render_dashboard,
    translate_headline,
    fetch_ls_intraday_and_quote,
    is_ls_market_open,
    ls_market_holidays,
    LS_INSTRUMENTS_BY_TICKER,
    main,
)


class SentimentTests(unittest.TestCase):
    def setUp(self):
        provider_config_patcher = patch(
            "daily_report.AI_PROVIDER_CONFIG",
            AIProviderConfig(
                provider_order=(
                    "gemini",
                    "gemini_fallback",
                    "gemini_flash_lite",
                ),
                max_retries=0,
                circuit_failure_threshold=50,
            ),
        )
        provider_config_patcher.start()
        self.addCleanup(provider_config_patcher.stop)
        token_count_patcher = patch(
            "daily_report.count_gemini_tokens",
            return_value=0,
        )
        token_count_patcher.start()
        self.addCleanup(token_count_patcher.stop)
        recent_news_patcher = patch(
            "daily_report.collect_recent_portfolio_news",
            return_value=[],
        )
        self.collect_recent_news_mock = recent_news_patcher.start()
        self.addCleanup(recent_news_patcher.stop)
        news_patcher = patch("daily_report.collect_financial_news", return_value=[])
        self.collect_news_mock = news_patcher.start()
        self.addCleanup(news_patcher.stop)
        web_verification_patcher = patch(
            "daily_report.collect_web_verification",
            return_value={
                "method": "test; sin Grounding",
                "status": "collected",
                "companies": [],
            },
        )
        self.collect_web_verification_mock = web_verification_patcher.start()
        self.addCleanup(web_verification_patcher.stop)
        radar_patcher = patch("daily_report.collect_market_radar", return_value=[])
        self.collect_radar_mock = radar_patcher.start()
        self.addCleanup(radar_patcher.stop)
        vix_patcher = patch(
            "daily_report.fetch_vix_data",
            return_value={"price": None, "change_pct": None},
        )
        self.fetch_vix_mock = vix_patcher.start()
        self.addCleanup(vix_patcher.stop)

    def test_sentiment_thresholds_and_missing_data(self):
        self.assertEqual(
            classify_sentiment(0.2),
            ("Tono textual positivo", "bullish"),
        )
        self.assertEqual(
            classify_sentiment(-0.2),
            ("Tono textual negativo", "bearish"),
        )
        self.assertEqual(classify_sentiment(0), ("Tono textual neutro", "neutral"))
        self.assertEqual(classify_sentiment(None), ("Sin datos", "neutral"))

    @patch("daily_report.feedparser.parse")
    @patch("daily_report.requests.get")
    def test_fetch_headlines_keeps_only_report_date(
        self, get_mock, parse_mock
    ):
        get_mock.return_value = SimpleNamespace(
            content=b"<rss/>",
            raise_for_status=lambda: None,
        )
        parse_mock.return_value = SimpleNamespace(
            bozo=False,
            entries=[
                SimpleNamespace(
                    title="Company reports strong growth",
                    link="https://example.com/today",
                    source={"title": "Example News"},
                    published_parsed=(2026, 9, 28, 13, 30, 0, 0, 0, 0),
                ),
                SimpleNamespace(
                    title="Old headline",
                    link="https://example.com/yesterday",
                    source={"title": "Example News"},
                    published_parsed=(2026, 9, 27, 13, 30, 0, 0, 0, 0),
                ),
                SimpleNamespace(
                    title="Unsafe headline",
                    link="javascript:alert(1)",
                    source={"title": "Example News"},
                    published_parsed=(2026, 9, 28, 13, 30, 0, 0, 0, 0),
                ),
            ],
        )
        headlines, warning = fetch_headlines(
            Company("Example Co", "EX"),
            date(2026, 9, 28),
            SentimentIntensityAnalyzer(),
        )

        self.assertIsNone(warning)
        self.assertEqual(len(headlines), 1)
        self.assertEqual(headlines[0].source, "Example News")
        self.assertGreater(headlines[0].sentiment, 0)
        self.assertIn("after%3A2026-09-27", get_mock.call_args.args[0])

    @patch("daily_report._ls_session")
    def test_fetch_ls_intraday_quote_uses_today_mid_and_previous_close(
        self, session_mock
    ):
        now = datetime(2026, 11, 3, 10, 15, tzinfo=TIMEZONE)

        def epoch(hour, minute):
            return int(
                datetime(
                    2026,
                    11,
                    3,
                    hour,
                    minute,
                    tzinfo=timezone.utc,
                ).timestamp()
                * 1000
            )

        response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "info": {
                    "plotlines": [
                        {"id": "previousDay", "label": "Vortag 100,000", "value": 100}
                    ]
                },
                "series": {
                    "intraday": {
                        "data": [
                            [epoch(7, 29), 99],
                            [epoch(7, 30), 101],
                            [epoch(10, 10), 110],
                            [epoch(10, 30), 111],
                            [epoch(23, 1), 112],
                        ]
                    }
                },
            },
        )
        session_mock.return_value.get.return_value = response

        quote = fetch_ls_intraday_and_quote(1234, now)

        self.assertIsNotNone(quote)
        self.assertEqual(quote.currency, "EUR")
        self.assertEqual(quote.current_price_eur, 110)
        self.assertEqual(quote.previous_close_eur, 100)
        self.assertEqual(quote.daily_change_abs_eur, 10)
        self.assertAlmostEqual(quote.daily_change_pct, 10)
        self.assertEqual(quote.market_date, date(2026, 11, 3))
        self.assertEqual(len(quote.intraday_series), 2)
        self.assertEqual(
            quote.intraday_series[-1][0],
            datetime(2026, 11, 3, 10, 10, tzinfo=TIMEZONE),
        )
        session_mock.return_value.get.assert_called_once_with(
            "https://www.ls-tc.de/_rpc/json/instrument/chart/dataForInstrument",
            params={
                "instrumentId": 1234,
                "marketId": 1,
                "quotetype": "mid",
                "series": "intraday",
                "localeId": 2,
            },
            timeout=(4, 10),
        )

    @patch("daily_report._ls_session")
    def test_fetch_ls_intraday_quote_uses_berlin_wall_time_and_clock_tolerance(
        self, session_mock
    ):
        now = datetime(2026, 11, 3, 10, 15, tzinfo=TIMEZONE)

        def wall_clock_epoch(hour, minute):
            return int(
                datetime(
                    2026,
                    11,
                    3,
                    hour,
                    minute,
                    tzinfo=timezone.utc,
                ).timestamp()
                * 1000
            )

        response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "info": {
                    "plotlines": [
                        {"id": "previousDay", "label": "Vortag 100,000", "value": 100}
                    ]
                },
                "series": {
                    "intraday": {
                        "data": [
                            [wall_clock_epoch(7, 30), 101],
                            [wall_clock_epoch(9, 50), 110],
                            [wall_clock_epoch(10, 14), 111],
                            [wall_clock_epoch(10, 17), 112],
                            [wall_clock_epoch(10, 18), 113],
                        ]
                    }
                },
            },
        )
        session_mock.return_value.get.return_value = response

        quote = fetch_ls_intraday_and_quote(4796122, now)

        self.assertIsNotNone(quote)
        self.assertEqual(quote.current_price_eur, 112)
        self.assertEqual(
            quote.intraday_series[-1][0],
            datetime(2026, 11, 3, 10, 17, tzinfo=TIMEZONE),
        )
        self.assertEqual(
            [timestamp.hour for timestamp, _price in quote.intraday_series],
            [7, 9, 10, 10],
        )

    @patch("daily_report.fetch_ls_intraday_and_quote", return_value=None)
    @patch("daily_report.yf.Ticker")
    def test_fetch_quote_falls_back_to_yfinance_when_ls_unavailable(
        self, ticker_mock, ls_quote_mock
    ):
        now = datetime.now(TIMEZONE)
        history = pd.DataFrame(
            {"Close": [90.0, 100.0]},
            index=pd.DatetimeIndex(
                [now - timedelta(days=1), now],
                name="Datetime",
            ),
        )
        ticker_mock.return_value.get_info.return_value = {
            "currency": "EUR",
            "previousClose": 90.0,
            "pegRatio": 1.2,
        }
        ticker_mock.return_value.history.return_value = history

        quote = fetch_quote(Company("Example Co", "EX", ls_id=9876))

        self.assertEqual(quote.current_price_eur, 100)
        self.assertEqual(quote.previous_close_eur, 90)
        self.assertEqual(quote.price_ticker, "EX")
        ls_quote_mock.assert_called_once_with(9876, unittest.mock.ANY)

    def test_fetch_quote_uses_ls_price_with_yfinance_fundamentals(self):
        now = datetime.now(TIMEZONE)
        history = pd.DataFrame(
            {"Close": [100.0]},
            index=pd.DatetimeIndex([now]),
        )
        ls_quote = Quote(
            current_price_native=110.0,
            previous_close=100.0,
            current_price_eur=110.0,
            previous_close_eur=100.0,
            daily_change_pct=10.0,
            market_date=now.date(),
            market_timezone=TIMEZONE.key,
            daily_change_abs_eur=10.0,
            currency="EUR",
            intraday_series=[(now, 110.0)],
        )

        def ticker_factory(symbol):
            if symbol == "EUR.SG":
                return SimpleNamespace(
                    get_info=lambda: {"currency": "EUR"},
                    history=lambda **_kwargs: history,
                )
            return SimpleNamespace(
                get_info=lambda: {
                    "currency": "USD",
                    "pegRatio": 1.2,
                    "trailingPE": 20,
                    "recommendationKey": "buy",
                    "numberOfAnalystOpinions": 8,
                    "targetMeanPrice": 150,
                    "fiftyTwoWeekHigh": 200,
                },
                history=lambda **_kwargs: pd.DataFrame(),
            )

        with (
            patch("daily_report.fetch_ls_intraday_and_quote", return_value=ls_quote) as ls_mock,
            patch("daily_report.yf.Ticker", side_effect=ticker_factory),
            patch("daily_report.get_fx_rate", return_value=0.9),
        ):
            quote = fetch_quote(Company("Example Co", "EUR.SG", "EX", ls_id=1234))

        self.assertEqual(quote.current_price_eur, 110)
        self.assertEqual(quote.previous_close_eur, 100)
        self.assertAlmostEqual(quote.daily_change_pct, 10)
        self.assertEqual(quote.currency, "EUR")
        self.assertEqual(quote.price_ticker, "EUR.SG")
        self.assertEqual(quote.peg_ratio, 1.2)
        self.assertEqual(quote.analyst_consensus, "Compra")
        self.assertEqual(quote.target_mean_eur, 135)
        self.assertEqual(quote.extra["analyst_upside_pct"], 22.7)
        self.assertEqual(quote.intraday_series, [(now, 110)])
        ls_mock.assert_called_once_with(1234, unittest.mock.ANY)

    def test_fetch_quote_keeps_ls_price_when_yahoo_fundamentals_and_history_fail(self):
        now = datetime.now(TIMEZONE)
        ls_quote = Quote(
            current_price_native=110.0,
            previous_close=100.0,
            current_price_eur=110.0,
            previous_close_eur=100.0,
            daily_change_pct=10.0,
            market_date=now.date(),
            market_timezone=TIMEZONE.key,
            currency="EUR",
        )

        def unavailable(*_args, **_kwargs):
            raise requests.Timeout("Yahoo unavailable")

        with (
            patch("daily_report.fetch_ls_intraday_and_quote", return_value=ls_quote),
            patch(
                "daily_report.yf.Ticker",
                return_value=SimpleNamespace(
                    get_info=unavailable,
                    history=unavailable,
                ),
            ),
        ):
            quote = fetch_quote(Company("Example Co", "EUR.SG", "EX", ls_id=4321))

        self.assertEqual(quote.current_price_eur, 110)
        self.assertEqual(quote.previous_close_eur, 100)
        self.assertIn("Yahoo Finance no devolvió fundamentales", quote.warning)

    @patch("daily_report.get_fx_rate", return_value=1.0)
    @patch("daily_report.yf.Ticker")
    def test_fetch_quote_reads_peg_ratio(self, ticker_mock, _fx_mock):
        ticker_mock.return_value.get_info.return_value = {
            "currency": "USD",
            "pegRatio": 1.15,
            "forwardPE": 22.0,
            "trailingPE": 28.5,
            "regularMarketTime": datetime(
                2026, 10, 9, 15, 30, tzinfo=timezone.utc
            ).timestamp(),
            "exchangeTimezoneName": "America/New_York",
        }

        quote = fetch_quote(Company("Example Co", "EX"))

        self.assertEqual(quote.peg_ratio, 1.15)
        self.assertEqual(quote.forward_pe, 22.0)
        self.assertEqual(quote.pe_ratio, 28.5)
        self.assertEqual(quote.market_date, date(2026, 10, 9))
        self.assertEqual(quote.market_timezone, "America/New_York")
        self.assertIsNone(quote.warning)

    @patch("daily_report.get_fx_rate", return_value=1.0)
    @patch("daily_report.yf.Ticker")
    def test_fetch_quote_falls_back_to_trailing_peg_ratio(self, ticker_mock, _fx_mock):
        ticker_mock.return_value.get_info.return_value = {
            "currency": "USD",
            "pegRatio": None,
            "trailingPegRatio": 2.4,
        }

        quote = fetch_quote(Company("Example Co", "EX"))

        self.assertEqual(quote.peg_ratio, 2.4)

    @patch("daily_report.get_previous_fx_rate", return_value=0.88)
    @patch("daily_report.get_fx_rate", return_value=0.9)
    @patch("daily_report.yf.Ticker")
    def test_fetch_quote_converts_live_price_and_previous_close_to_eur(
        self, ticker_mock, _fx_mock, _previous_fx_mock
    ):
        ticker_mock.return_value.get_info.return_value = {
            "currency": "USD",
            "regularMarketTime": datetime(
                2026, 10, 9, 15, 30, tzinfo=timezone.utc
            ).timestamp(),
            "exchangeTimezoneName": "America/New_York",
        }
        ticker_mock.return_value.history.return_value = pd.DataFrame(
            {"Close": [100.0, 110.0]},
            index=pd.date_range(
                "2026-10-08 16:00",
                periods=2,
                freq="D",
                tz="America/New_York",
            ),
        )

        quote = fetch_quote(Company("Example Co", "EX"))

        self.assertEqual(quote.currency, "USD")
        self.assertEqual(quote.price_ticker, "EX")
        self.assertAlmostEqual(quote.current_price_eur, 99.0)
        self.assertAlmostEqual(quote.previous_close_eur, 88.0)
        self.assertAlmostEqual(quote.daily_change_abs_eur, 11.0)
        self.assertAlmostEqual(quote.daily_change_pct, 12.5)

    @patch("daily_report.yf.Ticker")
    def test_previous_fx_rate_uses_the_most_recent_prior_daily_close(self, ticker_mock):
        history = pd.DataFrame(
            {"Close": [0.91, 0.92]},
            index=pd.DatetimeIndex(
                ["2030-01-01", "2030-01-02"],
                tz="UTC",
            ),
        )
        ticker_mock.return_value.history.return_value = history

        rate = get_previous_fx_rate(
            "USD",
            datetime(2030, 1, 2, 12, 0, tzinfo=timezone.utc),
        )

        self.assertEqual(rate, 0.91)
        ticker_mock.assert_called_once_with("USDEUR=X")

    @patch("daily_report.get_previous_fx_rate", return_value=0.88)
    @patch("daily_report.get_fx_rate", return_value=0.9)
    @patch("daily_report.yf.Ticker")
    def test_fetch_quote_falls_back_to_primary_ticker_without_eur_price(
        self, ticker_mock, _fx_mock, _previous_fx_mock
    ):
        now = datetime.now(TIMEZONE)
        history = pd.DataFrame(
            {"Close": [100.0, 110.0]},
            index=pd.date_range(
                now.date() - timedelta(days=1),
                periods=2,
                freq="D",
                tz="America/New_York",
            ),
        )

        def ticker_factory(symbol):
            if symbol == "EUR.SG":
                return SimpleNamespace(
                    get_info=lambda: {"currency": "EUR"},
                    history=lambda **_kwargs: pd.DataFrame(),
                )
            return SimpleNamespace(
                get_info=lambda: {
                    "currency": "USD",
                    "pegRatio": 1.2,
                    "trailingPE": 15,
                    "recommendationKey": "buy",
                    "numberOfAnalystOpinions": 10,
                    "targetMeanPrice": 120,
                    "sector": "Technology",
                },
                history=lambda **_kwargs: history,
            )

        ticker_mock.side_effect = ticker_factory

        quote = fetch_quote(Company("Example Co", "EUR.SG", "EX"))

        self.assertEqual(quote.price_ticker, "EX")
        self.assertEqual(quote.currency, "USD")
        self.assertAlmostEqual(quote.current_price_eur, 99.0)
        self.assertAlmostEqual(quote.previous_close_eur, 88.0)
        self.assertAlmostEqual(quote.peg_ratio, 1.2)
        self.assertAlmostEqual(quote.pe_ratio, 15)
        self.assertEqual(quote.analyst_consensus, "Compra")
        self.assertEqual(quote.analyst_count, 10)
        self.assertAlmostEqual(quote.target_mean_eur, 108.0)
        self.assertEqual(quote.sector, "Technology")

    def test_fetch_quote_keeps_today_european_quote_when_primary_is_older(self):
        now = datetime(2026, 11, 2, 15, 0, tzinfo=TIMEZONE)
        local_history = pd.DataFrame(
            {"Close": [100.0]},
            index=pd.DatetimeIndex(["2026-11-02 14:00"], tz="Europe/Berlin"),
        )
        primary_history = pd.DataFrame(
            {"Close": [110.0]},
            index=pd.DatetimeIndex(["2026-11-01 16:00"], tz="America/New_York"),
        )

        def ticker_factory(symbol):
            history = local_history if symbol == "EUR.SG" else primary_history
            info = {"currency": "EUR" if symbol == "EUR.SG" else "USD"}
            return SimpleNamespace(
                get_info=lambda: info,
                history=lambda **_kwargs: history,
            )

        with (
            patch("daily_report.datetime") as datetime_mock,
            patch("daily_report.yf.Ticker", side_effect=ticker_factory),
            patch(
                "daily_report._intraday_quote_is_stale",
                side_effect=lambda history, _now: history is local_history
                or history is primary_history,
            ),
        ):
            datetime_mock.now.return_value = now
            quote = fetch_quote(Company("Example Co", "EUR.SG", "EX"))

        self.assertEqual(quote.price_ticker, "EUR.SG")
        self.assertEqual(quote.current_price_eur, 100.0)

    @patch("daily_report.get_previous_fx_rate", return_value=0.88)
    @patch("daily_report.get_fx_rate", return_value=0.9)
    def test_fetch_quote_uses_newer_same_day_primary_quote(
        self, _fx_mock, _previous_fx_mock
    ):
        now = datetime(2026, 11, 2, 15, 35, tzinfo=TIMEZONE)
        local_history = pd.DataFrame(
            {"Close": [100.0]},
            index=pd.DatetimeIndex(["2026-11-02 14:00"], tz="Europe/Berlin"),
        )
        primary_history = pd.DataFrame(
            {"Close": [100.0, 110.0]},
            index=pd.DatetimeIndex(
                ["2026-11-01 16:00", "2026-11-02 09:30"],
                tz="America/New_York",
            ),
        )

        def ticker_factory(symbol):
            history = local_history if symbol == "EUR.SG" else primary_history
            info = {"currency": "EUR" if symbol == "EUR.SG" else "USD"}
            return SimpleNamespace(
                get_info=lambda: info,
                history=lambda **_kwargs: history,
            )

        with (
            patch("daily_report.datetime") as datetime_mock,
            patch("daily_report.yf.Ticker", side_effect=ticker_factory),
            patch(
                "daily_report._intraday_quote_is_stale",
                side_effect=lambda history, _now: history is local_history
                or history is primary_history,
            ),
        ):
            datetime_mock.now.return_value = now
            quote = fetch_quote(Company("Example Co", "EUR.SG", "EX"))

        self.assertEqual(quote.price_ticker, "EX")
        self.assertEqual(quote.current_price_eur, 99.0)
        self.assertAlmostEqual(quote.previous_close_eur, 88.0)

    @patch("daily_report.yf.Ticker")
    def test_primary_fundamentals_failure_preserves_european_fundamentals(
        self, ticker_mock
    ):
        def unavailable_info():
            raise requests.Timeout("Yahoo temporarily unavailable")

        def ticker_factory(symbol):
            if symbol == "EUR.SG":
                return SimpleNamespace(
                    get_info=lambda: {
                        "currency": "EUR",
                        "pegRatio": 2.1,
                        "trailingPE": 30,
                        "recommendationKey": "buy",
                        "numberOfAnalystOpinions": 4,
                        "sector": "Technology",
                    },
                    history=lambda **_kwargs: pd.DataFrame(),
                )
            return SimpleNamespace(
                get_info=unavailable_info,
                history=lambda **_kwargs: pd.DataFrame(),
            )

        ticker_mock.side_effect = ticker_factory

        quote = fetch_quote(Company("Example Co", "EUR.SG", "EX"))

        self.assertEqual(quote.price_ticker, "EUR.SG")
        self.assertEqual(quote.peg_ratio, 2.1)
        self.assertEqual(quote.pe_ratio, 30)
        self.assertEqual(quote.analyst_consensus, "Compra")
        self.assertEqual(quote.analyst_count, 4)
        self.assertEqual(quote.sector, "Technology")

    @patch("daily_report.yf.Ticker")
    def test_fetch_quote_turns_json_decode_error_into_quote_warning(self, ticker_mock):
        ticker_mock.return_value.get_info.side_effect = json.JSONDecodeError(
            "Invalid JSON", "{", 1
        )

        quote = fetch_quote(Company("Invalid ticker", "INVALID"))

        self.assertIn("JSONDecodeError", quote.warning)
        self.assertIn("Yahoo Finance", quote.warning)

    def test_extra_quote_fields_calculates_analyst_target_upside(self):
        extra = extra_quote_fields(
            {
                "currentPrice": 80,
                "targetMeanPrice": 100,
                "fiftyTwoWeekHigh": 120,
            },
            datetime(2026, 11, 2, tzinfo=TIMEZONE),
        )

        self.assertEqual(extra["analyst_upside_pct"], 25)
        self.assertEqual(extra["pct_from_52w_high"], -33.3)

    @patch("daily_report.get_fx_rate", return_value=0.9)
    @patch("daily_report.yf.Ticker")
    def test_fetch_quote_recalculates_analyst_and_reference_metrics_from_live_price(
        self, ticker_mock, _fx_mock
    ):
        now = datetime.now(TIMEZONE)
        local_info = {
            "currency": "EUR",
            "currentPrice": 90.0,
            "fiftyTwoWeekHigh": 120.0,
            "fiftyTwoWeekLow": 80.0,
            "fiftyDayAverage": 80.0,
            "twoHundredDayAverage": 110.0,
        }
        primary_info = {
            "currency": "USD",
            "currentPrice": 100.0,
            "targetMeanPrice": 120.0,
            "fiftyDayAverage": 100.0,
            "twoHundredDayAverage": 150.0,
            "allTimeHigh": 200.0,
        }
        local_history = pd.DataFrame(
            {"Close": [110.0]},
            index=pd.DatetimeIndex([now - timedelta(minutes=5)]),
        )

        def ticker_factory(symbol):
            if symbol == "EUR.SG":
                return SimpleNamespace(
                    get_info=lambda: local_info,
                    history=lambda **_kwargs: local_history,
                )
            return SimpleNamespace(
                get_info=lambda: primary_info,
                history=lambda **_kwargs: pd.DataFrame(),
            )

        ticker_mock.side_effect = ticker_factory

        quote = fetch_quote(Company("Example Co", "EUR.SG", "EX"))

        self.assertAlmostEqual(quote.current_price_eur, 110.0)
        self.assertAlmostEqual(quote.target_mean_eur, 108.0)
        self.assertAlmostEqual(quote.extra["analyst_upside_pct"], -1.8)
        self.assertAlmostEqual(quote.extra["pct_from_52w_high"], -8.3333)
        self.assertAlmostEqual(quote.extra["pct_above_52w_low"], 37.5)
        self.assertAlmostEqual(quote.extra["pct_vs_sma50"], 22.2222)
        self.assertAlmostEqual(quote.extra["pct_vs_sma200"], -18.5185)
        self.assertAlmostEqual(quote.extra["sma200_eur"], 135.0)
        self.assertAlmostEqual(quote.extra["all_time_high_eur"], 180.0)
        self.assertAlmostEqual(quote.extra["pct_from_all_time_high"], -38.8889)

    @patch("daily_report.get_previous_fx_rate", return_value=0.0006)
    @patch("daily_report.get_fx_rate", return_value=0.0007)
    @patch("daily_report.yf.Ticker")
    def test_primary_quote_fallback_preserves_gdr_unit_ratio(
        self,
        ticker_mock,
        _fx_mock,
        _previous_fx_mock,
    ):
        def ticker_factory(symbol):
            if symbol == "SMSN.IL":
                info = {"currency": "USD"}
            else:
                info = {
                    "currency": "KRW",
                    "currentPrice": 1000.0,
                    "previousClose": 900.0,
                    "targetMeanPrice": 1200.0,
                    "twoHundredDayAverage": 800.0,
                }
            return SimpleNamespace(
                get_info=lambda: info,
                history=lambda **_kwargs: pd.DataFrame(),
            )

        ticker_mock.side_effect = ticker_factory

        quote = fetch_quote(
            Company(
                "Samsung (GDR)",
                "SMSN.IL",
                "005930.KS",
                primary_quote_multiplier=25.0,
            )
        )

        self.assertEqual(quote.price_ticker, "005930.KS")
        self.assertAlmostEqual(quote.current_price_eur, 17.5)
        self.assertAlmostEqual(quote.previous_close_eur, 13.5)
        self.assertAlmostEqual(quote.target_mean_eur, 21.0)
        self.assertAlmostEqual(quote.extra["sma200_eur"], 14.0)

    def test_rsi14_calculates_and_handles_insufficient_history(self):
        increasing = pd.Series(range(1, 21), dtype="float64")

        self.assertEqual(calculate_rsi14(increasing), 100.0)
        self.assertIsNone(calculate_rsi14(pd.Series([1.0] * 14)))

    def test_fundamental_valuation_matrix_and_forward_pe_priority(self):
        cases = [
            (10, 0.8, "ideal_bargain", "La Ganga Ideal", "Múltiplos bajos según esta matriz orientativa."),
            (25, 0.8, "growth_at_fair_price", "Crecimiento a Buen Precio", "PEG bajo según esta matriz; valida el crecimiento."),
            (16, 1.2, "fair_value", "Valoración Justa", "Múltiplos intermedios según esta matriz orientativa."),
            (10, 2, "value_trap", "Trampa de Valor", "PER bajo y PEG alto; puede reflejar un ciclo adverso."),
            (25, 2, "overvalued", "Sobrevaloración Clara", "PER y PEG altos según esta matriz orientativa."),
            (45, 3, "bubble", "Burbuja / Euforia", "Múltiplos muy altos; las expectativas parecen exigentes."),
            (16, 0.8, "mixed", "Valoración Mixta", "Señales mixtas; requiere comparación sectorial."),
            (25, 1.2, "mixed", "Valoración Mixta", "Señales mixtas; requiere comparación sectorial."),
        ]
        for pe, peg, category, combination, verdict in cases:
            with self.subTest(pe=pe, peg=peg):
                result = fundamental_valuation(
                    Quote(pe_ratio=pe, peg_ratio=peg, sector="Technology")
                )
                self.assertEqual(result["valuation_category"], category)
                self.assertEqual(result["valuation_combination"], combination)
                self.assertEqual(result["valuation_verdict"], verdict)
                self.assertIn("Technology", result["valuation_interpretation"])
                self.assertIn(
                    "sin ajuste sectorial ni cíclico",
                    result["valuation_interpretation"],
                )

        forward = fundamental_valuation(
            Quote(forward_pe=10, pe_ratio=45, peg_ratio=0.8)
        )
        self.assertEqual(forward["valuation_category"], "ideal_bargain")
        self.assertEqual(forward["valuation_per"], 10)
        self.assertEqual(forward["valuation_per_type"], "Forward PE")
        trailing = fundamental_valuation(
            Quote(forward_pe=0, pe_ratio=10, peg_ratio=0.8)
        )
        self.assertEqual(trailing["valuation_per_type"], "PER (TTM)")
        self.assertEqual(trailing["valuation_per"], 10)
        self.assertEqual(
            fundamental_valuation(
                Quote(pe_ratio=10, peg_ratio=0.8, extra={"quote_type": "ETF"})
            )["valuation_category"],
            "insufficient_data",
        )
        self.assertEqual(
            fundamental_valuation(Quote(pe_ratio=10, peg_ratio=None))[
                "valuation_combination"
            ],
            "Sin datos suficientes",
        )

    def test_fundamental_valuation_is_exposed_to_analysis_prompt_and_card(self):
        report = StockReport(
            Company("Example", "EX"),
            quote=Quote(
                forward_pe=18,
                pe_ratio=25,
                peg_ratio=1.2,
                sector="Software",
                extra={
                    "sma200_eur": 95.65,
                    "pct_vs_sma200": 15.0,
                },
            ),
        )
        position = PortfolioPosition(
            PortfolioAsset("Example", "EX", 1, 100, "EUR"),
            prices_eur={"Hoy": 110},
            current_value_eur=110,
        )
        inputs = _analysis_inputs([report], [position])

        for section in ("portfolio", "watchlist"):
            item = inputs[section][0]
            self.assertEqual(item["forward_pe"], 18)
            self.assertEqual(item["valuation_per_type"], "Forward PE")
            self.assertEqual(item["valuation_combination"], "Valoración Justa")
            self.assertEqual(
                item["valuation_verdict"],
                "Múltiplos intermedios según esta matriz orientativa.",
            )
            self.assertEqual(item["sma200_eur"], 95.65)
            self.assertEqual(item["pct_vs_sma200"], 15.0)
        prompt = build_analysis_prompt(
            inputs,
            datetime(2026, 11, 10, 12, 0, tzinfo=TIMEZONE),
        )
        self.assertIn("beneficios TTM atípicos", prompt)
        self.assertIn("empresas del mismo sector", prompt)
        self.assertIn('"forward_pe": 18', prompt)
        self.assertIn('"sma200_eur": 95.65', prompt)
        self.assertIn('"pct_vs_sma200": 15.0', prompt)
        self.assertIn('"valuation_combination": "Valoración Justa"', prompt)

        html = render_dashboard(
            [report],
            generated_at=datetime(2026, 11, 10, 12, 0, tzinfo=TIMEZONE),
        )
        self.assertIn("Forward PE", html)
        self.assertIn("Media 200 sesiones (SMA200)", html)
        self.assertIn('data-sma200-eur="95.6500"', html)
        self.assertIn("+15.00%", html)
        self.assertIn("PER (TTM)", html)
        self.assertIn("Diagnóstico PER + PEG", html)
        self.assertIn("Múltiplos intermedios según esta matriz orientativa.", html)
        self.assertIn("Interpretación y sector", html)
        self.assertIn('id="valuation-filter"', html)
        self.assertIn('data-valuation-category="fair_value"', html)
        self.assertIn("valuation: document.getElementById('valuation-filter')", html)
        self.assertIn("card.dataset.valuationCategory", html)

    def test_floor_configuration_has_expected_assets_and_aliases(self):
        self.assertEqual(
            set(FLOOR_PRICE_CONFIG),
            {
                "AAPL",
                "META",
                "MSFT",
                "GOOGL",
                "AMZN",
                "IDR.MC",
                "TSM",
                "VRT",
                "ASML",
                "UBER",
                "GEV",
                "VST",
                "AVGO",
                "RKLB",
                "MU",
                "MOD",
                "NVDA",
            },
        )
        self.assertEqual(
            evaluate_floor_status(
                "NVD.SG",
                100,
                now=datetime(2026, 10, 10, 12, 0, tzinfo=TIMEZONE),
            )["ticker"],
            "NVDA",
        )
        self.assertEqual(
            evaluate_floor_status(
                "IDA.SG",
                60,
                now=datetime(2026, 10, 10, 12, 0, tzinfo=TIMEZONE),
            )["ticker"],
            "IDR.MC",
        )

    def test_floor_engine_limits_manual_shot_to_deepest_discount_per_fortnight(self):
        statuses = {
            "NVDA": {
                "action_code": "manual_shot",
                "extreme_distance_pct": -12,
            },
            "ASML": {
                "action_code": "manual_shot",
                "extreme_distance_pct": -8,
            },
        }

        limit_floor_manual_shots(statuses)

        self.assertEqual(statuses["NVDA"]["action_code"], "manual_shot")
        self.assertEqual(statuses["ASML"]["action_code"], "manual_limit")
        self.assertIn("NVDA", statuses["ASML"]["action"])

    def test_floor_technical_anchors_fx_threshold_and_cost_limit(self):
        now = datetime(2026, 10, 10, 12, 0, tzinfo=TIMEZONE)
        quote = Quote(
            currency="USD",
            extra={
                "pct_vs_sma200": -20,
                "pct_from_52w_high": -10,
                "rsi14": 29,
            },
        )
        status = evaluate_floor_status(
            "APC.SG",
            100,
            quote,
            now=now,
            eurusd=1.2,
        )
        self.assertAlmostEqual(status["technical_components_eur"]["sma200"], 125)
        self.assertAlmostEqual(
            status["technical_anchor_eur"],
            min(125, (100 / 0.9) * 0.85),
        )
        self.assertTrue(status["fx_adjustment_applied"])
        self.assertAlmostEqual(
            status["configured_plan_floor_eur"],
            280 * 1.1057 / 1.2,
        )

        no_fx_change = evaluate_floor_status(
            "APC.SG",
            500,
            now=now,
            eurusd=1.12,
        )
        self.assertFalse(no_fx_change["fx_adjustment_applied"])
        self.assertEqual(no_fx_change["configured_plan_floor_eur"], 280)

        position = PortfolioPosition(
            PortfolioAsset("ASML", "ASME.SG", 1, 1000, "EUR"),
            prices_eur={"Hoy": 850},
            current_value_eur=850,
        )
        concentrated = evaluate_floor_status(
            "ASML.AS",
            850,
            Quote(extra={"rsi14": 29}),
            [position],
            now,
            market_data_current=True,
        )
        self.assertTrue(concentrated["weight_limit_applied"])
        self.assertEqual(concentrated["cost_limit_eur"], 900)
        self.assertEqual(concentrated["plan_floor_eur"], 900)
        self.assertTrue(concentrated["purchase_allowed"])
        self.assertEqual(concentrated["action_code"], "manual_shot")

    def test_floor_schedule_moves_weekend_to_monday_and_thesis_blocks_manual_buy(self):
        next_date, days = _next_plan_window(
            datetime(2025, 3, 15, 12, 0, tzinfo=TIMEZONE)
        )
        self.assertEqual(next_date, date(2025, 3, 17))
        self.assertEqual(days, 2)

        status = evaluate_floor_status(
            "NVDA",
            100,
            Quote(
                forward_pe=-1,
                extra={"rsi14": 20},
            ),
            now=datetime(2026, 10, 10, 12, 0, tzinfo=TIMEZONE),
        )
        self.assertTrue(status["thesis_alert"])
        self.assertFalse(status["purchase_allowed"])
        self.assertEqual(status["action_code"], "thesis_alert")
        self.assertIn("No comprar", status["action"])

    def test_floor_thesis_blocks_only_forward_pe_rises_above_twenty_five_percent(self):
        now = datetime(2026, 10, 10, 12, 0, tzinfo=TIMEZONE)
        at_threshold = evaluate_floor_status(
            "NVDA",
            100,
            Quote(forward_pe=25, pe_ratio=20, extra={"rsi14": 20}),
            now=now,
        )
        above_threshold = evaluate_floor_status(
            "NVDA",
            100,
            Quote(forward_pe=25.01, pe_ratio=20, extra={"rsi14": 20}),
            now=now,
        )
        value_trap = evaluate_floor_status(
            "NVDA",
            100,
            Quote(pe_ratio=10, peg_ratio=2, extra={"rsi14": 20}),
            now=now,
        )
        self.assertFalse(at_threshold["thesis_alert"])
        self.assertTrue(above_threshold["thesis_alert"])
        self.assertFalse(value_trap["thesis_alert"])

    def test_floor_ignores_outlier_technical_support_below_ten_percent_of_price(self):
        status = evaluate_floor_status(
            "NVDA",
            140,
            Quote(extra={"support_3m_eur": 1}),
            now=datetime(2026, 11, 10, 12, 0, tzinfo=TIMEZONE),
        )

        self.assertEqual(status["plan_floor_eur"], 136)
        self.assertEqual(status["extreme_floor_eur"], 126)

    @patch("daily_report.yf.download")
    def test_floor_support_uses_three_month_low_and_converts_usd_to_eur(
        self,
        download_mock,
    ):
        closes = pd.Series(range(100, 116), dtype=float)
        download_mock.return_value = pd.DataFrame(
            {
                "Close": closes,
                "Low": closes - 10,
            }
        )
        report = StockReport(
            Company("Vertiv", "VRT"),
            quote=Quote(currency="USD", fx_rate=0.8),
        )

        enrich_reports_with_rsi14([report])

        self.assertEqual(report.quote.extra["support_3m_eur"], 72)
        self.assertEqual(report.quote.extra["rsi14"], 100)

    def test_floor_status_is_exported_to_market_data_html_and_analysis_inputs(self):
        generated_at = datetime(2026, 11, 10, 12, 0, tzinfo=TIMEZONE)
        report = StockReport(
            Company("NVIDIA", "NVD.SG", "NVDA"),
            quote=Quote(
                current_price_eur=80.1234,
                market_date=generated_at.date(),
                market_timezone=TIMEZONE.key,
                extra={"rsi14": 30},
            ),
        )
        position = PortfolioPosition(
            PortfolioAsset("NVIDIA", "NVD.SG", 1, 100, "EUR"),
            prices_eur={"Hoy": 80.1234},
            current_value_eur=80.1234,
            price_date=generated_at.date(),
            market_timezone=TIMEZONE.key,
        )
        floor_statuses = build_floor_statuses(
            [report],
            [position],
            generated_at,
            eurusd=1.1057,
        )
        self.assertIn("NVDA", floor_statuses)
        inputs = _analysis_inputs([report], [position], floor_statuses)
        self.assertEqual(inputs["portfolio"][0]["price_floor"]["ticker"], "NVDA")
        self.assertEqual(inputs["watchlist"][0]["price_floor"]["ticker"], "NVDA")

        payload = build_market_data(
            [report],
            [position],
            generated_at=generated_at,
            floor_statuses=floor_statuses,
        )
        self.assertIn("NVDA", payload["price_floors"])
        self.assertEqual(payload["watchlist"][0]["current_price_eur"], 80.1234)
        self.assertEqual(
            payload["portfolio"]["positions"][0]["current_price_eur"],
            80.1234,
        )
        self.assertEqual(
            payload["watchlist"][0]["price_floor"]["plan_floor_eur"],
            floor_statuses["NVDA"]["plan_floor_eur"],
        )
        html = render_dashboard(
            [report],
            generated_at=generated_at,
            portfolio=[position],
            floor_statuses=floor_statuses,
        )
        self.assertIn("Precios suelo", html)
        self.assertIn("Próxima aportación 2/16", html)
        self.assertIn("no ejecuta órdenes", html)
        self.assertIn('<strong data-live-price>80.12 €</strong>', html)
        self.assertIn('<dd data-live-price>80.12 €</dd>', html)
        self.assertIn('<span data-live-price>80.12 €</span>', html)
        self.assertIn('<dd data-risk-current-price>80.12 €</dd>', html)
        self.assertIn(
            '<td data-label="Valor actual" data-live-value>80.12 €</td>',
            html,
        )
        self.assertIn("data-risk-current-summary", html)
        self.assertIn("card.querySelectorAll('[data-live-price]')", html)
        self.assertIn("row.querySelectorAll('[data-live-price]')", html)
        self.assertIn("maximumFractionDigits: 2", html)
        self.assertIn(
            '"price_floors"',
            build_analysis_prompt(
                {
                    **inputs,
                    "deterministic_signals": {"price_floors": floor_statuses},
                },
                generated_at,
            ),
        )

    def test_buy_the_dip_does_not_score_the_sector_agnostic_valuation_matrix(self):
        base_extra = {
            "pct_from_52w_high": -25,
            "rsi14": 30,
            "pct_vs_sma200": -8,
            "analyst_upside_pct": 20,
            "days_to_earnings": 10,
        }
        bargain = StockReport(
            Company("Bargain", "BARGAIN"),
            quote=Quote(
                market_date=date(2026, 11, 10),
                market_timezone=TIMEZONE.key,
                forward_pe=10,
                pe_ratio=25,
                peg_ratio=0.8,
                extra=base_extra.copy(),
            ),
        )
        trap = StockReport(
            Company("Trap", "TRAP"),
            quote=Quote(
                market_date=date(2026, 11, 10),
                market_timezone=TIMEZONE.key,
                pe_ratio=10,
                peg_ratio=2,
                extra=base_extra.copy(),
            ),
        )

        bargain_score = score_buy_the_dip(bargain)
        trap_score = score_buy_the_dip(trap)

        self.assertEqual(bargain_score["score"], 5)
        self.assertEqual(bargain_score["details"]["valuation_adjustment"], 0)
        self.assertNotIn("La Ganga Ideal", " ".join(bargain_score["reasons"]))
        self.assertEqual(trap_score["score"], 4)
        self.assertEqual(trap_score["details"]["valuation_adjustment"], 0)
        self.assertNotIn("Trampa de Valor", " ".join(trap_score["reasons"]))

    def test_buy_the_dip_uses_floor_signal_and_blocks_thesis_deterioration(self):
        report = StockReport(
            Company("Dip candidate", "DIP"),
            quote=Quote(
                market_date=date(2026, 11, 10),
                market_timezone=TIMEZONE.key,
                forward_pe=10,
                peg_ratio=0.8,
                extra={
                    "pct_from_52w_high": -25,
                    "rsi14": 30,
                    "pct_vs_sma200": -8,
                    "analyst_upside_pct": 20,
                },
            ),
        )
        floor = {
            "in_plan_zone": True,
            "in_extreme_zone": True,
            "purchase_allowed": True,
            "thesis_alert": False,
            "weight_limit_applied": False,
            "action_code": "manual_shot",
        }
        candidate = score_buy_the_dip(report, floor)
        self.assertEqual(candidate["details"]["floor_adjustment"], 1)
        self.assertIn("suelo extremo", " ".join(candidate["reasons"]))
        self.assertEqual(candidate["max_score"], 7)

        floor.update(
            {
                "thesis_alert": True,
                "purchase_allowed": False,
                "action_code": "thesis_alert",
            }
        )
        warned = score_buy_the_dip(report, floor)
        self.assertEqual(warned["details"]["floor_adjustment"], -3)
        self.assertIn("alerta de tesis", " ".join(warned["reasons"]))

    def test_buy_the_dip_score_applies_earnings_penalty_and_held_filter(self):
        report = StockReport(
            Company("Dip candidate", "DIP"),
            quote=Quote(
                market_date=date(2026, 11, 2),
                market_timezone=TIMEZONE.key,
                peg_ratio=1.2,
                extra={
                    "pct_from_52w_high": -25,
                    "rsi14": 30,
                    "pct_vs_sma200": -8,
                    "analyst_upside_pct": 20,
                    "days_to_earnings": 2,
                },
            ),
        )
        held_position = PortfolioPosition(
            PortfolioAsset("Dip candidate", "DIP", 1, 10, "EUR"),
        )

        candidates = buy_the_dip_candidates(
            [report],
            [],
            datetime(2026, 11, 2, 12, 0, tzinfo=TIMEZONE),
        )
        self.assertEqual(candidates[0]["score"], 3)
        self.assertEqual(candidates[0]["threshold"], BUY_THE_DIP_SCORE_THRESHOLD)
        self.assertTrue(candidates[0]["details"]["earnings_risk"])
        self.assertEqual(
            buy_the_dip_candidates(
                [report],
                [held_position],
                datetime(2026, 11, 2, 12, 0, tzinfo=TIMEZONE),
            ),
            [],
        )

    def test_buy_the_dip_does_not_penalize_past_earnings(self):
        report = StockReport(
            Company("Dip candidate", "DIP"),
            quote=Quote(
                market_date=date(2026, 11, 10),
                market_timezone=TIMEZONE.key,
                extra={
                    "pct_from_52w_high": -25,
                    "rsi14": 30,
                    "pct_vs_sma200": -8,
                    "analyst_upside_pct": 20,
                    "days_to_earnings": -6,
                },
            ),
        )

        result = score_buy_the_dip(report)

        self.assertFalse(result["details"]["earnings_risk"])
        self.assertEqual(result["score"], 4)

    def test_portfolio_risk_metrics_use_euro_returns_and_yahoo_beta(self):
        sessions = pd.bdate_range("2026-01-01", periods=30)
        dates = [session.date() for session in sessions]
        world_prices = [100.0]
        for index in range(1, len(dates)):
            world_prices.append(
                world_prices[-1] * (1.01 if index % 2 else 0.99)
            )
        stock_prices = [100 * (price / 100) ** 2 for price in world_prices]
        portfolio = [
            PortfolioPosition(
                PortfolioAsset("World", "EUNL.DE", 1, 600, "EUR"),
                current_value_eur=600,
            ),
            PortfolioPosition(
                PortfolioAsset("Chipmaker", "NVDA", 1, 400, "USD"),
                current_value_eur=400,
            ),
        ]
        reports = [
            StockReport(
                Company("World", "EUNL.DE"),
                quote=Quote(extra={"quote_type": "ETF"}),
            ),
            StockReport(
                Company("Chipmaker", "NVDA"),
                quote=Quote(
                    sector="Technology",
                    currency="USD",
                    extra={"beta": 2, "industry": "Semiconductors"},
                ),
            ),
        ]
        histories = {
            "EUNL.DE": list(zip(dates, world_prices)),
            "NVDA": list(zip(dates, stock_prices)),
            "USDEUR=X": list(zip(dates, [0.9] * len(dates))),
        }

        metrics = calculate_portfolio_risk_metrics(
            portfolio,
            histories,
            reports,
            lookthrough={},
        )

        self.assertEqual(metrics["sample_days"], 29)
        self.assertAlmostEqual(metrics["beta_vs_eunl"], 1.4, places=2)
        self.assertEqual(metrics["usd_exposure"]["direct_pct"], 40)
        stress = {
            item["scenario"]: item for item in metrics["stress_tests"]
        }
        self.assertEqual(
            stress["Semiconductores -30%"]["estimated_impact_pct"],
            -12,
        )
        self.assertIsNotNone(metrics["annualized_volatility_pct"])
        self.assertEqual(len(metrics["correlation_matrix"]), 2)

    def test_portfolio_risk_metrics_do_not_reconvert_euro_primary_quote(self):
        sessions = pd.bdate_range("2026-01-01", periods=30)
        dates = [session.date() for session in sessions]
        euro_prices = [100 + index * 0.7 for index in range(len(dates))]
        benchmark_prices = [100 + index * 0.4 for index in range(len(dates))]
        fx_prices = [0.8 + index * 0.005 for index in range(len(dates))]
        histories_usd = {
            "MELI": list(
                zip(
                    dates,
                    [price / fx for price, fx in zip(euro_prices, fx_prices)],
                )
            ),
            "EUNL.DE": list(zip(dates, benchmark_prices)),
            "USDEUR=X": list(zip(dates, fx_prices)),
        }
        histories_eur = {
            "MELI": list(zip(dates, euro_prices)),
            "EUNL.DE": list(zip(dates, benchmark_prices)),
        }
        position_usd = PortfolioPosition(
            PortfolioAsset("MercadoLibre", "MELI", 1, 100, "USD"),
            current_value_eur=100,
        )
        position_eur = PortfolioPosition(
            PortfolioAsset("MercadoLibre", "MELI", 1, 100, "EUR"),
            current_value_eur=100,
        )
        reports = [
            StockReport(
                Company("MercadoLibre", "MLB1.SG", "MELI"),
                quote=Quote(currency="EUR", sector="Consumer cyclical"),
            )
        ]

        usd_account_metrics = calculate_portfolio_risk_metrics(
            [position_usd],
            histories_usd,
            reports,
        )
        euro_account_metrics = calculate_portfolio_risk_metrics(
            [position_eur],
            histories_eur,
            reports,
        )

        for key in (
            "annualized_volatility_pct",
            "max_drawdown_pct",
            "sharpe_ratio",
            "sortino_ratio",
        ):
            self.assertEqual(usd_account_metrics[key], euro_account_metrics[key])

    def test_portfolio_risk_metrics_handle_missing_history(self):
        portfolio = [
            PortfolioPosition(
                PortfolioAsset("World", "EUNL.DE", 1, 100, "EUR"),
                current_value_eur=100,
            ),
        ]

        metrics = calculate_portfolio_risk_metrics(
            portfolio,
            {},
            [],
            lookthrough={},
        )

        self.assertEqual(metrics["sample_days"], 0)
        self.assertEqual(metrics["historical_coverage_pct"], 0)
        self.assertIsNone(metrics["annualized_volatility_pct"])
        self.assertIn("Histórico común insuficiente", metrics["warning"])

    @patch("daily_report.yf.Ticker")
    def test_etf_lookthrough_extracts_holdings_and_sector_weights(self, ticker_mock):
        ticker_mock.return_value.funds_data = SimpleNamespace(
            top_holdings=pd.DataFrame(
                {
                    "Name": ["NVIDIA Corporation"],
                    "Holding Percent": [0.08],
                },
                index=["NVDA"],
            ),
            sector_weightings={"technology": 0.42},
        )
        portfolio = [
            PortfolioPosition(
                PortfolioAsset("ETF", "FUND.DE", 1, 100, "EUR"),
                current_value_eur=100,
            )
        ]
        reports = [
            StockReport(
                Company("ETF", "FUND.DE"),
                quote=Quote(extra={"quote_type": "ETF"}),
            )
        ]

        result = collect_fund_lookthrough(portfolio, reports)

        self.assertEqual(result["FUND.DE"]["holdings"][0]["ticker"], "NVDA")
        self.assertEqual(result["FUND.DE"]["holdings_coverage_pct"], 8)
        self.assertEqual(result["FUND.DE"]["sector_weights_pct"]["technology"], 42)

    def test_risk_metrics_are_included_in_the_ai_analysis_context(self):
        risk_metrics = {
            "annualized_volatility_pct": 22.4,
            "max_drawdown_pct": -18.3,
            "beta_vs_eunl": 1.2,
            "sector_exposure_pct": {"Technology": 55.0},
            "lookthrough": {
                "FUND.DE": {
                    "holdings": [{"ticker": "NVDA", "weight_pct": 8.0}],
                }
            },
            "correlation_matrix": [
                {"ticker": "NVDA", "values": {"EUNL.DE": 0.6}}
            ],
        }
        inputs = enrich_inputs(
            {"portfolio": [], "watchlist": []},
            [],
            [],
            datetime(2026, 11, 2, 12, 0, tzinfo=TIMEZONE),
            deterministic_signals={
                "portfolio_risk_metrics": risk_metrics,
            },
        )
        prompt = build_analysis_prompt(
            inputs,
            datetime(2026, 11, 2, 12, 0, tzinfo=TIMEZONE),
        )

        self.assertIn('"portfolio_risk_metrics"', prompt)
        self.assertIn('"annualized_volatility_pct": 22.4', prompt)
        self.assertIn('"sector_exposure_pct": {"Technology": 55.0}', prompt)
        self.assertIn('"correlation_matrix"', prompt)

    def test_portfolio_risk_details_are_not_rendered_in_the_dashboard(self):
        html = render_dashboard(
            [],
            chart_data=DashboardCharts(
                risk_metrics={
                    "sector_exposure_pct": {"Technology": 55.0},
                    "correlation_matrix": [],
                    "lookthrough": {},
                }
            ),
        )

        self.assertNotIn("Riesgo cuantitativo de cartera", html)
        self.assertNotIn("Exposición sectorial", html)
        self.assertNotIn("Look-through de fondos", html)
        self.assertNotIn("Matriz de correlación completa", html)
        self.assertNotIn("Próxima aportación", html)

    @patch("daily_report.requests.get")
    def test_translate_headline_requests_spanish_and_joins_translation_parts(self, get_mock):
        get_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: [[["Las acciones", "Stocks"], [" suben", " rise"]]],
        )

        translated, warning = translate_headline("Stocks rise")

        self.assertEqual(translated, "Las acciones suben")
        self.assertIsNone(warning)
        self.assertEqual(get_mock.call_args.kwargs["params"]["tl"], "es")

    @patch("daily_report.translate_headline")
    @patch("daily_report.time.sleep")
    @patch("daily_report.fetch_quote")
    @patch("daily_report.fetch_headlines")
    def test_collect_reports_translates_headlines_sequentially(
        self,
        headlines_mock,
        quote_mock,
        sleep_mock,
        translate_mock,
    ):
        companies = (Company("First", "ONE"), Company("Second", "TWO"))
        sequence = []

        def make_headlines(company, *_args):
            title_list = (
                ["First headline A", "First headline B"]
                if company.name == "First"
                else ["Second headline"]
            )
            return (
                [
                    Headline(
                        title,
                        f"https://news.test/{index}",
                        "Source",
                        datetime.now(timezone.utc),
                        0,
                    )
                    for index, title in enumerate(title_list)
                ],
                None,
            )

        headlines_mock.side_effect = make_headlines
        translate_mock.side_effect = lambda title: (
            sequence.append(f"translate:{title}") or f"ES {title}",
            None,
        )
        sleep_mock.side_effect = lambda delay: sequence.append(f"sleep:{delay}")
        quote_mock.return_value = Quote()

        reports = collect_reports(companies, date(2026, 10, 14))

        self.assertEqual(
            [call.args[0] for call in translate_mock.call_args_list],
            ["First headline A", "First headline B", "Second headline"],
        )
        self.assertEqual(sleep_mock.call_count, 3)
        self.assertEqual(
            sequence,
            [
                "sleep:0.2",
                "translate:First headline A",
                "sleep:0.2",
                "translate:First headline B",
                "sleep:0.2",
                "translate:Second headline",
            ],
        )
        self.assertEqual(
            [[headline.title_es for headline in report.headlines] for report in reports],
            [
                ["ES First headline A", "ES First headline B"],
                ["ES Second headline"],
            ],
        )

    def test_summary_aggregates_news_and_analyst_consensus(self):
        reports = [
            StockReport(
                Company("Example A", "EXA"),
                news_sentiment=0.3,
                quote=Quote(analyst_consensus="Compra"),
            ),
            StockReport(
                Company("Example B", "EXB"),
                news_sentiment=-0.3,
                quote=Quote(analyst_consensus="Mantener"),
            ),
            StockReport(Company("Example C", None)),
        ]
        summary = executive_summary(reports)
        self.assertEqual(summary["sentiment_label"], "Tono textual neutro")
        self.assertEqual(summary["companies_with_news"], 2)
        self.assertEqual(summary["analyst_total"], 2)
        self.assertEqual(summary["headline_count"], 0)

    def test_dashboard_escapes_external_content_and_renders_all_cards(self):
        headline = Headline(
            title='<script>alert("x")</script>',
            url="https://example.com/news?a=1&b=2",
            source="Example & Co",
            published=datetime(2026, 9, 28, 13, 30, tzinfo=timezone.utc),
            sentiment=0.7,
            title_es="Titular traducido",
        )
        reports = [
            StockReport(
                Company("Example <Company>", "EX"),
                headlines=[headline],
                quote=Quote(
                    daily_change_pct=1.25,
                    daily_change_abs_eur=1.0,
                    analyst_consensus="Compra",
                    analyst_count=8,
                    target_mean_eur=123.45,
                    peg_ratio=1.15,
                    pe_ratio=27.4,
                ),
                news_sentiment=0.7,
            ),
            StockReport(Company("Private Example", None)),
        ]
        html = render_dashboard(
            reports,
            generated_at=datetime(2026, 9, 28, 15, 0, tzinfo=timezone.utc),
        )
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>alert", html)
        self.assertIn("Titular traducido", html)
        self.assertIn('Original: &lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;', html)
        self.assertIn("Example &lt;Company&gt;", html)
        self.assertIn("Private Example", html)
        self.assertIn("1.25%", html)
        self.assertIn("No hay ticker público configurado", html)
        self.assertIn('data-sentiment="bullish"', html)
        self.assertIn("el PEG es una referencia informativa, no una recomendación de inversión.", html)
        self.assertIn('<span title="Price/Earnings-to-Growth; ratio informativo">PEG</span>', html)
        self.assertIn('<strong class="text-orange">1.15</strong>', html)
        self.assertIn('<span title="PER basado en beneficios de los últimos doce meses">PER (TTM)</span>', html)
        self.assertIn('<span title="PER basado en beneficios de los últimos doce meses">PER (TTM)</span><strong>27.40</strong>', html)
        self.assertIn("<strong>—</strong></div>", html)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px;", html)
        self.assertIn('<section aria-labelledby="portfolio-title">', html)
        self.assertLess(
            html.index('<h2 id="portfolio-title">Mi cartera'),
            html.index('<h2 id="stocks-title">Lista de seguimiento'),
        )
        self.assertIn("d3@7.9.0/dist/d3.min.js", html)
        self.assertIn('id="watchlist-heatmap"', html)
        self.assertIn('id="portfolio-heatmap"', html)

    def test_dashboard_navigation_groups_content_into_four_views(self):
        html = render_dashboard(
            [],
            market_events=[
                MarketEvent(date(2026, 11, 5), "EX", "Example", "Resultados")
            ],
        )

        self.assertIn('<nav class="section-nav" aria-label="Navegación principal">', html)
        self.assertIn('<a href="#market" aria-current="page">Mercado</a>', html)
        self.assertIn('<a href="#portfolio">Cartera</a>', html)
        self.assertIn('<a href="#watchlist">Seguimiento</a>', html)
        self.assertIn('<a href="#assistant">Asistente IA</a>', html)
        self.assertIn('<section id="market" class="dashboard-view"', html)
        self.assertIn(
            '<section id="portfolio" class="dashboard-view" aria-label="Mi cartera" hidden>',
            html,
        )
        self.assertIn(
            '<section id="watchlist" class="dashboard-view" aria-label="Seguimiento de mercado" hidden>',
            html,
        )
        self.assertIn(
            '<section id="assistant" class="dashboard-view" aria-label="Consultas al asistente de cartera" hidden>',
            html,
        )
        self.assertLess(html.index('id="portfolio-title"'), html.index('id="ai-analysis-title"'))
        self.assertLess(html.index('id="ai-analysis-title"'), html.index('id="market-events-title"'))
        self.assertIn("window.addEventListener('hashchange'", html)
        self.assertIn("window.scrollTo({top: 0, behavior: 'auto'})", html)

    def test_dashboard_chat_is_disabled_until_public_configuration_is_set(self):
        with patch.dict(
            os.environ,
            {"CHAT_API_URL": "", "CHAT_GOOGLE_CLIENT_ID": ""},
        ):
            html = render_dashboard([])

        self.assertIn("El asistente online aún no está configurado para esta web.", html)
        self.assertIn(
            '<script type="application/json" id="chat-config">'
            '{"apiUrl": "", "googleClientId": ""}</script>',
            html,
        )
        self.assertNotIn("accounts.google.com/gsi/client", html)
        self.assertIn("id=\"chat-transcript\"", html)
        self.assertIn("id=\"chat-input\"", html)

    def test_dashboard_chat_configuration_is_html_safe_and_loads_google_identity(self):
        with patch.dict(
            os.environ,
            {
                "CHAT_API_URL": "https://chat.example.test/<service>",
                "CHAT_GOOGLE_CLIENT_ID": "public-client-id",
            },
        ):
            html = render_dashboard([])

        self.assertIn(
            '{"apiUrl": "https://chat.example.test/\\u003cservice\\u003e", '
            '"googleClientId": "public-client-id"}',
            html,
        )
        self.assertIn('id="google-identity-script"', html)

    def test_dashboard_styles_high_peg_as_bearish_and_missing_peg_as_unavailable(self):
        reports = [
            StockReport(Company("High PEG Co", "HIGH"), quote=Quote(peg_ratio=2.1)),
            StockReport(Company("Missing PEG Co", "MISS")),
        ]

        html = render_dashboard(reports)

        self.assertIn('<strong class="text-bearish">2.10</strong></div>', html)
        self.assertIn('<span title="Price/Earnings-to-Growth; ratio informativo">PEG</span><strong class="">—</strong>', html)

    def test_dashboard_keeps_market_summary_and_orders_heatmaps_portfolio_and_news(self):
        generated_at = datetime(2026, 10, 26, 12, 0, tzinfo=TIMEZONE)
        report = StockReport(
            Company("Example Technology", "EX"),
            headlines=[
                Headline(
                    "Quarterly results improve",
                    "https://example.com/results",
                    "Example News",
                    generated_at,
                    0.7,
                )
            ],
            quote=Quote(
                daily_change_pct=2.5,
                market_date=generated_at.date(),
                market_timezone=TIMEZONE.key,
                analyst_consensus="Compra",
                analyst_count=3,
                sector="Technology",
            ),
            news_sentiment=0.7,
        )
        position = PortfolioPosition(
            asset=PortfolioAsset("Example Technology", "EX", 2, 100, "EUR"),
            prices_eur={"Hoy": 52.5, "1D": 51.2},
            returns_pct={"1D": 2.5},
            current_value_eur=105,
            price_date=generated_at.date(),
            market_timezone=TIMEZONE.key,
        )

        html = render_dashboard(
            [report],
            generated_at=generated_at,
            portfolio=[position],
            analysis=PortfolioAnalysis(
                portfolio_assessment="Mantener diversificación.",
                last_updated_utc="2026-10-26T10:00:00+00:00",
            ),
            market_events=[
                MarketEvent(
                    generated_at.date() + timedelta(days=4),
                    "EX",
                    "Example Technology",
                    "Resultados",
                )
            ],
        )

        self.assertIn("Instrumentos seguidos", html)
        self.assertIn("Cotizaciones actuales", html)
        self.assertIn(">1 / 1</div>", html)
        self.assertIn("Titulares recogidos", html)
        self.assertIn("Empresas con noticias", html)
        self.assertIn("Consenso de analistas", html)
        self.assertIn("Technology", html)
        self.assertIn("+2.50%", html)
        self.assertIn("Próximos eventos", html)
        self.assertIn("Quarterly results improve", html)
        self.assertIn("Análisis de cartera", html)
        self.assertLess(
            html.index('id="watchlist-heatmap"'),
            html.index('aria-label="Resumen ejecutivo del mercado"'),
        )
        self.assertLess(
            html.index('aria-label="Resumen ejecutivo del mercado"'),
            html.index('id="portfolio-heatmap"'),
        )
        self.assertLess(
            html.index('id="portfolio-heatmap"'),
            html.index('id="market-events-title"'),
        )
        self.assertLess(
            html.index('id="market-events-title"'),
            html.index('id="key-title"'),
        )
        self.assertLess(
            html.index('id="ai-analysis-title"'),
            html.index('id="market-events-title"'),
        )
        self.assertLess(
            html.index('id="key-title"'),
            html.index('id="stocks-title"'),
        )

    def test_peg_color_thresholds(self):
        for peg, css in [(None, ""), (-0.4, ""), (0.99, "text-bullish"), (1.0, "text-orange"),
                         (1.5, "text-orange"), (1.51, "text-bearish")]:
            with self.subTest(peg=peg):
                self.assertEqual(classify_peg(peg), css)

    def test_dashboard_has_sort_select_and_card_data(self):
        html = render_dashboard([
            StockReport(
                Company("A Co", "A"),
                quote=Quote(
                    daily_change_pct=1.5,
                    peg_ratio=0.9,
                    pe_ratio=18,
                    sector="Technology",
                    extra={
                        "market_cap": 2_000_000_000,
                        "dividend_yield_pct": 1.5,
                        "beta": 0.8,
                    },
                    analyst_consensus="Compra",
                    analyst_count=12,
                ),
                news_sentiment=0.4,
            )
        ])
        self.assertIn('<select id="sort-select"', html)
        self.assertNotIn("Ordenada por rendimiento de hoy", html)
        self.assertIn(
            'data-daily="1.5000" data-peg="0.9000" data-consensus="Compra" data-analysts="12" data-news="Tono textual positivo"',
            html,
        )
        self.assertIn(
            'data-pe="18.0000" data-valuation-category="mixed" data-sector="Technology"',
            html,
        )
        self.assertIn(
            'data-market-cap="2000000000.0000" data-dividend-yield="1.5000" data-beta="0.8000"',
            html,
        )
        self.assertIn('id="sector-filter"', html)
        self.assertIn('id="peg-filter"', html)
        self.assertIn('id="pe-filter"', html)
        self.assertIn('id="valuation-filter"', html)
        self.assertIn('id="daily-filter"', html)
        self.assertIn('id="consensus-filter"', html)
        self.assertIn('id="market-cap-filter"', html)
        self.assertIn('id="dividend-filter"', html)
        self.assertIn('id="beta-filter"', html)
        self.assertIn('id="stock-search"', html)
        self.assertIn('id="drawdown-filter"', html)
        self.assertIn("matchesFilters(card)", html)
        self.assertIn('value="pe">PER (de menor a mayor)', html)
        self.assertIn('value="marketCap">Capitalización (mayor a menor)', html)
        self.assertIn('value="dividend">Rentabilidad por dividendo', html)
        self.assertIn('value="under20">Caída de al menos 20%', html)

    def test_dashboard_exposes_snapshot_delta_api_and_preserves_stale_state(self):
        html = render_dashboard(
            [
                StockReport(
                    Company("Example", "EX"),
                    quote=Quote(
                        current_price_eur=10,
                        previous_close=9,
                        daily_change_pct=11.11,
                        market_date=date(2026, 10, 18),
                        market_timezone="Europe/Madrid",
                        extra={"pct_from_52w_high": -14.2},
                    ),
                )
            ],
            generated_at=datetime(2026, 10, 18, 12, 0, tzinfo=TIMEZONE),
        )

        self.assertIn("window.DashboardMarketData", html)
        self.assertIn("applySnapshot", html)
        self.assertIn("applyDelta", html)
        self.assertIn("data-market-stale-note", html)
        self.assertIn('data-live-change', html)
        self.assertIn("data-from-high=\"-14.2000\"", html)
        self.assertIn("Desde máximo 52 sem.", html)

    def test_current_day_cards_include_a_hidden_until_render_sparkline(self):
        charts = DashboardCharts(
            sparklines={
                "EX": [
                    {"timestamp": "2026-10-18T10:00:00+02:00", "value": -0.5},
                    {"timestamp": "2026-10-18T10:05:00+02:00", "value": 0.0},
                ]
            }
        )
        report = StockReport(
            Company("Example", "EX"),
            quote=Quote(
                daily_change_pct=5,
                market_date=date(2026, 10, 18),
                market_timezone="Europe/Madrid",
            ),
        )

        html = render_dashboard(
            [report],
            generated_at=datetime(2026, 10, 18, 12, 0, tzinfo=TIMEZONE),
            chart_data=charts,
        )

        self.assertIn('data-sparkline="EX"', html)
        self.assertIn("renderSparklines()", html)
        self.assertIn("payload.sparklines?.[ticker]", html)
        self.assertIn("node.setAttribute('hidden', '')", html)
        self.assertIn("node.removeAttribute('hidden')", html)
        self.assertIn('"value": -0.5', html)

    @patch("daily_report.yf.download")
    def test_portfolio_period_chart_payload_contains_daily_returns_and_benchmarks(
        self, download_mock
    ):
        today = datetime.now(TIMEZONE).date()
        index = pd.date_range(today - timedelta(days=400), periods=401, freq="D")
        columns = pd.MultiIndex.from_tuples(
            [
                ("AAA", "Close"),
                ("SXR8.DE", "Close"),
                ("EUNL.DE", "Close"),
            ],
            names=["Ticker", "Price"],
        )
        close_values = [100 + index_number * 0.1 for index_number in range(len(index))]
        download_mock.side_effect = [
            pd.DataFrame(
                [[101, 102, 99], [102, 103, 100]],
                index=pd.date_range(
                    today - timedelta(days=1), periods=2, freq="5min", tz="UTC"
                ),
                columns=columns,
            ),
            pd.DataFrame(
                [list(values) for values in zip(close_values, close_values, close_values, strict=True)],
                index=index,
                columns=columns,
            ),
        ]
        report = StockReport(
            Company("Alpha", "AAA"),
            quote=Quote(previous_close=close_values[-2]),
        )
        portfolio = [
            PortfolioPosition(
                PortfolioAsset("Alpha", "AAA", 1, 100, "EUR"),
                prices_eur={"Hoy": close_values[-1], "1D": close_values[-2]},
                current_value_eur=close_values[-1],
            )
        ]

        charts = collect_chart_data([report], portfolio)

        self.assertEqual(
            set(charts.portfolio_period_series),
            {"1D", "1W", "1M", "6M", "1Y", "YTD", "MAX"},
        )
        self.assertTrue(charts.portfolio_period_series["1Y"])
        self.assertTrue(charts.benchmark_period_series["1Y"])
        self.assertEqual(charts.as_of, today.isoformat())
        self.assertTrue(charts.portfolio_period_series["YTD"])
        self.assertTrue(charts.portfolio_period_series["MAX"])
        for points in charts.portfolio_period_series.values():
            for point in points:
                session_date = date.fromisoformat(point["timestamp"][:10])
                self.assertLess(session_date.weekday(), 5)
        week_start = today - timedelta(days=6)
        self.assertTrue(
            all(
                date.fromisoformat(point["timestamp"][:10]) >= week_start
                for point in charts.portfolio_period_series["1W"]
            )
        )

    def test_dashboard_separates_stale_market_quotes_after_fresh_quotes(self):
        generated_at = datetime(2026, 10, 9, 10, 0, tzinfo=TIMEZONE)
        reports = [
            StockReport(
                Company("US company", "US"),
                quote=Quote(
                    daily_change_pct=10,
                    market_date=date(2026, 10, 8),
                    market_timezone="America/New_York",
                ),
            ),
            StockReport(
                Company("European company", "EU"),
                quote=Quote(
                    daily_change_pct=-1,
                    market_date=date(2026, 10, 9),
                    market_timezone="Europe/Paris",
                ),
            ),
            StockReport(Company("Unknown quote", "NONE")),
        ]

        html = render_dashboard(reports, generated_at=generated_at)

        self.assertLess(html.index(">EU</p>"), html.index(">US</p>"))
        self.assertLess(html.index(">US</p>"), html.index(">NONE</p>"))
        self.assertIn('data-current-day="true"', html)
        self.assertIn('data-current-day="false"', html)
        self.assertIn("Cotizaciones pendientes de actualización", html)
        self.assertIn("último dato: 08/10/2026", html)

    def test_dashboard_orders_by_daily_performance_and_shows_report_price(self):
        reports = [
            StockReport(
                Company("Bearish Co", "BEAR"),
                quote=Quote(current_price_eur=40, daily_change_pct=9),
                news_sentiment=-0.6,
            ),
            StockReport(
                Company("No News Co", "NONE"),
                quote=Quote(current_price_eur=50),
            ),
            StockReport(
                Company("Neutral Co", "NEUT"),
                quote=Quote(current_price_eur=30, daily_change_pct=-9),
                news_sentiment=0,
            ),
            StockReport(
                Company("Bullish Co", "BULL"),
                quote=Quote(current_price_eur=20, daily_change_pct=-20),
                news_sentiment=0.7,
            ),
        ]

        html = render_dashboard(reports)

        positions = [html.index(f">{ticker}</p>") for ticker in ("BEAR", "NEUT", "BULL", "NONE")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn(
            '<span>Precio actual</span><strong data-live-price>20.00 €</strong>',
            html,
        )

    @patch("daily_report.yf.Ticker")
    def test_fetch_portfolio_converts_historical_prices_and_calculates_returns(self, ticker_mock):
        as_of = date(2025, 1, 13)
        asset = PortfolioAsset("Example", "EX", 2, 100, "USD")
        dates = pd.date_range("2024-01-01", "2025-01-14", freq="D")
        closes = [
            100.0
            if day.date() == date(2025, 1, 10)
            else 1000.0
            if day.date() == date(2025, 1, 14)
            else 110.0
            for day in dates
        ]
        stock_history = pd.DataFrame(
            {
                "High": [close + 2 for close in closes],
                "Low": [close - 2 for close in closes],
                "Close": closes,
            },
            index=dates,
        )
        fx_history = pd.DataFrame({"Close": [0.9] * len(dates)}, index=dates)
        history_calls = {"USDEUR=X": 0, "EX": 0}

        def ticker_factory(symbol):
            history = fx_history if symbol == "USDEUR=X" else stock_history

            def get_history(**_kwargs):
                history_calls[symbol] += 1
                return history

            return SimpleNamespace(history=get_history)

        ticker_mock.side_effect = ticker_factory

        positions = fetch_portfolio((asset,), as_of=as_of)

        position = positions[0]
        self.assertAlmostEqual(position.prices_eur["Hoy"], 99.0)
        self.assertAlmostEqual(position.prices_eur["1D"], 90.0)
        self.assertAlmostEqual(position.prices_eur["1W"], 99.0)
        self.assertAlmostEqual(position.returns_pct["1D"], 10.0)
        self.assertAlmostEqual(position.current_value_eur, 198.0)
        self.assertAlmostEqual(position.max_profit_eur, 98.0)
        self.assertAlmostEqual(position.max_return_pct, 98.0)
        self.assertIsNotNone(position.risk_zones)
        expected_history = stock_history.loc[
            [timestamp.date() <= as_of for timestamp in stock_history.index]
        ]
        previous_close = expected_history["Close"].shift()
        true_range = pd.concat(
            [
                expected_history["High"] - expected_history["Low"],
                (expected_history["High"] - previous_close).abs(),
                (expected_history["Low"] - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        expected_atr_pct = (
            true_range.rolling(ATR_WINDOW).mean().iloc[-1]
            / expected_history["Close"].iloc[-1]
            * 100
        )
        self.assertAlmostEqual(position.risk_zones.atr_pct, expected_atr_pct)
        self.assertAlmostEqual(
            position.risk_zones.primary_review_pct,
            -ATR_MULTIPLIER * expected_atr_pct,
        )
        self.assertAlmostEqual(
            position.risk_zones.primary_target_pct,
            REWARD_RISK_RATIO * ATR_MULTIPLIER * expected_atr_pct,
        )
        self.assertEqual(
            position.risk_zones.sessions_used,
            len(expected_history.dropna(subset=["High", "Low", "Close"])),
        )
        self.assertEqual(position.risk_zones.confidence, "high")
        self.assertEqual(history_calls, {"USDEUR=X": 1, "EX": 1})
        self.assertEqual(tuple(position.returns_pct), tuple(period for period, _ in PORTFOLIO_PERIODS))

    @patch("daily_report.yf.Ticker")
    def test_fetch_portfolio_uses_watchlist_quote_for_current_eur_price(
        self, ticker_mock
    ):
        as_of = date(2026, 11, 2)
        asset = PortfolioAsset("Example", "EUR.SG", 2, 200, "EUR")
        quote = Quote(
            current_price_native=123,
            previous_close=120,
            current_price_eur=123,
            previous_close_eur=120,
            daily_change_pct=2.5,
            market_date=as_of,
            market_timezone="Europe/Berlin",
            currency="EUR",
            price_ticker="EUR.SG",
            fx_rate=1,
        )
        report = StockReport(Company("Example", "EUR.SG"), quote=quote)
        history = pd.DataFrame(
            {
                "High": [121, 124],
                "Low": [119, 122],
                "Close": [120, 123],
            },
            index=pd.date_range("2026-10-30", periods=2, freq="D"),
        )
        ticker_mock.return_value.history.return_value = history

        position = fetch_portfolio(
            (asset,),
            as_of=as_of,
            reports=[report],
        )[0]

        self.assertEqual(position.prices_eur["Hoy"], quote.current_price_eur)
        self.assertEqual(position.prices_eur["1D"], quote.previous_close_eur)
        self.assertEqual(position.returns_pct["1D"], quote.daily_change_pct)
        self.assertEqual(position.current_value_eur, 246)

    @patch("daily_report.yf.Ticker")
    def test_fetch_portfolio_warns_and_keeps_position_when_risk_history_is_short(
        self, ticker_mock
    ):
        as_of = date(2025, 1, 15)
        history = pd.DataFrame(
            {
                "High": [101.0] * 14,
                "Low": [99.0] * 14,
                "Close": [100.0] * 14,
            },
            index=pd.date_range("2025-01-01", periods=14, freq="D"),
        )
        ticker_mock.return_value.history.return_value = history

        with self.assertLogs(level="WARNING") as captured:
            positions = fetch_portfolio(
                (PortfolioAsset("Short History", "SHORT", 2, 180, "EUR"),),
                as_of=as_of,
            )

        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0].risk_zones.status, "no_data")
        self.assertTrue(
            any("SHORT: niveles de riesgo sin datos: histórico insuficiente (14 de 15" in message
                for message in captured.output)
        )

    def test_calculate_risk_zones_uses_atr_and_trailing_peak_for_normal_position(self):
        index = pd.date_range("2025-01-01", periods=40, freq="D")
        history = pd.DataFrame(
            {
                "High": [101.0] * 40,
                "Low": [99.0] * 40,
                "Close": [100.0] * 40,
            },
            index=index,
        )

        risk = calculate_risk_zones(history, price_eur=100)

        self.assertEqual(risk.status, "ok")
        self.assertAlmostEqual(risk.atr_pct, 2.0)
        self.assertAlmostEqual(risk.review_eur, 96.0)
        self.assertAlmostEqual(risk.review_pct, -4.0)
        self.assertAlmostEqual(risk.target_eur, 108.0)
        self.assertAlmostEqual(risk.target_pct, 8.0)
        self.assertEqual(risk.atr_days, ATR_WINDOW)
        self.assertEqual(risk.atr_multiplier, ATR_MULTIPLIER)
        self.assertEqual(risk.peak_window, PEAK_WINDOW)
        self.assertEqual(risk.reward_risk, REWARD_RISK_RATIO)
        self.assertAlmostEqual(risk.primary_review_eur, 95.0)
        self.assertAlmostEqual(risk.primary_review_pct, -5.0)
        self.assertAlmostEqual(risk.primary_target_eur, 110.0)
        self.assertAlmostEqual(risk.primary_target_pct, 10.0)
        self.assertEqual(risk.sessions_used, 40)
        self.assertEqual(risk.confidence, "medium")

    def test_calculate_risk_zones_confidence_thresholds_and_actual_session_count(self):
        for sessions, expected_confidence in (
            (ATR_WINDOW + 1, "low"),
            (CONFIDENCE_MEDIUM_SESSIONS - 1, "low"),
            (CONFIDENCE_MEDIUM_SESSIONS, "medium"),
            (CONFIDENCE_HIGH_SESSIONS - 1, "medium"),
            (CONFIDENCE_HIGH_SESSIONS, "high"),
            (CONFIDENCE_HIGH_SESSIONS + 15, "high"),
        ):
            with self.subTest(sessions=sessions):
                history = pd.DataFrame(
                    {
                        "High": [101.0] * sessions,
                        "Low": [99.0] * sessions,
                        "Close": [100.0] * sessions,
                    },
                    index=pd.date_range("2025-01-01", periods=sessions, freq="D"),
                )
                risk = calculate_risk_zones(history, price_eur=100)

                self.assertEqual(risk.sessions_used, sessions)
                self.assertEqual(risk.confidence, expected_confidence)

    def test_risk_confidence_badges_and_explanation_for_each_label(self):
        for sessions, confidence in (
            (ATR_WINDOW + 1, "low"),
            (CONFIDENCE_MEDIUM_SESSIONS, "medium"),
            (CONFIDENCE_HIGH_SESSIONS, "high"),
        ):
            with self.subTest(confidence=confidence):
                history = pd.DataFrame(
                    {
                        "High": [101.0] * sessions,
                        "Low": [99.0] * sessions,
                        "Close": [100.0] * sessions,
                    },
                    index=pd.date_range("2025-01-01", periods=sessions, freq="D"),
                )
                position = PortfolioPosition(
                    asset=PortfolioAsset("Example", confidence.upper(), 1, 100, "EUR"),
                    prices_eur={"Hoy": 100},
                    current_value_eur=100,
                    risk_zones=calculate_risk_zones(history, 100),
                )
                html = render_dashboard([], portfolio=[position])

                self.assertIn(
                    f'class="portfolio-risk-confidence confidence-{confidence}">'
                    f"{confidence}</span>",
                    html,
                )
                self.assertIn(
                    f"Confianza {confidence} según las {sessions} sesiones de "
                    "histórico usadas en el cálculo.",
                    html,
                )
                self.assertNotIn("Confianza / sesiones", html)

    def test_no_data_warning_reason_distinguishes_missing_price_and_invalid_history(self):
        self.assertIn("precio ausente", _risk_no_data_reason(pd.DataFrame(), None))
        self.assertIn(
            "histórico insuficiente",
            _risk_no_data_reason(
                pd.DataFrame(
                    {"High": [101.0] * 14, "Low": [99.0] * 14, "Close": [100.0] * 14}
                ),
                100,
            ),
        )
        self.assertIn(
            "datos históricos no válidos",
            _risk_no_data_reason(pd.DataFrame({"Close": [100.0] * 30}), 100),
        )

    @patch("daily_report.yf.Ticker")
    def test_fetch_portfolio_logs_missing_current_price_reason(self, ticker_mock):
        history = pd.DataFrame(
            {
                "High": [101.0] * 20,
                "Low": [99.0] * 20,
                "Close": [100.0] * 20,
            },
            index=pd.date_range("2025-01-11", periods=20, freq="D"),
        )
        ticker_mock.return_value.history.return_value = history

        with self.assertLogs(level="WARNING") as captured:
            positions = fetch_portfolio(
                (PortfolioAsset("Future Quote", "FUTURE", 1, 100, "EUR"),),
                as_of=date(2025, 1, 10),
            )

        self.assertEqual(positions[0].risk_zones.status, "no_data")
        self.assertTrue(
            any("FUTURE: niveles de riesgo sin datos: precio ausente" in message
                for message in captured.output)
        )

    def test_calculate_risk_zones_marks_crossed_and_omits_target(self):
        history = pd.DataFrame(
            {
                "High": [120.0 if position == 20 else 101.0 for position in range(40)],
                "Low": [99.0] * 40,
                "Close": [100.0] * 40,
            },
            index=pd.date_range("2025-01-01", periods=40, freq="D"),
        )

        risk = calculate_risk_zones(history, price_eur=100)

        self.assertEqual(risk.status, "crossed")
        self.assertAlmostEqual(risk.review_eur, 115.0)
        self.assertAlmostEqual(risk.review_pct, 15.0)
        self.assertIsNone(risk.target_eur)
        self.assertIsNone(risk.target_pct)
        self.assertIsNotNone(risk.primary_review_eur)
        self.assertIsNotNone(risk.primary_target_eur)

    def test_calculate_risk_zones_returns_no_data_for_short_or_invalid_history(self):
        short_history = pd.DataFrame(
            {"High": [101.0] * 14, "Low": [99.0] * 14, "Close": [100.0] * 14}
        )
        missing_ohlc = pd.DataFrame({"Close": [100.0] * 30})

        short = calculate_risk_zones(short_history, price_eur=100)
        invalid = calculate_risk_zones(missing_ohlc, price_eur=100)
        no_price = calculate_risk_zones(short_history, price_eur=0)

        self.assertEqual(short.status, "no_data")
        self.assertEqual(invalid.status, "no_data")
        self.assertEqual(no_price.status, "no_data")
        self.assertIsNone(short.atr_pct)
        self.assertIsNone(short.review_eur)
        self.assertIsNone(short.target_eur)
        self.assertIsNone(short.primary_review_eur)
        self.assertIsNone(short.primary_target_eur)
        self.assertEqual(short.sessions_used, 14)
        self.assertIsNone(short.confidence)

    def test_portfolio_csv_import_builds_remaining_position_at_average_cost(self):
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "trades.csv"
            csv_path.write_text(
                "date,ticker,name,side,quantity,price_eur,currency,fees_eur\n"
                "2026-01-01,EX,Example,BUY,10,10,EUR,1\n"
                "2026-02-01,EX,Example,SELL,2,15,EUR,1\n",
                encoding="utf-8",
            )

            transactions = load_portfolio_transactions(csv_path)
            assets = portfolio_assets_from_transactions(transactions)

        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0].shares, 8)
        self.assertAlmostEqual(assets[0].investment_eur, 80.8)

    def test_partial_sales_use_fifo_cost_basis_across_portfolio_views(self):
        transactions = [
            PortfolioTransaction(
                date(2026, 1, 1), "EX", "Example", "BUY", 1, 10, "EUR",
                gross_amount_eur=10,
            ),
            PortfolioTransaction(
                date(2026, 1, 2), "EX", "Example", "BUY", 1, 20, "EUR",
                gross_amount_eur=20,
            ),
            PortfolioTransaction(
                date(2026, 1, 5), "EX", "Example", "SELL", 1, 30, "EUR",
                gross_amount_eur=30,
            ),
        ]

        assets = portfolio_assets_from_transactions(transactions)
        position = PortfolioPosition(
            asset=assets[0],
            current_value_eur=30,
            prices_eur={"Hoy": 30, "1D": 20},
            returns_pct={"1D": 50},
        )
        market_data = build_market_data(
            [],
            [position],
            transactions=transactions,
            generated_at=datetime(2026, 1, 3, 12, tzinfo=TIMEZONE),
        )
        with patch(
            "daily_report._consume_fifo_lots",
            wraps=_consume_fifo_lots,
        ) as consume_fifo:
            _portfolio_transaction_chart_data(
                transactions,
                historical_closes={
                    "EX": [
                        (date(2026, 1, 1), 10),
                        (date(2026, 1, 2), 20),
                        (date(2026, 1, 5), 30),
                    ]
                },
            )

        self.assertEqual(assets[0].shares, 1)
        self.assertEqual(assets[0].investment_eur, 20)
        self.assertEqual(
            market_data["portfolio"]["positions"][0]["realized_pnl_eur"],
            20,
        )
        self.assertEqual(consume_fifo.call_count, 1)

    def test_portfolio_activity_builds_positions_and_keeps_benefits_separate(self):
        rows = [
            {
                "date": "2026-01-01",
                "action": "BUY",
                "ticker": "NVD.SG",
                "name": "NVIDIA",
                "asset_class": "STOCK",
                "currency": "EUR",
                "shares": 10,
                "price_eur": 10,
                "amount_eur": -100,
                "fee_eur": -1,
                "tax_eur": 0,
            },
            {
                "date": "2026-01-02",
                "action": "DIVIDEND",
                "ticker": "NVD.SG",
                "name": "NVIDIA",
                "asset_class": "STOCK",
                "currency": "EUR",
                "shares": 10,
                "price_eur": None,
                "amount_eur": 2,
                "fee_eur": 0,
                "tax_eur": -0.3,
            },
            {
                "date": "2026-01-03",
                "action": "SELL",
                "ticker": "NVD.SG",
                "name": "NVIDIA",
                "asset_class": "STOCK",
                "currency": "EUR",
                "shares": 2,
                "price_eur": 15,
                "amount_eur": 30,
                "fee_eur": -1,
                "tax_eur": 0,
            },
            {
                "date": "2026-01-04",
                "action": "STOCKPERK",
                "ticker": "NVD.SG",
                "name": "NVIDIA",
                "asset_class": "STOCK",
                "currency": "EUR",
                "shares": None,
                "price_eur": None,
                "amount_eur": 5,
                "fee_eur": 0,
                "tax_eur": -0.5,
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            activity_path = Path(directory) / "portfolio_activity.json"
            activity_path.write_text(json.dumps(rows), encoding="utf-8")
            activities = load_portfolio_activity(activity_path)

        transactions = portfolio_transactions_from_activity(activities)
        assets = portfolio_assets_from_transactions(transactions)

        self.assertEqual(len(activities), 4)
        self.assertEqual(len(transactions), 2)
        self.assertEqual(assets[0].shares, 8)
        self.assertAlmostEqual(assets[0].investment_eur, 80.8)
        self.assertEqual(activities[1].action, "DIVIDEND")
        self.assertEqual(activities[3].action, "STOCKPERK")

    def test_portfolio_activity_accepts_microsoft_eur_ticker(self):
        rows = [
            {
                "date": "2026-12-02",
                "action": "BUY",
                "ticker": "MSF.SG",
                "name": "Microsoft",
                "asset_class": "STOCK",
                "currency": "EUR",
                "shares": 1,
                "price_eur": 100,
                "amount_eur": -100,
                "fee_eur": 0,
                "tax_eur": 0,
            }
        ]
        with tempfile.TemporaryDirectory() as directory:
            activity_path = Path(directory) / "portfolio_activity.json"
            activity_path.write_text(json.dumps(rows), encoding="utf-8")

            activities = load_portfolio_activity(activity_path)

        self.assertEqual(activities[0].ticker, "MSF.SG")

    def test_position_activity_details_allocate_sales_fifo_and_keep_remaining_lots(self):
        activities = [
            PortfolioActivity(
                date(2026, 1, 1), "BUY", "EX", "Example", "STOCK", "EUR",
                2, 10, -20, -1, 0,
            ),
            PortfolioActivity(
                date(2026, 1, 2), "BUY", "EX", "Example", "STOCK", "EUR",
                2, 20, -40, -2, 0,
            ),
            PortfolioActivity(
                date(2026, 1, 3), "SELL", "EX", "Example", "STOCK", "EUR",
                3, 25, 75, -1, -2,
            ),
            PortfolioActivity(
                date(2026, 1, 4), "DIVIDEND", "EX", "Example", "STOCK", "EUR",
                None, None, 2, 0, -0.5,
            ),
            PortfolioActivity(
                date(2026, 1, 5), "BENEFITS_SAVEBACK", "EX", "Example",
                "STOCK", "EUR", None, None, 3, 0, -0.2,
            ),
        ]

        details = _portfolio_position_activity_details(activities, "EX")

        self.assertTrue(details.has_history)
        self.assertAlmostEqual(details.total_purchase_cost_eur, 63)
        self.assertEqual([lot.remaining_shares for lot in details.purchases], [0, 1])
        self.assertAlmostEqual(details.purchases[0].remaining_cost_eur, 0)
        self.assertAlmostEqual(details.purchases[1].remaining_cost_eur, 21)
        self.assertAlmostEqual(details.sales[0].cost_basis_eur, 42)
        self.assertAlmostEqual(details.sales[0].net_proceeds_eur, 72)
        self.assertAlmostEqual(details.realized_result_eur, 30)
        self.assertAlmostEqual(details.dividends_net_eur, 1.5)
        self.assertAlmostEqual(details.other_benefits_net_eur, 2.8)
        self.assertEqual(len(details.income_activities), 2)

    def test_portfolio_technical_popover_shows_fifo_sales_and_live_lots(self):
        activities = [
            PortfolioActivity(
                date(2026, 1, 1), "BUY", "EX", "Example", "STOCK", "EUR",
                2, 10, -20, -1, 0,
            ),
            PortfolioActivity(
                date(2026, 1, 2), "SELL", "EX", "Example", "STOCK", "EUR",
                1, 15, 15, -1, 0,
            ),
        ]
        position = PortfolioPosition(
            asset=PortfolioAsset("Example", "EX", 1, 10.5, "EUR"),
            prices_eur={"Hoy": 25},
            current_value_eur=25,
        )

        html = render_dashboard(
            [],
            portfolio=[position],
            portfolio_activity=activities,
        )

        self.assertIn('class="portfolio-technical-trigger"', html)
        self.assertIn('aria-label="Abrir ficha técnica de Example (EX)"', html)
        self.assertIn('class="portfolio-technical-popover"', html)
        self.assertIn("Ficha técnica · EX", html)
        self.assertIn("Compras registradas (1)", html)
        self.assertIn("Ventas registradas (1)", html)
        self.assertIn("Dividendos y otros movimientos (0)", html)
        self.assertIn("primero a las compras más antiguas (FIFO)", html)
        self.assertIn("Coste FIFO", html)
        self.assertIn('data-tech-realized="3.5000"', html)
        self.assertIn('data-lot-shares="1.0000"', html)
        self.assertIn('data-lot-cost-eur="10.5000"', html)
        self.assertIn('data-tech-total class="', html)
        self.assertIn("+18.00 €", html)
        self.assertIn("(+85.71%)", html)
        self.assertIn("updateResultNode(totalNode, totalResult)", html)
        self.assertIn("updatePercentNode(totalPctNode, totalResult / purchaseCost * 100)", html)
        self.assertIn("No es un cálculo fiscal.", html)
        self.assertIn("data-lot-current-value", html)
        self.assertIn("data-tech-current-value", html)

    def test_dashboard_renders_filtered_portfolio_activity(self):
        activities = [
            PortfolioActivity(
                trade_date=date(2026, 10, 2),
                action="DIVIDEND",
                ticker="NVDA",
                name="NVIDIA",
                asset_class="STOCK",
                currency="USD",
                shares=0.5,
                price_eur=None,
                amount_eur=1.2,
                fee_eur=0,
                tax_eur=-0.2,
            ),
            PortfolioActivity(
                trade_date=date(2026, 10, 1),
                action="BUY",
                ticker="NVDA",
                name="NVIDIA",
                asset_class="STOCK",
                currency="USD",
                shares=0.1,
                price_eur=100,
                amount_eur=-10,
                fee_eur=-1,
                tax_eur=0,
            ),
            PortfolioActivity(
                trade_date=date(2026, 9, 30),
                action="BENEFITS_SAVEBACK",
                ticker="ASML.AS",
                name="ASML",
                asset_class="STOCK",
                currency="EUR",
                shares=None,
                price_eur=None,
                amount_eur=5,
                fee_eur=0,
                tax_eur=-1,
            ),
        ]

        dashboard = render_dashboard([], portfolio_activity=activities)

        self.assertIn("Historial de inversión · 3 movimientos", dashboard)
        self.assertIn("02/10/2026", dashboard)
        self.assertIn("Dividendos netos", dashboard)
        self.assertIn("Beneficios netos", dashboard)
        self.assertIn("Beneficio Saveback", dashboard)
        self.assertIn("Flujo neto", dashboard)

    def test_portfolio_csv_rejects_sales_above_owned_quantity(self):
        transactions = [
            PortfolioTransaction(
                date(2026, 1, 1), "EX", "Example", "BUY", 1, 10, "EUR"
            ),
            PortfolioTransaction(
                date(2026, 1, 2), "EX", "Example", "SELL", 2, 12, "EUR"
            ),
        ]

        with self.assertRaisesRegex(ValueError, "supera las participaciones"):
            portfolio_assets_from_transactions(transactions)

    @patch("daily_report.yf.download")
    def test_portfolio_history_replays_imported_buys_and_sells(self, download_mock):
        index = pd.date_range("2026-01-01", periods=5, freq="D")
        columns = pd.MultiIndex.from_tuples([("EX", "Close")])
        download_mock.return_value = pd.DataFrame(
            [[10.0], [11.0], [11.0], [11.0], [12.0]],
            index=index,
            columns=columns,
        )
        transactions = [
            PortfolioTransaction(
                date(2026, 1, 1), "EX", "Example", "BUY", 2, 9, "EUR"
            ),
            PortfolioTransaction(
                date(2026, 1, 5), "EX", "Example", "SELL", 1, 12, "EUR"
            ),
        ]

        series = portfolio_history_from_transactions(transactions)

        self.assertEqual([point["value"] for point in series], [20, 22, 12])

    def test_portfolio_profit_history_includes_fees_dividends_and_saveback(self):
        transactions = [
            PortfolioTransaction(
                date(2026, 1, 1), "EX", "Example", "BUY", 2, 10, "EUR",
                fees_eur=1, gross_amount_eur=20,
            ),
            PortfolioTransaction(
                date(2026, 1, 5), "EX", "Example", "SELL", 1, 12, "EUR",
                fees_eur=1, gross_amount_eur=12,
            ),
        ]
        activities = [
            PortfolioActivity(
                date(2026, 1, 2), "DIVIDEND", "EX", "Example", "STOCK", "EUR",
                1, None, 2, 0, -0.3,
            ),
            PortfolioActivity(
                date(2026, 1, 5), "BENEFITS_SAVEBACK", "EX", "Example", "STOCK",
                "EUR", None, None, 1, 0, 0,
            ),
        ]
        closes = {
            "EX": [
                (date(2026, 1, 1), 10),
                (date(2026, 1, 2), 11),
                (date(2026, 1, 5), 12),
            ],
            "SXR8.DE": [
                (date(2026, 1, 1), 100),
                (date(2026, 1, 2), 101),
                (date(2026, 1, 5), 102),
            ],
            "EUNL.DE": [
                (date(2026, 1, 1), 200),
                (date(2026, 1, 2), 202),
                (date(2026, 1, 5), 204),
            ],
        }

        chart_data = _portfolio_transaction_chart_data(
            transactions, activities, closes
        )

        self.assertEqual(
            [point["value"] for point in chart_data["portfolio_profit_series"]],
            [-1, 3, 5],
        )
        self.assertEqual(len(chart_data["portfolio_transaction_events"]), 4)
        self.assertEqual(chart_data["portfolio_transaction_events"][1]["action"], "DIVIDEND")
        self.assertEqual(
            [item["ticker"] for item in chart_data["benchmark_history_series"]],
            ["SXR8.DE", "EUNL.DE"],
        )

    def test_market_events_include_only_upcoming_quote_dates(self):
        reports = [
            StockReport(
                Company("Upcoming", "UP"),
                quote=Quote(
                    extra={
                        "earnings_date": "2026-10-20",
                        "ex_dividend_date": "2026-10-25",
                    }
                ),
            ),
            StockReport(
                Company("Past", "PAST"),
                quote=Quote(extra={"earnings_date": "2026-10-01"}),
            ),
        ]

        events = collect_market_events(reports, as_of=date(2026, 10, 18))
        dashboard = render_dashboard([], market_events=events)

        self.assertEqual(
            [(event.event_date, event.event_type) for event in events],
            [
                (date(2026, 10, 20), "Resultados"),
                (date(2026, 10, 25), "Fecha ex-dividendo"),
            ],
        )
        self.assertIn("Próximos eventos", dashboard)
        self.assertIn("Yahoo Finance", dashboard)
        self.assertIn('<details class="market-events-details">', dashboard)
        self.assertIn('id="market-events-title">Próximos eventos</strong>', dashboard)
        self.assertNotIn('<details class="market-events-details" open>', dashboard)

    def test_dashboard_renders_portfolio_price_history_and_max_returns(self):
        asset = PortfolioAsset("Example ETF", "ETF.DE", 1.5, 100, "EUR")
        position = PortfolioPosition(
            asset=asset,
            prices_eur={"Hoy": 120, "1D": 110, "1W": 100, "1M": 90, "6M": 80, "1Y": 70},
            returns_pct={"1D": 9.09, "1W": 20, "1M": 33.33, "6M": 50, "1Y": 71.43},
            current_value_eur=180,
            max_profit_eur=80,
            max_return_pct=80,
        )

        html = render_dashboard(
            [],
            portfolio=[position],
            chart_data=DashboardCharts(
                portfolio=[
                    {
                        "ticker": "ETF.DE",
                        "name": "Example ETF",
                        "prices_eur_by_period": {
                            "1D": 110,
                            "1W": 100,
                            "1M": 90,
                            "6M": 80,
                            "1Y": 70,
                            "YTD": 65,
                            "MAX": 66.67,
                        },
                        "returns_pct_by_period": {"YTD": 84.62},
                    }
                ]
            ),
        )

        self.assertIn('<th scope="col" id="portfolio-selected-heading">Rendimiento 1D</th>', html)
        self.assertIn('data-portfolio-period="1D" data-portfolio-kind="return" class="text-bullish">+9.09%', html)
        self.assertIn('data-portfolio-period="1Y" data-portfolio-kind="return" class="text-bullish">+71.43%', html)
        self.assertIn('data-portfolio-period="1W" data-portfolio-kind="return" class="text-bullish">+20.00%', html)
        self.assertIn('data-portfolio-period="MAX" data-portfolio-kind="profit" class="text-bullish">80.00 €', html)
        self.assertIn('<select id="portfolio-period" class="sort-select">', html)
        self.assertIn('<option value="MAX">MAX</option>', html)
        self.assertIn("portfolio-period", html)
        self.assertIn("portfolio-metric", html)
        self.assertEqual(html.count('id="portfolio-period"'), 1)
        self.assertNotIn('id="portfolio-history-period"', html)
        self.assertIn('<th scope="col">Inversión base</th>', html)
        self.assertIn('<th scope="col">Valor actual</th>', html)
        self.assertIn(
            'data-label="Precio actual"><span data-live-price>120.00 €</span>',
            html,
        )
        self.assertIn(
            'data-label="Valor actual" data-live-value>180.00 €',
            html,
        )
        self.assertIn("80.00 €", html)
        self.assertIn('data-portfolio-kind="close">110.00 €', html)
        self.assertIn('data-portfolio-kind="close">70.00 €', html)
        self.assertIn("Precio de cierre (€)", html)
        self.assertIn("DashboardPortfolioChartSelect", html)
        self.assertIn('data-basis-1d="110.0000"', html)
        self.assertIn('data-basis-ytd="65.0000"', html)
        self.assertIn("row.getAttribute(`data-basis-${period.toLowerCase()}`)", html)

    def test_private_portfolio_negative_euro_and_percent_returns_are_red(self):
        position = PortfolioPosition(
            asset=PortfolioAsset("Loss position", "LOSS", 1, 100, "EUR"),
            current_value_eur=90,
            returns_pct={"1D": -5},
            max_profit_eur=-10,
            max_return_pct=-10,
        )

        html = render_dashboard([], portfolio=[position])

        self.assertIn(
            'data-portfolio-period="1D" data-portfolio-kind="return" '
            'class="text-bearish">-5.00%',
            html,
        )
        self.assertIn(
            'data-portfolio-period="MAX" data-portfolio-kind="profit" '
            'class="text-bearish">-10.00 €',
            html,
        )
        self.assertIn(
            'data-portfolio-total-profit class="text-bearish">-10.00 €',
            html,
        )
        self.assertIn(
            'data-portfolio-total-return class="text-bearish">-10.00%',
            html,
        )

    def test_dashboard_shows_trailing_risk_and_marks_breached_review_level(self):
        position = PortfolioPosition(
            asset=PortfolioAsset('Example <script>alert("x")</script>', "EX", 1, 100, "EUR"),
            prices_eur={"Hoy": 90},
            risk_zones=RiskZones(
                status="crossed",
                atr_pct=2.0,
                review_eur=95.0,
                review_pct=5.56,
                target_eur=None,
                target_pct=None,
                atr_days=ATR_WINDOW,
                atr_multiplier=ATR_MULTIPLIER,
                peak_window=PEAK_WINDOW,
                reward_risk=REWARD_RISK_RATIO,
                confidence="low",
                sessions_used=PEAK_WINDOW,
            ),
        )

        html = render_dashboard([], portfolio=[position])

        self.assertIn('aria-label="Ver niveles de riesgo de Example &lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; (EX)"', html)
        self.assertIn('popovertarget="portfolio-risk-', html)
        self.assertIn('popover="auto"', html)
        self.assertIn('class="portfolio-risk-trigger"', html)
        self.assertNotIn('class="portfolio-risk-trigger is-crossed"', html)
        self.assertIn('class="portfolio-risk-confidence confidence-low">low</span>', html)
        self.assertIn("Confianza low según las 22 sesiones de histórico usadas en el cálculo.", html)
        self.assertIn('class="portfolio-risk-secondary is-crossed"', html)
        self.assertIn("Zonas de alerta · EX", html)
        self.assertIn("▼ Nivel de revisión", html)
        self.assertIn("▲ Toma de beneficios", html)
        self.assertIn("95.00 €", html)
        self.assertIn("—", html)
        self.assertIn("Desde máximos de 22 sesiones", html)
        self.assertIn("El precio está un 5.26 % por debajo de ese nivel.", html)
        self.assertIn("Precio actual", html)
        self.assertIn("Precio medio", html)
        self.assertIn("Volatilidad (ATR 14d)", html)
        self.assertIn("2.5 × ATR(14)", html)
        self.assertIn("¿Por qué estos niveles?", html)
        self.assertIn("Niveles educativos, no órdenes de compra/venta.", html)
        self.assertNotIn('<th scope="col">Riesgo ATR</th>', html)
        self.assertNotIn('<script>alert("x")</script>', html)
        self.assertIn('data-risk-atr-pct="2.0000"', html)
        self.assertIn('data-risk-secondary-level="95.0000"', html)

    def test_dashboard_renders_no_data_risk_panel(self):
        position = PortfolioPosition(
            asset=PortfolioAsset("Short History", "SHORT", 1, 100, "EUR"),
            prices_eur={"Hoy": 100},
            risk_zones=calculate_risk_zones(pd.DataFrame(), 100),
        )

        html = render_dashboard([], portfolio=[position])

        self.assertIn("▼ Nivel de revisión", html)
        self.assertIn("▲ Toma de beneficios", html)
        self.assertIn("Se necesitan al menos 15 sesiones válidas de histórico.", html)
        self.assertIn('aria-label="Ver niveles de riesgo de Short History (SHORT)"', html)
        self.assertIn('class="portfolio-risk-trigger is-no-data"', html)
        self.assertIn("No hay historial de operaciones para esta posición", html)

    def test_risk_explanation_covers_cost_relationships_and_missing_position_data(self):
        examples = (
            (
                "near",
                100,
                100,
                "El nivel de revisión casi coincide con tu coste medio",
            ),
            (
                "below",
                100,
                110,
                "Podrías perder hasta 9.09 % sobre tu coste",
            ),
            (
                "above",
                100,
                90,
                "conservarías 11.11 % de ganancia sobre tu coste",
            ),
        )
        for ticker, price, average, expected in examples:
            with self.subTest(ticker=ticker):
                position = PortfolioPosition(
                    asset=PortfolioAsset(
                        "Example",
                        ticker,
                        1,
                        average,
                        "EUR",
                    ),
                    prices_eur={"Hoy": price},
                    current_value_eur=price,
                    risk_zones=RiskZones(
                        status="ok",
                        atr_pct=2.0,
                        review_eur=95.0,
                        review_pct=-5.0,
                        target_eur=110.0,
                        target_pct=10.0,
                        atr_days=ATR_WINDOW,
                        atr_multiplier=ATR_MULTIPLIER,
                        peak_window=PEAK_WINDOW,
                        reward_risk=REWARD_RISK_RATIO,
                        primary_review_eur=100,
                        primary_review_pct=-5.0,
                        primary_target_eur=110.0,
                        primary_target_pct=10.0,
                        confidence="low",
                        sessions_used=PEAK_WINDOW,
                    ),
                )
                html = render_dashboard([], portfolio=[position])
                self.assertIn(expected, html)
                self.assertIn("La toma de beneficios supone", html)
                self.assertIn("ratio 1:2", html)
                self.assertIn("100.00 €", html)
                self.assertIn("-5.00%", html)
                self.assertIn("+10.00%", html)
                self.assertIn("Confianza low según las 22 sesiones", html)

        missing_position = PortfolioPosition(
            asset=PortfolioAsset("No Cost", "NOCOST", 0, 0, "EUR"),
            prices_eur={"Hoy": None},
            risk_zones=calculate_risk_zones(pd.DataFrame(), None),
        )
        missing_html = render_dashboard([], portfolio=[missing_position])
        self.assertIn("Niveles educativos, no órdenes de compra/venta.", missing_html)
        self.assertNotIn("Tienes 0.000000 acciones", missing_html)
        self.assertNotIn("El nivel de revisión casi coincide", missing_html)

    def test_live_risk_script_contains_dynamic_level_and_secondary_state_updates(self):
        html = render_dashboard([])

        self.assertIn("row.dataset.riskAtrPct", html)
        self.assertIn("row.dataset.riskSecondaryLevel", html)
        self.assertIn("price - riskDistance", html)
        self.assertIn("price + rewardRatio * riskDistance", html)
        self.assertIn("(secondaryLevel / price - 1) * 100", html)
        self.assertIn("secondaryBlockNode.classList.toggle('is-crossed', crossed)", html)
        self.assertIn("riskButton.classList.toggle('is-no-data', !hasSecondaryLevel)", html)
        self.assertNotIn("riskButton.classList.toggle('is-crossed'", html)
        self.assertIn("const maxTop = Math.max(", html)
        self.assertIn(": Math.min(maxTop, Math.max(margin", html)

    def test_dashboard_embeds_chart_data_safely_and_shows_last_ai_query_time(self):
        charts = DashboardCharts(
            watchlist=[
                {"ticker": "</script>", "name": "Unsafe", "change_pct": 1.2}
            ],
            portfolio=[
                {"ticker": "EX", "name": "Example", "change_pct": -0.5}
            ],
            watchlist_series=[
                {"timestamp": "2026-10-07T09:00:00+00:00", "value": 0.25}
            ],
            portfolio_series=[
                {"timestamp": "2026-10-07T09:00:00+00:00", "value": -0.5}
            ],
            portfolio_profit_series=[
                {"timestamp": "2026-10-07T09:00:00+00:00", "value": -3.2}
            ],
            portfolio_transaction_events=[
                {
                    "timestamp": "2026-10-07T09:00:00+00:00",
                    "ticker": "EX",
                    "action": "BUY",
                    "shares": 1,
                    "price_eur": 10,
                    "amount_eur": 10,
                }
            ],
        )
        analysis = PortfolioAnalysis(
            portfolio_assessment="Evaluación",
            diversification="Diversificación",
            recommended_changes="Cambios",
            market_context="Mercado",
            last_updated_utc="2026-10-07T09:15:00+00:00",
        )

        html = render_dashboard([], analysis=analysis, chart_data=charts)

        self.assertIn('id="dashboard-chart-data"', html)
        self.assertIn(r"\u003c/script\u003e", html)
        self.assertIn("Beneficio o pérdida intradía de la cartera", html)
        self.assertNotIn('id="portfolio-history-period"', html)
        self.assertIn('id="portfolio-period"', html)
        self.assertIn("document.getElementById('portfolio-period')?.value", html)
        self.assertIn('<option value="YTD">YTD</option>', html)
        self.assertIn("portfolio_transaction_events", html)
        self.assertIn("07/10/2026 · 11:15 CEST", html)

    def test_watchlist_matches_updated_company_list(self):
        mercadolibre = next(
            company for company in COMPANIES if company.name == "MercadoLibre"
        )
        self.assertEqual(mercadolibre.ticker, "MLB1.SG")
        self.assertIn("MLB1.SG", AI_EXCLUDED_PORTFOLIO_TICKERS)
        self.assertIn("MELI", AI_EXCLUDED_PORTFOLIO_TICKERS)
        self.assertTrue(_mentions_ai_excluded_position("MLB1.SG"))
        self.assertTrue(_mentions_ai_excluded_position("MELI"))

    @patch("daily_report.feedparser.parse")
    @patch("daily_report.requests.get")
    def test_yahoo_finance_rss_collects_only_today_and_cleans_summaries(
        self, get_mock, parse_mock
    ):
        get_mock.return_value = SimpleNamespace(
            content=b"<rss/>",
            raise_for_status=lambda: None,
        )
        parse_mock.return_value = SimpleNamespace(
            bozo=False,
            entries=[
                SimpleNamespace(
                    title="Company reports <b>growth</b>",
                    link="https://finance.yahoo.com/news/example",
                    published_parsed=(2026, 10, 11, 9, 0, 0, 0, 0, 0),
                    summary="<p>Revenue &amp; profits increased.</p>",
                ),
                SimpleNamespace(
                    title="Old story",
                    link="https://finance.yahoo.com/news/old",
                    published_parsed=(2026, 10, 10, 12, 0, 0, 0, 0, 0),
                    summary="Yesterday",
                ),
            ],
        )

        news = fetch_financial_news(
            Company("Example Corp", "EUR.SG", "EX"),
            date(2026, 10, 11),
        )

        self.assertEqual(len(news), 1)
        self.assertEqual(news[0].ticker, "EUR.SG")
        self.assertEqual(news[0].title, "Company reports growth")
        self.assertEqual(news[0].summary, "Revenue & profits increased.")
        self.assertIn("s=EX", get_mock.call_args.args[0])

    @patch("daily_report.requests.get", side_effect=requests.Timeout("RSS timeout"))
    def test_yahoo_finance_rss_failure_returns_no_news(self, get_mock):
        news = fetch_financial_news(
            Company("Example Corp", "EX"),
            date(2026, 10, 11),
        )

        self.assertEqual(news, [])
        get_mock.assert_called_once()

    @patch("daily_report.feedparser.parse")
    @patch("daily_report.requests.get")
    def test_macro_feed_keeps_entries_from_bozo_feed(
        self, get_mock, parse_mock
    ):
        get_mock.return_value = SimpleNamespace(
            content=b"<rss/>",
            raise_for_status=lambda: None,
        )
        parse_mock.return_value = SimpleNamespace(
            bozo=True,
            bozo_exception="minor XML parse error",
            entries=[
                SimpleNamespace(
                    title="Markets rally after earnings beat",
                    summary="<p>Global markets gain after results.</p>",
                    link="https://news.example/earnings",
                    source={"title": "Example News"},
                    published_parsed=(2026, 10, 11, 9, 0, 0, 0, 0, 0),
                ),
                SimpleNamespace(
                    title="Yesterday story",
                    link="https://news.example/yesterday",
                    published_parsed=(2026, 10, 10, 9, 0, 0, 0, 0, 0),
                ),
            ],
        )

        with self.assertLogs(level="WARNING") as log:
            news = _fetch_macro_feed(
                "Fallback source",
                "https://feeds.example/markets.xml",
                date(2026, 10, 11),
            )

        self.assertIn("minor XML parse error", log.output[0])
        self.assertEqual(len(news), 1)
        self.assertEqual(news[0].title, "Markets rally after earnings beat")
        self.assertEqual(news[0].source, "Example News")
        self.assertEqual(news[0].published.date(), date(2026, 10, 11))
        self.assertEqual(news[0].url, "https://news.example/earnings")
        self.assertEqual(news[0].summary, "Global markets gain after results.")

    def test_macro_feeds_include_bloomberg_and_investing_spain(self):
        self.assertEqual(
            MACRO_FEEDS,
            (
                (
                    "Yahoo Finance Markets",
                    "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC,%5EIXIC,%5EDJI&region=US&lang=en-US",
                ),
                (
                    "CNBC Top News",
                    "https://www.cnbc.com/id/100003114/device/rss/rss.html",
                ),
                (
                    "CNBC Finance",
                    "https://www.cnbc.com/id/10000664/device/rss/rss.html",
                ),
                ("MarketWatch", "https://feeds.marketwatch.com/marketwatch/topstories/"),
                ("Seeking Alpha", "https://seekingalpha.com/market_currents.xml"),
                ("WSJ Markets", "https://feeds.a.dj.com/rss/RSSMarketsMain.xml"),
                ("Bloomberg Markets", "https://feeds.bloomberg.com/markets/news.rss"),
                ("Investing.com España", "https://es.investing.com/rss/news.rss"),
            ),
        )

    @patch("daily_report._fetch_macro_feed")
    def test_collect_market_radar_sorts_newest_and_caps_total(self, fetch_mock):
        reference = datetime(2026, 10, 11, 12, 0, tzinfo=TIMEZONE)
        fetch_mock.side_effect = [
            [
                GlobalMarketNews(
                    title=f"{source} Headline {index}",
                    source=source,
                    published=reference - timedelta(minutes=index),
                    url=f"https://news.example/{index}",
                )
                for index in range(100)
            ]
            for source, _ in MACRO_FEEDS
        ]

        news = collect_market_radar(reference)

        self.assertEqual(len(news), MAX_MARKET_RADAR_ITEMS)
        self.assertEqual(len(news), 400)
        self.assertEqual(news[0].published, reference)
        self.assertEqual(
            news[-1].published,
            reference
            - timedelta(minutes=(MAX_MARKET_RADAR_ITEMS - 1) // len(MACRO_FEEDS)),
        )
        self.assertEqual(fetch_mock.call_count, len(MACRO_FEEDS))

    @patch("daily_report._fetch_macro_feed")
    def test_collect_market_radar_deduplicates_normalized_titles(self, fetch_mock):
        reference = datetime(2026, 10, 11, 12, 0, tzinfo=TIMEZONE)
        feed_patch = patch(
            "daily_report.MACRO_FEEDS",
            (
                ("Feed A", "https://news.example/a"),
                ("Feed B", "https://news.example/b"),
                ("Feed C", "https://news.example/c"),
            ),
        )
        feed_patch.start()
        self.addCleanup(feed_patch.stop)
        fetch_mock.side_effect = [
            [
                GlobalMarketNews(
                    title="Fed holds rates steady!",
                    source="Feed A",
                    published=reference,
                    url="https://news.example/a/1",
                )
            ],
            [
                GlobalMarketNews(
                    title=" fed   HOLDS rates steady ",
                    source="Feed B",
                    published=reference - timedelta(minutes=1),
                    url="https://news.example/b/1",
                )
            ],
            [
                GlobalMarketNews(
                    title="Markets rise after earnings",
                    source="Feed C",
                    published=reference - timedelta(minutes=2),
                    url="https://news.example/c/1",
                )
            ],
        ]

        news = collect_market_radar(reference)

        self.assertEqual(
            [item.title for item in news],
            ["Fed holds rates steady!", "Markets rise after earnings"],
        )
        self.assertEqual(fetch_mock.call_count, 3)

    def test_analysis_inputs_include_up_to_max_headlines(self):
        published = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
        report = StockReport(
            Company("Example", "EX"),
            headlines=[
                Headline(
                    title=f"Headline {index}",
                    url=f"https://news.example/{index}",
                    source="Example News",
                    published=published,
                    sentiment=0.1,
                )
                for index in range(MAX_HEADLINES + 2)
            ],
        )

        inputs = _analysis_inputs([report], [])

        self.assertEqual(len(inputs["watchlist"][0]["headlines"]), MAX_HEADLINES)


    @patch("daily_report.fetch_financial_news")
    def test_collect_financial_news_caps_items_at_the_gemini_limit(self, fetch_mock):
        companies = tuple(
            Company(f"Company {index}", f"T{index}")
            for index in range(30)
        )
        published = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
        fetch_mock.side_effect = lambda company, _report_date: [
            FinancialNewsItem(
                ticker=company.ticker or "",
                company=company.name,
                title=f"{company.ticker} headline {headline_index}",
                summary="Summary",
                url=f"https://news.example/{company.ticker}/{headline_index}",
                published=published,
            )
            for headline_index in range(MAX_HEADLINES)
        ]

        news = collect_financial_news(companies, published.date())

        self.assertEqual(len(news), MAX_GEMINI_NEWS_ITEMS)
        self.assertEqual(fetch_mock.call_count, len(companies))

    @patch("daily_report.fetch_headlines")
    @patch("daily_report.fetch_financial_news")
    def test_recent_portfolio_news_prioritizes_positions_and_previous_afternoon(
        self,
        yahoo_mock,
        google_mock,
    ):
        reference = datetime(2026, 10, 12, 9, 30, tzinfo=TIMEZONE)
        portfolio_company = Company("NVIDIA", "NVD.SG")
        yahoo_mock.return_value = [
            FinancialNewsItem(
                ticker="NVD.SG",
                company="NVIDIA",
                title="NVIDIA results update",
                summary="New guidance",
                url="https://finance.yahoo.com/news/nvidia",
                published=reference - timedelta(hours=18),
            )
        ]
        google_mock.return_value = ([], None)

        news = collect_recent_portfolio_news(
            (portfolio_company,),
            reference,
            window_hours=48,
        )

        self.assertEqual(len(news), 1)
        self.assertEqual(news[0].ticker, "NVD.SG")
        self.assertGreater(news[0].published, reference - timedelta(hours=48))
        yahoo_mock.assert_called_once()
        self.assertEqual(yahoo_mock.call_args.kwargs["window_hours"], 48)

    def test_analysis_inputs_round_daily_and_period_returns_to_two_decimals(self):
        quote = Quote(
            daily_change_pct=1.234567,
            peg_ratio=0.8,
        )
        position = PortfolioPosition(
            PortfolioAsset("Example", "EX", 1, 100, "EUR"),
            returns_pct={"1D": -0.456789, "1M": 3.210987},
            max_return_pct=12.345678,
        )
        report = StockReport(
            Company("Example", "EX"),
            quote=quote,
        )

        inputs = _analysis_inputs([report], [position])
        row = inputs["portfolio"][0]

        self.assertEqual(row["daily_change_pct"], 1.23)
        self.assertEqual(row["returns_pct"]["1D"], -0.46)
        self.assertEqual(row["returns_pct"]["1M"], 3.21)
        self.assertEqual(row["max_return_pct"], 12.35)

    def test_telegram_text_and_bullets_preserve_punctuation_and_percentages(self):
        cleaned = _telegram_clean_text(
            "[HECHO] NVIDIA sube 21,9 % sin cambios .",
        )

        self.assertNotIn(" .", cleaned)
        self.assertIn("21,9 %", cleaned)
        bullets = _telegram_bullets(
            "NVIDIA sube 21,9 % después de resultados sólidos "
            "y mantiene una tesis positiva pese a la volatilidad."
        )
        joined = "\n".join(bullets)
        self.assertIn("21,9 %", joined)

    def test_prompt_template_contains_concision_rounding_and_position_causality(self):
        self.assertIn("2 decimales", PROMPT_TEMPLATE)
        self.assertIn("+0,20 %", PROMPT_TEMPLATE)
        self.assertIn("telegram_summary máximo 55 palabras", PROMPT_TEMPLATE)
        self.assertIn("120–180 palabras", PROMPT_TEMPLATE)
        self.assertIn("por qué hoy", PROMPT_TEMPLATE)

    @patch("daily_report.feedparser.parse")
    @patch("daily_report.requests.get")
    def test_collect_web_verification_adds_bing_and_finviz_discrepancies(
        self,
        get_mock,
        feed_parse_mock,
    ):
        company = Company("Example Corp", "EX.SG", "EX")
        report = StockReport(
            company=company,
            quote=Quote(
                forward_pe=10,
                peg_ratio=1.0,
                target_mean_native=100,
                target_currency="USD",
                extra={
                    "rsi14": 45,
                    "earnings_date": "2026-11-20",
                },
            ),
        )
        position = PortfolioPosition(
            asset=PortfolioAsset(
                name=company.name,
                ticker=company.ticker or "",
                shares=1,
                investment_eur=100,
                currency="EUR",
            )
        )
        published = (2026, 11, 16, 10, 0, 0, 0, 0, 0)
        feed_parse_mock.return_value = SimpleNamespace(
            entries=[
                SimpleNamespace(
                    title="Fresh earnings outlook",
                    link="https://news.example/fresh",
                    source=SimpleNamespace(title="Example News"),
                    published_parsed=published,
                ),
                SimpleNamespace(
                    title="Existing Yahoo headline",
                    link="https://news.example/duplicate",
                    source=SimpleNamespace(title="Example News"),
                    published_parsed=published,
                ),
            ],
            bozo=False,
        )
        finviz_html = b"""
            <table class="snapshot-table2">
              <tr><td>Forward P/E</td><td>20.00</td>
                  <td>PEG</td><td>1.20</td></tr>
              <tr><td>RSI (14)</td><td>55.00</td>
                  <td>Target Price</td><td>120.00</td></tr>
              <tr><td>Earnings</td><td>Nov 21 AMC</td></tr>
            </table>
        """

        def response_for(url, **_kwargs):
            content = finviz_html if "finviz.com" in url else b"<rss/>"
            return SimpleNamespace(
                content=content,
                raise_for_status=lambda: None,
            )

        get_mock.side_effect = response_for
        existing_news = [
            FinancialNewsItem(
                ticker=company.ticker or "",
                company=company.name,
                title="Existing Yahoo headline",
                summary="",
                url="https://news.example/yahoo",
                published=datetime(2026, 11, 16, 10, tzinfo=timezone.utc),
            )
        ]

        verification = collect_web_verification(
            [report],
            [position],
            existing_news,
        )

        self.assertEqual(verification["status"], "collected")
        self.assertIn("sin Google Search Grounding", verification["method"])
        asset_verification = verification["companies"][0]
        self.assertEqual(
            [item["title"] for item in asset_verification["additional_headlines"]],
            ["Fresh earnings outlook"],
        )
        self.assertEqual(asset_verification["secondary_metrics"]["rsi14"], 55)
        self.assertEqual(
            {item["metric"] for item in asset_verification["discrepancies"]},
            {"Forward P/E", "PEG", "Target Price", "Earnings Date"},
        )
        self.assertEqual(
            asset_verification["source_status"]["Finviz"],
            "ok",
        )

    @patch("daily_report.requests.get", side_effect=requests.Timeout("offline"))
    def test_collect_web_verification_degrades_on_network_failure(self, get_mock):
        company = Company("Example Corp", "EX.SG", "EX")
        report = StockReport(company=company)
        position = PortfolioPosition(
            asset=PortfolioAsset(
                name=company.name,
                ticker=company.ticker or "",
                shares=1,
                investment_eur=100,
                currency="EUR",
            )
        )

        with self.assertLogs(level="WARNING"):
            verification = collect_web_verification(
                [report],
                [position],
                [],
            )

        self.assertEqual(verification["status"], "unavailable")
        self.assertEqual(get_mock.call_count, 2)

    @patch(
        "daily_report._fetch_macro_feed",
        side_effect=[requests.Timeout("feed timeout"), []],
    )
    def test_collect_market_radar_omits_failed_feed_and_continues(self, fetch_mock):
        two_feeds_patch = patch(
            "daily_report.MACRO_FEEDS",
            MACRO_FEEDS[:2],
        )
        two_feeds_patch.start()
        self.addCleanup(two_feeds_patch.stop)

        news = collect_market_radar(
            datetime(2026, 10, 11, 12, 0, tzinfo=TIMEZONE)
        )

        self.assertEqual(news, [])
        self.assertEqual(fetch_mock.call_count, 2)

    def test_analysis_prompt_uses_technical_fallback_when_news_are_missing(self):
        prompt = build_analysis_prompt(
            {},
            datetime(2026, 10, 11, 12, 0, tzinfo=TIMEZONE),
        )

        self.assertIn("Aquí tienes las noticias de hoy:", prompt)
        self.assertIn("No se recibieron noticias recientes del RSS.", prompt)
        self.assertIn("haz un análisis técnico básico", prompt)
        self.assertIn("global_market_radar", prompt)
        self.assertIn(
            "global_market_radar (que contiene titulares en inglés y español)",
            prompt,
        )
        self.assertIn("external_ideas", prompt)

    def test_market_session_series_uses_exchange_date_not_a_rolling_24_hour_window(self):
        index = pd.to_datetime(
            [
                "2026-10-07 20:55:00+00:00",
                "2026-10-08 01:00:00+00:00",
                "2026-10-08 14:30:00+00:00",
            ]
        )
        series = pd.Series([101, 102, 103], index=index)

        session = _market_session_series(
            series,
            date(2026, 10, 7),
            "America/New_York",
        )

        self.assertEqual(session.tolist(), [101, 102])

    @patch("daily_report.yf.download")
    def test_collect_chart_data_aggregates_intraday_returns_for_watchlist_and_portfolio(self, download_mock):
        index = pd.date_range(
            "2026-10-07 08:00",
            periods=2,
            freq="5min",
            tz="UTC",
        )
        columns = pd.MultiIndex.from_product(
            [["AAA", "BBB"], ["Close"]],
            names=["Ticker", "Price"],
        )
        history = pd.DataFrame(
            [[101, 99], [102, 98]],
            index=index,
            columns=columns,
        )
        download_mock.return_value = history
        reports = [
            StockReport(
                Company("Alpha", "AAA"),
                quote=Quote(
                    current_price_eur=102,
                    previous_close=100,
                    daily_change_pct=2,
                ),
            ),
            StockReport(
                Company("Beta", "BBB"),
                quote=Quote(
                    current_price_eur=98,
                    previous_close=100,
                    daily_change_pct=-2,
                ),
            ),
        ]
        portfolio = [
            PortfolioPosition(
                asset=PortfolioAsset("Alpha", "AAA", 1, 100, "EUR"),
                prices_eur={"Hoy": 102, "1D": 100},
                returns_pct={"1D": 2},
            )
        ]

        charts = collect_chart_data(reports, portfolio)

        self.assertEqual(len(charts.watchlist), 2)
        self.assertEqual([point["value"] for point in charts.watchlist_series], [0, 0])
        for actual, expected in zip(
            [point["value"] for point in charts.portfolio_series],
            [1, 2],
            strict=True,
        ):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(charts.portfolio[0]["ticker"], "AAA")
        for actual, expected in zip(
            [point["value"] for point in charts.sparklines["AAA"]],
            [1, 2],
            strict=True,
        ):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(download_mock.call_count, 2)

    @patch("daily_report.yf.download", return_value=pd.DataFrame())
    def test_collect_chart_data_prefers_ls_intraday_series(self, _download_mock):
        now = datetime(2026, 11, 3, 10, 15, tzinfo=TIMEZONE)
        report = StockReport(
            Company("SpaceX", "SPX.SG", "SPCX", "US84615Q1031", 4796122),
            quote=Quote(
                current_price_native=110,
                previous_close=100,
                current_price_eur=110,
                previous_close_eur=100,
                daily_change_pct=10,
                market_date=now.date(),
                market_timezone=TIMEZONE.key,
                currency="EUR",
                price_ticker="SPX.SG",
                intraday_series=[
                    (now - timedelta(minutes=5), 105),
                    (now, 110),
                ],
            ),
        )

        charts = collect_chart_data([report], [])

        for actual, expected in zip(
            [point["value"] for point in charts.sparklines["SPX.SG"]],
            [5, 10],
            strict=True,
        ):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(
            [point["value"] for point in charts.watchlist_series],
            [5, 10],
            strict=True,
        ):
            self.assertAlmostEqual(actual, expected)

    @patch("daily_report.yf.download")
    def test_portfolio_intraday_series_is_value_weighted_and_compared_to_benchmarks(
        self, download_mock
    ):
        intraday_index = pd.date_range(
            "2026-10-07 08:00", periods=2, freq="5min", tz="UTC"
        )
        tickers = ["AAA", "BBB", "SXR8.DE", "EUNL.DE"]
        intraday_columns = pd.MultiIndex.from_product(
            [tickers, ["Close"]], names=["Ticker", "Price"]
        )
        intraday = pd.DataFrame(
            [
                [110, 90, 102, 99],
                [111, 91, 103, 98],
            ],
            index=intraday_index,
            columns=intraday_columns,
        )
        daily_index = pd.date_range("2026-10-06", periods=2, freq="D")
        daily_columns = pd.MultiIndex.from_product(
            [["SXR8.DE", "EUNL.DE"], ["Close"]],
            names=["Ticker", "Price"],
        )
        daily = pd.DataFrame(
            [[100, 100], [101, 100]],
            index=daily_index,
            columns=daily_columns,
        )
        download_mock.side_effect = [intraday, daily]
        reports = [
            StockReport(Company("Alpha", "AAA"), quote=Quote(previous_close=100)),
            StockReport(Company("Beta", "BBB"), quote=Quote(previous_close=100)),
        ]
        portfolio = [
            PortfolioPosition(
                PortfolioAsset("Alpha", "AAA", 1, 90, "EUR"),
                prices_eur={"1D": 100},
                current_value_eur=90,
            ),
            PortfolioPosition(
                PortfolioAsset("Beta", "BBB", 1, 10, "EUR"),
                prices_eur={"1D": 100},
                current_value_eur=10,
            ),
        ]

        charts = collect_chart_data(reports, portfolio)

        self.assertAlmostEqual(charts.portfolio_series[0]["value"], 8.0)
        self.assertEqual(
            [item["name"] for item in charts.benchmark_series],
            ["S&P 500 EUR", "MSCI World EUR"],
        )

    @patch("daily_report.yf.download")
    def test_portfolio_usd_intraday_series_includes_eur_fx_move(self, download_mock):
        index = pd.date_range(
            "2026-10-07 08:00", periods=1, freq="5min", tz="UTC"
        )
        intraday_columns = pd.MultiIndex.from_tuples(
            [
                ("AAA", "Close"),
                ("USDEUR=X", "Close"),
                ("SXR8.DE", "Close"),
                ("EUNL.DE", "Close"),
            ],
            names=["Ticker", "Price"],
        )
        intraday = pd.DataFrame([[110, 0.91, 102, 99]], index=index, columns=intraday_columns)
        daily_index = pd.date_range("2026-10-06", periods=2, freq="D")
        daily_columns = pd.MultiIndex.from_tuples(
            [
                ("USDEUR=X", "Close"),
                ("SXR8.DE", "Close"),
                ("EUNL.DE", "Close"),
            ],
            names=["Ticker", "Price"],
        )
        daily = pd.DataFrame(
            [[0.90, 100, 100], [0.90, 101, 100]],
            index=daily_index,
            columns=daily_columns,
        )
        download_mock.side_effect = [intraday, daily]
        report = StockReport(
            Company("US company", "AAA"),
            quote=Quote(previous_close=100, currency="USD"),
        )
        portfolio = [
            PortfolioPosition(
                PortfolioAsset("US company", "AAA", 1, 90, "USD"),
                prices_eur={"1D": 90},
                current_value_eur=100,
            )
        ]

        charts = collect_chart_data([report], portfolio)

        self.assertAlmostEqual(charts.portfolio_series[0]["value"], (110 * 0.91 / 90 - 1) * 100)

    @patch("daily_report.calculate_portfolio_risk_metrics", return_value=None)
    @patch("daily_report.yf.download")
    def test_chart_history_converts_usd_primary_ticker_for_eur_position(
        self, download_mock, risk_metrics_mock
    ):
        daily_index = pd.date_range("2026-10-05", periods=2, freq="D")
        daily_columns = pd.MultiIndex.from_product(
            [["EX", "USDEUR=X", "SXR8.DE", "EUNL.DE"], ["Close"]],
            names=["Ticker", "Price"],
        )
        daily = pd.DataFrame(
            [[100, 0.9, 100, 100], [110, 0.8, 101, 102]],
            index=daily_index,
            columns=daily_columns,
        )
        download_mock.side_effect = [pd.DataFrame(), daily]
        company = Company("Example", "EUR.SG", "EX")
        report = StockReport(
            company,
            quote=Quote(currency="USD", price_ticker="EX"),
        )
        portfolio = [
            PortfolioPosition(
                PortfolioAsset("Example", "EUR.SG", 1, 90, "EUR"),
                current_value_eur=90,
            )
        ]

        collect_chart_data([report], portfolio)

        historical_closes = risk_metrics_mock.call_args.args[1]
        self.assertEqual(
            historical_closes["EUR.SG"],
            [(date(2026, 10, 5), 90), (date(2026, 10, 6), 88)],
        )

    @patch("daily_report.calculate_portfolio_risk_metrics", return_value=None)
    @patch("daily_report.yf.download")
    def test_chart_history_converts_eur_primary_ticker_for_usd_account_position(
        self, download_mock, risk_metrics_mock
    ):
        daily_index = pd.date_range("2026-10-05", periods=2, freq="D")
        daily_columns = pd.MultiIndex.from_product(
            [["MLB1.SG", "USDEUR=X", "SXR8.DE", "EUNL.DE"], ["Close"]],
            names=["Ticker", "Price"],
        )
        daily = pd.DataFrame(
            [[90, 0.9, 100, 100], [88, 0.8, 101, 102]],
            index=daily_index,
            columns=daily_columns,
        )
        download_mock.side_effect = [pd.DataFrame(), daily]
        report = StockReport(
            Company("MercadoLibre", "MLB1.SG", "MELI"),
            quote=Quote(currency="EUR", price_ticker="MLB1.SG"),
        )
        portfolio = [
            PortfolioPosition(
                PortfolioAsset("MercadoLibre", "MELI", 1, 5, "USD"),
                current_value_eur=90,
            )
        ]

        collect_chart_data([report], portfolio)

        historical_closes = risk_metrics_mock.call_args.args[1]
        self.assertEqual(
            historical_closes["MELI"],
            [(date(2026, 10, 5), 100), (date(2026, 10, 6), 110)],
        )

    @patch("daily_report.yf.download", return_value=pd.DataFrame())
    def test_portfolio_heatmap_items_use_portfolio_weights_and_quote_freshness(
        self, _download_mock
    ):
        reports = [
            StockReport(
                Company("Current asset", "CUR"),
                quote=Quote(
                    daily_change_pct=1.5,
                    market_date=date(2026, 10, 9),
                    market_timezone="Europe/Paris",
                ),
            ),
            StockReport(
                Company("Stale asset", "OLD"),
                quote=Quote(
                    daily_change_pct=9,
                    market_date=date(2026, 10, 8),
                    market_timezone="America/New_York",
                ),
            ),
        ]
        portfolio = [
            PortfolioPosition(
                asset=PortfolioAsset("Current asset", "CUR", 1, 50, "EUR"),
                returns_pct={
                    "1D": 1.5,
                    "1W": 2.5,
                    "1M": 3.5,
                    "6M": 8,
                    "1Y": 20,
                },
                max_return_pct=25,
                current_value_eur=50,
                price_date=date(2026, 10, 9),
            ),
            PortfolioPosition(
                asset=PortfolioAsset("Stale asset", "OLD", 1, 50, "USD"),
                current_value_eur=50,
                price_date=date(2026, 10, 8),
            ),
        ]

        charts = collect_chart_data(reports, portfolio)
        html = render_dashboard(
            reports,
            generated_at=datetime(2026, 10, 9, 10, 0, tzinfo=TIMEZONE),
            portfolio=portfolio,
            chart_data=charts,
        )
        payload = json.loads(
            html.split('id="dashboard-chart-data">', 1)[1].split("</script>", 1)[0]
        )

        self.assertEqual(
            [item["weight_pct"] for item in charts.portfolio],
            [50, 50],
        )
        self.assertEqual(
            [item["current_day"] for item in payload["portfolio"]],
            [True, False],
        )
        self.assertEqual(
            payload["portfolio"][0]["returns_pct_by_period"],
            {
                "1D": 1.5,
                "1W": 2.5,
                "1M": 3.5,
                "6M": 8.0,
                "1Y": 20.0,
                "MAX": 25.0,
                "YTD": None,
            },
        )
        self.assertIsNone(payload["portfolio"][1]["change_pct"])
        self.assertIn(".attr('class', 'heatmap-name')", html)
        self.assertIn("Number(item.weight_pct)", html)
        self.assertIn("'var(--bg)'", html)
        self.assertIn(
            ".heatmap-name, .heatmap-return { fill: #000000; stroke: none;",
            html,
        )
        self.assertIn(
            '.heatmap-name { font-family: system-ui, "Segoe UI", sans-serif; font-size: 11px; font-weight: 600; }',
            html,
        )
        self.assertIn("Math.min(13, boxHeight * 0.21", html)
        self.assertIn(".heatmap-return { font-size: 10px; font-weight: 500;", html)
        self.assertIn("const nameLabels = groups.filter((item) => item.data.current_day)", html)
        self.assertIn(
            "behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches",
            html,
        )
        self.assertIn("@media (prefers-reduced-motion: reduce)", html)
        self.assertIn('<a class="skip-link" href="#main-content">', html)
        self.assertIn(".attr('role', 'link')", html)
        self.assertIn("window.DashboardPortfolioHeatmapSelect?.(period)", html)
        self.assertIn("d3.scaleThreshold().domain(scale.thresholds).range(scale.colors)", html)
        self.assertIn('<option value="YTD">YTD</option>', html)

    def test_dashboard_includes_safe_reduced_motion_liquid_webgl_background(self):
        html = render_dashboard([])
        public_html = render_dashboard([], private_view=False)

        self.assertIn(
            '<body>\n  <canvas id="liquid-bg" aria-hidden="true"></canvas>',
            html,
        )
        self.assertIn(
            '<body>\n  <canvas id="liquid-bg" aria-hidden="true"></canvas>',
            public_html,
        )
        self.assertLess(
            html.find('<canvas id="liquid-bg"'),
            html.find('<a class="skip-link"'),
        )
        self.assertIn(
            "#liquid-bg { position: fixed; inset: 0; width: 100%; height: 100%; z-index: 0;",
            html,
        )
        self.assertIn("body { width: 100%; min-width: 0; margin: 0; background: transparent;", html)
        self.assertIn(".shell { position: relative; z-index: 1;", html)
        self.assertIn("float t = u_time * 0.25;", html)
        self.assertIn("d = smin(d, length(uv - vec2(sin(t * 0.9)", html)
        self.assertIn("vec3 bg   = vec3(0.031, 0.035, 0.045);", html)
        self.assertIn("vec3 core = vec3(0.062, 0.090, 0.145);", html)
        self.assertIn("vec3 glow = vec3(0.240, 0.335, 0.480);", html)
        self.assertIn("float rim = exp(d * 13.0) * inside;", html)
        self.assertIn("glow * rim * 0.62", html)
        self.assertIn("gl.getShaderParameter(shader, gl.COMPILE_STATUS)", html)
        self.assertIn("gl.getProgramParameter(program, gl.LINK_STATUS)", html)
        self.assertIn("document.documentElement.style.backgroundColor = '#08090c';", html)
        self.assertIn("Math.min(window.devicePixelRatio || 1, 1.5)", html)
        self.assertIn(
            "window.matchMedia('(prefers-reduced-motion: reduce)')",
            html,
        )
        self.assertIn("document.addEventListener('visibilitychange', syncMotion)", html)

    @patch("daily_report.yf.download", return_value=pd.DataFrame())
    def test_portfolio_heatmap_uses_watchlist_daily_return_and_purchase_return_for_max(
        self, _download_mock
    ):
        today = datetime.now(TIMEZONE).date()
        report = StockReport(
            Company("Current asset", "CUR"),
            quote=Quote(
                daily_change_pct=1.5,
                market_date=today,
                market_timezone=TIMEZONE.key,
            ),
        )
        position = PortfolioPosition(
            asset=PortfolioAsset("Current asset", "CUR", 1, 100, "EUR"),
            returns_pct={
                "1D": -0.5,
                "1W": 5,
                "1M": 10,
                "6M": 20,
                "1Y": 25,
            },
            current_value_eur=140,
            max_return_pct=40,
            price_date=today,
            market_timezone=TIMEZONE.key,
        )

        charts = collect_chart_data([report], [position])
        html = render_dashboard(
            [report],
            generated_at=datetime.now(TIMEZONE),
            portfolio=[position],
            chart_data=charts,
        )
        payload = json.loads(
            html.split('id="dashboard-chart-data">', 1)[1].split("</script>", 1)[0]
        )
        heatmap_position = payload["portfolio"][0]

        self.assertEqual(heatmap_position["change_pct"], 1.5)
        self.assertEqual(
            heatmap_position["returns_pct_by_period"],
            {
                "1D": -0.5,
                "1W": 5.0,
                "1M": 10.0,
                "6M": 20.0,
                "1Y": 25.0,
                "MAX": 40.0,
                "YTD": None,
            },
        )
        self.assertIn("MAX desde compra", html)

    @patch("daily_report.calculate_portfolio_risk_metrics", return_value=None)
    @patch("daily_report.yf.download")
    def test_portfolio_heatmap_calculates_ytd_return_from_eur_closes(
        self, download_mock, _risk_metrics_mock
    ):
        today = datetime.now(TIMEZONE).date()
        tickers = ["YTD", *(ticker for _, ticker in MARKET_BENCHMARKS)]
        columns = pd.MultiIndex.from_product(
            [tickers, ["Close"]], names=["Ticker", "Price"]
        )
        index = pd.DatetimeIndex(
            [date(today.year, 1, 1), today],
        )
        history = pd.DataFrame(
            [[100] * len(tickers), [100] * len(tickers)],
            index=index,
            columns=columns,
        )
        download_mock.side_effect = [pd.DataFrame(), history]
        position = PortfolioPosition(
            asset=PortfolioAsset("YTD asset", "YTD", 1, 100, "EUR"),
            prices_eur={"Hoy": 110},
            current_value_eur=110,
            price_date=today,
        )

        charts = collect_chart_data([], [position])

        expected_return = (
            0.0 if today == date(today.year, 1, 1) else 10.0
        )
        self.assertAlmostEqual(
            charts.portfolio[0]["returns_pct_by_period"]["YTD"],
            expected_return,
        )

    @patch("daily_report.yf.download", return_value=pd.DataFrame())
    def test_heatmap_payload_uses_short_asset_names(self, _download_mock):
        reports = [
            StockReport(Company("Core MSCI World USD (Acc)", "EUNL.DE")),
            StockReport(Company("Palantir Technologies", "PLTR")),
            StockReport(Company("Marvell Technology", "MRVL")),
            StockReport(Company("Space Innovators USD (Acc)", "JEDI")),
        ]

        charts = collect_chart_data(reports, [])
        html = render_dashboard(reports, chart_data=charts)
        payload = json.loads(
            html.split('id="dashboard-chart-data">', 1)[1].split("</script>", 1)[0]
        )

        self.assertEqual(
            [item["name"] for item in charts.watchlist],
            ["MSCI World", "Palantir", "Marvell", "Space Innovators"],
        )
        self.assertEqual(
            [item["name"] for item in payload["watchlist"]],
            ["MSCI World", "Palantir", "Marvell", "Space Innovators"],
        )
        self.assertIn('id="card-EUNL.DE"', html)
        self.assertIn('id="card-PLTR"', html)

    @patch("daily_report.yf.download", return_value=pd.DataFrame())
    def test_portfolio_heatmap_shortens_world_information_technology(self, _download_mock):
        position = PortfolioPosition(
            asset=PortfolioAsset(
                "MSCI World Information Technology USD (Acc)",
                "XDWT.DE",
                1,
                100,
                "EUR",
            ),
            prices_eur={"Hoy": 100, "1D": 99},
            returns_pct={"1D": 1.01},
            current_value_eur=100,
            price_date=date(2026, 10, 26),
            market_timezone=TIMEZONE.key,
        )

        charts = collect_chart_data([], [position])
        html = render_dashboard([], portfolio=[position], chart_data=charts)
        payload = json.loads(
            html.split('id="dashboard-chart-data">', 1)[1].split("</script>", 1)[0]
        )

        self.assertEqual(charts.portfolio[0]["name"], "World IT")
        self.assertEqual(payload["portfolio"][0]["name"], "World IT")

    def test_risk_popover_typography_and_secondary_level_layout_are_scoped(self):
        position = PortfolioPosition(
            asset=PortfolioAsset("Example", "EX", 1, 100, "EUR"),
            prices_eur={"Hoy": 100},
            risk_zones=RiskZones(
                status="ok",
                atr_pct=2,
                review_eur=95,
                review_pct=-5,
                target_eur=110,
                target_pct=10,
                atr_days=ATR_WINDOW,
                atr_multiplier=ATR_MULTIPLIER,
                peak_window=PEAK_WINDOW,
                reward_risk=REWARD_RISK_RATIO,
            ),
        )
        html = render_dashboard([], portfolio=[position])

        self.assertIn(
            "background: var(--surface); color: var(--text-primary); "
            "font-weight: 400;",
            html,
        )
        self.assertIn(
            ".portfolio-asset-main { display: flex; flex: 1 1 auto; "
            "flex-direction: column; gap: 6px; min-width: 0; }",
            html,
        )
        self.assertNotIn(".portfolio-table tbody th span { display: block;", html)
        self.assertIn(
            '<strong>Desde máximos de 22 sesiones:</strong> '
            '<span data-risk-secondary-level-text>95.00 €</span> '
            '(<span data-risk-secondary-pct>-5.00%</span>)',
            html,
        )

    def test_heatmap_labels_are_clipped_and_mobile_layout_is_fluid(self):
        html = render_dashboard([])

        self.assertIn("@media (max-width: 420px)", html)
        self.assertIn("width: min(100%, 1440px);", html)
        self.assertIn(".heatmap-chart { display: block; width: 100%; max-width: 100%;", html)
        self.assertNotIn("getComputedTextLength", html)
        self.assertNotIn("label.style('display', 'none')", html)
        self.assertIn("Math.max(3,", html)
        self.assertIn("nameLabels.append('tspan')", html)
        self.assertIn(".attr('clip-path', (item) => `url(#${item.clipId})`)", html)
        self.assertIn(".attr('text-anchor', 'middle')", html)
        self.assertIn("renderHeatmap('watchlist-heatmap', payload.watchlist)", html)
        self.assertIn("renderHeatmap('portfolio-heatmap', payload.portfolio, true, portfolioPeriod)", html)
        self.assertIn("thresholds: [-1.25, -0.75, -0.25, 0.25, 0.75, 1.25]", html)
        self.assertIn("thresholds: [-5.5, -3, -0.875, 0.875, 3, 5.5]", html)
        self.assertIn("thresholds: [-20.5, -10.5, -2.75, 2.75, 10.5, 20.5]", html)

    @patch("daily_report.requests.post")
    def test_analyze_portfolio_calls_standard_flash_api_with_portfolio_and_watchlist(self, post_mock):
        reports = [
            StockReport(
                Company("Example Inc.", "EX"),
                quote=Quote(
                    current_price_eur=42,
                    daily_change_pct=1.2,
                    peg_ratio=1.4,
                    analyst_consensus="Compra",
                    target_mean_eur=50,
                    sector="Technology",
                    extra={
                        "earnings_date": "2026-10-20",
                        "pct_from_52w_high": -12.5,
                    },
                ),
                news_sentiment=0.3,
            )
        ]
        portfolio = [
            PortfolioPosition(
                asset=PortfolioAsset("Example Inc.", "EX", 2, 80, "EUR"),
                prices_eur={"Hoy": 42},
                current_value_eur=84,
            )
        ]
        result = {
            "portfolio_assessment": "Posición pequeña y positiva.",
            "diversification": "Falta diversificación.",
            "recommended_changes": "Evitar concentrar más en tecnología.",
            "position_analysis": [
                {
                    "ticker": "EX",
                    "name": "Example Inc.",
                    "action": "MANTENER",
                    "reason": "La variación diaria es del 1,2%; no hay catalizador confirmado.",
                }
            ],
            "top_buys": [
                {"ticker": "EX", "name": "Example Inc.", "reason": "Datos favorables."},
                {"ticker": "FAKE", "name": "Invented Co.", "reason": "No está en lista."},
            ],
            "sell_candidates": [
                {"ticker": "FAKE", "name": "Invented Co.", "reason": "No está en cartera."}
            ],
            "market_context": "Sentimiento positivo.",
            "risks": [],
            "external_ideas": [
                {
                    "category": "<script>alert(1)</script>",
                    "examples": "ETF global & defensivo",
                    "reason": "Diversifica <b>riesgo</b>.",
                }
            ],
        }
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )
        self.collect_news_mock.return_value = [
            FinancialNewsItem(
                ticker="EX",
                company="Example Inc.",
                title="Example announces quarterly results",
                summary="Revenue rises year over year.",
                url="https://finance.yahoo.com/news/example",
                published=datetime(2026, 10, 11, 10, 0, tzinfo=timezone.utc),
            )
        ]
        self.collect_radar_mock.return_value = [
            GlobalMarketNews(
                title="Global markets set new record",
                source="CNBC Top News",
                published=datetime(2026, 10, 11, 11, 0, tzinfo=timezone.utc),
                url="https://www.cnbc.com/example",
                summary="Markets climbed after company earnings.",
            )
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            dip_candidates = [
                {"ticker": "EX", "name": "Example Inc.", "score": 4}
            ]
            analysis = analyze_portfolio(
                reports,
                portfolio,
                api_key="secret-test-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
                deterministic_signals={
                    "dip_candidates": dip_candidates,
                    "price_floors": {},
                },
            )

        self.assertEqual(
            self.collect_web_verification_mock.call_args.kwargs["dip_candidates"],
            dip_candidates,
        )
        self.assertEqual(analysis.portfolio_assessment, "Posición pequeña y positiva.")
        self.assertEqual([item["ticker"] for item in analysis.top_buys], ["EX"])
        self.assertEqual(analysis.sell_candidates, [])
        self.assertEqual(len(analysis.external_ideas), 1)
        self.assertTrue(any("Se omitieron recomendaciones" in risk for risk in analysis.risks))
        endpoint, = post_mock.call_args.args
        self.assertEqual(
            endpoint,
            "https://generativelanguage.googleapis.com/v1beta/interactions",
        )
        self.assertNotIn("secret-test-key", endpoint)
        self.assertEqual(post_mock.call_args.kwargs["headers"]["x-goog-api-key"], "secret-test-key")
        prompt = post_mock.call_args.kwargs["json"]["input"]
        self.assertIn("Aquí tienes las noticias de hoy:", prompt)
        self.assertIn("Example announces quarterly results", prompt)
        self.assertIn("Revenue rises year over year.", prompt)
        self.assertIn("https://finance.yahoo.com/news/example", prompt)
        self.assertIn('"global_market_radar": [', prompt)
        self.assertIn('"title": "Global markets set new record"', prompt)
        self.assertIn('"summary": "Markets climbed after company earnings."', prompt)
        self.assertIn('"source": "CNBC Top News"', prompt)
        self.assertIn('"url": "https://www.cnbc.com/example"', prompt)
        self.assertIn('"quantity": 2', prompt)
        self.assertIn('"price_eur": 42', prompt)
        self.assertIn('"global_news_sentiment": "Tono textual positivo"', prompt)
        self.assertIn('"sector": "Technology"', prompt)
        self.assertIn("3 a 5 mejores candidatas", prompt)
        self.assertIn('"external_ideas"', prompt)
        self.assertIn('"investment_base_eur": 80', prompt)
        self.assertIn('"weight_pct": 100.0', prompt)
        self.assertIn('"earnings_date"', prompt)
        hydrogen_body = post_mock.call_args.kwargs["json"]
        self.assertEqual(
            hydrogen_body["generation_config"],
            {"thinking_level": "high", "max_output_tokens": 65_536},
        )
        self.assertEqual(
            hydrogen_body["response_format"],
            {"type": "text", "mime_type": "application/json"},
        )
        self.assertFalse(hydrogen_body["store"])
        self.assertNotIn("tools", post_mock.call_args.kwargs["json"])

        html = render_dashboard(reports, portfolio=portfolio, analysis=analysis)
        self.assertIn("Análisis de cartera", html)
        self.assertIn("Posición pequeña y positiva.", html)
        self.assertIn("Análisis por posición", html)
        self.assertIn("La variación diaria es del 1,2%", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("Invented Co.", html)

    @patch("daily_report.requests.post")
    def test_analysis_excludes_selected_positions_and_includes_vix(self, post_mock):
        reports = [
            StockReport(Company("NVIDIA", "NVDA")),
            StockReport(Company("MercadoLibre", "MELI")),
            StockReport(Company("World Information Tech", "XDWT.DE")),
        ]
        portfolio = [
            PortfolioPosition(
                asset=PortfolioAsset("NVIDIA", "NVDA", 1, 100, "EUR"),
                prices_eur={"Hoy": 100},
                current_value_eur=100,
            ),
            PortfolioPosition(
                asset=PortfolioAsset("MercadoLibre", "MELI", 1, 100, "EUR"),
                prices_eur={"Hoy": 100},
                current_value_eur=100,
            ),
            PortfolioPosition(
                asset=PortfolioAsset("World Information Tech", "XDWT.DE", 1, 100, "EUR"),
                prices_eur={"Hoy": 100},
                current_value_eur=100,
            ),
        ]
        self.collect_news_mock.return_value = [
            FinancialNewsItem(
                ticker="NVDA",
                company="NVIDIA",
                title="NVIDIA reports results",
                summary="Revenue increased.",
                url="https://example.com/nvda",
                published=datetime(2026, 10, 11, 10, 0, tzinfo=timezone.utc),
            ),
            FinancialNewsItem(
                ticker="MELI",
                company="MercadoLibre",
                title="MercadoLibre reports results",
                summary="Revenue increased.",
                url="https://example.com/meli",
                published=datetime(2026, 10, 11, 10, 0, tzinfo=timezone.utc),
            ),
        ]
        self.fetch_vix_mock.return_value = {"price": 17.5, "change_pct": 1.2}
        result = {
            "portfolio_assessment": "Cartera concentrada en tecnología.",
            "diversification": "Una posición elegible.",
            "recommended_changes": "Mantener NVDA.",
            "position_analysis": [
                {
                    "ticker": "NVDA",
                    "name": "NVIDIA",
                    "action": "MANTENER",
                    "reason": "Sin catalizador confirmado.",
                }
            ],
            "top_buys": [],
            "external_ideas": [],
            "sell_candidates": [],
            "market_context": "VIX en 17,5.",
            "risks": [],
        }
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            analyze_portfolio(
                reports,
                portfolio,
                api_key="analysis-test-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
                send_telegram=False,
            )

        prompt = post_mock.call_args.kwargs["json"]["input"]
        prompt_data = json.loads(prompt.split("DATOS (JSON):\n", 1)[1])
        self.assertEqual(
            [item["ticker"] for item in prompt_data["portfolio"]],
            ["NVDA"],
        )
        self.assertEqual(
            [item["ticker"] for item in prompt_data["watchlist"]],
            ["NVDA"],
        )
        self.assertEqual(
            prompt_data["macro_indicators"]["vix"],
            {"price": 17.5, "change_pct": 1.2},
        )
        self.assertIn("NVIDIA reports results", prompt)
        self.assertNotIn("MercadoLibre reports results", prompt)

    @patch("daily_report.send_telegram_alert")
    @patch("daily_report.requests.post")
    def test_analysis_failure_never_sends_telegram(self, post_mock, telegram_mock):
        error_response = SimpleNamespace(
            status_code=503,
            json=lambda: {"error": {"message": "temporarily unavailable"}},
        )

        def raise_unavailable():
            raise requests.HTTPError(response=error_response)

        post_mock.return_value = SimpleNamespace(raise_for_status=raise_unavailable)
        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="analysis-failure-test-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertIsNotNone(analysis.warning)
        telegram_mock.assert_not_called()

    @patch("daily_report.requests.post")
    def test_gemini_model_not_found_retries_with_fallback_model(self, post_mock):
        unavailable = SimpleNamespace(
            status_code=404,
            json=lambda: {
                "error": {"message": "models/gemini-4-hydrogen is not found"}
            },
        )
        failed_response = SimpleNamespace(
            raise_for_status=lambda: (_ for _ in ()).throw(
                requests.HTTPError(response=unavailable)
            )
        )
        result = {
            "portfolio_assessment": "Evaluación válida",
            "diversification": "Diversificada",
            "recommended_changes": "Sin cambios",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto actual",
            "risks": [],
        }
        successful_response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )
        post_mock.side_effect = [failed_response, successful_response]

        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="test-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertEqual(analysis.portfolio_assessment, "Evaluación válida")
        self.assertEqual(
            [call.args[0] for call in post_mock.call_args_list],
            [
                "https://generativelanguage.googleapis.com/v1beta/interactions",
                "https://generativelanguage.googleapis.com/v1beta/models/"
                "gemini-3.8-flash:generateContent",
            ],
        )
        self.assertEqual(
            post_mock.call_args_list[0].kwargs["json"]["generation_config"],
            {"thinking_level": "high", "max_output_tokens": 65_536},
        )
        self.assertNotIn("tools", post_mock.call_args.kwargs["json"])

    def test_yahoo_quote_enrichment_and_optional_external_ideas_are_safe(self):
        now = datetime(2026, 10, 8, 12, 0, tzinfo=TIMEZONE)
        metrics = extra_quote_fields(
            {
                "currentPrice": 90,
                "fiftyTwoWeekHigh": 100,
                "fiftyTwoWeekLow": 60,
                "fiftyDayAverage": 80,
                "twoHundredDayAverage": 75,
                "marketCap": 2_000_000_000,
                "forwardPE": 20,
                "revenueGrowth": 0.12,
                "beta": 1.25,
                "dividendYield": 0.015,
                "earningsTimestamp": datetime(
                    2026, 10, 20, tzinfo=timezone.utc
                ).timestamp(),
                "exDividendDate": datetime(
                    2026, 10, 21, tzinfo=timezone.utc
                ).timestamp(),
                "industry": "Semiconductors",
            },
            now,
        )
        self.assertEqual(metrics["pct_from_52w_high"], -10.0)
        self.assertEqual(metrics["pct_above_52w_low"], 50.0)
        self.assertEqual(metrics["pct_vs_sma50"], 12.5)
        self.assertEqual(metrics["pct_vs_sma200"], 20.0)
        self.assertEqual(metrics["revenue_growth_pct"], 12.0)
        self.assertEqual(metrics["market_cap"], 2_000_000_000)
        self.assertEqual(metrics["dividend_yield_pct"], 1.5)
        self.assertEqual(metrics["earnings_date"], "2026-10-20")
        self.assertEqual(metrics["ex_dividend_date"], "2026-10-21")
        self.assertEqual(metrics["industry"], "Semiconductors")

        valid = {
            "category": "Salud",
            "examples": "<img src=x>",
            "reason": "Un hueco diversificador.",
        }
        excluded_idea = {
            "category": "Fintech",
            "examples": "MELI · MercadoLibre",
            "reason": "No debe aparecer en recomendaciones.",
        }
        ideas = parse_external_ideas(
            {
                "external_ideas": [
                    valid,
                    excluded_idea,
                    {"category": "inválida"},
                ]
            }
        )
        self.assertEqual(len(ideas), 1)
        safe_html = external_ideas_html(ideas)
        self.assertIn("&lt;img src=x&gt;", safe_html)
        self.assertNotIn("<img src=x>", safe_html)

    @patch("daily_report.requests.post")
    def test_gemini_request_sends_standard_payload_and_returns_response(self, post_mock):
        response = SimpleNamespace(raise_for_status=lambda: None)
        post_mock.return_value = response

        actual_response = post_gemini(
            "https://example.test",
            "key",
            "prompt",
            model="gemini-3.8-flash",
        )

        self.assertIs(actual_response, response)
        self.assertEqual(post_mock.call_count, 1)
        self.assertNotIn("tools", post_mock.call_args.kwargs["json"])
        self.assertEqual(post_mock.call_args.kwargs["timeout"], (10, 60))
        self.assertEqual(
            build_request_body("prompt", "gemini-4-hydrogen")["generation_config"],
            {"thinking_level": "high", "max_output_tokens": 65_536},
        )
        fallback_body = build_request_body("prompt", "gemini-3.8-flash")
        self.assertEqual(
            fallback_body["generationConfig"],
            {"responseMimeType": "application/json"},
        )
        self.assertNotIn("thinkingConfig", fallback_body["generationConfig"])

    @patch("daily_report.time.sleep")
    @patch("daily_report.count_gemini_tokens", return_value=200_001)
    @patch("daily_report.requests.post")
    def test_hydrogen_summarizes_oversized_context_then_waits_before_final_call(
        self,
        post_mock,
        count_mock,
        sleep_mock,
    ):
        summary = {
            "facts": ["NVDA quote context preserved"],
            "coverage": "RSS and market data",
        }
        analysis_result = {
            "portfolio_assessment": "Evaluación válida",
            "diversification": "Diversificada",
            "recommended_changes": "Sin cambios",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto actual",
            "risks": [],
        }
        post_mock.side_effect = [
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "candidates": [
                        {"content": {"parts": [{"text": json.dumps(summary)}]}}
                    ]
                },
            ),
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {"type": "text", "text": json.dumps(analysis_result)}
                            ],
                        }
                    ]
                },
            ),
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="test-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertEqual(analysis.portfolio_assessment, "Evaluación válida")
        count_mock.assert_called_once()
        self.assertEqual(
            count_mock.call_args.args[0],
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-helium:countTokens",
        )
        self.assertEqual(
            [call.args[0] for call in post_mock.call_args_list],
            [
                "https://generativelanguage.googleapis.com/v1beta/models/"
                "gemini-3.8-flash:generateContent",
                "https://generativelanguage.googleapis.com/v1beta/interactions",
            ],
        )
        summary_body = post_mock.call_args_list[0].kwargs["json"]
        self.assertEqual(
            summary_body["generationConfig"]["maxOutputTokens"],
            2_048,
        )
        self.assertNotIn("thinkingConfig", summary_body["generationConfig"])
        final_body = post_mock.call_args_list[1].kwargs["json"]
        self.assertIn('"context_summaries"', final_body["input"])
        self.assertIn("NVDA quote context preserved", final_body["input"])
        sleep_mock.assert_called_once_with(65)

    @patch(
        "daily_report.count_gemini_tokens",
        side_effect=requests.Timeout("countTokens unavailable"),
    )
    def test_hydrogen_count_tokens_failure_uses_conservative_byte_estimate(
        self,
        count_mock,
    ):
        prompt = "áportfolio"

        measured = _measure_hydrogen_prompt_tokens(
            prompt,
            "gemini-4-hydrogen",
            "https://generativelanguage.googleapis.com/v1beta/models",
            ["key"],
            0,
        )

        self.assertEqual(measured, len(prompt.encode("utf-8")))
        count_mock.assert_called_once()

    def test_gemini_endpoint_routes_hydrogen_to_interactions_only(self):
        base_url = "https://generativelanguage.googleapis.com/v1beta/models"

        self.assertEqual(
            gemini_endpoint(base_url, "gemini-4-hydrogen"),
            "https://generativelanguage.googleapis.com/v1beta/interactions",
        )
        self.assertEqual(
            gemini_endpoint(base_url, "gemini-helium"),
            "https://generativelanguage.googleapis.com/v1beta/interactions",
        )
        self.assertTrue(_uses_interactions_api("gemini-helium"))
        self.assertTrue(_uses_interactions_api("gemini-4-hydrogen"))
        self.assertEqual(
            gemini_endpoint(base_url, "gemini-3.8-flash"),
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-3.8-flash:generateContent",
        )

    def test_gemini_synthesis_candidates_prioritize_generate_content_models(self):
        candidates = _gemini_synthesis_candidates("gemini-helium")
        candidate_models = [model for model, _ in candidates]

        self.assertGreater(len(candidate_models), 0)
        self.assertEqual(candidate_models[0], "gemini-3.8-flash")
        self.assertIn("gemini-3.5-flash-lite", candidate_models)
        self.assertNotIn("gemini-helium", candidate_models)
        self.assertNotIn("gemini-4-hydrogen", candidate_models)

    def test_gemini_quota_warning_includes_provider_quota_dimensions(self):
        response = SimpleNamespace(
            status_code=429,
            json=lambda: {
                "error": {
                    "message": "Quota exceeded",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {
                                    "quotaMetric": "generate_content_free_tier_requests",
                                    "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                    "quotaValue": "20",
                                    "quotaDimensions": {
                                        "model": "gemini-3.8-flash",
                                        "location": "global",
                                    },
                                }
                            ],
                        },
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "10h",
                        },
                    ],
                }
            },
        )
        error = requests.HTTPError(response=response)

        warning = _gemini_request_warning(
            error,
            api_keys=("secret-key",),
            request_errors=[error],
        )

        self.assertIn("generate_content_free_tier_requests", warning)
        self.assertIn("model=gemini-3.8-flash", warning)
        self.assertIn("valor=20", warning)
        self.assertIn("espera indicada por Google=10h", warning)
        self.assertNotIn("secret-key", warning)

    @patch("daily_report.requests.post")
    def test_analyze_portfolio_reports_missing_api_key_without_calling_provider(self, post_mock):
        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertIn("GEMINI_API_KEY", analysis.warning)
        post_mock.assert_not_called()

        html = render_dashboard([], analysis=analysis)
        self.assertIn("configura GEMINI_API_KEY", html)

    @patch("daily_report.requests.post")
    def test_analyze_portfolio_shows_gemini_http_error_without_exposing_api_key(self, post_mock):
        response = SimpleNamespace(
            status_code=429,
            json=lambda: {"error": {"message": "Quota exceeded"}},
        )
        post_mock.return_value.raise_for_status.side_effect = requests.HTTPError(
            response=response
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="secret-test-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertIn("HTTP 429", analysis.warning)
        self.assertIn("Quota exceeded", analysis.warning)
        self.assertNotIn("secret-test-key", analysis.warning)

    @patch("daily_report.requests.post")
    def test_gemini_pool_rotates_after_429_and_succeeds_with_next_key(self, post_mock):
        quota_response = SimpleNamespace(
            status_code=429,
            headers={},
            json=lambda: {"error": {"message": "Quota exceeded"}},
        )
        quota_result = SimpleNamespace(
            raise_for_status=lambda: (_ for _ in ()).throw(
                requests.HTTPError(response=quota_response)
            )
        )
        success_data = {
            "portfolio_assessment": "Evaluación válida",
            "diversification": "Diversificada",
            "recommended_changes": "Sin cambios",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Mixto",
            "risks": [],
        }
        success_response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(success_data)}]}}
                ]
            },
        )
        post_mock.side_effect = [quota_result, success_response]

        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key=" first-key ,second-key,first-key ",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertEqual(analysis.portfolio_assessment, "Evaluación válida")
        self.assertEqual(post_mock.call_count, 2)
        self.assertEqual(
            [call.kwargs["headers"]["x-goog-api-key"] for call in post_mock.call_args_list],
            ["first-key", "second-key"],
        )

    @patch("daily_report.requests.post")
    def test_gemini_402_key_is_skipped_across_remaining_models(self, post_mock):
        payment_response = SimpleNamespace(
            status_code=402,
            headers={},
            json=lambda: {"error": {"message": "Credits exhausted"}},
        )
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: (_ for _ in ()).throw(
                requests.HTTPError(response=payment_response)
            )
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="first-key,second-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertEqual(post_mock.call_count, 2)
        used_keys = [
            call.kwargs["headers"]["x-goog-api-key"]
            for call in post_mock.call_args_list
        ]
        self.assertEqual(used_keys, ["first-key", "second-key"])

    @patch("daily_report.requests.post")
    def test_gemini_pool_exhausts_keys_on_503_and_negative_caches_all_429(
        self, post_mock
    ):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        service_error_response = SimpleNamespace(
            status_code=503,
            headers={},
            json=lambda: {"error": {"message": "Temporary outage"}},
        )
        post_mock.return_value.raise_for_status.side_effect = requests.HTTPError(
            response=service_error_response
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            service_failure = analyze_portfolio(
                [],
                [],
                api_key="primary,backup",
                cache_path=cache_path,
                now_utc=now,
            )
            self.assertIn("se agotaron los intentos", service_failure.warning)
            self.assertIn("HTTP 503", service_failure.warning)
            self.assertEqual(post_mock.call_count, 6)

            quota_response = SimpleNamespace(
                status_code=429,
                headers={},
                json=lambda: {"error": {"message": "Quota exceeded"}},
            )
            post_mock.reset_mock()
            post_mock.return_value.raise_for_status.side_effect = requests.HTTPError(
                response=quota_response
            )
            quota_cache_path = Path(temp_dir) / "quota-cache.json"
            all_quota = analyze_portfolio(
                [],
                [],
                api_key="primary,backup",
                cache_path=quota_cache_path,
                now_utc=now + timedelta(minutes=1),
            )
            cached = json.loads(quota_cache_path.read_text(encoding="utf-8"))
            suppressed = analyze_portfolio(
                [],
                [],
                api_key="primary,backup",
                cache_path=quota_cache_path,
                now_utc=now + timedelta(minutes=4),
            )
            retried = analyze_portfolio(
                [],
                [],
                api_key="primary,backup",
                cache_path=quota_cache_path,
                now_utc=now + timedelta(minutes=6),
            )

        self.assertIn("las 2 claves configuradas", all_quota.warning)
        self.assertIn("por proyecto", all_quota.warning)
        self.assertIn("no por clave API", all_quota.warning)
        self.assertIn("límite por minuto o por tokens", all_quota.warning)
        self.assertIn("Reintento breve pendiente", suppressed.warning)
        self.assertEqual(post_mock.call_count, 12)
        self.assertIn("HTTP 429", retried.warning)
        self.assertEqual(cached["next_api_key_index"], 1)
        self.assertEqual(cached["failure_policy"], "short_retry")
        self.assertEqual(
            [
                call.kwargs["headers"]["x-goog-api-key"]
                for call in post_mock.call_args_list
            ],
            [
                "primary",
                "backup",
                "primary",
                "backup",
                "primary",
                "backup",
                "backup",
                "primary",
                "backup",
                "primary",
                "backup",
                "primary",
            ],
        )
        self.assertIn("retry_after_utc", cached)
        self.assertNotIn("primary", json.dumps(cached))
        self.assertNotIn("backup", json.dumps(cached))
        self.assertIn("api_key_fingerprint", cached)

    @patch("daily_report.requests.post")
    def test_exhausted_primary_model_retries_pool_on_fallback_model(self, post_mock):
        unavailable = SimpleNamespace(
            status_code=503,
            json=lambda: {"error": {"message": "Service unavailable"}},
        )
        failed_response = SimpleNamespace(
            raise_for_status=lambda: (_ for _ in ()).throw(
                requests.HTTPError(response=unavailable)
            )
        )
        result = {
            "portfolio_assessment": "Evaluación válida",
            "diversification": "Diversificada",
            "recommended_changes": "Sin cambios",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto actual",
            "risks": [],
        }
        successful_response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )
        post_mock.side_effect = [
            failed_response,
            failed_response,
            successful_response,
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="first,second",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertEqual(analysis.portfolio_assessment, "Evaluación válida")
        self.assertEqual(
            [
                call.args[0].split("/models/")[-1]
                for call in post_mock.call_args_list
            ],
            [
                "https://generativelanguage.googleapis.com/v1beta/interactions",
                "https://generativelanguage.googleapis.com/v1beta/interactions",
                "gemini-3.8-flash:generateContent",
            ],
        )
        self.assertEqual(
            [
                call.kwargs["headers"]["x-goog-api-key"]
                for call in post_mock.call_args_list
            ],
            ["first", "second", "first"],
        )

    @patch("daily_report.requests.post")
    def test_timeout_in_primary_pool_retries_with_fallback_model(self, post_mock):
        result = {
            "portfolio_assessment": "Evaluación válida",
            "diversification": "Diversificada",
            "recommended_changes": "Sin cambios",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto actual",
            "risks": [],
        }
        successful_response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )
        post_mock.side_effect = [
            requests.Timeout("Connection timed out"),
            successful_response,
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="test-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertEqual(analysis.portfolio_assessment, "Evaluación válida")
        self.assertEqual(
            [call.args[0].split("/models/")[-1] for call in post_mock.call_args_list],
            [
                "https://generativelanguage.googleapis.com/v1beta/interactions",
                "gemini-3.8-flash:generateContent",
            ],
        )

    def test_model_pool_allows_network_and_server_errors_for_fallback(self):
        for error in (
            requests.Timeout("Connection timed out"),
            requests.ConnectionError("Connection failed"),
            *(
                requests.HTTPError(
                    response=SimpleNamespace(status_code=status_code)
                )
                for status_code in (429, 500, 502, 503, 504)
            ),
        ):
            with self.subTest(error=error):
                self.assertTrue(_model_pool_allows_fallback([error]))

        client_error = requests.HTTPError(
            response=SimpleNamespace(status_code=400)
        )
        self.assertFalse(_model_pool_allows_fallback([client_error]))

    @patch("daily_report.requests.post")
    def test_failure_warning_lists_only_models_actually_attempted(self, post_mock):
        bad_request = SimpleNamespace(
            status_code=400,
            json=lambda: {"error": {"message": "Invalid request"}},
        )
        failed_response = SimpleNamespace(
            raise_for_status=lambda: (_ for _ in ()).throw(
                requests.HTTPError(response=bad_request)
            )
        )
        post_mock.return_value = failed_response

        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = analyze_portfolio(
                [],
                [],
                api_key="single-key",
                cache_path=Path(temp_dir) / "gemini_cache.json",
            )

        self.assertIn("Gemini (gemini-helium)", analysis.warning)
        self.assertIn("Gemini (gemini-3.8-flash)", analysis.warning)
        self.assertIn("Gemini (gemini-3.5-flash-lite)", analysis.warning)
        self.assertNotIn("groq", analysis.warning)
        self.assertEqual(post_mock.call_count, 3)

    @patch("daily_report.requests.post")
    def test_gemini_successful_requests_rotate_starting_key_across_milestones(
        self, post_mock
    ):
        success_data = {
            "portfolio_assessment": "Evaluación",
            "diversification": "Diversificación",
            "recommended_changes": "Cambios",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto",
            "risks": [],
        }
        post_mock.return_value.raise_for_status.return_value = None
        post_mock.return_value.json.return_value = {
            "candidates": [
                {"content": {"parts": [{"text": json.dumps(success_data)}]}}
            ]
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            key_pool = "key1,key2,key3,key4,key5"
            first_time = datetime(2026, 10, 7, 8, 55, tzinfo=TIMEZONE)
            analyze_portfolio(
                [],
                [],
                api_key=key_pool,
                cache_path=cache_path,
                now_utc=first_time,
            )
            stored = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(stored["next_api_key_index"], 1)

            stored["timestamp"] = datetime(
                2026, 10, 7, 8, 59, tzinfo=TIMEZONE
            ).isoformat()
            cache_path.write_text(json.dumps(stored), encoding="utf-8")
            analyze_portfolio(
                [],
                [],
                api_key=key_pool,
                cache_path=cache_path,
                now_utc=datetime(2026, 10, 7, 9, 5, tzinfo=TIMEZONE),
            )
            stored = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(stored["next_api_key_index"], 2)

            stored["timestamp"] = datetime(
                2026, 10, 7, 11, 59, tzinfo=TIMEZONE
            ).isoformat()
            cache_path.write_text(json.dumps(stored), encoding="utf-8")
            analyze_portfolio(
                [],
                [],
                api_key=key_pool,
                cache_path=cache_path,
                now_utc=datetime(2026, 10, 7, 12, 5, tzinfo=TIMEZONE),
            )

        self.assertEqual(
            [
                call.kwargs["headers"]["x-goog-api-key"]
                for call in post_mock.call_args_list
            ],
            ["key1", "key2", "key3"],
        )

    @patch("daily_report.requests.post")
    def test_gemini_429_without_daily_detail_retries_after_five_minutes(
        self, post_mock
    ):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        response = SimpleNamespace(
            status_code=429,
            headers={},
            json=lambda: {
                "error": {
                    "message": (
                        "Quota exceeded. Please retry in 10h49m15.795500506s."
                    )
                }
            },
        )
        post_mock.return_value.raise_for_status.side_effect = requests.HTTPError(
            response=response
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            failed = analyze_portfolio(
                [],
                [],
                api_key="secret-test-key",
                cache_path=cache_path,
                now_utc=now,
            )
            suppressed = analyze_portfolio(
                [],
                [],
                api_key="secret-test-key",
                cache_path=cache_path,
                now_utc=now + timedelta(minutes=4),
            )

            cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
            retried = analyze_portfolio(
                [],
                [],
                api_key="secret-test-key",
                cache_path=cache_path,
                now_utc=now + timedelta(minutes=5),
            )

        self.assertIn("HTTP 429", failed.warning)
        self.assertIn("10h49m15.795500506s", cache_data["failure_warning"])
        self.assertIn("retry_after_utc", cache_data)
        self.assertIn("Reintento breve pendiente", suppressed.warning)
        self.assertEqual(post_mock.call_count, 6)
        self.assertIn("HTTP 429", retried.warning)

    @patch("daily_report.requests.post")
    def test_mixed_gemini_daily_quota_and_overload_caches_until_next_milestone(
        self, post_mock
    ):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        daily_quota_payload = {
            "error": {
                "message": "Daily quota exceeded",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                        "violations": [
                            {
                                "quotaMetric": (
                                    "generativelanguage.googleapis.com/"
                                    "generate_content_free_tier_requests"
                                ),
                                "quotaId": (
                                    "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
                                ),
                            }
                        ],
                    }
                ],
            }
        }

        def failed_response(status_code, payload):
            response = SimpleNamespace(
                status_code=status_code,
                headers={},
                json=lambda: payload,
            )

            def raise_for_status():
                raise requests.HTTPError(response=response)

            response.raise_for_status = raise_for_status
            return response

        mixed_failures = [
            failed_response(503, {"error": {"message": "Server overloaded"}}),
            failed_response(429, daily_quota_payload),
            failed_response(503, {"error": {"message": "Server overloaded"}}),
            failed_response(429, daily_quota_payload),
            failed_response(503, {"error": {"message": "Server overloaded"}}),
            failed_response(429, daily_quota_payload),
        ]
        post_mock.side_effect = mixed_failures + mixed_failures

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            failed = analyze_portfolio(
                [],
                [],
                api_key="first-test-key,second-test-key",
                cache_path=cache_path,
                now_utc=now,
            )
            suppressed = analyze_portfolio(
                [],
                [],
                api_key="first-test-key,second-test-key",
                cache_path=cache_path,
                now_utc=now + timedelta(minutes=10),
            )
            cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
            retried = analyze_portfolio(
                [],
                [],
                api_key="first-test-key,second-test-key",
                cache_path=cache_path,
                now_utc=datetime(2026, 10, 7, 13, 1, tzinfo=timezone.utc),
            )

        self.assertIn("HTTP 429", failed.warning)
        self.assertIn(cache_data["warning"], failed.warning)
        self.assertNotIn("retry_after_utc", cache_data)
        self.assertEqual(cache_data["failure_policy"], "daily")
        self.assertIn("siguiente hito de análisis: 07/10/2026 15:00", suppressed.warning)
        self.assertEqual(post_mock.call_count, 12)
        self.assertIn("HTTP 429", retried.warning)

    @patch("daily_report.requests.post")
    def test_gemini_503_retries_after_five_minutes_not_next_milestone(self, post_mock):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        response = SimpleNamespace(
            status_code=503,
            headers={},
            json=lambda: {"error": {"message": "Service unavailable"}},
        )
        post_mock.return_value.raise_for_status.side_effect = requests.HTTPError(
            response=response
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            failed = analyze_portfolio(
                [],
                [],
                api_key="first,second",
                cache_path=cache_path,
                now_utc=now,
            )
            cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
            before_retry = analyze_portfolio(
                [],
                [],
                api_key="first,second",
                cache_path=cache_path,
                now_utc=now + timedelta(minutes=4),
            )
            retried = analyze_portfolio(
                [],
                [],
                api_key="first,second",
                cache_path=cache_path,
                now_utc=now + timedelta(minutes=5),
            )

        self.assertIn("HTTP 503", failed.warning)
        self.assertIn("retry_after_utc", cache_data)
        self.assertEqual(cache_data["failure_policy"], "short_retry")
        self.assertIn("Reintento breve pendiente", before_retry.warning)
        self.assertIn("HTTP 503", retried.warning)
        self.assertEqual(post_mock.call_count, 12)

    @patch("daily_report.requests.post")
    def test_new_api_key_bypasses_failure_cooldown(self, post_mock):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        error_response = SimpleNamespace(
            status_code=429,
            headers={},
            json=lambda: {
                "error": {
                    "message": "Quota exceeded. Please retry in 10h."
                }
            },
        )
        post_mock.return_value.raise_for_status.side_effect = requests.HTTPError(
            response=error_response
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            analyze_portfolio(
                [],
                [],
                api_key="old-account-key",
                cache_path=cache_path,
                now_utc=now,
            )

            success = {
                "portfolio_assessment": "Evaluación",
                "diversification": "Diversificación",
                "recommended_changes": "Sin cambios",
                "top_buys": [],
                "sell_candidates": [],
                "market_context": "Contexto",
                "risks": [],
            }
            post_mock.return_value.raise_for_status.side_effect = None
            post_mock.return_value.json.return_value = {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(success)}]}}
                ]
            }
            result = analyze_portfolio(
                [],
                [],
                api_key="new-account-key",
                cache_path=cache_path,
                now_utc=now + timedelta(minutes=1),
            )

        self.assertEqual(result.portfolio_assessment, "Evaluación")
        self.assertEqual(post_mock.call_count, 4)

    def test_legacy_failure_cache_is_not_allowed_to_block_new_key(self):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        cached_failure = {
            "timestamp": now.isoformat(),
            "warning": "Análisis IA no disponible (HTTP 503).",
            "failure_warning": "Análisis IA no disponible (HTTP 429).",
            "retry_after_utc": (now + timedelta(hours=10)).isoformat(),
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_failure), encoding="utf-8")

            result = _read_gemini_cache(
                cache_path,
                now + timedelta(minutes=1),
                api_key_fingerprint="new-key-fingerprint",
            )

        self.assertIsNone(result)

    def test_legacy_failure_cache_without_policy_expires_after_five_minutes(self):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        cached_failure = {
            "timestamp": now.isoformat(),
            "warning": "Análisis IA no disponible (HTTP 429).",
            "failure_warning": "Análisis IA no disponible (HTTP 429).",
            "api_key_fingerprint": "same-key-fingerprint",
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_failure), encoding="utf-8")

            waiting = _read_gemini_cache(
                cache_path,
                now + timedelta(minutes=4),
                api_key_fingerprint="same-key-fingerprint",
            )
            retry_allowed = _read_gemini_cache(
                cache_path,
                now + timedelta(minutes=5),
                api_key_fingerprint="same-key-fingerprint",
            )

        self.assertIn("Reintento breve pendiente", waiting.warning)
        self.assertIsNone(retry_allowed)

    def test_failure_cache_preserves_and_displays_last_good_analysis(self):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        successful = PortfolioAnalysis(
            portfolio_assessment="Evaluación anterior.",
            diversification="Diversificación anterior.",
            recommended_changes="Mantener.",
            top_buys=[],
            external_ideas=[],
            sell_candidates=[],
            market_context="Contexto anterior.",
            risks=["Riesgo anterior."],
            last_updated_utc=now.isoformat(),
            provider_used="gemini",
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            _write_gemini_cache(
                cache_path,
                successful,
                now,
                "fingerprint",
                1,
                telegram_messages_date="2026-10-07",
                telegram_message_ids=[101, 102],
            )
            _write_gemini_failure_cache(
                cache_path,
                "Gemini no está disponible.",
                now + timedelta(minutes=1),
                "fingerprint",
                1,
                retry_after_utc=now + timedelta(minutes=6),
            )
            stored = json.loads(cache_path.read_text(encoding="utf-8"))
            stale = _read_gemini_cache(
                cache_path,
                now + timedelta(minutes=2),
                api_key_fingerprint="fingerprint",
            )

        self.assertIn("last_good_analysis", stored)
        self.assertEqual(stored["telegram_messages_date"], "2026-10-07")
        self.assertEqual(stored["telegram_message_ids"], [101, 102])
        self.assertEqual(stale.portfolio_assessment, "Evaluación anterior.")
        self.assertEqual(stale.provider_used, "gemini")
        self.assertTrue(stale.is_stale)
        self.assertIn("Análisis desactualizado", stale.warning)
        rendered = _analysis_section(stale)
        self.assertIn("Evaluación anterior.", rendered)
        self.assertIn("Análisis desactualizado", rendered)
        self.assertIn('class="analysis-warning"', rendered)

    def test_dashboard_stale_notice_is_plain_text_when_cached_analysis_is_rendered(self):
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        successful = PortfolioAnalysis(
            portfolio_assessment="Evaluación anterior.",
            diversification="Diversificación anterior.",
            recommended_changes="Mantener.",
            market_context="Contexto anterior.",
            last_updated_utc=now.isoformat(),
            provider_used="gemini",
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            _write_gemini_cache(cache_path, successful, now, "fingerprint", 1)
            stale = _last_good_analysis_for_dashboard(cache_path)

        self.assertIsNotNone(stale)
        rendered = _analysis_section(stale)
        self.assertIn('class="analysis-stale-note"', rendered)
        self.assertNotIn('class="analysis-warning"', rendered)

    def test_analysis_failure_without_narrative_keeps_highlighted_warning(self):
        analysis = PortfolioAnalysis(
            warning="Narrativa IA no disponible: Gemini no respondió."
        )

        rendered = _analysis_section(analysis)

        self.assertIn('class="analysis-warning"', rendered)
        self.assertIn("Narrativa IA no disponible", rendered)
        self.assertIn(
            "Narrativa IA no disponible; mostrando datos verificados.",
            rendered,
        )

    @patch("daily_report.requests.post")
    def test_analyze_portfolio_returns_fresh_cache_without_calling_gemini(self, post_mock):
        now_utc = datetime(2026, 10, 6, 10, 5, tzinfo=TIMEZONE).astimezone(
            timezone.utc
        )
        cached_data = {
            "timestamp": datetime(2026, 10, 6, 9, 1, tzinfo=TIMEZONE).isoformat(),
            "prompt_version": AI_ANALYSIS_PROMPT_VERSION,
            "portfolio_assessment": "Análisis desde caché.",
            "diversification": "Diversificación desde caché.",
            "recommended_changes": "Sin cambios.",
            "position_analysis": [],
            "top_buys": [
                {"ticker": "EX", "name": "Example", "reason": "Razón almacenada."}
            ],
            "sell_candidates": [],
            "market_context": "Contexto almacenado.",
            "risks": ["Riesgo almacenado."],
            "warning": None,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")

            analysis = analyze_portfolio(
                [],
                [],
                api_key="unused-test-key",
                cache_path=cache_path,
                now_utc=now_utc,
            )

        self.assertEqual(analysis.portfolio_assessment, "Análisis desde caché.")
        self.assertEqual(analysis.top_buys[0]["ticker"], "EX")
        self.assertIsNone(analysis.warning)
        post_mock.assert_not_called()

    def test_urgent_portfolio_trigger_requires_new_unalerted_anomaly(self):
        today = datetime.now(TIMEZONE).date().isoformat()
        crossed = PortfolioPosition(
            asset=PortfolioAsset("Crossed", "CROSS", 1, 100, "EUR"),
            risk_zones=RiskZones(
                status="crossed",
                atr_pct=None,
                review_eur=None,
                review_pct=None,
                target_eur=None,
                target_pct=None,
                atr_days=ATR_WINDOW,
                atr_multiplier=ATR_MULTIPLIER,
                peak_window=PEAK_WINDOW,
                reward_risk=REWARD_RISK_RATIO,
            ),
        )
        volatile = PortfolioPosition(
            asset=PortfolioAsset("Volatile", "VOL", 1, 100, "EUR"),
            returns_pct={"1D": -4.0},
            risk_zones=RiskZones(
                status="ok",
                atr_pct=1.0,
                review_eur=95.0,
                review_pct=-5.0,
                target_eur=110.0,
                target_pct=10.0,
                atr_days=ATR_WINDOW,
                atr_multiplier=ATR_MULTIPLIER,
                peak_window=PEAK_WINDOW,
                reward_risk=REWARD_RISK_RATIO,
            ),
        )
        cache = {
            "warning": None,
            "alerted_tickers_date": today,
            "alerted_tickers_today": [],
        }

        self.assertTrue(_has_urgent_portfolio_trigger([crossed], cache))
        self.assertTrue(_has_urgent_portfolio_trigger([volatile], cache))
        self.assertFalse(
            _has_urgent_portfolio_trigger(
                [crossed],
                {**cache, "alerted_tickers_today": ["CROSS"]},
            )
        )
        self.assertFalse(
            _has_urgent_portfolio_trigger(
                [crossed],
                {**cache, "failure_warning": "fallo temporal"},
            )
        )

    def test_analysis_inputs_add_risk_zones_when_available(self):
        risk = RiskZones(
            status="ok",
            atr_pct=1.0,
            review_eur=95.0,
            review_pct=-5.0,
            target_eur=110.0,
            target_pct=10.0,
            atr_days=ATR_WINDOW,
            atr_multiplier=ATR_MULTIPLIER,
            peak_window=PEAK_WINDOW,
            reward_risk=REWARD_RISK_RATIO,
        )
        position = PortfolioPosition(
            asset=PortfolioAsset("Example", "EX", 1, 100, "EUR"),
            risk_zones=risk,
        )

        payload = _analysis_inputs([], [position])

        self.assertEqual(payload["portfolio"][0]["risk_zones"]["status"], "ok")
        self.assertEqual(payload["portfolio"][0]["risk_zones"]["atr_pct"], 1.0)

    def test_cache_telegram_message_ids_only_returns_ids_for_current_local_date(self):
        current_date = date(2026, 10, 6)
        cached_data = {
            "telegram_messages_date": "2026-10-06",
            "telegram_message_ids": [11, 12, 12, True, "13"],
        }

        self.assertEqual(
            _cache_telegram_message_ids(cached_data, current_date),
            [11, 12],
        )
        self.assertEqual(
            _cache_telegram_message_ids(
                {**cached_data, "telegram_messages_date": "2026-10-05"},
                current_date,
            ),
            [],
        )
        self.assertEqual(_cache_telegram_message_ids(None, current_date), [])

    @patch("daily_report.send_telegram_alert")
    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar", return_value=[])
    @patch("daily_report.requests.post")
    def test_urgent_trigger_bypasses_fresh_cache_and_records_ticker(
        self,
        post_mock,
        _radar_mock,
        _news_mock,
        telegram_mock,
    ):
        now = datetime(2026, 10, 6, 9, 5, tzinfo=TIMEZONE).astimezone(timezone.utc)
        position = PortfolioPosition(
            asset=PortfolioAsset("Volatile", "VOL", 1, 100, "EUR"),
            returns_pct={"1D": -4.0},
            prices_eur={"Hoy": 100.0},
        )
        cached_data = {
            "timestamp": datetime(2026, 10, 6, 9, 1, tzinfo=TIMEZONE).isoformat(),
            "telegram_messages_date": "2026-10-06",
            "telegram_message_ids": [71, 72],
            "portfolio_assessment": "Caché reciente.",
            "diversification": "Diversificación previa.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "external_ideas": [],
            "sell_candidates": [],
            "market_context": "Contexto anterior.",
            "risks": [],
            "warning": None,
        }
        result = {
            "portfolio_assessment": "Análisis actualizado.",
            "diversification": "Diversificada.",
            "recommended_changes": "Revisar la volatilidad.",
            "position_analysis": [
                {
                    "ticker": "VOL",
                    "name": "Volatile",
                    "action": "MANTENER",
                    "reason": "Movimiento diario del -4%; sin catalizador confirmado.",
                }
            ],
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )
        telegram_mock.return_value = [81, 82]
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")

            analysis = analyze_portfolio(
                [],
                [position],
                api_key="urgent-test-key",
                cache_path=cache_path,
                now_utc=now,
            )
            saved_cache = json.loads(cache_path.read_text(encoding="utf-8"))

        self.assertEqual(analysis.portfolio_assessment, "Análisis actualizado.")
        self.assertEqual(post_mock.call_count, 1)
        self.assertEqual(saved_cache["alerted_tickers_today"], ["VOL"])
        self.assertEqual(saved_cache["alerted_tickers_date"], "2026-10-06")
        self.assertEqual(saved_cache["telegram_messages_date"], "2026-10-06")
        self.assertEqual(saved_cache["telegram_message_ids"], [81, 82])
        telegram_mock.assert_called_once_with(
            analysis,
            True,
            previous_message_ids=[71, 72],
        )

    @patch("daily_report.send_telegram_alert")
    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar", return_value=[])
    @patch("daily_report.requests.post")
    def test_analysis_does_not_replace_previous_day_telegram_messages(
        self,
        post_mock,
        _radar_mock,
        _news_mock,
        telegram_mock,
    ):
        now = datetime(2026, 10, 7, 9, 5, tzinfo=TIMEZONE).astimezone(timezone.utc)
        previous_day = (now.astimezone(TIMEZONE).date() - timedelta(days=1)).isoformat()
        cached_data = {
            "timestamp": datetime(2026, 10, 6, 8, 59, tzinfo=TIMEZONE).isoformat(),
            "prompt_version": AI_ANALYSIS_PROMPT_VERSION,
            "telegram_messages_date": previous_day,
            "telegram_message_ids": [71, 72],
        }
        result = {
            "portfolio_assessment": "Análisis actualizado.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "position_analysis": [],
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )
        telegram_mock.return_value = [91, 92]

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")
            analyze_portfolio(
                [],
                [],
                api_key="next-day-test-key",
                cache_path=cache_path,
                now_utc=now,
            )
            saved_cache = json.loads(cache_path.read_text(encoding="utf-8"))

        self.assertEqual(telegram_mock.call_count, 1)
        self.assertFalse(telegram_mock.call_args.args[1])
        self.assertEqual(
            telegram_mock.call_args.kwargs["previous_message_ids"],
            [],
        )
        self.assertEqual(saved_cache["telegram_messages_date"], "2026-10-07")
        self.assertEqual(saved_cache["telegram_message_ids"], [91, 92])

    @patch("daily_report.send_telegram_alert", return_value=[])
    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar", return_value=[])
    @patch("daily_report.requests.post")
    def test_analysis_keeps_same_day_telegram_ids_when_send_returns_none(
        self,
        post_mock,
        _radar_mock,
        _news_mock,
        telegram_mock,
    ):
        now = datetime(2026, 10, 6, 9, 5, tzinfo=TIMEZONE).astimezone(timezone.utc)
        position = PortfolioPosition(
            asset=PortfolioAsset("Volatile", "VOL", 1, 100, "EUR"),
            returns_pct={"1D": -4.0},
            prices_eur={"Hoy": 100.0},
        )
        cached_data = {
            "timestamp": datetime(2026, 10, 6, 9, 1, tzinfo=TIMEZONE).isoformat(),
            "prompt_version": AI_ANALYSIS_PROMPT_VERSION,
            "telegram_messages_date": "2026-10-06",
            "telegram_message_ids": [71, 72],
        }
        result = {
            "portfolio_assessment": "Análisis actualizado.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "position_analysis": [
                {
                    "ticker": "VOL",
                    "name": "Volatile",
                    "action": "MANTENER",
                    "reason": "Variación diaria del -4%; sin catalizador.",
                }
            ],
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")
            analyze_portfolio(
                [],
                [position],
                api_key="empty-telegram-test-key",
                cache_path=cache_path,
                now_utc=now,
            )
            saved_cache = json.loads(cache_path.read_text(encoding="utf-8"))

        self.assertEqual(saved_cache["telegram_messages_date"], "2026-10-06")
        self.assertEqual(saved_cache["telegram_message_ids"], [71, 72])
        self.assertEqual(
            telegram_mock.call_args.kwargs["previous_message_ids"],
            [71, 72],
        )

    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar", return_value=[])
    @patch("daily_report.requests.post")
    def test_analysis_prompt_includes_valid_previous_analysis_memory(
        self,
        post_mock,
        _radar_mock,
        _news_mock,
    ):
        now = datetime(2026, 10, 6, 9, 5, tzinfo=TIMEZONE).astimezone(timezone.utc)
        cached_data = {
            "timestamp": datetime(2026, 10, 6, 8, 59, tzinfo=TIMEZONE).isoformat(),
            "prompt_version": AI_ANALYSIS_PROMPT_VERSION,
            "last_updated_utc": datetime(
                2026, 10, 6, 6, 59, tzinfo=timezone.utc
            ).isoformat(),
            "portfolio_assessment": "La cartera estaba equilibrada.",
            "recommended_changes": "Mantener DCA.",
            "top_buys": [
                {"ticker": "EX", "name": "Example", "reason": "Razón previa."}
            ],
            "sell_candidates": [],
        }
        result = {
            "portfolio_assessment": "Evaluación actual.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")
            analysis = analyze_portfolio(
                [],
                [],
                api_key="memory-test-key",
                cache_path=cache_path,
                now_utc=now,
            )

        self.assertEqual(analysis.portfolio_assessment, "Evaluación actual.")
        prompt = post_mock.call_args.kwargs["json"]["input"]
        self.assertIn('"previous_analysis_memory": {', prompt)
        self.assertIn('"portfolio_assessment": "La cartera estaba equilibrada."', prompt)
        self.assertIn('"recommended_changes": "Mantener DCA."', prompt)
        self.assertIn('"ticker": "EX"', prompt)

    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar", return_value=[])
    @patch("daily_report.requests.post")
    def test_analysis_falls_back_from_gemini_to_groq_then_openrouter(
        self,
        post_mock,
        _radar_mock,
        _news_mock,
    ):
        provider_config = AIProviderConfig(
            provider_order=("gemini", "groq", "openrouter"),
            max_retries=0,
            circuit_failure_threshold=20,
            providers={
                "gemini": {
                    "kind": "gemini",
                    "default_model": "gemini-test",
                    "max_prompt_chars": 150_000,
                },
                "groq": {
                    "kind": "openai_compatible",
                    "base_url": "https://api.groq.test/v1",
                    "api_key_env": "GROQ_API_KEY",
                    "model_env": "GROQ_MODEL",
                    "default_model": "groq-test-model",
                    "extra_headers": {},
                    "json_mode": True,
                    "max_prompt_chars": 20_000,
                    "enabled": True,
                },
                "openrouter": {
                    "kind": "openai_compatible",
                    "base_url": "https://openrouter.test/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "model_env": "OPENROUTER_MODEL",
                    "default_model": "openrouter/free",
                    "extra_headers": {},
                    "json_mode": True,
                    "max_prompt_chars": 20_000,
                    "enabled": True,
                },
            },
            profiles={
                "full": {"max_prompt_chars": 150_000},
                "reduced": {
                    "max_prompt_chars": 20_000,
                    "company_news_items": 25,
                    "news_per_company": 3,
                    "macro_headlines": 40,
                    "watchlist_items": 15,
                    "summary_chars": 200,
                },
            },
        )
        gemini_error = requests.HTTPError(
            response=SimpleNamespace(status_code=503, headers={})
        )
        groq_error = requests.HTTPError(
            response=SimpleNamespace(status_code=429, headers={})
        )
        valid_result = {
            "portfolio_assessment": "Análisis de OpenRouter.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        openrouter_response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "model": "actual-router-model:free",
                "choices": [
                    {"message": {"content": json.dumps(valid_result)}}
                ],
            },
        )
        post_mock.side_effect = [gemini_error, groq_error, openrouter_response]

        with (
            patch("daily_report.AI_PROVIDER_CONFIG", provider_config),
            patch.dict(
                "os.environ",
                {
                    "GEMINI_API_KEY": "gemini-test-key",
                    "GROQ_API_KEY": "groq-test-key",
                    "OPENROUTER_API_KEY": "router-test-key",
                },
            ),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            cache_path = Path(temp_dir) / "gemini_cache.json"
            with self.assertLogs(level="WARNING") as captured_logs:
                analysis = analyze_portfolio(
                    [],
                    [],
                    cache_path=cache_path,
                    now_utc=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
                )
            cached_text = cache_path.read_text(encoding="utf-8")

        self.assertEqual(analysis.portfolio_assessment, "Análisis de OpenRouter.")
        self.assertEqual(analysis.provider_used, "openrouter")
        self.assertEqual(analysis.model_used, "actual-router-model:free")
        self.assertEqual(post_mock.call_count, 3)
        self.assertEqual(
            post_mock.call_args_list[1].args[0],
            "https://api.groq.test/v1/chat/completions",
        )
        self.assertEqual(
            post_mock.call_args_list[2].args[0],
            "https://openrouter.test/api/v1/chat/completions",
        )
        self.assertEqual(
            post_mock.call_args_list[1].kwargs["headers"]["Authorization"],
            "Bearer groq-test-key",
        )
        for secret in ("gemini-test-key", "groq-test-key", "router-test-key"):
            self.assertNotIn(secret, cached_text)
            self.assertNotIn(secret, "\n".join(captured_logs.output))
            self.assertNotIn(secret, _analysis_section(analysis))

    @patch("daily_report.time.sleep")
    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar")
    @patch("daily_report.requests.post")
    def test_provider_retries_once_with_smaller_prompt_after_413(
        self,
        post_mock,
        radar_mock,
        _news_mock,
        _sleep_mock,
    ):
        provider_config = AIProviderConfig(
            provider_order=("groq",),
            max_retries=0,
            circuit_failure_threshold=20,
            providers={
                "groq": {
                    "kind": "openai_compatible",
                    "base_url": "https://api.groq.test/v1",
                    "api_key_env": "GROQ_API_KEY",
                    "model_env": "GROQ_MODEL",
                    "default_model": "groq-test-model",
                    "extra_headers": {},
                    "json_mode": True,
                    "max_prompt_chars": 20_000,
                    "enabled": True,
                },
            },
            profiles={
                "reduced": {
                    "max_prompt_chars": 20_000,
                    "company_news_items": 25,
                    "news_per_company": 3,
                    "macro_headlines": 40,
                    "watchlist_items": 15,
                    "summary_chars": 200,
                },
            },
        )
        now = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
        radar_mock.return_value = [
            GlobalMarketNews(
                title=f"Titular {index} " + ("x" * 500),
                source="Fuente",
                published=now,
                url=f"https://example.test/{index}",
                summary="Resumen " + ("y" * 500),
            )
            for index in range(40)
        ]
        too_large = requests.HTTPError(
            response=SimpleNamespace(status_code=413, headers={})
        )
        valid_result = {
            "portfolio_assessment": "Análisis reducido.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        post_mock.side_effect = [
            too_large,
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "model": "groq-test-model",
                    "choices": [
                        {"message": {"content": json.dumps(valid_result)}}
                    ],
                },
            ),
        ]
        with (
            patch("daily_report.AI_PROVIDER_CONFIG", provider_config),
            patch.dict("os.environ", {"GROQ_API_KEY": "groq-test-key"}),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            analysis = analyze_portfolio(
                [],
                [],
                cache_path=Path(temp_dir) / "gemini_cache.json",
                now_utc=now,
            )

        self.assertEqual(analysis.provider_used, "groq")
        self.assertEqual(post_mock.call_count, 2)
        first_prompt = post_mock.call_args_list[0].kwargs["json"]["messages"][0]["content"]
        second_prompt = post_mock.call_args_list[1].kwargs["json"]["messages"][0]["content"]
        self.assertLess(len(second_prompt), len(first_prompt))

    @patch("daily_report.time.sleep")
    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar", return_value=[])
    @patch("daily_report.requests.post")
    def test_openrouter_retries_invalid_json_and_records_returned_model(
        self,
        post_mock,
        _radar_mock,
        _news_mock,
        _sleep_mock,
    ):
        provider_config = AIProviderConfig(
            provider_order=("openrouter",),
            max_retries=0,
            circuit_failure_threshold=20,
            providers={
                "openrouter": {
                    "kind": "openai_compatible",
                    "base_url": "https://openrouter.test/api/v1",
                    "api_key_env": "OPENROUTER_API_KEY",
                    "model_env": "OPENROUTER_MODEL",
                    "default_model": "openrouter/free",
                    "extra_headers": {},
                    "json_mode": True,
                    "max_prompt_chars": 20_000,
                    "enabled": True,
                },
            },
            profiles={
                "reduced": {"max_prompt_chars": 20_000},
            },
        )
        valid_result = {
            "portfolio_assessment": "Análisis de OpenRouter.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        post_mock.side_effect = [
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "model": "random-model-a:free",
                    "choices": [{"message": {"content": "respuesta inválida"}}],
                },
            ),
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "model": "random-model-b:free",
                    "choices": [
                        {"message": {"content": json.dumps(valid_result)}}
                    ],
                },
            ),
        ]
        with (
            patch("daily_report.AI_PROVIDER_CONFIG", provider_config),
            patch.dict(
                "os.environ",
                {"OPENROUTER_API_KEY": "router-test-key"},
            ),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            analysis = analyze_portfolio(
                [],
                [],
                cache_path=Path(temp_dir) / "gemini_cache.json",
                now_utc=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
            )

        self.assertEqual(analysis.provider_used, "openrouter")
        self.assertEqual(analysis.model_used, "random-model-b:free")
        self.assertEqual(post_mock.call_count, 2)

    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar", return_value=[])
    @patch("daily_report.requests.post")
    def test_invalid_provider_json_skips_to_next_provider(
        self,
        post_mock,
        _radar_mock,
        _news_mock,
    ):
        provider_config = AIProviderConfig(
            provider_order=("groq", "openrouter"),
            max_retries=0,
            circuit_failure_threshold=20,
            providers={
                name: {
                    "kind": "openai_compatible",
                    "base_url": f"https://{name}.test/api/v1",
                    "api_key_env": f"{name.upper()}_API_KEY",
                    "model_env": f"{name.upper()}_MODEL",
                    "default_model": (
                        "openrouter/free" if name == "openrouter" else "groq-model"
                    ),
                    "extra_headers": {},
                    "json_mode": True,
                    "max_prompt_chars": 20_000,
                    "enabled": True,
                }
                for name in ("groq", "openrouter")
            },
            profiles={"reduced": {"max_prompt_chars": 20_000}},
        )
        valid_result = {
            "portfolio_assessment": "Proveedor alternativo.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        post_mock.side_effect = [
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "model": "groq-model",
                    "choices": [{"message": {"content": '{"portfolio_assessment": 1}'}}],
                },
            ),
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "model": "router-model:free",
                    "choices": [
                        {"message": {"content": json.dumps(valid_result)}}
                    ],
                },
            ),
        ]
        with (
            patch("daily_report.AI_PROVIDER_CONFIG", provider_config),
            patch.dict(
                "os.environ",
                {
                    "GROQ_API_KEY": "groq-test-key",
                    "OPENROUTER_API_KEY": "router-test-key",
                },
            ),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            analysis = analyze_portfolio(
                [],
                [],
                cache_path=Path(temp_dir) / "gemini_cache.json",
                now_utc=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
            )

        self.assertEqual(analysis.provider_used, "openrouter")
        self.assertEqual(analysis.model_used, "router-model:free")
        self.assertEqual(post_mock.call_count, 2)

    @patch("daily_report.collect_financial_news", return_value=[])
    @patch("daily_report.collect_market_radar", return_value=[])
    @patch("daily_report.requests.post")
    def test_analysis_omits_openai_provider_without_configured_key(
        self,
        post_mock,
        _radar_mock,
        _news_mock,
    ):
        provider_config = AIProviderConfig(
            provider_order=("groq",),
            max_retries=0,
            providers={
                "groq": {
                    "kind": "openai_compatible",
                    "base_url": "https://api.groq.test/v1",
                    "api_key_env": "GROQ_API_KEY",
                    "model_env": "GROQ_MODEL",
                    "default_model": "groq-test-model",
                    "enabled": True,
                },
            },
            profiles={"reduced": {"max_prompt_chars": 20_000}},
        )
        with (
            patch("daily_report.AI_PROVIDER_CONFIG", provider_config),
            patch.dict("os.environ", {}, clear=True),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            analysis = analyze_portfolio(
                [],
                [],
                cache_path=Path(temp_dir) / "gemini_cache.json",
                now_utc=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
            )

        self.assertIsNone(analysis.provider_used)
        self.assertIsNotNone(analysis.warning)
        post_mock.assert_not_called()

    def test_previous_analysis_memory_uses_last_good_analysis_after_failure(self):
        generated_at = datetime(2026, 10, 6, 6, 59, tzinfo=timezone.utc)
        cached_data = {
            "prompt_version": AI_ANALYSIS_PROMPT_VERSION,
            "last_updated_utc": datetime(
                2026, 10, 6, 9, 0, tzinfo=timezone.utc
            ).isoformat(),
            "warning": "Fallo de la consulta más reciente.",
            "failure_warning": "HTTP 503",
            "last_good_analysis": {
                "prompt_version": AI_ANALYSIS_PROMPT_VERSION,
                "last_updated_utc": generated_at.isoformat(),
                "portfolio_assessment": "La evaluación válida anterior.",
                "recommended_changes": "Mantener.",
                "top_buys": [],
                "sell_candidates": [],
            },
        }

        memory = _previous_analysis_memory(cached_data)

        self.assertEqual(
            memory,
            {
                "last_updated_utc": generated_at.isoformat(),
                "portfolio_assessment": "La evaluación válida anterior.",
                "recommended_changes": "Mantener.",
                "position_analysis": [],
                "top_buys": [],
                "sell_candidates": [],
            },
        )
        cached_data["last_good_analysis"]["position_analysis"] = [
            {
                "ticker": "MELI",
                "name": "MercadoLibre",
                "action": "MANTENER",
                "reason": "Análisis histórico.",
            }
        ]
        self.assertIsNone(_previous_analysis_memory(cached_data))

    def test_prompt_reduction_compacts_large_portfolio_risk_and_memory(self):
        now = datetime(2026, 10, 6, 12, 0, tzinfo=TIMEZONE)
        portfolio = []
        for index in range(11):
            portfolio.append(
                {
                    "ticker": f"EX{index}",
                    "name": f"Example {index}",
                    "weight_pct": 9.09,
                    "current_price_eur": 100.0 + index,
                    "daily_change_pct": 1.25,
                    "returns_pct": {"1D": 1.25, "1W": -2.0},
                    "risk_zones": {"status": "review"},
                    "forward_pe": 20.0,
                    "peg": 1.1,
                    "valuation_combination": "Crecimiento a Buen Precio",
                    "price_floor": {"review_eur": 90.0},
                    "valuation_interpretation": "Texto redundante " * 400,
                    "criteria": "Criterios largos " * 400,
                    "prices_eur": {"1Y": 999.0},
                    "technical_components_eur": {"sma": 999.0},
                    "valuation_verdict": "Veredicto largo " * 400,
                }
            )
        inputs = {
            "portfolio": portfolio,
            "watchlist": [
                {"ticker": f"WL{index}", "name": "Activo", "headlines": []}
                for index in range(15)
            ],
            "global_market_radar": [
                {"title": "Radar " * 1000},
            ],
            "deterministic_signals": {
                "portfolio_risk_metrics": {
                    "correlation_matrix": {"EX0": {"EX1": 0.9}},
                    "lookthrough": {"EX0": ["A" * 1000]},
                    "correlation_vs_eunl": 0.75,
                    "note": "Nota " * 1000,
                    "stress_tests": [
                        {
                            "scenario": "crash",
                            "return_pct": -20.0,
                            "assumption": "Supuesto " * 500,
                        }
                    ],
                    "max_drawdown_pct": -12.5,
                }
            },
            "previous_analysis_memory": {
                "position_analysis": ["Posición histórica " * 500],
                "portfolio_assessment": "Texto anterior " * 1000,
            },
        }

        reduced, news_text = _reduce_analysis_context(
            inputs,
            "Noticias largas " * 1000,
            now,
            18_000,
        )
        prompt = build_analysis_prompt(reduced, now, news_text=news_text)

        self.assertLessEqual(len(prompt), 18_000)
        self.assertEqual(len(reduced["portfolio"]), 11)
        for position in reduced["portfolio"]:
            self.assertIn("ticker", position)
            self.assertIn("name", position)
            self.assertIn("weight_pct", position)
            self.assertNotIn("valuation_interpretation", position)
            self.assertNotIn("criteria", position)
            self.assertNotIn("prices_eur", position)
        risk_metrics = reduced["deterministic_signals"]["portfolio_risk_metrics"]
        self.assertNotIn("correlation_matrix", risk_metrics)
        self.assertNotIn("lookthrough", risk_metrics)
        self.assertEqual(risk_metrics["max_drawdown_pct"], -12.5)
        self.assertNotIn("assumption", risk_metrics["stress_tests"][0])

    def test_prompt_reduction_keeps_portfolio_and_previous_analysis_memory(self):
        now = datetime(2026, 10, 6, 12, 0, tzinfo=TIMEZONE)
        inputs = {
            "portfolio": [{"ticker": "KEEP", "headlines": []}],
            "watchlist": [],
            "web_verification": {
                "status": "collected",
                "companies": [
                    {
                        "ticker": "KEEP",
                        "name": "Holding",
                        "roles": ["portfolio"],
                        "additional_headlines": [
                            {"title": "Headline " + "z" * 10000}
                        ],
                        "yahoo_metrics": {"forward_pe": 12},
                    }
                ],
            },
            "global_market_radar": [
                {"title": "Reciente " + "x" * 10000},
                {"title": "Antiguo " + "y" * 10000},
            ],
            "previous_analysis_memory": {
                "portfolio_assessment": "La tesis anterior.",
            },
        }
        expected_reduced = {
            **inputs,
            "global_market_radar": [],
            "web_verification": {
                **inputs["web_verification"],
                "companies": [
                    {
                        **inputs["web_verification"]["companies"][0],
                        "additional_headlines": [],
                    }
                ],
            },
        }
        max_chars = len(build_analysis_prompt(expected_reduced, now))

        reduced, news_text = _reduce_analysis_context(
            inputs,
            "Noticia " * 1000,
            now,
            max_chars,
        )
        prompt = build_analysis_prompt(reduced, now, news_text=news_text)

        self.assertLessEqual(len(prompt), max_chars)
        self.assertEqual(reduced["portfolio"][0]["ticker"], "KEEP")
        self.assertEqual(
            reduced["web_verification"]["companies"][0]["additional_headlines"],
            [],
        )
        self.assertEqual(
            reduced["web_verification"]["companies"][0]["yahoo_metrics"],
            {"forward_pe": 12},
        )
        self.assertEqual(
            reduced["previous_analysis_memory"],
            inputs["previous_analysis_memory"],
        )
        self.assertEqual(len(reduced["global_market_radar"]), 0)
        self.assertEqual(
            len(inputs["global_market_radar"]),
            2,
            "La reducción no debe mutar la entrada original.",
        )

    def test_reduced_payload_profile_applies_news_watchlist_and_summary_limits(self):
        inputs = {
            "portfolio": [],
            "web_verification": {
                "status": "collected",
                "companies": [
                    {
                        "ticker": "AAA",
                        "name": "Company A",
                        "roles": ["portfolio"],
                        "additional_headlines": [
                            {
                                "title": f"Headline {index} " + "x" * 250,
                                "source": "Source",
                                "published": "2026-11-16T10:00:00+01:00",
                                "url": "https://news.example/a",
                            }
                            for index in range(3)
                        ],
                    },
                    {
                        "ticker": "BBB",
                        "name": "Company B",
                        "roles": ["buy_the_dip"],
                        "additional_headlines": [],
                    },
                ],
            },
            "watchlist": [
                {
                    "ticker": "LOW",
                    "name": "Low",
                    "daily_change_pct": 1,
                    "description": "no debe incluirse",
                    "headlines": [{"title": "Low news"}],
                },
                {
                    "ticker": "HIGH",
                    "name": "High",
                    "daily_change_pct": 20,
                    "forward_pe": 24,
                    "valuation_category": "growth_at_fair_price",
                    "valuation_combination": "Crecimiento a Buen Precio",
                    "valuation_verdict": "Sí, barata por crecimiento.",
                    "valuation_interpretation": "Contexto del sector Technology.",
                    "valuation_per": 24,
                    "valuation_per_type": "Forward PE",
                    "trailing_pe": 50,
                    "peg_ratio": 0.8,
                    "valuation_sector": "Technology",
                    "description": "no debe incluirse",
                    "headlines": [{"title": "High news"}],
                },
            ],
            "global_market_radar": [
                {"title": "Macro 1", "summary": "x" * 20},
                {"title": "Macro 2", "summary": "y" * 20},
            ],
        }
        news_text = "\n".join(
            (
                "- A (AAA) · 2026-10-26: titular. "
                "Resumen: " + "a" * 20 + " Fuente: Fuente",
                "- B (AAA) · 2026-10-26: titular. "
                "Resumen: " + "b" * 20 + " Fuente: Fuente",
                "- C (BBB) · 2026-10-26: titular. "
                "Resumen: " + "c" * 20 + " Fuente: Fuente",
            )
        )

        reduced, reduced_news = _apply_payload_profile(
            inputs,
            news_text,
            {
                "company_news_items": 3,
                "news_per_company": 1,
                "macro_headlines": 1,
                "watchlist_items": 1,
                "summary_chars": 4,
                "web_verification_companies": 1,
            },
        )

        self.assertEqual(len(reduced["web_verification"]["companies"]), 1)
        self.assertEqual(
            len(
                reduced["web_verification"]["companies"][0][
                    "additional_headlines"
                ]
            ),
            2,
        )
        self.assertLessEqual(
            len(
                reduced["web_verification"]["companies"][0][
                    "additional_headlines"
                ][0]["title"]
            ),
            180,
        )
        self.assertEqual(len(reduced["global_market_radar"]), 1)
        self.assertEqual(reduced["global_market_radar"][0]["summary"], "xxxx")
        self.assertEqual([item["ticker"] for item in reduced["watchlist"]], ["HIGH"])
        self.assertNotIn("description", reduced["watchlist"][0])
        self.assertEqual(
            reduced["watchlist"][0]["valuation_combination"],
            "Crecimiento a Buen Precio",
        )
        self.assertEqual(reduced["watchlist"][0]["forward_pe"], 24)
        self.assertEqual(len(reduced["watchlist"][0]["headlines"]), 1)
        self.assertEqual(len(reduced_news.splitlines()), 2)
        self.assertIn("Resumen: aaaa", reduced_news)
        self.assertIn("Resumen: cccc", reduced_news)

    @patch("daily_report.requests.post")
    @patch.dict(
        "os.environ",
        {
            "TELEGRAM_BOT_TOKEN": "test-bot-token",
            "TELEGRAM_CHAT_ID": "12345",
            "TELEGRAM_ALERTS_BOT_TOKEN": "alerts-bot-token",
            "TELEGRAM_ALERTS_CHAT_ID": "alerts-chat-id",
        },
        clear=True,
    )
    def test_send_telegram_alert_posts_full_report_and_splits_long_messages(self, post_mock):
        post_mock.return_value.raise_for_status.return_value = None
        analysis = PortfolioAnalysis(
            action_signal="RISK_ALERT",
            telegram_summary="Revisar el soporte & riesgo <ahora>.",
            market_context="Mercado con datos mixtos.",
            portfolio_assessment="Revisar la concentración.",
            diversification="Exposición sectorial concentrada.",
            recommended_changes="Mantener la disciplina.",
            position_analysis=[
                {
                    "ticker": "Y5C.SG",
                    "name": "GE Vernova (Y5C.SG)",
                    "action": "MANTENER",
                    "reason": (
                        "La señal Y5C.SG requiere revisión. Comparar Alphabet "
                        "(ABEA.SG) y 0V6.SG."
                    ),
                }
            ],
            top_buys=[
                {
                    "ticker": "0V6.SG",
                    "name": "Vistra",
                    "reason": "La candidata requiere seguimiento.",
                }
            ],
            external_ideas=[
                {
                    "category": "Tecnología",
                    "examples": "NVIDIA (NVD.SG, -37,2%)",
                    "reason": "Revisar valoración.",
                }
            ],
            sell_candidates=[
                {
                    "ticker": "ABEA.SG",
                    "name": "Alphabet (ABEA.SG)",
                    "reason": "Revisar riesgos.",
                }
            ],
            risks=["Riesgo de concentración."],
        )

        send_telegram_alert(analysis, triggered_by_anomaly=False)

        post_mock.assert_called_once()
        endpoint = post_mock.call_args.args[0]
        self.assertIn("/bottest-bot-token/sendMessage", endpoint)
        payload = post_mock.call_args.kwargs["json"]
        report_text = payload["text"]
        self.assertEqual(payload["parse_mode"], "HTML")
        self.assertTrue(payload["disable_web_page_preview"])
        self.assertIn("<b>RADAR BURSÁTIL · ANÁLISIS IA</b>", report_text)
        self.assertIn("<blockquote>", report_text)
        self.assertIn("&amp;", report_text)
        self.assertIn("&lt;ahora&gt;", report_text)
        self.assertIn("<b>GE Vernova</b>", report_text)
        self.assertIn("<b>Vistra</b>", report_text)
        self.assertIn("· <i>CANDIDATA</i>", report_text)
        self.assertIn("📌 <b>POSICIONES</b>", report_text)
        self.assertIn("💡 <b>IDEAS EXTERNAS</b>", report_text)
        self.assertEqual(report_text.count("<blockquote>"), 1)
        self.assertEqual(report_text.count("</blockquote>"), 1)
        self.assertNotIn("Y5C.SG", report_text)
        self.assertNotIn("ABEA.SG", report_text)
        self.assertNotIn("0V6.SG", report_text)
        self.assertNotIn("NVD.SG", report_text)
        self.assertIn("Alphabet", report_text)
        self.assertIn("NVIDIA (-37,2%)", report_text)
        post_mock.reset_mock()
        send_telegram_alert(PortfolioAnalysis(), triggered_by_anomaly=False)
        post_mock.assert_not_called()
        long_summary = PortfolioAnalysis(
            action_signal="WATCH",
            telegram_summary="palabra " * 1200,
        )
        send_telegram_alert(long_summary, triggered_by_anomaly=False)
        self.assertGreater(post_mock.call_count, 1)
        sent_messages = [
            call.kwargs["json"]["text"] for call in post_mock.call_args_list
        ]
        self.assertEqual(sum(message.count("palabra") for message in sent_messages), 1200)
        self.assertTrue(
            all(
                len(message.encode("utf-16-le")) // 2 <= 4096
                for message in sent_messages
            )
        )
        emoji_chunks = _telegram_message_chunks("😀" * 5000, max_units=3900)
        self.assertEqual(sum(chunk.count("😀") for chunk in emoji_chunks), 5000)
        self.assertTrue(
            all(
                "<b>Análisis de cartera" not in chunk
                and "<b>" not in chunk
                for chunk in emoji_chunks
            )
        )
        self.assertTrue(
            all(
                len(chunk.encode("utf-16-le")) // 2 <= 3900
                for chunk in emoji_chunks
            )
        )
        post_mock.reset_mock()
        post_mock.side_effect = requests.ConnectionError("offline")
        with self.assertLogs(level="WARNING"):
            send_telegram_alert(analysis, triggered_by_anomaly=False)
        self.assertEqual(post_mock.call_count, 1)

    def test_plain_telegram_chunks_have_no_html_or_analysis_header(self):
        chunks = _telegram_message_chunks("línea uno\nlínea dos")

        self.assertEqual(chunks, ["línea uno\nlínea dos"])
        self.assertNotIn("<b>", "\n".join(chunks))
        self.assertNotIn("Análisis de cartera", "\n".join(chunks))

    def test_ticker_replacement_is_case_sensitive_and_cleans_punctuation(self):
        text = _replace_tickers_with_names(
            "to be, BE, Y5C.SG, Alphabet (ABEA.SG),"
        )

        self.assertEqual(
            text,
            "to be, Bloom Energy, GE Vernova, Alphabet,",
        )
        self.assertNotIn("  ", text)
        self.assertNotIn(" ,", text)

    def test_analysis_telegram_sections_use_compact_bullets_and_one_summary_quote(self):
        formatted = _format_telegram_analysis(
            PortfolioAnalysis(
                telegram_summary="Resumen uno. Resumen dos.",
                market_context="Contexto uno. Contexto dos.",
                portfolio_assessment="Cartera uno. Cartera dos.",
            )
        )

        self.assertIn(
            "<blockquote>Resumen uno. Resumen dos.</blockquote>",
            formatted,
        )
        self.assertEqual(formatted.count("<blockquote>"), 1)
        self.assertIn(
            "🌍 <b>CONTEXTO DEL MERCADO</b>\n"
            "• Contexto uno.\n• Contexto dos.",
            formatted,
        )
        self.assertIn(
            "\n\n💼 <b>ESTADO DE LA CARTERA</b>\n"
            "• Cartera uno.\n• Cartera dos.",
            formatted,
        )

    def test_telegram_html_chunks_keep_cards_and_split_bullet_sections(self):
        text = (
            "<b>POSICIONES</b>\n\n"
            "<b>Empresa Uno</b> · <i>MANTENER</i>\n• Motivo breve.\n\n"
            "<b>Empresa Dos</b>\n• Otro motivo breve."
        )

        chunks = _telegram_html_chunks(text, max_units=115)

        self.assertEqual(len(chunks), 2)
        self.assertTrue(
            all(chunk.count("<b>") == chunk.count("</b>") for chunk in chunks)
        )
        self.assertTrue(
            all(chunk.count("<i>") == chunk.count("</i>") for chunk in chunks)
        )
        self.assertTrue(any("Empresa Uno" in chunk for chunk in chunks))
        self.assertTrue(any("Empresa Dos" in chunk for chunk in chunks))

        bullet_section = "<b>RIESGOS</b>\n" + "\n".join(
            f"• Riesgo {index} con contexto breve."
            for index in range(8)
        )
        split_chunks = _telegram_html_chunks(bullet_section, max_units=115)
        self.assertGreater(len(split_chunks), 1)
        self.assertEqual(
            sum(chunk.count("Riesgo ") for chunk in split_chunks),
            8,
        )
        self.assertTrue(
            all(
                chunk.count("<b>") == chunk.count("</b>")
                and _telegram_html_is_balanced(chunk)
                for chunk in split_chunks
            )
        )

    @patch("daily_report.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        clear=True,
    )
    def test_telegram_html_parse_error_retries_once_as_plain_text(self, post_mock):
        def raise_parse_error():
            response = requests.Response()
            response.status_code = 400
            response._content = (
                b"{\"description\":\"Bad Request: can't parse entities\"}"
            )
            raise requests.HTTPError(response=response)

        post_mock.side_effect = [
            SimpleNamespace(raise_for_status=raise_parse_error),
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {"ok": True, "result": {"message_id": 401}},
            ),
        ]
        analysis = PortfolioAnalysis(telegram_summary="A & B < C > D")

        message_ids = send_telegram_alert(
            analysis,
            triggered_by_anomaly=False,
        )

        self.assertEqual(message_ids, [401])
        self.assertEqual(post_mock.call_count, 2)
        html_payload = post_mock.call_args_list[0].kwargs["json"]
        plain_payload = post_mock.call_args_list[1].kwargs["json"]
        self.assertEqual(html_payload["parse_mode"], "HTML")
        self.assertNotIn("parse_mode", plain_payload)
        self.assertNotIn("<b>", plain_payload["text"])
        self.assertIn("A & B < C > D", plain_payload["text"])

    @patch("daily_report.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        clear=True,
    )
    def test_send_telegram_alert_captures_each_chunk_and_deletes_old_messages(
        self,
        post_mock,
    ):
        sent_ids: list[int] = []
        deleted_ids: list[int] = []

        def telegram_response(url, *, json, timeout):
            if url.endswith("/sendMessage"):
                message_id = 100 + len(sent_ids)
                sent_ids.append(message_id)
                return SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {"ok": True, "result": {"message_id": message_id}},
                )
            deleted_id = json["message_id"]
            deleted_ids.append(deleted_id)
            return SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {"ok": True, "result": True},
            )

        post_mock.side_effect = telegram_response
        analysis = PortfolioAnalysis(
            action_signal="WATCH",
            telegram_summary="palabra " * 1200,
        )
        expected_chunks = len(
            _telegram_html_chunks(_format_telegram_analysis(analysis))
        )

        message_ids = send_telegram_alert(
            analysis,
            triggered_by_anomaly=False,
            previous_message_ids=[11, 12],
        )

        self.assertEqual(len(message_ids), expected_chunks)
        self.assertEqual(message_ids, sent_ids)
        self.assertEqual(deleted_ids, [11, 12])
        self.assertEqual(
            [call.kwargs["timeout"] for call in post_mock.call_args_list[-2:]],
            [(5, 10), (5, 10)],
        )
        self.assertEqual(
            [
                call.args[0]
                for call in post_mock.call_args_list[-2:]
            ],
            [
                "https://api.telegram.org/bottest-token/deleteMessage",
                "https://api.telegram.org/bottest-token/deleteMessage",
            ],
        )
        self.assertEqual(
            [
                call.kwargs["json"]
                for call in post_mock.call_args_list[-2:]
            ],
            [
                {"chat_id": "12345", "message_id": 11},
                {"chat_id": "12345", "message_id": 12},
            ],
        )
        self.assertTrue(
            all(
                call.args[0].endswith("/sendMessage")
                for call in post_mock.call_args_list[:expected_chunks]
            )
        )

    @patch("daily_report.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        clear=True,
    )
    def test_telegram_delete_failure_does_not_invalidate_new_message_ids(
        self,
        post_mock,
    ):
        def telegram_response(url, *, json, timeout):
            if url.endswith("/sendMessage"):
                return SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {"ok": True, "result": {"message_id": 201}},
                )

            def raise_delete_error():
                raise requests.HTTPError(
                    response=SimpleNamespace(status_code=400)
                )

            return SimpleNamespace(
                raise_for_status=raise_delete_error,
                json=lambda: {"ok": False},
            )

        post_mock.side_effect = telegram_response

        with self.assertLogs(level="WARNING") as logs:
            message_ids = send_telegram_alert(
                PortfolioAnalysis(telegram_summary="Informe nuevo."),
                triggered_by_anomaly=False,
                previous_message_ids=[99, 100],
            )

        self.assertEqual(message_ids, [201])
        self.assertEqual(post_mock.call_count, 3)
        self.assertTrue(any("No se pudo borrar" in line for line in logs.output))

    @patch("daily_report.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "12345"},
        clear=True,
    )
    def test_failed_new_telegram_report_does_not_delete_previous_messages(
        self,
        post_mock,
    ):
        post_mock.side_effect = [
            SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {"ok": True, "result": {"message_id": 301}},
            ),
            requests.ConnectionError("offline"),
        ]
        analysis = PortfolioAnalysis(telegram_summary="palabra " * 1200)

        with self.assertLogs(level="WARNING"):
            message_ids = send_telegram_alert(
                analysis,
                triggered_by_anomaly=False,
                previous_message_ids=[99, 100],
            )

        self.assertEqual(message_ids, [])
        self.assertEqual(post_mock.call_count, 2)
        self.assertTrue(
            all(
                call.args[0].endswith("/sendMessage")
                for call in post_mock.call_args_list
            )
        )

    @patch("daily_report.requests.post")
    @patch.dict("os.environ", {}, clear=True)
    def test_telegram_without_credentials_keeps_existing_messages(self, post_mock):
        message_ids = send_telegram_alert(
            PortfolioAnalysis(telegram_summary="Informe nuevo."),
            triggered_by_anomaly=False,
            previous_message_ids=[99, 100],
        )

        self.assertEqual(message_ids, [])
        post_mock.assert_not_called()

    def test_gemini_cache_schedule_uses_local_midnight_and_evening_milestones(self):
        cached_data = {
            "timestamp": datetime(2026, 10, 5, 21, 0, tzinfo=TIMEZONE).isoformat(),
            "portfolio_assessment": "Análisis almacenado.",
            "diversification": "Diversificación almacenada.",
            "recommended_changes": "Sin cambios.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto almacenado.",
            "risks": [],
            "warning": None,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")
            before_nine_am_fresh = _read_gemini_cache(
                cache_path,
                datetime(2026, 10, 6, 7, 30, tzinfo=TIMEZONE),
            )

            cached_data["timestamp"] = datetime(
                2026, 10, 5, 20, 59, 59, tzinfo=TIMEZONE
            ).isoformat()
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")
            before_nine_am_expired = _read_gemini_cache(
                cache_path,
                datetime(2026, 10, 6, 7, 30, tzinfo=TIMEZONE),
            )

            cached_data["timestamp"] = datetime(
                2026, 10, 6, 9, 0, tzinfo=TIMEZONE
            ).isoformat()
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")
            exactly_at_nine = _read_gemini_cache(
                cache_path,
                datetime(2026, 10, 6, 9, 0, tzinfo=TIMEZONE),
            )

            cached_data["timestamp"] = datetime(
                2026, 10, 6, 21, 0, tzinfo=TIMEZONE
            ).isoformat()
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")
            at_2350 = _read_gemini_cache(
                cache_path,
                datetime(2026, 10, 6, 23, 50, tzinfo=TIMEZONE),
            )

            cached_data["timestamp"] = datetime(
                2026, 10, 6, 20, 59, 59, tzinfo=TIMEZONE
            ).isoformat()
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")
            just_before_nine_pm = _read_gemini_cache(
                cache_path,
                datetime(2026, 10, 6, 23, 50, tzinfo=TIMEZONE),
            )

        self.assertIsNotNone(before_nine_am_fresh)
        self.assertIsNone(before_nine_am_expired)
        self.assertIsNotNone(exactly_at_nine)
        self.assertIsNotNone(at_2350)
        self.assertIsNone(just_before_nine_pm)

    def test_ls_market_holidays_computes_easter_fixed_and_extra_dates(self):
        with patch.dict("os.environ", {"LS_EXTRA_CLOSED_DATES": ""}, clear=False):
            holidays_2026 = ls_market_holidays(2026)
            holidays_2027 = ls_market_holidays(2027)

        self.assertEqual(
            holidays_2026,
            {
                date(2026, 1, 1),
                date(2026, 4, 3),
                date(2026, 4, 6),
                date(2026, 5, 1),
                date(2026, 12, 24),
                date(2026, 12, 25),
                date(2026, 12, 26),
                date(2026, 12, 31),
            },
        )
        self.assertIn(date(2027, 3, 26), holidays_2027)
        self.assertIn(date(2027, 3, 29), holidays_2027)

        with (
            patch.dict(
                "os.environ",
                {"LS_EXTRA_CLOSED_DATES": "2026-10-03, invalid-date, 2027-06-01"},
                clear=False,
            ),
            self.assertLogs(level="WARNING") as captured_logs,
        ):
            extra_2026 = ls_market_holidays(2026)

        self.assertIn(date(2026, 10, 3), extra_2026)
        self.assertNotIn(date(2027, 6, 1), extra_2026)
        self.assertTrue(
            any("invalid-date" in entry for entry in captured_logs.output)
        )

    def test_is_ls_market_open_detects_closed_weekends_holidays_hours_and_us_only_fallback(
        self,
    ):
        berlin_tz = ZoneInfo("Europe/Berlin")
        ls_today = datetime(2026, 10, 26, 12, 0, tzinfo=berlin_tz)
        with patch.dict(
            "os.environ",
            {"LS_EXTRA_CLOSED_DATES": "2026-10-28"},
            clear=False,
        ):
            for closed_dt in (
                datetime(2026, 10, 24, 12, 0, tzinfo=berlin_tz),  # sábado
                datetime(2026, 10, 25, 12, 0, tzinfo=berlin_tz),  # domingo
                datetime(2026, 4, 3, 12, 0, tzinfo=berlin_tz),    # Viernes Santo
                datetime(2026, 5, 1, 12, 0, tzinfo=berlin_tz),    # 1 mayo
                datetime(2026, 12, 24, 12, 0, tzinfo=berlin_tz),  # Nochebuena
                datetime(2026, 10, 28, 12, 0, tzinfo=berlin_tz),  # extra
                datetime(2026, 10, 26, 7, 29, tzinfo=berlin_tz),  # antes apertura
                datetime(2026, 10, 26, 23, 1, tzinfo=berlin_tz), # tras cierre
            ):
                is_open, reason = is_ls_market_open(closed_dt)
                self.assertFalse(is_open, f"Esperado cerrado para {closed_dt}")
                self.assertTrue(reason)

        # Día laborable con solo fallback USA y ETF europeo desactualizado
        us_fallback_reports = [
            StockReport(
                Company("NVIDIA", "NVD.SG", "NVDA", ls_id=43763),
                quote=Quote(
                    current_price_eur=100.0,
                    market_date=date(2026, 10, 26),
                    intraday_series=[],
                ),
            ),
            StockReport(
                Company("Core MSCI World", "EUNL.DE", instrument_type="etf"),
                quote=Quote(
                    current_price_eur=95.0,
                    market_date=date(2026, 10, 23),
                ),
            ),
        ]
        is_open, reason = is_ls_market_open(
            datetime(2026, 10, 26, 16, 0, tzinfo=berlin_tz),
            us_fallback_reports,
        )
        self.assertFalse(is_open)
        self.assertIn("Lang & Schwarz", reason)

        # Velas L&S presentes pero del día anterior -> cerrado
        stale_ls_reports = [
            StockReport(
                Company("NVIDIA", "NVD.SG", "NVDA", ls_id=43763),
                quote=Quote(
                    current_price_eur=100.0,
                    market_date=date(2026, 10, 23),
                    intraday_series=[
                        (datetime(2026, 10, 23, 22, 55, tzinfo=berlin_tz), 100.0)
                    ],
                ),
            ),
        ]
        is_open, _ = is_ls_market_open(ls_today, stale_ls_reports)
        self.assertFalse(is_open)

    def test_is_ls_market_open_accepts_live_ls_candles_and_european_fallback(self):
        berlin_tz = ZoneInfo("Europe/Berlin")
        today_candle = [
            (datetime(2026, 10, 26, 10, 0, tzinfo=berlin_tz), 110.0)
        ]
        live_ls_reports = [
            StockReport(
                Company("NVIDIA", "NVD.SG", "NVDA", ls_id=43763),
                quote=Quote(
                    current_price_eur=110.0,
                    market_date=date(2026, 10, 26),
                    intraday_series=today_candle,
                ),
            ),
        ]
        for hour, minute in ((7, 30), (12, 0), (23, 0)):
            now = datetime(2026, 10, 26, hour, minute, tzinfo=berlin_tz)
            self.assertEqual(
                is_ls_market_open(now, live_ls_reports),
                (True, "sesión abierta"),
            )

        # Caída de ls-tc.de (sin velas L&S) pero ETF europeo con market_date de hoy
        european_fallback_reports = [
            StockReport(
                Company("NVIDIA", "NVD.SG", "NVDA", ls_id=43763),
                quote=Quote(current_price_eur=110.0, intraday_series=[]),
            ),
            StockReport(
                Company("Core MSCI World", "EUNL.DE", instrument_type="etf"),
                quote=Quote(
                    current_price_eur=96.0,
                    market_date=date(2026, 10, 26),
                ),
            ),
        ]
        self.assertEqual(
            is_ls_market_open(
                datetime(2026, 10, 26, 12, 0, tzinfo=berlin_tz),
                european_fallback_reports,
            ),
            (True, "sesión abierta"),
        )

    @patch("daily_report.send_telegram_alert")
    @patch("daily_report.requests.post")
    def test_analyze_portfolio_skips_ai_and_telegram_when_ls_market_closed_and_preserves_cache(
        self,
        post_mock,
        telegram_mock,
    ):
        berlin_tz = ZoneInfo("Europe/Berlin")
        valid_cache = {
            "timestamp": datetime(2026, 10, 23, 21, 0, tzinfo=berlin_tz)
            .astimezone(timezone.utc)
            .isoformat(),
            "prompt_version": AI_ANALYSIS_PROMPT_VERSION,
            "portfolio_assessment": "Último análisis válido.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "position_analysis": [],
            "top_buys": [],
            "external_ideas": [],
            "sell_candidates": [],
            "market_context": "Cierre semanal.",
            "risks": [],
            "warning": None,
            "action_signal": "HOLD",
            "telegram_summary": "Sin cambios.",
            "provider_used": "gemini",
            "model_used": "gemini-helium",
        }
        closed_times = (
            datetime(2026, 10, 24, 12, 0, tzinfo=berlin_tz),  # sábado
            datetime(2026, 5, 1, 12, 0, tzinfo=berlin_tz),    # festivo
            datetime(2026, 10, 26, 23, 30, tzinfo=berlin_tz), # noche
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            original_content = json.dumps(valid_cache)
            cache_path.write_text(original_content, encoding="utf-8")

            for closed_dt in closed_times:
                with (
                    patch.dict("os.environ", {"ALLOW_CLOSED_MARKET_AI": "false"}),
                    self.assertLogs(level="INFO") as captured_logs,
                ):
                    analysis = analyze_portfolio(
                        [],
                        [],
                        api_key="test-key",
                        cache_path=cache_path,
                        now_utc=closed_dt.astimezone(timezone.utc),
                        send_telegram=True,
                        require_market_open=True,
                    )
                self.assertEqual(
                    analysis.portfolio_assessment,
                    "Último análisis válido.",
                )
                self.assertEqual(
                    cache_path.read_text(encoding="utf-8"),
                    original_content,
                )
                self.assertTrue(
                    any(
                        "Mercado Lang & Schwarz cerrado" in entry
                        for entry in captured_logs.output
                    )
                )

            post_mock.assert_not_called()
            telegram_mock.assert_not_called()

            # Sin caché previa no crea archivo y devuelve aviso
            empty_cache = Path(temp_dir) / "missing_cache.json"
            with patch.dict("os.environ", {"ALLOW_CLOSED_MARKET_AI": "false"}):
                no_cache_analysis = analyze_portfolio(
                    [],
                    [],
                    api_key="test-key",
                    cache_path=empty_cache,
                    now_utc=closed_times[0].astimezone(timezone.utc),
                    send_telegram=True,
                    require_market_open=True,
                )
            self.assertFalse(empty_cache.exists())
            self.assertIn("Mercado Lang & Schwarz cerrado", no_cache_analysis.warning)
            post_mock.assert_not_called()
            telegram_mock.assert_not_called()

            # ALLOW_CLOSED_MARKET_AI=true permite saltarse el bloqueo
            forced_result = {
                "portfolio_assessment": "Análisis forzado.",
                "diversification": "Diversificada.",
                "recommended_changes": "Mantener.",
                "top_buys": [],
                "sell_candidates": [],
                "market_context": "Prueba manual.",
                "risks": [],
            }
            post_mock.return_value = SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "candidates": [
                        {"content": {"parts": [{"text": json.dumps(forced_result)}]}}
                    ]
                },
            )
            with patch.dict("os.environ", {"ALLOW_CLOSED_MARKET_AI": "true"}):
                forced = analyze_portfolio(
                    [],
                    [],
                    api_key="test-key",
                    cache_path=empty_cache,
                    now_utc=closed_times[0].astimezone(timezone.utc),
                    send_telegram=True,
                    require_market_open=True,
                )
            self.assertEqual(forced.portfolio_assessment, "Análisis forzado.")
            post_mock.assert_called_once()
            telegram_mock.assert_called_once()

    def test_latest_and_next_gemini_target_handle_early_morning_and_late_evening(self):
        for hour, minute in ((0, 0), (7, 30), (8, 59)):
            self.assertEqual(
                _latest_gemini_target(
                    datetime(2026, 10, 6, hour, minute, tzinfo=TIMEZONE)
                ),
                datetime(2026, 10, 5, 21, 0, tzinfo=TIMEZONE),
            )
        self.assertEqual(
            _latest_gemini_target(datetime(2026, 10, 6, 9, 0, tzinfo=TIMEZONE)),
            datetime(2026, 10, 6, 9, 0, tzinfo=TIMEZONE),
        )
        self.assertEqual(
            _next_gemini_target(datetime(2026, 10, 6, 21, 5, tzinfo=TIMEZONE)),
            datetime(2026, 10, 7, 9, 0, tzinfo=TIMEZONE),
        )
        self.assertEqual(
            _next_gemini_target(datetime(2026, 10, 6, 7, 30, tzinfo=TIMEZONE)),
            datetime(2026, 10, 6, 9, 0, tzinfo=TIMEZONE),
        )

    @patch("daily_report.requests.post")
    def test_analyze_portfolio_refreshes_expired_cache_and_persists_success(self, post_mock):
        now_utc = datetime(2026, 10, 6, 9, 5, tzinfo=TIMEZONE).astimezone(
            timezone.utc
        )
        cached_data = {
            "timestamp": datetime(
                2026, 10, 6, 8, 59, 59, tzinfo=TIMEZONE
            ).isoformat(),
            "portfolio_assessment": "Expirado.",
            "diversification": "Expirado.",
            "recommended_changes": "Expirado.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Expirado.",
            "risks": [],
            "warning": None,
        }
        result = {
            "portfolio_assessment": "Actualizado por Gemini.",
            "diversification": "Diversificación actualizada.",
            "recommended_changes": "Mantener las posiciones.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Mercado mixto.",
            "risks": ["No se conoce el horizonte de inversión."],
        }
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text(json.dumps(cached_data), encoding="utf-8")

            analysis = analyze_portfolio(
                [],
                [],
                api_key="test-key",
                cache_path=cache_path,
                now_utc=now_utc,
            )
            saved_data = json.loads(cache_path.read_text(encoding="utf-8"))

        self.assertEqual(analysis.portfolio_assessment, "Actualizado por Gemini.")
        saved_timestamp = datetime.fromisoformat(saved_data["timestamp"])
        self.assertEqual(saved_timestamp.tzinfo, timezone.utc)
        self.assertLess(abs((datetime.now(timezone.utc) - saved_timestamp).total_seconds()), 5)
        self.assertEqual(saved_data["portfolio_assessment"], "Actualizado por Gemini.")
        post_mock.assert_called_once()

    @patch("daily_report.requests.post")
    def test_analyze_portfolio_ignores_corrupt_cache_and_rewrites_on_success(self, post_mock):
        now_utc = datetime(2026, 10, 6, 14, 0, tzinfo=timezone.utc)
        result = {
            "portfolio_assessment": "Caché reparada.",
            "diversification": "Evaluada.",
            "recommended_changes": "Ninguno.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Neutral.",
            "risks": [],
        }
        post_mock.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(result)}]}}
                ]
            },
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "gemini_cache.json"
            cache_path.write_text("{corrupt", encoding="utf-8")

            analysis = analyze_portfolio(
                [],
                [],
                api_key="test-key",
                cache_path=cache_path,
                now_utc=now_utc,
            )
            saved_data = json.loads(cache_path.read_text(encoding="utf-8"))

        self.assertEqual(analysis.portfolio_assessment, "Caché reparada.")
        saved_timestamp = datetime.fromisoformat(saved_data["timestamp"])
        self.assertEqual(saved_timestamp.tzinfo, timezone.utc)
        self.assertLess(abs((datetime.now(timezone.utc) - saved_timestamp).total_seconds()), 5)
        post_mock.assert_called_once()

    def test_market_data_export_contains_frontend_contract_and_finite_json(self):
        generated_at = datetime(2026, 10, 26, 12, tzinfo=TIMEZONE)
        headline = Headline(
            title="Strong quarterly results",
            url="https://example.com/results",
            source="Example News",
            published=generated_at,
            sentiment=0.8,
            title_es="Fuertes resultados trimestrales",
        )
        report = StockReport(
            company=Company("Example Fund", "EXF"),
            headlines=[headline],
            quote=Quote(
                current_price_eur=11,
                daily_change_pct=10,
                market_date=generated_at.date(),
                market_timezone=TIMEZONE.key,
                currency="EUR",
                sector="Technology",
                extra={"quote_type": "ETF", "market_cap": float("nan")},
            ),
            news_sentiment=0.8,
        )
        position = PortfolioPosition(
            asset=PortfolioAsset("Example Fund", "EXF", 1, 10, "EUR"),
            prices_eur={
                "Hoy": 11,
                "1D": 10,
                "1W": 9,
                "1M": 8,
                "6M": 7,
                "1Y": 6,
            },
            returns_pct={
                "1D": 10,
                "1W": 22.2,
                "1M": 37.5,
                "6M": 57.1,
                "1Y": 83.3,
            },
            current_value_eur=11,
            max_profit_eur=1,
            max_return_pct=10,
            price_date=generated_at.date(),
            market_timezone=TIMEZONE.key,
            risk_zones=RiskZones(
                status="ok",
                atr_pct=2.0,
                review_eur=9.5,
                review_pct=-13.64,
                target_eur=14.0,
                target_pct=27.27,
                atr_days=ATR_WINDOW,
                atr_multiplier=ATR_MULTIPLIER,
                peak_window=PEAK_WINDOW,
                reward_risk=REWARD_RISK_RATIO,
                primary_review_eur=10.45,
                primary_review_pct=-5.0,
                primary_target_eur=12.1,
                primary_target_pct=10.0,
                confidence="high",
                sessions_used=CONFIDENCE_HIGH_SESSIONS,
            ),
        )
        analysis = PortfolioAnalysis(
            portfolio_assessment="Mantener la diversificación.",
            action_signal="WATCH",
            telegram_summary="Revisar exposición tecnológica.",
            risks=["Riesgo de concentración."],
            last_updated_utc="2026-10-26T11:00:00+00:00",
        )

        payload = build_market_data(
            [report],
            [position],
            transactions=[
                PortfolioTransaction(
                    trade_date=date(2026, 1, 1),
                    ticker="EXF",
                    name="Example Fund",
                    side="BUY",
                    quantity=2,
                    price_eur=10,
                    currency="EUR",
                ),
                PortfolioTransaction(
                    trade_date=date(2026, 2, 1),
                    ticker="EXF",
                    name="Example Fund",
                    side="SELL",
                    quantity=1,
                    price_eur=12,
                    currency="EUR",
                    fees_eur=1,
                ),
            ],
            analysis=analysis,
            chart_data=DashboardCharts(
                watchlist=[{"value": float("inf")}],
                risk_metrics={"annualized_volatility_pct": 12.3},
            ),
            generated_at=generated_at,
            vix={"price": 18.5, "change_pct": 2.1},
        )

        self.assertEqual(payload["schema_version"], 1)
        widget_script = (
            Path(__file__).resolve().parents[1]
            / "scripts"
            / "ios_widget_scriptable.js"
        )
        self.assertTrue(widget_script.is_file())
        widget_source = widget_script.read_text(encoding="utf-8")
        for field_name in (
            "portfolio.totals",
            'returns_pct["1D"]',
            'returns_pct["MAX"]',
            "portfolio.positions",
            "quote_is_stale",
            "day_delta_pct",
            "analysis.action_signal",
            "analysis.telegram_summary",
            "quant_summary.atr_crossed",
            "price_floors",
            "in_plan_zone",
            "in_extreme_zone",
            "macro_indicators",
            "vix",
            "generated_at",
        ):
            with self.subTest(widget_field=field_name):
                self.assertIn(field_name, widget_source)
        for field_name in ("current_value_eur", "daily_change_eur", "current_price_eur"):
            with self.subTest(private_widget_field=field_name):
                self.assertNotIn(field_name, widget_source)
        self.assertIn("returns_pct", payload["portfolio"]["totals"])
        self.assertIn("1D", payload["portfolio"]["totals"]["returns_pct"])
        self.assertIn("MAX", payload["portfolio"]["totals"]["returns_pct"])
        self.assertIn("current_value_eur", payload["portfolio"]["totals"])
        self.assertIn("daily_change_eur", payload["portfolio"]["totals"])
        self.assertIn("positions", payload["portfolio"])
        widget_position = payload["portfolio"]["positions"][0]
        for field_name in ("quote_is_stale", "day_delta_pct", "current_price_eur"):
            with self.subTest(widget_position_field=field_name):
                self.assertIn(field_name, widget_position)
        self.assertIn("price_floors", payload)
        self.assertIn("atr_crossed", payload["quant_summary"])
        self.assertEqual(payload["analysis"]["action_signal"], "WATCH")
        self.assertEqual(
            payload["analysis"]["telegram_summary"],
            "Revisar exposición tecnológica.",
        )
        self.assertEqual(payload["macro_indicators"]["vix"]["price"], 18.5)
        self.assertIn("generated_at", payload)
        self.assertNotIn("contribution_plan", payload)
        self.assertEqual(
            payload["risk_metrics"],
            {"annualized_volatility_pct": 12.3},
        )
        self.assertEqual(
            payload["macro_indicators"]["vix"],
            {"price": 18.5, "change_pct": 2.1},
        )
        self.assertEqual(payload["watchlist"][0]["ticker"], "EXF")
        self.assertEqual(
            payload["watchlist"][0]["valuation_category"],
            "insufficient_data",
        )
        self.assertEqual(
            payload["portfolio"]["positions"][0]["valuation_combination"],
            "Sin datos suficientes",
        )
        self.assertEqual(
            payload["watchlist"][0]["headlines"][0]["display_title"],
            "Fuertes resultados trimestrales",
        )
        self.assertEqual(
            payload["market_summary"]["sentiment_label"],
            "Tono textual positivo",
        )
        self.assertEqual(payload["market_summary"]["current_quote_count"], 1)
        self.assertEqual(payload["portfolio"]["positions"][0]["asset_class"], "fund")
        self.assertIs(payload["portfolio"]["positions"][0]["quote_is_stale"], False)
        self.assertEqual(
            payload["portfolio"]["positions"][0]["day_delta_pct"],
            10,
        )
        self.assertEqual(
            payload["portfolio"]["positions"][0]["current_price_eur"],
            11,
        )
        self.assertEqual(payload["portfolio"]["positions"][0]["avg_cost_eur"], 10)
        self.assertEqual(payload["portfolio"]["positions"][0]["day_delta_eur"], 1)
        self.assertEqual(payload["portfolio"]["positions"][0]["invested_cost_eur"], 20)
        self.assertEqual(
            payload["portfolio"]["positions"][0]["risk_zones"],
            {
                "status": "ok",
                "atr_pct": 2.0,
                "review_eur": 9.5,
                "review_pct": -13.64,
                "target_eur": 14.0,
                "target_pct": 27.27,
                "atr_days": ATR_WINDOW,
                "atr_multiplier": ATR_MULTIPLIER,
                "peak_window": PEAK_WINDOW,
                "reward_risk": REWARD_RISK_RATIO,
                "primary_review_eur": 10.45,
                "primary_review_pct": -5.0,
                "primary_target_eur": 12.1,
                "primary_target_pct": 10.0,
                "confidence": "high",
                "sessions_used": CONFIDENCE_HIGH_SESSIONS,
            },
        )
        self.assertEqual(payload["portfolio"]["positions"][0]["realized_pnl_eur"], 1)
        self.assertEqual(payload["portfolio"]["totals"]["current_value_eur"], 11)
        self.assertEqual(payload["portfolio"]["totals"]["total_return_pct"], 10)
        self.assertEqual(
            payload["analysis"]["portfolio_assessment"],
            "Mantener la diversificación.",
        )
        self.assertIsNone(payload["analysis"]["provider_used"])
        self.assertFalse(payload["analysis"]["is_stale"])
        self.assertIn("quant_summary", payload)
        self.assertEqual(
            payload["quant_summary"]["volatile_daily_moves"][0]["ticker"],
            "EXF",
        )
        self.assertIsNone(
            build_market_data(
                [report],
                [position],
                generated_at=generated_at,
            )["analysis"]
        )
        self.assertEqual(
            build_market_data(
                [report],
                [position],
                generated_at=generated_at,
            )["macro_indicators"]["vix"],
            {"price": None, "change_pct": None},
        )
        self.assertIn(
            "Narrativa IA no disponible",
            _analysis_section(None, payload["quant_summary"]),
        )
        self.assertIsNone(payload["watchlist"][0]["fundamentals"]["market_cap"])
        self.assertIsNone(payload["charts"]["watchlist"][0]["value"])
        json.dumps(payload, ensure_ascii=False, allow_nan=False)

    def test_market_data_exports_valuation_for_portfolio_and_watchlist(self):
        generated_at = datetime(2026, 11, 10, 12, 0, tzinfo=TIMEZONE)
        report = StockReport(
            Company("Growth Co", "GROW"),
            quote=Quote(
                forward_pe=24,
                pe_ratio=50,
                peg_ratio=0.8,
                sector="Technology",
            ),
        )
        position = PortfolioPosition(
            PortfolioAsset("Growth Co", "GROW", 1, 100, "EUR"),
            current_value_eur=110,
        )

        payload = build_market_data(
            [report],
            [position],
            generated_at=generated_at,
        )

        for item in (
            payload["watchlist"][0],
            payload["portfolio"]["positions"][0],
        ):
            self.assertEqual(item["forward_pe"], 24)
            self.assertEqual(item["valuation_per"], 24)
            self.assertEqual(item["valuation_per_type"], "Forward PE")
            self.assertEqual(
                item["valuation_combination"],
                "Crecimiento a Buen Precio",
            )
            self.assertEqual(
                item["valuation_verdict"],
                "PEG bajo según esta matriz; valida el crecimiento.",
            )
            self.assertIn("Technology", item["valuation_interpretation"])
        json.dumps(payload, ensure_ascii=False, allow_nan=False)

    def test_public_market_data_preserves_watchlist_prices_and_hides_amounts(self):
        private_data = {
            "schema_version": 1,
            "watchlist": [
                {
                    "ticker": "EX",
                    "current_price_eur": 37.25,
                    "daily_change_abs_eur": 0.75,
                }
            ],
            "portfolio": {
                "positions": [
                    {
                        "ticker": "EX",
                        "name": "Example",
                        "shares": 2.5,
                        "investment_eur": 80.0,
                        "current_price_eur": 42.0,
                        "current_value_eur": 105.0,
                        "weight_pct": 100.0,
                        "returns_pct": {"1D": 1.5},
                        "price_date": "2026-01-02",
                    }
                ],
                "totals": {
                    "investment_base_eur": 80.0,
                    "current_value_eur": 105.0,
                    "total_return_pct": 31.25,
                    "returns_pct": {"MAX": 31.25},
                },
            },
            "charts": {
                "watchlist": [{"ticker": "EX", "price": 37.25, "value": 42.0}],
                "watchlist_series": [
                    {
                        "timestamp": "2026-01-01T10:00:00+00:00",
                        "value": 0.75,
                        "price_eur": 987654.32,
                    }
                ],
                "sparklines": {
                    "EX": [
                        {
                            "timestamp": "2026-01-01T10:00:00+00:00",
                            "value": -0.5,
                            "price_eur": 987654.32,
                        },
                        {
                            "timestamp": "2026-01-01T10:05:00+00:00",
                            "value": 1.25,
                            "price_eur": 987654.32,
                        },
                    ]
                },
                "portfolio_series": [
                    {
                        "timestamp": "2026-01-01T10:00:00+00:00",
                        "value": 1.5,
                        "amount_eur": 987654.32,
                    }
                ],
                "portfolio_intraday_profit_series": [
                    {
                        "timestamp": "2026-01-01T10:00:00+00:00",
                        "value": 987654.32,
                    }
                ],
                "portfolio_period_series": {
                    "1W": [
                        {
                            "timestamp": "2026-01-01T10:00:00+00:00",
                            "value": -2.5,
                            "amount_eur": 987654.32,
                        }
                    ]
                },
                "benchmark_series": [
                    {
                        "ticker": "SP500",
                        "name": "S&P 500",
                        "series": [
                            {
                                "timestamp": "2026-01-01T10:00:00+00:00",
                                "value": 0.75,
                                "price_eur": 987654.32,
                            }
                        ],
                        "current_value_eur": 987654.32,
                    }
                ],
                "benchmark_period_series": {
                    "1W": [
                        {
                            "ticker": "SP500",
                            "name": "S&P 500",
                            "series": [
                                {
                                    "timestamp": "2026-01-01T10:00:00+00:00",
                                    "value": 1.25,
                                    "price_eur": 987654.32,
                                }
                            ],
                            "current_value_eur": 987654.32,
                        }
                    ]
                },
                "portfolio_return_series": [
                    {"timestamp": "2026-01-01T00:00:00+00:00", "value": -4.25}
                ],
                "portfolio": [
                    {
                        "ticker": "EX",
                        "name": "Example",
                        "weight_pct": 100.0,
                        "change_pct": 1.5,
                        "current_value_eur": 105.0,
                    }
                ],
                "portfolio_history_series": [{"value": 105.0}],
                "portfolio_profit_series": [
                    {"timestamp": "2026-01-01T00:00:00+00:00", "value": 987654.32}
                ],
                "portfolio_return_series": [
                    {"timestamp": "2026-01-01T00:00:00+00:00", "value": -4.25}
                ],
                "portfolio_transaction_events": [
                    {
                        "timestamp": "2026-01-01T00:00:00+00:00",
                        "ticker": "EX",
                        "action": "BUY",
                        "shares": 2.5,
                        "price_eur": 42.0,
                        "amount_eur": 105.0,
                    }
                ],
            },
            "portfolio_activity": [{"amount_eur": 80.0}],
            "macro_indicators": {
                "vix": {"price": 18.5, "change_pct": 2.1}
            },
        }

        public_data = public_market_data(private_data, "encrypted-snapshot")

        self.assertEqual(public_data["watchlist"][0]["current_price_eur"], 37.25)
        self.assertEqual(public_data["charts"]["watchlist"][0]["price"], 37.25)
        self.assertEqual(
            public_data["charts"]["watchlist_series"],
            [{"timestamp": "2026-01-01T10:00:00+00:00", "value": 0.75}],
        )
        self.assertEqual(
            public_data["charts"]["sparklines"]["EX"],
            [
                {"timestamp": "2026-01-01T10:00:00+00:00", "value": -0.5},
                {"timestamp": "2026-01-01T10:05:00+00:00", "value": 1.25},
            ],
        )
        self.assertEqual(
            public_data["macro_indicators"]["vix"]["price"],
            18.5,
        )
        self.assertEqual(
            public_data["portfolio"]["positions"][0]["weight_pct"],
            100.0,
        )
        self.assertNotIn("shares", public_data["portfolio"]["positions"][0])
        self.assertNotIn("current_value_eur", public_data["portfolio"]["positions"][0])
        self.assertNotIn("current_value_eur", public_data["portfolio"]["totals"])
        self.assertEqual(
            public_data["charts"]["portfolio"],
            [
                {
                    "ticker": "EX",
                    "name": "Example",
                    "weight_pct": 100.0,
                    "change_pct": 1.5,
                }
            ],
        )
        self.assertEqual(public_data["charts"]["portfolio_history_series"], [])
        self.assertEqual(public_data["charts"]["portfolio_profit_series"], [])
        self.assertEqual(public_data["charts"]["portfolio_intraday_profit_series"], [])
        self.assertEqual(
            public_data["charts"]["portfolio_series"],
            [{"timestamp": "2026-01-01T10:00:00+00:00", "value": 1.5}],
        )
        self.assertEqual(
            public_data["charts"]["portfolio_period_series"]["1W"],
            [{"timestamp": "2026-01-01T10:00:00+00:00", "value": -2.5}],
        )
        expected_benchmark = {
            "ticker": "SP500",
            "name": "S&P 500",
            "series": [
                {"timestamp": "2026-01-01T10:00:00+00:00", "value": 0.75}
            ],
        }
        self.assertEqual(
            public_data["charts"]["benchmark_series"],
            [expected_benchmark],
        )
        self.assertEqual(
            public_data["charts"]["benchmark_period_series"]["1W"],
            [
                {
                    **expected_benchmark,
                    "series": [
                        {
                            "timestamp": "2026-01-01T10:00:00+00:00",
                            "value": 1.25,
                        }
                    ],
                }
            ],
        )
        self.assertEqual(
            public_data["charts"]["portfolio_return_series"],
            [{"timestamp": "2026-01-01T00:00:00+00:00", "value": -4.25}],
        )
        self.assertEqual(
            public_data["charts"]["portfolio_transaction_events"],
            [
                {
                    "timestamp": "2026-01-01T00:00:00+00:00",
                    "ticker": "EX",
                    "action": "BUY",
                }
            ],
        )
        self.assertNotIn("portfolio_activity", public_data)
        self.assertEqual(
            public_data["private_portfolio_encrypted"],
            "encrypted-snapshot",
        )
        serialized = json.dumps(public_data, allow_nan=False)
        self.assertNotIn("105.0", serialized)
        self.assertNotIn("80.0", serialized)
        self.assertNotIn("987654.32", serialized)
        self.assertNotIn('"price_eur"', serialized)
        self.assertNotIn("shares", serialized)
        self.assertNotIn(
            "price_eur",
            public_data["charts"]["portfolio_transaction_events"][0],
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            html_path = root / "index.html"
            data_path = root / "market_data.json"
            html_path.write_text(
                '<section id="portfolio">100 %</section>'
                '<section id="watchlist"></section>',
                encoding="utf-8",
            )
            data_path.write_text(
                json.dumps(public_data, allow_nan=False),
                encoding="utf-8",
            )
            validate_public_portfolio(html_path, data_path)

    def test_public_dashboard_portfolio_section_uses_percentages_only(self):
        position = PortfolioPosition(
            PortfolioAsset("Example", "EX", 2.5, 80.0, "EUR"),
            prices_eur={"Hoy": 42.0},
            current_value_eur=105.0,
            returns_pct={"1D": 1.5, "1W": -2.25, "1M": 0.0},
            max_return_pct=31.25,
        )

        chart_data = DashboardCharts(
            portfolio=[
                {
                    "ticker": "EX",
                    "name": "Example",
                    "returns_pct_by_period": {"YTD": 3.5},
                }
            ],
            portfolio_series=[
                {"timestamp": "2026-01-01T10:00:00+00:00", "value": 1.25}
            ],
            portfolio_intraday_profit_series=[
                {"timestamp": "2026-01-01T10:00:00+00:00", "value": 987654.32}
            ],
            sparklines={
                "EX": [
                    {"timestamp": "2026-01-01T10:00:00+00:00", "value": -0.5},
                    {"timestamp": "2026-01-01T10:05:00+00:00", "value": 0.75},
                ]
            },
            portfolio_profit_series=[
                {"timestamp": "2026-01-01T00:00:00+00:00", "value": 987654.32}
            ],
            portfolio_return_series=[
                {"timestamp": "2026-01-01T00:00:00+00:00", "value": -4.25},
                {"timestamp": "2026-02-01T00:00:00+00:00", "value": 2.5},
            ],
            portfolio_transaction_events=[
                {
                    "timestamp": "2026-01-01T00:00:00+00:00",
                    "ticker": "EX",
                    "action": "BUY",
                    "shares": 2.5,
                    "price_eur": 42.0,
                    "amount_eur": 105.0,
                }
            ],
        )
        html = render_dashboard(
            [],
            portfolio=[position],
            chart_data=chart_data,
            private_view=False,
        )
        section_start = html.find('<section id="portfolio"')
        section_end = html.find('<section id="watchlist"', section_start)
        public_portfolio_html = html[section_start:section_end]

        self.assertGreaterEqual(section_start, 0)
        self.assertGreater(section_end, section_start)
        self.assertNotIn("€", public_portfolio_html)
        self.assertNotIn("80.00", public_portfolio_html)
        self.assertNotIn("105.00", public_portfolio_html)
        self.assertIn("100.00 %", public_portfolio_html)
        self.assertIn("31.25 %", public_portfolio_html)
        self.assertIn(
            'data-portfolio-period="1D" data-portfolio-kind="return" '
            'class="text-bullish">+1.50 %',
            public_portfolio_html,
        )
        self.assertIn(
            'data-portfolio-period="1W" data-portfolio-kind="return" '
            'class="text-bearish">-2.25 %',
            public_portfolio_html,
        )
        self.assertIn(
            'data-portfolio-period="1M" data-portfolio-kind="return" '
            'class="text-neutral">+0.00 %',
            public_portfolio_html,
        )
        self.assertIn(
            'data-portfolio-period="YTD" data-portfolio-kind="return" '
            'class="text-bullish">+3.50 %',
            public_portfolio_html,
        )
        self.assertIn('<select id="portfolio-period" class="sort-select">', public_portfolio_html)
        self.assertIn('<option value="YTD">YTD</option>', public_portfolio_html)
        self.assertNotIn('id="portfolio-metric"', public_portfolio_html)
        self.assertNotIn("Precio de cierre", public_portfolio_html)
        self.assertIn("Cartera vs. referencias", public_portfolio_html)
        self.assertIn('id="portfolio-history-chart"', public_portfolio_html)
        self.assertIn("Rendimiento neto acumulado (%)", public_portfolio_html)
        self.assertNotIn("987654.32", html)
        chart_payload_start = html.index(
            '<script type="application/json" id="dashboard-chart-data">'
        ) + len('<script type="application/json" id="dashboard-chart-data">')
        chart_payload_end = html.index("</script>", chart_payload_start)
        chart_payload = json.loads(html[chart_payload_start:chart_payload_end])
        self.assertEqual(
            chart_payload["portfolio_series"],
            [{"timestamp": "2026-01-01T10:00:00+00:00", "value": 1.25}],
        )
        self.assertEqual(
            chart_payload["sparklines"]["EX"],
            [
                {"timestamp": "2026-01-01T10:00:00+00:00", "value": -0.5},
                {"timestamp": "2026-01-01T10:05:00+00:00", "value": 0.75},
            ],
        )
        self.assertEqual(chart_payload["portfolio_intraday_profit_series"], [])
        self.assertIn("payload.portfolio_series || []", html)
        self.assertIn(
            "addPoint(payload.sparklines[ticker], {timestamp, value: daily})",
            html,
        )

    def test_private_dashboard_keeps_intraday_profit_series_in_euros(self):
        private_series = [
            {"timestamp": "2026-01-01T10:00:00+00:00", "value": 12.34}
        ]
        html = render_dashboard(
            [],
            chart_data=DashboardCharts(
                portfolio_intraday_profit_series=private_series,
            ),
            private_view=True,
        )
        chart_payload_start = html.index(
            '<script type="application/json" id="dashboard-chart-data">'
        ) + len('<script type="application/json" id="dashboard-chart-data">')
        chart_payload_end = html.index("</script>", chart_payload_start)
        chart_payload = json.loads(html[chart_payload_start:chart_payload_end])

        self.assertEqual(
            chart_payload["portfolio_intraday_profit_series"],
            private_series,
        )
        self.assertIn(
            ": payload.portfolio_intraday_profit_series || []",
            html,
        )

    @patch("daily_report.enrich_reports_with_rsi14")
    @patch(
        "daily_report.fetch_vix_data",
        return_value={"price": None, "change_pct": None},
    )
    @patch("daily_report.collect_market_events", return_value=[])
    @patch("daily_report.collect_chart_data", return_value=DashboardCharts())
    @patch("daily_report.analyze_portfolio")
    @patch("daily_report.fetch_portfolio")
    @patch("daily_report.collect_reports", return_value=[])
    def test_generated_public_files_hide_amounts_and_encrypt_private_view(
        self,
        _reports_mock,
        fetch_portfolio_mock,
        analysis_mock,
        _charts_mock,
        _events_mock,
        _vix_mock,
        _rsi_mock,
    ):
        private_values = ("3.1415", "91.23", "123.45", "72.34")
        asset = PortfolioAsset("Example", "EX", 3.1415, 91.23, "EUR")
        position = PortfolioPosition(
            asset,
            prices_eur={"Hoy": 39.29, "1D": 38.5},
            current_value_eur=123.45,
            returns_pct={"1D": 2.05, "MAX": 35.25},
            risk_zones=RiskZones(
                status="crossed",
                atr_pct=2.0,
                review_eur=72.34,
                review_pct=-10.0,
                target_eur=145.0,
                target_pct=50.0,
                atr_days=14,
                atr_multiplier=2.5,
                peak_window=22,
                reward_risk=2.0,
            ),
        )
        fetch_portfolio_mock.return_value = [position]
        analysis_mock.return_value = PortfolioAnalysis(
            portfolio_assessment="Coste 91.23 € y 3.1415 participaciones.",
            position_analysis=[
                {
                    "ticker": "EX",
                    "name": "Example",
                    "action": "HOLD",
                    "reason": "Valor actual 123.45 €.",
                }
            ],
            risks=["Revisar 72.34 € y 3.1415 acciones."],
        )
        key = Fernet.generate_key()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            html_path = root / "index.html"
            data_path = root / "market_data.json"
            with (
                patch("daily_report.PORTFOLIO", (asset,)),
                patch(
                    "daily_report.PORTFOLIO_ACTIVITY_FILE",
                    root / "missing.json",
                ),
                patch.dict(
                    os.environ,
                    {"PORTFOLIO_ENCRYPTION_KEY": key.decode("ascii")},
                ),
                patch(
                    "sys.argv",
                    [
                        "daily_report.py",
                        "--output",
                        str(html_path),
                        "--data-output",
                        str(data_path),
                        "--no-ai",
                    ],
                ),
            ):
                self.assertEqual(main(), 0)

            public_html = html_path.read_text(encoding="utf-8")
            public_data = json.loads(data_path.read_text(encoding="utf-8"))
            serialized_public = public_html + json.dumps(public_data)
            encrypted = public_data["private_portfolio_encrypted"]
            private_snapshot = json.loads(
                Fernet(key).decrypt(encrypted.encode("ascii"))
            )
            validate_public_portfolio(html_path, data_path)

        for value in private_values:
            self.assertNotIn(value, serialized_public)
        private_position = private_snapshot["market_data"]["portfolio"][
            "positions"
        ][0]
        self.assertEqual(private_position["shares"], 3.1415)
        self.assertEqual(private_position["investment_eur"], 91.23)
        self.assertEqual(private_position["current_value_eur"], 123.45)
        self.assertEqual(
            private_snapshot["market_data"]["quant_summary"]["atr_crossed"][0][
                "review_eur"
            ],
            72.34,
        )
        self.assertIn("91.23 €", private_snapshot["html"])
        self.assertIn("€", private_snapshot["html"])

    def test_market_data_includes_only_today_deterministic_alerts(self):
        generated_at = datetime(2026, 10, 26, 12, 0, tzinfo=TIMEZONE)
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "agent_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "date": "2026-10-26",
                        "alerts": {
                            "EX": {
                                "last_drop_pct": -2.5,
                                "sent_at": "2026-10-26T11:30:00+01:00",
                                "name": "Example",
                                "current_price_eur": 97.5,
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            alerts = _alerts_today_for_market_data(state_path, generated_at)
            state_path.write_text(
                json.dumps({"date": "2026-10-25", "alerts": {}}),
                encoding="utf-8",
            )
            old_alerts = _alerts_today_for_market_data(state_path, generated_at)

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["ticker"], "EX")
        self.assertEqual(alerts[0]["daily_change_pct"], -2.5)
        self.assertEqual(old_alerts, [])

    @patch("daily_report.enrich_reports_with_rsi14")
    @patch(
        "daily_report.fetch_vix_data",
        return_value={"price": None, "change_pct": None},
    )
    @patch("daily_report.collect_market_events", return_value=[])
    @patch("daily_report.collect_chart_data", return_value=DashboardCharts())
    @patch("daily_report.analyze_portfolio", return_value=PortfolioAnalysis())
    @patch("daily_report.fetch_portfolio", return_value=[])
    @patch("daily_report.collect_reports", return_value=[])
    def test_main_writes_data_only_without_generating_legacy_html(
        self,
        _reports_mock,
        _portfolio_mock,
        _analysis_mock,
        _charts_mock,
        _events_mock,
        _vix_mock,
        _rsi_mock,
    ):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data_path = root / "market_data.json"
            html_path = root / "dashboard.html"
            with (
                patch("daily_report.PORTFOLIO_ACTIVITY_FILE", root / "missing.json"),
                patch(
                    "daily_report.PORTFOLIO",
                    (PortfolioAsset("Example", "EX", 1, 100, "EUR"),),
                ),
                patch(
                    "daily_report.encrypt_private_snapshot",
                    return_value="encrypted-snapshot",
                ),
                patch(
                    "sys.argv",
                    [
                        "daily_report.py",
                        "--no-html",
                        "--data-output",
                        str(data_path),
                        "--output",
                        str(html_path),
                    ],
                ),
            ):
                result = main()

            payload = json.loads(data_path.read_text(encoding="utf-8"))

        self.assertEqual(result, 0)
        self.assertFalse(html_path.exists())
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["watchlist"], [])
        self.assertEqual(payload["portfolio"]["positions"], [])

    @patch("daily_report.enrich_reports_with_rsi14")
    @patch(
        "daily_report.fetch_vix_data",
        return_value={"price": 18.5, "change_pct": 2.1},
    )
    @patch("daily_report.collect_market_events", return_value=[])
    @patch("daily_report.collect_chart_data", return_value=DashboardCharts())
    @patch("daily_report.analyze_portfolio", return_value=PortfolioAnalysis())
    @patch("daily_report.fetch_portfolio", return_value=[])
    @patch("daily_report.collect_reports", return_value=[])
    def test_main_writes_original_dashboard_and_json_together(
        self,
        _reports_mock,
        _portfolio_mock,
        _analysis_mock,
        _charts_mock,
        _events_mock,
        _vix_mock,
        _rsi_mock,
    ):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data_path = root / "public" / "market_data.json"
            html_path = root / "public" / "index.html"
            with (
                patch("daily_report.PORTFOLIO_ACTIVITY_FILE", root / "missing.json"),
                patch(
                    "daily_report.PORTFOLIO",
                    (PortfolioAsset("Example", "EX", 1, 100, "EUR"),),
                ),
                patch(
                    "daily_report.encrypt_private_snapshot",
                    return_value="encrypted-snapshot",
                ),
                patch(
                    "sys.argv",
                    [
                        "daily_report.py",
                        "--output",
                        str(html_path),
                        "--data-output",
                        str(data_path),
                    ],
                ),
            ):
                result = main()

            html = html_path.read_text(encoding="utf-8")
            payload = json.loads(data_path.read_text(encoding="utf-8"))

        self.assertEqual(result, 0)
        self.assertLess(
            html.index('id="watchlist-heatmap"'),
            html.index('<h2 id="portfolio-title">Mi cartera'),
        )
        self.assertLess(
            html.index('<h2 id="portfolio-title">Mi cartera'),
            html.index('<h2 id="stocks-title">Lista de seguimiento'),
        )
        self.assertIn('id="portfolio-heatmap"', html)
        self.assertIn('id="stock-grid"', html)
        self.assertIn("data-sparkline=", html)
        self.assertIn('class="vix-indicator vix-normal"', html)
        self.assertIn("18.50", html)
        self.assertIn("+2.10%", html)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(
            payload["macro_indicators"]["vix"],
            {"price": 18.5, "change_pct": 2.1},
        )
        self.assertEqual(payload["watchlist"], [])

    @patch("daily_report.yf.Ticker")
    def test_fetch_vix_uses_latest_close_and_daily_change(self, ticker_mock):
        ticker_mock.return_value.history.return_value = pd.DataFrame(
            {"Close": [17.0, 18.5]},
            index=pd.to_datetime(["2026-10-30", "2026-10-31"]),
        )

        self.assertEqual(
            fetch_vix_data(),
            {"price": 18.5, "change_pct": (18.5 / 17.0 - 1) * 100},
        )
        ticker_mock.assert_called_once_with("^VIX")

    @patch("daily_report.yf.Ticker", side_effect=RuntimeError("Yahoo unavailable"))
    def test_fetch_vix_returns_null_values_when_yahoo_fails(self, _ticker_mock):
        self.assertEqual(
            fetch_vix_data(),
            {"price": None, "change_pct": None},
        )

    def test_dashboard_vix_indicator_uses_sentiment_thresholds(self):
        for price, css_class in (
            (14.99, "vix-low"),
            (15.0, "vix-normal"),
            (25.0, "vix-normal"),
            (25.01, "vix-high"),
        ):
            with self.subTest(price=price):
                html = render_dashboard([], vix={"price": price, "change_pct": 0.5})
                self.assertIn(f'class="vix-indicator {css_class}"', html)
        unavailable_html = render_dashboard([])
        self.assertIn('class="vix-indicator vix-unavailable"', unavailable_html)
        self.assertIn("Datos no disponibles", unavailable_html)

    @patch("daily_report.enrich_reports_with_rsi14")
    @patch(
        "daily_report.fetch_vix_data",
        return_value={"price": None, "change_pct": None},
    )
    @patch("daily_report.analyze_portfolio")
    @patch("daily_report.collect_market_events", return_value=[])
    @patch("daily_report.collect_chart_data", return_value=DashboardCharts())
    @patch("daily_report.fetch_portfolio", return_value=[])
    @patch("daily_report.collect_reports", return_value=[])
    def test_main_no_ai_uses_cached_analysis_without_calling_gemini(
        self,
        _reports_mock,
        _portfolio_mock,
        _charts_mock,
        _events_mock,
        analysis_mock,
        _vix_mock,
        _rsi_mock,
    ):
        now = datetime.now(timezone.utc)
        cached_analysis = PortfolioAnalysis(
            portfolio_assessment="Último análisis.",
            diversification="Diversificada.",
            recommended_changes="Mantener.",
            market_context="Contexto.",
            last_updated_utc=now.isoformat(),
            provider_used="gemini",
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cache_path = root / "gemini_cache.json"
            _write_gemini_cache(cache_path, cached_analysis, now, "fingerprint", 0)
            data_path = root / "market_data.json"
            with (
                patch("daily_report.GEMINI_CACHE_FILE", cache_path),
                patch("daily_report.PORTFOLIO_ACTIVITY_FILE", root / "missing.json"),
                patch(
                    "daily_report.PORTFOLIO",
                    (PortfolioAsset("Example", "EX", 1, 100, "EUR"),),
                ),
                patch(
                    "daily_report.encrypt_private_snapshot",
                    return_value="encrypted-snapshot",
                ),
                patch.dict("os.environ", {"AI_ENABLED": "false"}),
                patch(
                    "sys.argv",
                    [
                        "daily_report.py",
                        "--no-html",
                        "--data-output",
                        str(data_path),
                    ],
                ),
            ):
                result = main()
            payload = json.loads(data_path.read_text(encoding="utf-8"))

        self.assertEqual(result, 0)
        analysis_mock.assert_not_called()
        self.assertEqual(
            payload["analysis"]["portfolio_assessment"],
            "Último análisis.",
        )
        self.assertTrue(payload["analysis"]["is_stale"])
        self.assertIn("no ejecutó Gemini", payload["analysis"]["warning"])
        self.assertEqual(payload["alerts_today"], [])

    @patch("daily_report.requests.post")
    def test_gemini_chain_passes_configured_timeouts_and_thinking_levels(
        self,
        post_mock,
    ):
        repo_config = load_ai_config(
            Path(__file__).resolve().parents[1] / "ai_config.json"
        )
        custom_providers = copy.deepcopy(repo_config.providers)
        custom_providers["gemini"]["thinking_level"] = "low"
        custom_config = AIProviderConfig(
            provider_order=repo_config.provider_order,
            max_retries=0,
            circuit_failure_threshold=10,
            providers=custom_providers,
            profiles=repo_config.profiles,
        )
        not_found_payload = {"error": {"message": "model is not found"}}

        def model_not_found_response():
            response = SimpleNamespace(
                status_code=404,
                headers={},
                json=lambda: not_found_payload,
            )
            response.raise_for_status = lambda: (_ for _ in ()).throw(
                requests.HTTPError(response=response)
            )
            return response

        valid_result = {
            "portfolio_assessment": "Evaluación final.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        success_response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(valid_result)}]}}
                ]
            },
        )
        post_mock.side_effect = [
            model_not_found_response(),
            model_not_found_response(),
            model_not_found_response(),
            success_response,
        ]

        with (
            patch("daily_report.AI_PROVIDER_CONFIG", custom_config),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            analysis = analyze_portfolio(
                [],
                [],
                api_key="key-1",
                cache_path=Path(temp_dir) / "gemini_cache.json",
                send_telegram=False,
            )

        self.assertEqual(analysis.model_used, "gemini-3.5-flash-lite")
        self.assertEqual(post_mock.call_count, 4)
        self.assertEqual(
            [call.kwargs["timeout"] for call in post_mock.call_args_list],
            [(10, 180), (10, 180), (10, 90), (10, 60)],
        )
        self.assertEqual(
            post_mock.call_args_list[0].kwargs["json"]["model"],
            "gemini-helium",
        )
        self.assertEqual(
            post_mock.call_args_list[0].kwargs["json"]["generation_config"][
                "thinking_level"
            ],
            "low",
        )
        self.assertEqual(
            post_mock.call_args_list[1].kwargs["json"]["model"],
            "gemini-4-hydrogen",
        )
        self.assertEqual(
            post_mock.call_args_list[1].kwargs["json"]["generation_config"][
                "thinking_level"
            ],
            "high",
        )

    @patch("ai_providers.time.sleep")
    @patch("daily_report.requests.post")
    def test_interactions_timeout_attempts_single_medium_rescue_without_exhausting_pool(
        self,
        post_mock,
        sleep_mock,
    ):
        repo_config = load_ai_config(
            Path(__file__).resolve().parents[1] / "ai_config.json"
        )
        valid_result = {
            "portfolio_assessment": "Resuelta en Hydrogen.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        hydrogen_success = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": json.dumps(valid_result)}
                        ],
                    }
                ]
            },
        )
        post_mock.side_effect = [
            requests.ReadTimeout("helium high timed out"),
            requests.ReadTimeout("helium medium timed out"),
            hydrogen_success,
        ]

        with (
            patch("daily_report.AI_PROVIDER_CONFIG", repo_config),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            with self.assertLogs(level="WARNING") as captured_logs:
                analysis = analyze_portfolio(
                    [],
                    [],
                    api_key="key1,key2,key3,key4,key5",
                    cache_path=Path(temp_dir) / "gemini_cache.json",
                    send_telegram=False,
                )

        self.assertEqual(analysis.model_used, "gemini-4-hydrogen")
        self.assertEqual(post_mock.call_count, 3)
        sleep_mock.assert_not_called()
        first_call, rescue_call, hydrogen_call = post_mock.call_args_list
        self.assertEqual(first_call.kwargs["headers"]["x-goog-api-key"], "key1")
        self.assertEqual(first_call.kwargs["timeout"], (10, 180))
        self.assertEqual(first_call.kwargs["json"]["model"], "gemini-helium")
        self.assertEqual(
            first_call.kwargs["json"]["generation_config"]["thinking_level"],
            "high",
        )
        self.assertEqual(rescue_call.kwargs["headers"]["x-goog-api-key"], "key2")
        self.assertEqual(rescue_call.kwargs["timeout"], (10, 120))
        self.assertEqual(rescue_call.kwargs["json"]["model"], "gemini-helium")
        self.assertEqual(
            rescue_call.kwargs["json"]["generation_config"]["thinking_level"],
            "medium",
        )
        self.assertEqual(hydrogen_call.kwargs["headers"]["x-goog-api-key"], "key1")
        self.assertEqual(hydrogen_call.kwargs["timeout"], (10, 180))
        self.assertEqual(hydrogen_call.kwargs["json"]["model"], "gemini-4-hydrogen")
        self.assertEqual(
            hydrogen_call.kwargs["json"]["generation_config"]["thinking_level"],
            "high",
        )
        self.assertTrue(
            any("ReadTimeout" in message for message in captured_logs.output)
        )

        # Verify rescue succeeding on gemini-helium with thinking_level="medium"
        post_mock.reset_mock()
        post_mock.side_effect = [
            requests.ReadTimeout("helium high timed out"),
            hydrogen_success,
        ]
        with (
            patch("daily_report.AI_PROVIDER_CONFIG", repo_config),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            rescued = analyze_portfolio(
                [],
                [],
                api_key="key1,key2,key3,key4,key5",
                cache_path=Path(temp_dir) / "gemini_cache.json",
                send_telegram=False,
            )

        self.assertEqual(rescued.model_used, "gemini-helium")
        self.assertEqual(post_mock.call_count, 2)
        self.assertEqual(
            post_mock.call_args_list[1].kwargs["json"]["generation_config"][
                "thinking_level"
            ],
            "medium",
        )
        self.assertEqual(
            post_mock.call_args_list[1].kwargs["timeout"],
            (10, 120),
        )

    @patch("daily_report.requests.post")
    def test_daily_quota_429_does_not_open_circuit_breaker_for_remaining_keys(
        self,
        post_mock,
    ):
        repo_config = load_ai_config(
            Path(__file__).resolve().parents[1] / "ai_config.json"
        )
        strict_config = AIProviderConfig(
            provider_order=repo_config.provider_order,
            max_retries=1,
            circuit_failure_threshold=1,
            circuit_cooldown_seconds=300,
            providers=repo_config.providers,
            profiles=repo_config.profiles,
        )
        daily_quota_payload = {
            "error": {
                "message": "Daily quota exceeded",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                        "violations": [
                            {
                                "quotaMetric": "generate_content_free_tier_requests",
                                "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                            }
                        ],
                    }
                ],
            }
        }

        def quota_429():
            response = SimpleNamespace(
                status_code=429,
                headers={},
                text="GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                json=lambda: daily_quota_payload,
            )
            response.raise_for_status = lambda: (_ for _ in ()).throw(
                requests.HTTPError(response=response)
            )
            return response

        valid_result = {
            "portfolio_assessment": "Cuarta clave exitosa en Helium.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        helium_success = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": json.dumps(valid_result)}
                        ],
                    }
                ]
            },
        )
        post_mock.side_effect = [
            quota_429(),
            quota_429(),
            quota_429(),
            helium_success,
        ]

        with (
            patch("daily_report.AI_PROVIDER_CONFIG", strict_config),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            cache_path = Path(temp_dir) / "gemini_cache.json"
            state_path = Path(temp_dir) / "ai_provider_state.json"
            analysis = analyze_portfolio(
                [],
                [],
                api_key="k1,k2,k3,k4,k5",
                cache_path=cache_path,
                send_telegram=False,
            )
            state_data = (
                json.loads(state_path.read_text(encoding="utf-8"))
                if state_path.exists()
                else {}
            )

        self.assertEqual(analysis.model_used, "gemini-helium")
        self.assertEqual(
            [
                call.kwargs["headers"]["x-goog-api-key"]
                for call in post_mock.call_args_list
            ],
            ["k1", "k2", "k3", "k4"],
        )
        self.assertNotIn("gemini:gemini-helium", state_data)

    @patch("daily_report.requests.post")
    def test_circuit_open_breaks_key_loop_immediately_and_logs_error_types_without_status(
        self,
        post_mock,
    ):
        repo_config = load_ai_config(
            Path(__file__).resolve().parents[1] / "ai_config.json"
        )
        valid_result = {
            "portfolio_assessment": "Resuelta tras salto de circuito.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        hydrogen_success = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": json.dumps(valid_result)}
                        ],
                    }
                ]
            },
        )
        post_mock.side_effect = [
            requests.ConnectionError("upstream reset"),
            hydrogen_success,
        ]
        future_open = (
            datetime.now(timezone.utc) + timedelta(minutes=5)
        ).isoformat()

        with (
            patch(
                "daily_report.AI_PROVIDER_CONFIG",
                AIProviderConfig(
                    provider_order=repo_config.provider_order,
                    max_retries=0,
                    circuit_failure_threshold=5,
                    providers=repo_config.providers,
                    profiles=repo_config.profiles,
                ),
            ),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            cache_path = Path(temp_dir) / "gemini_cache.json"
            state_path = Path(temp_dir) / "ai_provider_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "gemini:gemini-helium": {
                            "failures": 5,
                            "opened_until": future_open,
                        }
                    }
                ),
                encoding="utf-8",
            )
            with self.assertLogs(level="WARNING") as captured_logs:
                analysis = analyze_portfolio(
                    [],
                    [],
                    api_key="k1,k2,k3,k4,k5",
                    cache_path=cache_path,
                    send_telegram=False,
                )

        self.assertEqual(analysis.model_used, "gemini-4-hydrogen")
        self.assertEqual(post_mock.call_count, 2)
        circuit_logs = [
            line
            for line in captured_logs.output
            if "El cortacircuitos de gemini-helium está abierto; se salta al siguiente modelo."
            in line
        ]
        self.assertEqual(len(circuit_logs), 1)
        self.assertTrue(
            any(
                "Falló una clave Gemini para gemini-4-hydrogen (ConnectionError); se continúa la cadena."
                in line
                for line in captured_logs.output
            )
        )

    @patch("daily_report.requests.post")
    def test_prompt_reduction_is_cached_across_gemini_fallback_models(
        self,
        post_mock,
    ):
        repo_config = load_ai_config(
            Path(__file__).resolve().parents[1] / "ai_config.json"
        )
        test_config = AIProviderConfig(
            provider_order=repo_config.provider_order,
            max_retries=0,
            circuit_failure_threshold=20,
            providers=repo_config.providers,
            profiles=repo_config.profiles,
        )
        now_utc = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
        self.collect_radar_mock.return_value = [
            GlobalMarketNews(
                title=f"Macro {index} " + ("x" * 600),
                source="CNBC",
                published=now_utc,
                url=f"https://example.test/macro/{index}",
                summary="Resumen " + ("y" * 600),
            )
            for index in range(180)
        ]
        not_found = SimpleNamespace(
            status_code=404,
            headers={},
            json=lambda: {"error": {"message": "model is not found"}},
        )
        not_found.raise_for_status = lambda: (_ for _ in ()).throw(
            requests.HTTPError(response=not_found)
        )
        valid_result = {
            "portfolio_assessment": "Evaluación cacheada.",
            "diversification": "Diversificada.",
            "recommended_changes": "Mantener.",
            "top_buys": [],
            "sell_candidates": [],
            "market_context": "Contexto.",
            "risks": [],
        }
        flash_lite_success = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(valid_result)}]}}
                ]
            },
        )
        post_mock.side_effect = [
            not_found,
            not_found,
            not_found,
            flash_lite_success,
        ]

        with (
            patch("daily_report.AI_PROVIDER_CONFIG", test_config),
            patch(
                "daily_report._reduce_analysis_context",
                wraps=_reduce_analysis_context,
            ) as reduce_spy,
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            with self.assertLogs(level="WARNING") as captured_logs:
                analysis = analyze_portfolio(
                    [],
                    [],
                    api_key="k1,k2",
                    cache_path=Path(temp_dir) / "gemini_cache.json",
                    now_utc=now_utc,
                    send_telegram=False,
                )

        self.assertEqual(analysis.model_used, "gemini-3.5-flash-lite")
        self.assertEqual(post_mock.call_count, 4)
        self.assertEqual(reduce_spy.call_count, 1)
        reduction_warnings = [
            line
            for line in captured_logs.output
            if "Se redujo el contexto IA al límite de 150000 caracteres" in line
        ]
        self.assertEqual(len(reduction_warnings), 1)


class RotationMetricTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 17, 12, 0, tzinfo=TIMEZONE)
        self.position = PortfolioPosition(
            asset=PortfolioAsset("Example Corp", "EX", 1, 100, "EUR"),
            prices_eur={"Hoy": 200},
            current_value_eur=200,
            price_date=self.now.date(),
            market_timezone=TIMEZONE.key,
        )
        self.report = StockReport(
            Company("Example Corp", "EX"),
            quote=Quote(
                current_price_eur=200,
                market_date=self.now.date(),
                market_timezone=TIMEZONE.key,
                extra={
                    "sma200_eur": 140,
                    "pct_vs_sma200": 42.8571,
                    "all_time_high_eur": 200,
                },
            ),
        )
        self.calendar_returns = [{"year": 2025, "return_pct": 100.0}]

    def test_calendar_returns_use_complete_years_since_position_started(self):
        transactions = [
            PortfolioTransaction(
                trade_date=date(2024, 6, 15),
                ticker="EX",
                name="Example Corp",
                side="BUY",
                quantity=1,
                price_eur=10,
                currency="EUR",
            ),
            PortfolioTransaction(
                trade_date=date(2024, 12, 1),
                ticker="EX",
                name="Example Corp",
                side="BUY",
                quantity=1,
                price_eur=15,
                currency="EUR",
            ),
            PortfolioTransaction(
                trade_date=date(2024, 12, 15),
                ticker="EX",
                name="Example Corp",
                side="SELL",
                quantity=1,
                price_eur=20,
                currency="EUR",
            ),
        ]
        price_history = [
            (date(2024, 6, 14), 9.0),
            (date(2024, 6, 15), 10.0),
            (date(2024, 12, 31), 20.0),
            (date(2025, 12, 31), 30.0),
        ]

        returns = _portfolio_calendar_returns(
            "EX",
            price_history,
            transactions,
            date(2026, 1, 1),
        )

        self.assertEqual([item["year"] for item in returns], [2024, 2025])
        self.assertEqual([item["return_pct"] for item in returns], [60.0, 50.0])

    def test_azvalor_nav_parser_reads_and_orders_official_xml_history(self):
        payload = b"""<?xml version="1.0"?>
        <Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet">
          <Worksheet><Table>
            <Row><Cell><Data>Fecha</Data></Cell><Cell><Data>VL</Data></Cell></Row>
            <Row><Cell><Data>02/01/2025</Data></Cell><Cell><Data>120.25</Data></Cell></Row>
            <Row><Cell><Data>01/01/2025</Data></Cell><Cell><Data>119.50</Data></Cell></Row>
          </Table></Worksheet>
        </Workbook>"""

        history = _parse_azvalor_nav_xml(payload)

        self.assertEqual(
            history,
            [(date(2025, 1, 1), 119.5), (date(2025, 1, 2), 120.25)],
        )

    def test_azvalor_quote_calculates_sma200_from_public_nav_history(self):
        first_date = date(2025, 1, 1)
        rows = "".join(
            "<Row><Cell><Data>"
            f"{(first_date + timedelta(days=index)).strftime('%d/%m/%Y')}"
            "</Data></Cell><Cell><Data>"
            f"{100 + index}</Data></Cell></Row>"
            for index in range(200)
        )
        payload = (
            '<?xml version="1.0"?>'
            '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet">'
            f"<Worksheet><Table><Row><Cell><Data>Fecha</Data></Cell>"
            f"<Cell><Data>VL</Data></Cell></Row>{rows}</Table></Worksheet></Workbook>"
        ).encode()
        response = SimpleNamespace(
            content=payload,
            raise_for_status=lambda: None,
        )
        company = next(
            company for company in COMPANIES
            if company.name == "Azvalor International"
        )

        with patch("daily_report.requests.get", return_value=response):
            quote = fetch_quote(company)

        self.assertEqual(quote.current_price_eur, 299)
        self.assertEqual(quote.extra["sma200_eur"], 199.5)
        self.assertAlmostEqual(quote.extra["pct_vs_sma200"], 49.8747)
        self.assertEqual(quote.extra["all_time_high_eur"], 299)

    def test_etf_sma200_falls_back_to_200_daily_closes(self):
        now = datetime.now(TIMEZONE)
        current_history = pd.DataFrame(
            {"Close": [300.0]},
            index=pd.DatetimeIndex([now]),
        )
        daily_history = pd.DataFrame(
            {"Close": range(1, 201)},
            index=pd.date_range(end=now.date(), periods=200, freq="D"),
        )

        def ticker_factory(_symbol):
            return SimpleNamespace(
                get_info=lambda: {
                    "currency": "EUR",
                    "quoteType": "ETF",
                    "currentPrice": 300.0,
                    "regularMarketPrice": 300.0,
                },
                history=lambda **kwargs: (
                    daily_history
                    if kwargs.get("period") == "2y"
                    else current_history
                ),
            )

        with patch("daily_report.yf.Ticker", side_effect=ticker_factory):
            quote = fetch_quote(
                Company("Example ETF", "ETF.DE", instrument_type="etf")
            )

        self.assertEqual(quote.extra["sma200_eur"], 100.5)
        self.assertAlmostEqual(quote.extra["pct_vs_sma200"], 198.5075)

    def test_rotation_signal_requires_all_conditions_and_live_data(self):
        signal = portfolio_rotation_signal(
            self.position,
            self.report,
            self.calendar_returns,
            self.now,
        )
        self.assertTrue(signal["triggered"])

        failing_quotes = [
            {"pct_vs_sma200": 40.0, "all_time_high_eur": 200},
            {"pct_vs_sma200": 42.8571, "all_time_high_eur": 200.01},
        ]
        for extra in failing_quotes:
            with self.subTest(extra=extra):
                report = StockReport(
                    self.report.company,
                    quote=Quote(
                        current_price_eur=200,
                        market_date=self.now.date(),
                        market_timezone=TIMEZONE.key,
                        extra={"sma200_eur": 140, **extra},
                    ),
                )
                self.assertFalse(
                    portfolio_rotation_signal(
                        self.position,
                        report,
                        self.calendar_returns,
                        self.now,
                    )["triggered"]
                )

        self.assertFalse(
            portfolio_rotation_signal(
                self.position,
                self.report,
                [{"year": 2025, "return_pct": 99.99}],
                self.now,
            )["triggered"]
        )

        stale_report = StockReport(
            self.report.company,
            quote=Quote(
                current_price_eur=200,
                market_date=date(2026, 11, 16),
                market_timezone=TIMEZONE.key,
                extra=self.report.quote.extra,
            ),
        )
        self.assertFalse(
            portfolio_rotation_signal(
                self.position,
                stale_report,
                self.calendar_returns,
                self.now,
            )["triggered"]
        )

    def test_rotation_signal_excludes_funds_and_requires_a_complete_year(self):
        fund_report = StockReport(
            Company("Index fund", "FUND", instrument_type="etf"),
            quote=self.report.quote,
        )
        self.assertFalse(
            portfolio_rotation_signal(
                self.position,
                fund_report,
                self.calendar_returns,
                self.now,
            )["eligible"]
        )

        no_year_report = portfolio_rotation_signal(
            self.position,
            self.report,
            [{"year": 2026, "return_pct": 150.0}],
            self.now,
        )
        self.assertFalse(no_year_report["triggered"])
        self.assertFalse(no_year_report["data_complete"])

    def test_partial_sale_requires_euphoria_or_concentration_and_core_is_protected(self):
        portfolio = [
            PortfolioPosition(
                asset=PortfolioAsset("Example Corp", "EX", 1, 100, "EUR"),
                prices_eur={"Hoy": 200},
                current_value_eur=200,
                price_date=self.now.date(),
                market_timezone=TIMEZONE.key,
                returns_pct={"1Y": 120},
            ),
            PortfolioPosition(
                asset=PortfolioAsset("Other", "OTHER", 1, 100, "EUR"),
                prices_eur={"Hoy": 100},
                current_value_eur=100,
                price_date=self.now.date(),
                market_timezone=TIMEZONE.key,
            ),
        ]
        report = StockReport(
            Company("Example Corp", "EX"),
            quote=Quote(
                current_price_eur=200,
                market_date=self.now.date(),
                market_timezone=TIMEZONE.key,
                extra={
                    "quote_type": "EQUITY",
                    "sma200_eur": 140,
                    "pct_vs_sma200": 42.8571,
                    "all_time_high_eur": 200,
                },
                pe_ratio=45,
                forward_pe=45,
                peg_ratio=3.0,
            ),
        )

        signal = portfolio_sell_signals(
            portfolio[0],
            report,
            portfolio,
            None,
            self.now,
        )
        self.assertTrue(signal["partial_triggered"])
        self.assertEqual(signal["partial_sale_pct"], "30-50")
        self.assertIn("valoración extrema", signal["partial_reasons"])

        weak_report = StockReport(
            Company("Example Corp", "EX"),
            quote=Quote(
                current_price_eur=200,
                market_date=self.now.date(),
                market_timezone=TIMEZONE.key,
                extra=report.quote.extra,
                pe_ratio=20,
                forward_pe=18,
                peg_ratio=1.2,
            ),
        )
        weak = portfolio_sell_signals(
            portfolio[0],
            weak_report,
            portfolio,
            None,
            self.now,
        )
        self.assertTrue(weak["partial_triggered"])

        concentrated_portfolio = [
            portfolio[0],
            PortfolioPosition(
                asset=PortfolioAsset("Other", "OTHER", 1, 20, "EUR"),
                prices_eur={"Hoy": 20},
                current_value_eur=20,
                price_date=self.now.date(),
                market_timezone=TIMEZONE.key,
            ),
        ]
        concentrated = portfolio_sell_signals(
            concentrated_portfolio[0],
            weak_report,
            concentrated_portfolio,
            None,
            self.now,
        )
        self.assertTrue(concentrated["weight_pct"] > 12)
        self.assertTrue(concentrated["partial_triggered"])

        core_position = PortfolioPosition(
            asset=PortfolioAsset("Core MSCI World", "EUNL.DE", 1, 100, "EUR"),
            prices_eur={"Hoy": 200},
            returns_pct={"1Y": 120},
            current_value_eur=200,
            price_date=self.now.date(),
            market_timezone=TIMEZONE.key,
        )
        core_report = StockReport(
            Company("Core MSCI World", "EUNL.DE", instrument_type="etf"),
            quote=report.quote,
        )
        core = portfolio_sell_signals(
            core_position,
            core_report,
            [core_position],
            None,
            self.now,
        )
        self.assertTrue(core["core_position"])
        self.assertFalse(core["partial_triggered"])
        self.assertFalse(core["thesis_triggered"])

    def test_thesis_sale_requires_evidence_and_minimum_value(self):
        position = PortfolioPosition(
            asset=PortfolioAsset("Example Corp", "EX", 1, 100, "EUR"),
            prices_eur={"Hoy": 30},
            current_value_eur=30,
            price_date=self.now.date(),
            market_timezone=TIMEZONE.key,
        )
        report = StockReport(
            Company("Example Corp", "EX"),
            quote=Quote(
                current_price_eur=30,
                market_date=self.now.date(),
                market_timezone=TIMEZONE.key,
                forward_pe=-5,
                pe_ratio=20,
            ),
        )
        thesis = portfolio_sell_signals(
            position,
            report,
            [position],
            None,
            self.now,
        )
        self.assertTrue(thesis["thesis_triggered"])

        small = PortfolioPosition(
            asset=PortfolioAsset("Example Corp", "EX", 1, 20, "EUR"),
            prices_eur={"Hoy": 20},
            current_value_eur=20,
            price_date=self.now.date(),
            market_timezone=TIMEZONE.key,
        )
        no_small_sale = portfolio_sell_signals(
            small,
            report,
            [small],
            None,
            self.now,
        )
        self.assertFalse(no_small_sale["thesis_triggered"])


class PortfolioTableRenderTests(unittest.TestCase):
    def test_asset_cell_layout_and_active_badges_match_public_and_private_views(self):
        now = datetime(2026, 11, 17, 12, 0, tzinfo=TIMEZONE)
        positions = [
            PortfolioPosition(
                PortfolioAsset(name, ticker, 1, 100, "EUR"),
                prices_eur={"Hoy": 100},
                current_value_eur=100,
                price_date=now.date(),
                market_timezone=TIMEZONE.key,
            )
            for name, ticker in (
                ("Example equity", "NVD.SG"),
                ("Triggered equity", "ROT"),
                ("Core ETF", "EUNL.DE"),
            )
        ]
        reports = [
            StockReport(
                Company(
                    position.asset.name,
                    position.asset.ticker,
                    instrument_type=(
                        "etf" if position.asset.ticker == "EUNL.DE" else "equity"
                    ),
                ),
                quote=Quote(
                    current_price_eur=100,
                    market_date=now.date(),
                    market_timezone=TIMEZONE.key,
                ),
            )
            for position in positions
        ]

        def rotation_signal(position, *_args):
            eligible = position.asset.ticker != "EUNL.DE"
            triggered = position.asset.ticker in {"ROT", "EUNL.DE"}
            return {
                "eligible": eligible,
                "triggered": triggered,
                "market_data_current": True,
                "calendar_year": 2025,
                "calendar_year_return_pct": 50.0,
                "sma200_eur": 70.0,
                "pct_vs_sma200": 42.8571,
                "all_time_high_eur": 100.0,
            }

        def sell_signal(position, *_args):
            active = position.asset.ticker == "ROT"
            return {
                "core_position": False,
                "partial_triggered": active,
                "thesis_triggered": active,
                "partial_reasons": ["valoración extrema"],
                "current_value_eur": 100.0,
                "weight_pct": 33.3333,
                "return_12m_pct": 120.0,
                "sma200_eur": 70.0,
                "all_time_high_eur": 100.0,
                "valuation_category": "overvalued" if active else "fair",
                "thesis_deterioration": active,
            }

        views = []
        floor_statuses = {
            "NVDA": {
                "plan_floor_eur": 95.0,
                "extreme_floor_eur": 90.0,
                "current_price_eur": 100.0,
                "zone": "outside",
                "next_plan_date": None,
                "days_to_next_plan_window": None,
                "rsi14": None,
                "rsi_panic": False,
                "action": "Esperar.",
                "criteria": "Condiciones sintéticas.",
            }
        }
        with (
            patch("daily_report.portfolio_rotation_signal", side_effect=rotation_signal),
            patch("daily_report.portfolio_sell_signals", side_effect=sell_signal),
        ):
            for private_view in (False, True):
                views.append(
                    render_dashboard(
                        reports,
                        generated_at=now,
                        portfolio=positions,
                        chart_data=DashboardCharts(),
                        floor_statuses=floor_statuses,
                        private_view=private_view,
                    )
                )

        for is_private, html in zip((False, True), views):
            rows = {
                ticker: html.split(f'<tr data-ticker="{ticker}"', 1)[1].split(
                    "</tr>", 1
                )[0]
                for ticker in ("NVD.SG", "ROT", "EUNL.DE")
            }
            self.assertIn('class="portfolio-asset-main"', rows["NVD.SG"])
            self.assertIn('class="portfolio-asset-identity"', rows["NVD.SG"])
            self.assertIn('class="portfolio-asset-actions"', rows["NVD.SG"])
            self.assertIn("portfolio-risk-action", rows["NVD.SG"])
            self.assertIn("portfolio-technical-action", rows["NVD.SG"])
            self.assertIn("portfolio-risk-trigger", rows["NVD.SG"])
            self.assertIn("portfolio-technical-trigger", rows["NVD.SG"])
            self.assertLess(
                rows["NVD.SG"].index('class="portfolio-asset-main"'),
                rows["NVD.SG"].index('class="portfolio-asset-actions"'),
            )
            if is_private:
                self.assertIn('data-rotation-badge hidden', rows["NVD.SG"])
                self.assertIn("data-rotation-badge", rows["ROT"])
                self.assertNotIn("data-rotation-badge hidden", rows["ROT"])
                self.assertNotIn("data-rotation-badge", rows["EUNL.DE"])
                self.assertNotIn("Rotación a revisar", rows["EUNL.DE"])
                self.assertNotIn("data-partial-sale-badge", rows["NVD.SG"])
                self.assertNotIn("data-thesis-sale-badge", rows["NVD.SG"])
                self.assertIn("data-partial-sale-badge", rows["ROT"])
                self.assertIn("data-thesis-sale-badge", rows["ROT"])
                self.assertIn('class="portfolio-asset-metadata"', rows["NVD.SG"])
                self.assertIn('<details class="floor-status">', rows["NVD.SG"])
            else:
                self.assertNotIn('class="portfolio-asset-metadata"', rows["NVD.SG"])
                self.assertIn("disabled", rows["NVD.SG"])
            self.assertIn(
                ".portfolio-table th:not(:first-child), "
                ".portfolio-table td:not(:first-child)",
                html,
            )
            self.assertIn("white-space: nowrap; text-align: right;", html)
            self.assertIn(".portfolio-rotation-badge[hidden] { display: none; }", html)
            self.assertIn("row.dataset.instrumentType === 'equity'", html)
            self.assertNotIn("Boolean(pos.rotation_signal)", html)
            self.assertIn("portfolio-private-button", html)
            self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr))", html)

if __name__ == "__main__":
    unittest.main()
