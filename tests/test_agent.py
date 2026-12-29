import json
import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from agent import (
    find_dip_candidate_alerts,
    find_floor_alerts,
    find_price_alerts,
    find_rotation_alerts,
    find_sell_alerts,
    load_agent_state,
    run_agent,
    send_price_alerts,
)
from daily_report import (
    AI_ANALYSIS_PROMPT_VERSION,
    Company,
    PortfolioAsset,
    PortfolioAnalysis,
    PortfolioPosition,
    Quote,
    StockReport,
    TIMEZONE,
)


class AutonomousAgentTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 10, 26, 12, 0, tzinfo=TIMEZONE)

    def _position(self, ticker, price_date):
        return PortfolioPosition(
            asset=PortfolioAsset(ticker, ticker, 1, 100, "EUR"),
            prices_eur={"Hoy": 90},
            returns_pct={"1D": -3.0},
            price_date=price_date,
            market_timezone=TIMEZONE.key,
        )

    def _report(self, ticker, market_date, change=-3.0):
        return StockReport(
            Company(ticker, ticker),
            quote=Quote(
                current_price_eur=90,
                daily_change_pct=change,
                market_date=market_date,
                market_timezone=TIMEZONE.key,
            ),
        )

    def test_price_alerts_ignore_stale_quotes_and_realert_by_direction(self):
        fresh = self._position("FRESH", self.now.date())
        stale = self._position("STALE", date(2026, 10, 23))
        reports = [
            self._report("FRESH", self.now.date(), -3.0),
            self._report("STALE", date(2026, 10, 23), -8.0),
        ]
        state = {"date": "2026-10-26", "alerts": {}}

        initial = find_price_alerts([fresh, stale], reports, state, self.now)
        muted = find_price_alerts(
            [fresh],
            [self._report("FRESH", self.now.date(), -3.8)],
            {
                "date": "2026-10-26",
                "alerts": {"FRESH": {"last_alerted_pct": -3.0}},
            },
            self.now,
        )
        deteriorated = find_price_alerts(
            [fresh],
            [self._report("FRESH", self.now.date(), -4.1)],
            {
                "date": "2026-10-26",
                "alerts": {"FRESH": {"last_alerted_pct": -3.0}},
            },
            self.now,
        )

        self.assertEqual([item["ticker"] for item in initial], ["FRESH"])
        self.assertEqual(muted, [])
        self.assertEqual([item["ticker"] for item in deteriorated], ["FRESH"])

    def test_price_alerts_cover_portfolio_rises_and_watchlist_only_rises(self):
        holdings = [
            self._position("HOLD", self.now.date()),
            self._position("UP", self.now.date()),
            self._position("DOWN", self.now.date()),
        ]
        reports = [
            self._report("HOLD", self.now.date(), 8.0),
            self._report("UP", self.now.date(), 3.0),
            self._report("DOWN", self.now.date(), -4.0),
            self._report("WATCH-UP", self.now.date(), 3.0),
            self._report("WATCH-DOWN", self.now.date(), -8.0),
            self._report("WATCH-STALE", date(2026, 10, 23), 8.0),
            self._report("WATCH-BELOW", self.now.date(), 1.9),
        ]

        alerts = find_price_alerts(holdings, reports, {"alerts": {}}, self.now)

        self.assertEqual(
            [(item["ticker"], item["category"]) for item in alerts],
            [
                ("HOLD", "portfolio_rise"),
                ("UP", "portfolio_rise"),
                ("DOWN", "portfolio_drop"),
                ("WATCH-UP", "watchlist_rise"),
            ],
        )

    @patch("agent.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"},
        clear=True,
    )
    def test_price_alerts_include_fundamental_valuation(self, post_mock):
        post_mock.return_value.raise_for_status.return_value = None
        position = self._position("GROWTH", self.now.date())
        report = self._report("GROWTH", self.now.date(), -3.0)
        report.quote.forward_pe = 25
        report.quote.pe_ratio = 40
        report.quote.peg_ratio = 0.8
        report.quote.sector = "Technology"

        alerts = find_price_alerts(
            [position],
            [report],
            {"alerts": {}},
            self.now,
        )

        self.assertEqual(
            alerts[0]["valuation_combination"],
            "Crecimiento a Buen Precio",
        )
        self.assertTrue(send_price_alerts(alerts))
        message = post_mock.call_args.kwargs["json"]["text"]
        self.assertIn(
            "· Crecimiento a Buen Precio (PEG bajo según esta matriz; valida el crecimiento)",
            message,
        )

    def test_realerts_when_move_strengthens_in_either_direction(self):
        position = self._position("EX", self.now.date())
        cases = (
            (3.0, 3.9, False),
            (3.0, 4.0, True),
            (-3.0, -3.9, False),
            (-3.0, -4.0, True),
            (-3.0, 2.0, True),
            (3.0, -2.0, True),
        )
        for last_value, current, expected in cases:
            with self.subTest(last_value=last_value, current=current):
                alerts = find_price_alerts(
                    [position],
                    [self._report("EX", self.now.date(), current)],
                    {
                        "alerts": {
                            "EX": {"last_alerted_pct": last_value}
                        }
                    },
                    self.now,
                )
                self.assertEqual(bool(alerts), expected)

    @patch("agent.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"},
        clear=True,
    )
    def test_price_alerts_are_grouped_into_one_telegram_message(self, post_mock):
        post_mock.return_value.raise_for_status.return_value = None
        alerts = [
            {
                "ticker": "AAA",
                "name": "Alpha",
                "daily_change_pct": -2.5,
                "current_price_eur": 12.34,
                "category": "portfolio_drop",
            },
            {
                "ticker": "BBB",
                "name": "Beta",
                "daily_change_pct": -4.0,
                "current_price_eur": 56.78,
                "category": "portfolio_drop",
            },
            {
                "ticker": "CCC",
                "name": "Gamma",
                "daily_change_pct": 3.5,
                "current_price_eur": 78.9,
                "category": "portfolio_rise",
            },
            {
                "ticker": "DDD",
                "name": "Delta",
                "daily_change_pct": 2.5,
                "current_price_eur": 10.0,
                "category": "watchlist_rise",
            },
        ]

        self.assertTrue(send_price_alerts(alerts))
        post_mock.assert_called_once()
        text = post_mock.call_args.kwargs["json"]["text"]
        self.assertIn("🔴 CAÍDAS EN CARTERA:", text)
        self.assertIn("🟢 SUBIDAS EN CARTERA:", text)
        self.assertIn("🚀 SUBIDAS EN SEGUIMIENTO:", text)
        self.assertIn("Alpha (AAA): -2.50% | 12.34 €", text)
        self.assertIn("Gamma (CCC): +3.50% | 78.90 €", text)
        self.assertIn("Delta (DDD): +2.50% | 10.00 €", text)
        self.assertEqual(text.count("\n- "), 4)

    @patch("agent.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"},
        clear=True,
    )
    def test_price_alerts_remain_plain_text_without_analysis_html_header(
        self,
        post_mock,
    ):
        post_mock.return_value.raise_for_status.return_value = None

        self.assertTrue(
            send_price_alerts(
                [
                    {
                        "ticker": "AAA",
                        "name": "Alpha",
                        "daily_change_pct": -3.0,
                        "current_price_eur": 12.34,
                        "category": "portfolio_drop",
                    }
                ]
            )
        )

        text = post_mock.call_args.kwargs["json"]["text"]
        self.assertNotIn("<b>", text)
        self.assertNotIn("</b>", text)
        self.assertNotIn("Análisis de cartera", text)

    @patch("agent.requests.post")
    @patch.dict(
        "os.environ",
        {
            "TELEGRAM_BOT_TOKEN": "analysis-token",
            "TELEGRAM_CHAT_ID": "analysis-chat",
            "TELEGRAM_ALERTS_BOT_TOKEN": "alerts-token",
            "TELEGRAM_ALERTS_CHAT_ID": "alerts-chat",
        },
        clear=True,
    )
    def test_price_alerts_use_dedicated_bot_when_configured(self, post_mock):
        post_mock.return_value.raise_for_status.return_value = None

        self.assertTrue(
            send_price_alerts(
                [
                    {
                        "ticker": "AAA",
                        "name": "Alpha",
                        "daily_change_pct": -3.0,
                        "current_price_eur": 12.34,
                        "category": "portfolio_drop",
                    }
                ]
            )
        )

        post_mock.assert_called_once()
        self.assertIn(
            "/botalerts-token/sendMessage",
            post_mock.call_args.args[0],
        )
        self.assertEqual(post_mock.call_args.kwargs["json"]["chat_id"], "alerts-chat")

    @patch("agent.requests.post")
    @patch.dict(
        "os.environ",
        {
            "TELEGRAM_BOT_TOKEN": "analysis-token",
            "TELEGRAM_CHAT_ID": "analysis-chat",
        },
        clear=True,
    )
    def test_price_alerts_fall_back_to_analysis_bot_without_alert_bot(
        self, post_mock
    ):
        post_mock.return_value.raise_for_status.return_value = None

        self.assertTrue(send_price_alerts([self._sample_price_alert()]))

        post_mock.assert_called_once()
        self.assertIn("/botanalysis-token/sendMessage", post_mock.call_args.args[0])
        self.assertEqual(
            post_mock.call_args.kwargs["json"]["chat_id"],
            "analysis-chat",
        )

    @patch("agent.requests.post")
    @patch.dict(
        "os.environ",
        {
            "TELEGRAM_BOT_TOKEN": "analysis-token",
            "TELEGRAM_CHAT_ID": "analysis-chat",
            "TELEGRAM_ALERTS_BOT_TOKEN": "alerts-token",
        },
        clear=True,
    )
    def test_price_alerts_fall_back_to_complete_analysis_pair_if_alert_pair_partial(
        self, post_mock
    ):
        post_mock.return_value.raise_for_status.return_value = None

        with self.assertLogs(level="WARNING") as captured:
            self.assertTrue(send_price_alerts([self._sample_price_alert()]))

        post_mock.assert_called_once()
        self.assertIn("/botanalysis-token/sendMessage", post_mock.call_args.args[0])
        self.assertEqual(
            post_mock.call_args.kwargs["json"]["chat_id"],
            "analysis-chat",
        )
        self.assertIn("configuración del bot de alertas", captured.output[0])

    @staticmethod
    def _sample_price_alert():
        return {
            "ticker": "AAA",
            "name": "Alpha",
            "daily_change_pct": -3.0,
            "current_price_eur": 12.34,
            "category": "portfolio_drop",
        }

    def test_dip_alert_is_deduplicated_until_score_increases(self):
        report = self._report("DIP", self.now.date(), -1.0)
        report.quote.peg_ratio = 1.2
        report.quote.forward_pe = 25
        report.quote.pe_ratio = 50
        report.quote.sector = "Technology"
        report.quote.extra.update(
            {
                "pct_from_52w_high": -25,
                "rsi14": 30,
                "pct_vs_sma200": -5,
                "analyst_upside_pct": 20,
                "days_to_earnings": 10,
            }
        )
        state = {"alerts": {}, "dip_candidates": {}}

        initial = find_dip_candidate_alerts([], [report], state, self.now)
        score = initial[0]["score"]
        state["dip_candidates"]["DIP"] = {"last_score": score}
        repeated = find_dip_candidate_alerts([], [report], state, self.now)

        self.assertEqual([item["category"] for item in initial], ["dip_candidate"])
        self.assertEqual(
            initial[0]["valuation_combination"],
            "Valoración Mixta",
        )
        self.assertEqual(repeated, [])
        self.assertEqual(state["dip_candidates"]["DIP"]["last_score"], score)

    def test_dip_alert_ignores_stale_quotes_and_removes_inactive_score(self):
        report = self._report("DIP", date(2026, 10, 23), -1.0)
        state = {
            "alerts": {},
            "dip_candidates": {"DIP": {"last_score": 4}},
        }

        alerts = find_dip_candidate_alerts([], [report], state, self.now)

        self.assertEqual(alerts, [])
        self.assertIn("DIP", state["dip_candidates"])

    @patch("agent.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"},
        clear=True,
    )
    def test_dip_candidate_telegram_message_includes_score_and_factors(
        self,
        post_mock,
    ):
        post_mock.return_value.raise_for_status.return_value = None
        alert = {
            "ticker": "DIP",
            "name": "Dip Corp",
            "score": 3,
            "max_score": 6,
            "reasons": [
                "RSI(14) 30.0",
                "PEG 1.20",
                "Trampa de Valor: Falsamente barata. (Evitar).",
            ],
            "category": "dip_candidate",
            "valuation_category": "value_trap",
            "valuation_combination": "Trampa de Valor",
            "valuation_verdict": "Falsamente barata. (Evitar).",
        }

        self.assertTrue(send_price_alerts([alert]))

        text = post_mock.call_args.kwargs["json"]["text"]
        self.assertIn("CANDIDATAS BUY THE DIP", text)
        self.assertIn("score 3/6", text)
        self.assertIn("RSI(14) 30.0; PEG 1.20", text)
        self.assertIn("· Trampa de Valor (Falsamente barata. (Evitar))", text)
        self.assertEqual(text.count("Trampa de Valor"), 1)

    @patch("agent.analyze_portfolio")
    @patch(
        "agent.collect_chart_data",
        return_value=SimpleNamespace(
            risk_metrics={},
            portfolio_calendar_returns={},
        ),
    )
    @patch("agent.fetch_portfolio", return_value=[])
    @patch("agent.collect_reports", return_value=[])
    @patch("agent.portfolio_assets_from_transactions")
    @patch("agent.portfolio_transactions_from_activity", return_value=[])
    @patch("agent.load_portfolio_activity", return_value=[])
    def test_run_agent_initializes_assets_with_private_activity(
        self,
        activity_mock,
        transactions_mock,
        assets_mock,
        reports_mock,
        portfolio_mock,
        chart_mock,
        analysis_mock,
    ):
        expected_asset = PortfolioAsset("Example", "PRIVATE", 1, 100, "EUR")
        assets_mock.return_value = (expected_asset,)

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            activity_path = root / "missing.json"
            with (
                patch("agent.PORTFOLIO_ACTIVITY_FILE", activity_path),
                patch("agent.PORTFOLIO", ()),
                patch(
                    "agent.PORTFOLIO_PRIVATE_INPUTS",
                    {"portfolio": [], "activity": [{"ticker": "PRIVATE"}]},
                ),
                patch.dict(
                    "os.environ",
                    {"PORTFOLIO_TRANSACTIONS_CSV": ""},
                    clear=False,
                ),
            ):
                run_agent(
                    now=self.now,
                    state_path=root / "agent_state.json",
                )

        activity_mock.assert_called_once_with(activity_path)
        transactions_mock.assert_called_once_with(activity_mock.return_value)
        assets_mock.assert_called_once_with(transactions_mock.return_value)
        portfolio_mock.assert_called_once_with((expected_asset,))

    @patch("agent.collect_chart_data", return_value=SimpleNamespace(
        risk_metrics={"annualized_volatility_pct": 12.3},
        portfolio_calendar_returns={},
    ))
    @patch("agent.analyze_portfolio", return_value=PortfolioAnalysis(
        warning="Narrativa IA no disponible."
    ))
    @patch("agent.send_price_alerts", return_value=True)
    @patch("agent.fetch_portfolio")
    @patch("agent.collect_reports")
    @patch("agent.enrich_reports_with_rsi14")
    def test_deterministic_alert_is_sent_when_ai_chain_is_unavailable(
        self,
        rsi_mock,
        reports_mock,
        portfolio_mock,
        alert_mock,
        analysis_mock,
        risk_mock,
    ):
        reports_mock.return_value = [self._report("FRESH", self.now.date(), -3.0)]
        portfolio_mock.return_value = [self._position("FRESH", self.now.date())]
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_path = root / "agent_state.json"
            with (
                patch("agent.PORTFOLIO_ACTIVITY_FILE", root / "missing.json"),
                patch(
                    "agent.PORTFOLIO",
                    (PortfolioAsset("Example", "FRESH", 1, 100, "EUR"),),
                ),
                patch.dict(
                    "os.environ",
                    {"PORTFOLIO_TRANSACTIONS_CSV": ""},
                    clear=False,
                ),
            ):
                run_agent(now=self.now, state_path=state_path)
            state = json.loads(state_path.read_text(encoding="utf-8"))

        alert_mock.assert_called_once()
        analysis_mock.assert_called_once()
        self.assertTrue(analysis_mock.call_args.kwargs["require_market_open"])
        self.assertIn("FRESH", state["alerts"])
        self.assertEqual(state["alerts"]["FRESH"]["last_alerted_pct"], -3.0)
        self.assertNotIn("last_drop_pct", state["alerts"]["FRESH"])
        self.assertEqual(
            analysis_mock.call_args.kwargs["deterministic_signals"][
                "portfolio_risk_metrics"
            ],
            risk_mock.return_value.risk_metrics,
        )

    def test_load_state_migrates_legacy_drop_percentage(self):
        with TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "agent_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "date": self.now.date().isoformat(),
                        "alerts": {
                            "EX": {
                                "last_drop_pct": -2.5,
                                "sent_at": self.now.isoformat(),
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            state = load_agent_state(state_path, self.now.date().isoformat())

        self.assertEqual(state["alerts"]["EX"]["last_alerted_pct"], -2.5)
        self.assertNotIn("last_drop_pct", state["alerts"]["EX"])
        self.assertEqual(state["rotation_alerts"], {})

    def test_rotation_alerts_require_all_conditions_and_are_deduplicated(self):
        position = PortfolioPosition(
            asset=PortfolioAsset("EX", "EX", 1, 100, "EUR"),
            prices_eur={"Hoy": 200},
            current_value_eur=200,
            price_date=self.now.date(),
            market_timezone=TIMEZONE.key,
        )
        report = StockReport(
            Company("EX", "EX"),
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
        calendar_returns = {"EX": [{"year": 2025, "return_pct": 100}]}
        state = {"rotation_alerts": {}}

        alerts = find_rotation_alerts(
            [position],
            [report],
            calendar_returns,
            state,
            self.now,
        )

        self.assertEqual([item["category"] for item in alerts], ["rotation_signal"])
        self.assertEqual(alerts[0]["calendar_year_return_pct"], 100)
        state["rotation_alerts"]["EX"] = {"active": True}
        self.assertEqual(
            find_rotation_alerts(
                [position],
                [report],
                calendar_returns,
                state,
                self.now,
            ),
            [],
        )

    def test_sell_alerts_cover_partial_euphoria_and_thesis_deterioration(self):
        position = PortfolioPosition(
            asset=PortfolioAsset("EX", "EX", 1, 100, "EUR"),
            prices_eur={"Hoy": 200},
            returns_pct={"1Y": 120},
            current_value_eur=200,
            price_date=self.now.date(),
            market_timezone=TIMEZONE.key,
        )
        report = StockReport(
            Company("EX", "EX"),
            quote=Quote(
                current_price_eur=200,
                market_date=self.now.date(),
                market_timezone=TIMEZONE.key,
                pe_ratio=45,
                forward_pe=18,
                peg_ratio=3.0,
                extra={
                    "sma200_eur": 140,
                    "pct_vs_sma200": 42.8571,
                    "all_time_high_eur": 200,
                },
            ),
        )
        state = {"sell_alerts": {}}

        alerts = find_sell_alerts(
            [position],
            [report],
            {},
            state,
            self.now,
        )
        self.assertEqual(
            [item["category"] for item in alerts],
            ["partial_sale"],
        )

        thesis_state = {"sell_alerts": {}}
        thesis_report = StockReport(
            Company("EX", "EX"),
            quote=Quote(
                current_price_eur=30,
                market_date=self.now.date(),
                market_timezone=TIMEZONE.key,
                pe_ratio=20,
                forward_pe=-5,
            ),
        )
        thesis_position = PortfolioPosition(
            asset=PortfolioAsset("EX", "EX", 1, 100, "EUR"),
            prices_eur={"Hoy": 30},
            current_value_eur=30,
            price_date=self.now.date(),
            market_timezone=TIMEZONE.key,
        )
        thesis_alerts = find_sell_alerts(
            [thesis_position],
            [thesis_report],
            {},
            thesis_state,
            self.now,
        )
        self.assertEqual(
            [item["category"] for item in thesis_alerts],
            ["thesis_sale"],
        )

    @patch("agent.requests.post")
    @patch.dict(
        "os.environ",
        {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"},
        clear=True,
    )
    def test_rotation_alert_telegram_message_is_informative_not_an_order(
        self,
        post_mock,
    ):
        post_mock.return_value.raise_for_status.return_value = None

        self.assertTrue(
            send_price_alerts(
                [
                    {
                        "ticker": "EX",
                        "name": "Example Corp",
                        "calendar_year": 2025,
                        "calendar_year_return_pct": 100,
                        "pct_vs_sma200": 42.86,
                        "category": "rotation_signal",
                    }
                ]
            )
        )

        message = post_mock.call_args.kwargs["json"]["text"]
        self.assertIn("CONDICIONES DE ROTACIÓN OBSERVADAS", message)
        self.assertIn("100.00% en 2025", message)
        self.assertIn("42.86% sobre SMA200", message)
        self.assertIn("no es una orden", message)

    def test_floor_alerts_deduplicate_daily_and_telegram_includes_action(self):
        state = {"floor_alerts_today": {}}
        floor = {
            "ticker": "NVDA",
            "name": "NVIDIA",
            "market_data_current": True,
            "in_plan_zone": True,
            "zone": "extreme",
            "action_code": "manual_shot",
            "action": "DISPARO MANUAL 1 €",
            "current_price_eur": 120,
            "plan_floor_eur": 136,
            "extreme_floor_eur": 126,
            "fortnight_key": "2026-10-01",
        }
        alerts = find_floor_alerts({"NVDA": floor}, state)
        self.assertEqual([item["category"] for item in alerts], ["price_floor"])
        state["floor_alerts_today"]["NVDA"] = {"action_code": "manual_shot"}
        self.assertEqual(find_floor_alerts({"NVDA": floor}, state), [])

        with patch("agent.requests.post") as post_mock, patch.dict(
            "os.environ",
            {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"},
            clear=True,
        ):
            post_mock.return_value.raise_for_status.return_value = None
            price_alert = {
                "ticker": "NVDA",
                "name": "NVIDIA",
                "daily_change_pct": -3.2,
                "current_price_eur": 120,
                "category": "portfolio_drop",
                "price_floor": {
                    "in_plan_zone": True,
                    "plan_floor_eur": 136,
                },
            }
            self.assertTrue(send_price_alerts([*alerts, price_alert]))
        message = post_mock.call_args.kwargs["json"]["text"]
        self.assertIn("PRECIOS SUELO", message)
        self.assertIn("NVIDIA (NVDA): 120.00 €", message)
        self.assertIn("plan 136.00 €", message)
        self.assertIn("DISPARO MANUAL", message)
        self.assertIn("Suelo plan 136.00 €", message)

    def test_daily_agent_state_resets_floor_alerts_but_preserves_quincena_shot(self):
        with TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "agent_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "date": "2026-10-25",
                        "alerts": {},
                        "dip_candidates": {},
                        "floor_alerts_today": {"NVDA": {"action_code": "manual_shot"}},
                        "last_manual_shot_quincena": "2026-10-16",
                    }
                ),
                encoding="utf-8",
            )
            state = load_agent_state(state_path, "2026-10-26")

        self.assertEqual(state["floor_alerts_today"], {})
        self.assertEqual(state["last_manual_shot_quincena"], "2026-10-16")
        self.assertEqual(state["alerts"], {})

    @patch("daily_report.send_telegram_alert")
    @patch("daily_report.requests.post")
    @patch("agent.collect_chart_data", return_value=SimpleNamespace(
        risk_metrics={},
        portfolio_calendar_returns={},
    ))
    @patch("agent.fetch_portfolio", return_value=[])
    @patch("agent.collect_reports", return_value=[])
    @patch("agent.enrich_reports_with_rsi14")
    def test_run_agent_skips_ai_and_telegram_when_ls_market_is_closed(
        self,
        _rsi_mock,
        _reports_mock,
        _portfolio_mock,
        _chart_mock,
        post_mock,
        telegram_mock,
    ):
        saturday = datetime(2026, 10, 24, 12, 0, tzinfo=TIMEZONE)
        valid_cache = {
            "timestamp": datetime(2026, 10, 23, 21, 0, tzinfo=TIMEZONE).isoformat(),
            "prompt_version": AI_ANALYSIS_PROMPT_VERSION,
            "portfolio_assessment": "Análisis del viernes.",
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
        original_content = json.dumps(valid_cache)
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cache_path = root / "gemini_cache.json"
            cache_path.write_text(original_content, encoding="utf-8")
            with (
                patch("agent.PORTFOLIO_ACTIVITY_FILE", root / "missing.json"),
                patch(
                    "agent.PORTFOLIO",
                    (PortfolioAsset("Example", "EX", 1, 100, "EUR"),),
                ),
                patch("daily_report.GEMINI_CACHE_FILE", cache_path),
                patch.dict(
                    "os.environ",
                    {"PORTFOLIO_TRANSACTIONS_CSV": "", "ALLOW_CLOSED_MARKET_AI": "false"},
                    clear=False,
                ),
            ):
                run_agent(now=saturday, state_path=root / "agent_state.json")
            self.assertEqual(cache_path.read_text(encoding="utf-8"), original_content)

        post_mock.assert_not_called()
        telegram_mock.assert_not_called()

if __name__ == "__main__":
    unittest.main()
