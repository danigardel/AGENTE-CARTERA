from __future__ import annotations

import json
import logging
import math
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import requests

from daily_report import (
    ALERT_DROP_PCT,
    BUY_THE_DIP_SCORE_THRESHOLD,
    TIMEZONE,
    PORTFOLIO,
    PORTFOLIO_ACTIVITY_FILE,
    PORTFOLIO_PRIVATE_INPUTS,
    PortfolioPosition,
    StockReport,
    _telegram_message_chunks,
    _http_status,
    _floor_config_key,
    _market_data_is_current,
    analyze_portfolio,
    build_floor_statuses,
    buy_the_dip_candidates,
    collect_reports,
    collect_chart_data,
    enrich_reports_with_rsi14,
    fundamental_valuation,
    fetch_portfolio,
    limit_floor_manual_shots,
    load_portfolio_activity,
    load_portfolio_transactions,
    portfolio_assets_from_transactions,
    portfolio_rotation_signal,
    portfolio_sell_signals,
    portfolio_transactions_from_activity,
)


REALERT_STEP_PCT = 1.0
STATE_FILE = Path(os.getenv("AGENT_STATE_PATH", "agent_state.json"))


def _empty_state(
    local_date: str,
    last_manual_shot_quincena: str | None = None,
    rotation_alerts: dict[str, dict[str, Any]] | None = None,
    sell_alerts: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    state = {
        "date": local_date,
        "alerts": {},
        "dip_candidates": {},
        "floor_alerts_today": {},
        "rotation_alerts": rotation_alerts or {},
        "sell_alerts": sell_alerts or {},
    }
    if last_manual_shot_quincena:
        state["last_manual_shot_quincena"] = last_manual_shot_quincena
    return state


def _validated_quincena_marker(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        marker_date = date.fromisoformat(value)
    except ValueError:
        return None
    return value if marker_date.day in {1, 16} else None


def _validated_rotation_alerts(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    return {
        ticker: {"active": True}
        for ticker, item in value.items()
        if isinstance(ticker, str)
        and isinstance(item, dict)
        and item.get("active") is True
    }


def _validated_sell_alerts(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    return {
        ticker: {"active": True, "mode": item["mode"]}
        for ticker, item in value.items()
        if isinstance(ticker, str)
        and isinstance(item, dict)
        and item.get("active") is True
        and item.get("mode") in {"partial", "thesis"}
    }


def load_agent_state(path: Path, local_date: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty_state(local_date)
    except (OSError, json.JSONDecodeError) as error:
        logging.warning("No se pudo leer el estado del agente %s: %s", path, error)
        return _empty_state(local_date)
    if not isinstance(value, dict):
        logging.warning("El estado del agente no es un objeto JSON; se reinicia.")
        return _empty_state(local_date)
    if value.get("date") != local_date:
        previous_manual_shot = _validated_quincena_marker(
            value.get("last_manual_shot_quincena")
        )
        return _empty_state(
            local_date,
            previous_manual_shot,
            _validated_rotation_alerts(value.get("rotation_alerts", {})),
            _validated_sell_alerts(value.get("sell_alerts", {})),
        )
    alerts = value.get("alerts")
    if not isinstance(alerts, dict):
        logging.warning("Las alertas guardadas del agente no son válidas; se reinician.")
        return _empty_state(local_date)
    normalized_alerts: dict[str, dict[str, Any]] = {}
    for ticker, item in alerts.items():
        if not isinstance(ticker, str) or not isinstance(item, dict):
            logging.warning(
                "Las alertas guardadas del agente no son válidas; se reinician."
            )
            return _empty_state(local_date)
        last_alerted_pct = item.get("last_alerted_pct")
        if last_alerted_pct is None:
            last_alerted_pct = item.get("last_drop_pct")
        if (
            not isinstance(last_alerted_pct, (int, float))
            or isinstance(last_alerted_pct, bool)
            or not math.isfinite(last_alerted_pct)
        ):
            logging.warning(
                "Las alertas guardadas del agente no son válidas; se reinician."
            )
            return _empty_state(local_date)
        normalized_alert = dict(item)
        normalized_alert.pop("last_drop_pct", None)
        normalized_alert["last_alerted_pct"] = float(last_alerted_pct)
        normalized_alerts[ticker] = normalized_alert
    dip_candidates = value.get("dip_candidates", {})
    if not isinstance(dip_candidates, dict):
        logging.warning(
            "Las alertas buy-the-dip guardadas no son válidas; se reinician."
        )
        dip_candidates = {}
    normalized_dip_candidates: dict[str, dict[str, Any]] = {}
    for ticker, item in dip_candidates.items():
        if (
            not isinstance(ticker, str)
            or not isinstance(item, dict)
            or not isinstance(item.get("last_score"), int)
            or isinstance(item.get("last_score"), bool)
        ):
            logging.warning(
                "Las alertas buy-the-dip guardadas no son válidas; se reinician."
            )
            normalized_dip_candidates = {}
            break
        normalized_dip_candidates[ticker] = {
            "last_score": item["last_score"],
            "sent_at": item.get("sent_at"),
        }
    floor_alerts_today = value.get("floor_alerts_today", {})
    if not isinstance(floor_alerts_today, dict):
        logging.warning("Las alertas de suelo guardadas no son válidas; se reinician.")
        floor_alerts_today = {}
    if any(
        not isinstance(ticker, str) or not isinstance(item, dict)
        for ticker, item in floor_alerts_today.items()
    ):
        logging.warning("Las alertas de suelo guardadas no son válidas; se reinician.")
        floor_alerts_today = {}
    normalized_floor_alerts = {
        ticker: dict(item) for ticker, item in floor_alerts_today.items()
    }
    last_manual_shot_quincena = _validated_quincena_marker(
        value.get("last_manual_shot_quincena")
    )
    if value.get("last_manual_shot_quincena") and last_manual_shot_quincena is None:
        logging.warning("El marcador de quincena de aportación manual no es válido.")
    return {
        "date": local_date,
        "alerts": normalized_alerts,
        "dip_candidates": normalized_dip_candidates,
        "floor_alerts_today": normalized_floor_alerts,
        "rotation_alerts": _validated_rotation_alerts(
            value.get("rotation_alerts", {})
        ),
        "sell_alerts": _validated_sell_alerts(value.get("sell_alerts", {})),
        **(
            {"last_manual_shot_quincena": last_manual_shot_quincena}
            if last_manual_shot_quincena
            else {}
        ),
    }


def find_dip_candidate_alerts(
    portfolio: list[PortfolioPosition],
    reports: list[StockReport],
    state: dict[str, Any],
    now: datetime,
    floor_statuses: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    held_tickers = {position.asset.ticker for position in portfolio}
    active_reports = [
        report
        for report in reports
        if report.company.ticker
        and report.company.ticker not in held_tickers
        and _market_data_is_current(
            report.quote.market_date,
            report.quote.market_timezone,
            now,
        )
    ]
    candidates = buy_the_dip_candidates(
        active_reports,
        portfolio,
        now,
        BUY_THE_DIP_SCORE_THRESHOLD,
        floor_statuses=floor_statuses,
    )
    candidates_by_ticker = {
        candidate["ticker"]: candidate for candidate in candidates
    }
    tracked = state.setdefault("dip_candidates", {})
    active_tickers = {
        report.company.ticker for report in active_reports if report.company.ticker
    }
    for ticker in list(tracked):
        if ticker in held_tickers or (
            ticker in active_tickers and ticker not in candidates_by_ticker
        ):
            tracked.pop(ticker, None)

    alerts = []
    for ticker, candidate in candidates_by_ticker.items():
        previous = tracked.get(ticker)
        previous_score = (
            previous.get("last_score") if isinstance(previous, dict) else None
        )
        if previous_score is None or candidate["score"] > previous_score:
            alerts.append(
                {
                    **candidate,
                    "category": "dip_candidate",
                }
            )
    return alerts


def _current_daily_change(
    position: PortfolioPosition,
    reports: list[StockReport],
    now: datetime,
) -> tuple[float, float | None] | None:
    report = next(
        (
            candidate
            for candidate in reports
            if candidate.company.ticker == position.asset.ticker
            or candidate.company.name.casefold() == position.asset.name.casefold()
        ),
        None,
    )
    if report is not None:
        quote = report.quote
        if not _market_data_is_current(
            quote.market_date,
            quote.market_timezone,
            now,
        ):
            return None
        daily_change = (
            quote.daily_change_pct
            if quote.daily_change_pct is not None
            else position.returns_pct.get("1D")
        )
        current_price = quote.current_price_eur or position.prices_eur.get("Hoy")
    else:
        if not _market_data_is_current(
            position.price_date,
            position.market_timezone,
            now,
        ):
            return None
        daily_change = position.returns_pct.get("1D")
        current_price = position.prices_eur.get("Hoy")
    if (
        not isinstance(daily_change, (int, float))
        or isinstance(daily_change, bool)
        or not math.isfinite(daily_change)
    ):
        return None
    return float(daily_change), current_price


def find_price_alerts(
    portfolio: list[PortfolioPosition],
    reports: list[StockReport],
    state: dict[str, Any],
    now: datetime,
    floor_statuses: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    state_alerts = state.get("alerts", {})
    alerts: list[dict[str, Any]] = []
    portfolio_tickers: set[str] = set()
    reports_by_ticker = {
        report.company.ticker: report
        for report in reports
        if report.company.ticker
    }
    reports_by_name = {
        report.company.name.casefold(): report
        for report in reports
    }

    def valuation_alert_fields(
        ticker: str,
        name: str | None = None,
    ) -> dict[str, Any]:
        report = reports_by_ticker.get(ticker) or (
            reports_by_name.get(name.casefold()) if name else None
        )
        if report is None:
            return {}
        valuation = fundamental_valuation(report.quote)
        if valuation["valuation_category"] == "insufficient_data":
            return {}
        return {
            key: valuation[key]
            for key in (
                "valuation_category",
                "valuation_combination",
                "valuation_verdict",
            )
        }

    def floor_alert_fields(ticker: str, name: str | None = None) -> dict[str, Any]:
        if not floor_statuses:
            return {}
        report = reports_by_ticker.get(ticker) or (
            reports_by_name.get(name.casefold()) if name else None
        )
        canonical = _floor_config_key(
            ticker,
            report.company.primary_ticker if report is not None else None,
        )
        status = floor_statuses.get(canonical) if canonical else None
        return {"price_floor": status} if status is not None else {}

    def should_alert(ticker: str, daily_change: float) -> bool:
        previous = state_alerts.get(ticker)
        if not isinstance(previous, dict):
            return True
        previous_value = previous.get("last_alerted_pct")
        if previous_value is None:
            previous_value = previous.get("last_drop_pct")
        if (
            not isinstance(previous_value, (int, float))
            or isinstance(previous_value, bool)
            or not math.isfinite(previous_value)
        ):
            return True
        if (daily_change >= 0) != (previous_value >= 0):
            return True
        return abs(daily_change) >= abs(previous_value) + REALERT_STEP_PCT

    for position in portfolio:
        ticker = position.asset.ticker
        if ticker:
            portfolio_tickers.add(ticker)
        shares = position.asset.shares
        if (
            not ticker
            or not isinstance(shares, (int, float))
            or isinstance(shares, bool)
            or not math.isfinite(shares)
            or shares <= 0
        ):
            continue
        current = _current_daily_change(position, reports, now)
        if current is None:
            continue
        daily_change, current_price = current
        if abs(daily_change) < ALERT_DROP_PCT:
            continue
        if not should_alert(ticker, daily_change):
            continue
        alerts.append(
            {
                "ticker": ticker,
                "name": position.asset.name,
                "daily_change_pct": daily_change,
                "current_price_eur": current_price,
                "category": (
                    "portfolio_rise" if daily_change > 0 else "portfolio_drop"
                ),
                **valuation_alert_fields(ticker, position.asset.name),
                **floor_alert_fields(ticker, position.asset.name),
            }
        )
    for report in reports:
        ticker = report.company.ticker
        if not ticker or ticker in portfolio_tickers:
            continue
        quote = report.quote
        if not _market_data_is_current(
            quote.market_date,
            quote.market_timezone,
            now,
        ):
            continue
        daily_change = quote.daily_change_pct
        if (
            not isinstance(daily_change, (int, float))
            or isinstance(daily_change, bool)
            or not math.isfinite(daily_change)
            or daily_change < ALERT_DROP_PCT
            or not should_alert(ticker, float(daily_change))
        ):
            continue
        alerts.append(
            {
                "ticker": ticker,
                "name": report.company.name,
                "daily_change_pct": float(daily_change),
                "current_price_eur": quote.current_price_eur,
                "category": "watchlist_rise",
                **valuation_alert_fields(ticker, report.company.name),
                **floor_alert_fields(ticker, report.company.name),
            }
        )
    return alerts


def find_floor_alerts(
    floor_statuses: dict[str, dict[str, Any]],
    state: dict[str, Any],
) -> list[dict[str, Any]]:
    tracked = state.setdefault("floor_alerts_today", {})
    alerts = []
    for ticker, status in floor_statuses.items():
        if not status.get("market_data_current") or not status.get("in_plan_zone"):
            continue
        if ticker in tracked:
            continue
        alerts.append(
            {
                **status,
                "ticker": ticker,
                "category": "price_floor",
            }
        )
    return alerts


def find_rotation_alerts(
    portfolio: list[PortfolioPosition],
    reports: list[StockReport],
    calendar_returns: dict[str, list[dict[str, Any]]],
    state: dict[str, Any],
    now: datetime,
) -> list[dict[str, Any]]:
    tracked = state.setdefault("rotation_alerts", {})
    reports_by_ticker = {
        report.company.ticker: report
        for report in reports
        if report.company.ticker
    }
    reports_by_name = {
        report.company.name.casefold(): report for report in reports
    }
    held_tickers = {position.asset.ticker for position in portfolio}
    alerts = []
    for ticker in list(tracked):
        if ticker not in held_tickers:
            tracked.pop(ticker, None)

    for position in portfolio:
        ticker = position.asset.ticker
        report = reports_by_ticker.get(ticker) or reports_by_name.get(
            position.asset.name.casefold()
        )
        signal = portfolio_rotation_signal(
            position,
            report,
            calendar_returns.get(ticker, []),
            now,
        )
        if not signal["eligible"]:
            tracked.pop(ticker, None)
            continue
        if not signal["data_complete"] or not signal["market_data_current"]:
            continue
        if not signal["triggered"]:
            tracked.pop(ticker, None)
            continue
        if ticker in tracked:
            continue
        alerts.append(
            {
                "ticker": ticker,
                "name": position.asset.name,
                "current_price_eur": (
                    report.quote.current_price_eur
                    if report is not None
                    else position.prices_eur.get("Hoy")
                ),
                "category": "rotation_signal",
                "calendar_year": signal["calendar_year"],
                "calendar_year_return_pct": signal["calendar_year_return_pct"],
                "pct_vs_sma200": signal["pct_vs_sma200"],
            }
        )
    return alerts


def find_sell_alerts(
    portfolio: list[PortfolioPosition],
    reports: list[StockReport],
    floor_statuses: dict[str, dict[str, Any]],
    state: dict[str, Any],
    now: datetime,
) -> list[dict[str, Any]]:
    tracked = state.setdefault("sell_alerts", {})
    reports_by_ticker = {
        report.company.ticker: report
        for report in reports
        if report.company.ticker
    }
    reports_by_name = {
        report.company.name.casefold(): report for report in reports
    }
    held_tickers = {position.asset.ticker for position in portfolio}
    for ticker in list(tracked):
        if ticker not in held_tickers:
            tracked.pop(ticker, None)

    alerts = []
    for position in portfolio:
        ticker = position.asset.ticker
        report = reports_by_ticker.get(ticker) or reports_by_name.get(
            position.asset.name.casefold()
        )
        status = floor_statuses.get(ticker)
        signal = portfolio_sell_signals(
            position,
            report,
            portfolio,
            status,
            now,
        )
        mode = (
            "partial"
            if signal["partial_triggered"]
            else "thesis"
            if signal["thesis_triggered"]
            else None
        )
        if mode is None:
            tracked.pop(ticker, None)
            continue
        previous = tracked.get(ticker)
        if isinstance(previous, dict) and previous.get("mode") == mode:
            continue
        alerts.append(
            {
                "ticker": ticker,
                "name": position.asset.name,
                "category": "partial_sale" if mode == "partial" else "thesis_sale",
                "mode": mode,
                "current_value_eur": signal["current_value_eur"],
                "weight_pct": signal["weight_pct"],
                "return_12m_pct": signal["return_12m_pct"],
                "pct_vs_sma200": signal["pct_vs_sma200"],
                "valuation_category": signal["valuation_category"],
                "partial_reasons": signal["partial_reasons"],
            }
        )
    return alerts


def send_price_alerts(alerts: list[dict[str, Any]]) -> bool:
    if not alerts:
        return False
    alerts_bot_token = os.environ.get("TELEGRAM_ALERTS_BOT_TOKEN")
    alerts_chat_id = os.environ.get("TELEGRAM_ALERTS_CHAT_ID")
    if alerts_bot_token and alerts_chat_id:
        bot_token = alerts_bot_token
        chat_id = alerts_chat_id
    else:
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN")
        chat_id = os.environ.get("TELEGRAM_CHAT_ID")
        if alerts_bot_token or alerts_chat_id:
            logging.warning(
                "La configuración del bot de alertas de precios está incompleta; "
                "se usará el bot principal de Telegram."
            )
    if not bot_token or not chat_id:
        logging.warning(
            "No se enviaron avisos de precio: configura un par completo de "
            "credenciales del bot de alertas o del bot principal."
        )
        return False

    headings = (
        ("portfolio_drop", "🔴 CAÍDAS EN CARTERA:"),
        ("portfolio_rise", "🟢 SUBIDAS EN CARTERA:"),
        ("watchlist_rise", "🚀 SUBIDAS EN SEGUIMIENTO:"),
        ("dip_candidate", "🎯 CANDIDATAS BUY THE DIP:"),
        ("price_floor", "🧱 PRECIOS SUELO:"),
        ("rotation_signal", "🔄 CONDICIONES DE ROTACIÓN OBSERVADAS:"),
        ("partial_sale", "⚖️ VENTA PARCIAL POR EUFORIA / REBALANCEO:"),
        ("thesis_sale", "🚨 POSIBLE VENTA TOTAL POR TESIS ROTA:"),
    )
    lines: list[str] = []
    for category, heading in headings:
        grouped = [alert for alert in alerts if alert.get("category") == category]
        if not grouped:
            continue
        if lines:
            lines.append("")
        lines.append(heading)
        for alert in grouped:
            if category == "price_floor":
                current_price = alert.get("current_price_eur")
                current_text = (
                    f"{current_price:.2f} €"
                    if isinstance(current_price, (int, float))
                    and not isinstance(current_price, bool)
                    and math.isfinite(current_price)
                    else "sin precio"
                )
                lines.append(
                    f"- {alert['name']} ({alert['ticker']}): {current_text} · "
                    f"plan {alert['plan_floor_eur']:.2f} € · "
                    f"extremo {alert['extreme_floor_eur']:.2f} € · "
                    f"{alert['action']}"
                )
                continue
            if category == "dip_candidate":
                score = alert["score"]
                max_score = alert.get("max_score", 6)
                valuation_combination = alert.get("valuation_combination")
                valuation_verdict = alert.get("valuation_verdict")
                valuation_reason = (
                    f"{valuation_combination}: {valuation_verdict}"
                    if valuation_combination and valuation_verdict
                    else None
                )
                reasons = "; ".join(
                    reason
                    for reason in alert["reasons"]
                    if reason != valuation_reason
                ) or "señales técnicas"
                valuation_label = (
                    f' · {valuation_combination} '
                    f'({valuation_verdict.rstrip(".")})'
                    if alert.get("valuation_category") != "insufficient_data"
                    and valuation_combination
                    and valuation_verdict
                    else ""
                )
                lines.append(
                    f"- {alert['name']} ({alert['ticker']}): "
                    f"score {score}/{max_score} · {reasons}{valuation_label}"
                )
                continue
            if category == "rotation_signal":
                lines.append(
                    f"- {alert['name']} ({alert['ticker']}): "
                    f"{alert['calendar_year_return_pct']:+.2f}% en "
                    f"{alert['calendar_year']} · "
                    f"{alert['pct_vs_sma200']:+.2f}% sobre SMA200 · ATH. "
                    "Aviso informativo para revisión manual; no es una orden."
                )
                continue
            if category == "partial_sale":
                reasons = ", ".join(alert["partial_reasons"]) or "criterios activados"
                return_12m = alert["return_12m_pct"]
                lines.append(
                    f"- {alert['name']} ({alert['ticker']}): crecimiento 12M "
                    f"{return_12m:+.2f}% · {alert['pct_vs_sma200']:+.2f}% "
                    f"sobre SMA200 · ATH · {reasons}. "
                    "Revisar venta parcial del 30-50 % y rotar hacia Core/ETF infravalorado."
                )
                continue
            if category == "thesis_sale":
                lines.append(
                    f"- {alert['name']} ({alert['ticker']}): deterioro estructural "
                    "cuantitativo detectable por los datos (beneficios, valoración o "
                    "precio). Revisar antes de considerar venta total; no es una orden."
                )
                continue
            daily_change = alert["daily_change_pct"]
            price = alert["current_price_eur"]
            price_text = (
                f"{price:.2f} €"
                if isinstance(price, (int, float))
                and not isinstance(price, bool)
                and math.isfinite(price)
                else "sin precio"
            )
            valuation_label = (
                f' · {alert["valuation_combination"]} '
                f'({alert["valuation_verdict"].rstrip(".")})'
                if alert.get("valuation_category") != "insufficient_data"
                and alert.get("valuation_combination")
                and alert.get("valuation_verdict")
                else ""
            )
            floor_status = alert.get("price_floor")
            floor_label = (
                f' · Suelo plan {floor_status["plan_floor_eur"]:.2f} €'
                if isinstance(floor_status, dict)
                and floor_status.get("in_plan_zone")
                and isinstance(floor_status.get("plan_floor_eur"), (int, float))
                else ""
            )
            lines.append(
                f"- {alert['name']} ({alert['ticker']}): "
                f"{daily_change:+.2f}% | {price_text}{valuation_label}{floor_label}"
            )
    for chunk in _telegram_message_chunks("\n".join(lines)):
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={"chat_id": chat_id, "text": chunk},
                timeout=(10, 20),
            )
            response.raise_for_status()
        except requests.RequestException as error:
            status = _http_status(error)
            logging.warning(
                "No se pudo enviar el aviso determinista de Telegram (%s%s).",
                type(error).__name__,
                f", HTTP {status}" if status is not None else "",
            )
            return False
    return True


find_drop_alerts = find_price_alerts
send_drop_alerts = send_price_alerts


def save_agent_state(path: Path, state: dict[str, Any]) -> None:
    temporary_path = path.with_name(f".{path.name}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path.write_text(
            json.dumps(state, ensure_ascii=False, allow_nan=False),
            encoding="utf-8",
        )
        os.replace(temporary_path, path)
    except (OSError, TypeError, ValueError) as error:
        logging.error("No se pudo guardar el estado del agente %s: %s", path, error)
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError as cleanup_error:
            logging.error(
                "No se pudo limpiar el estado temporal %s: %s",
                temporary_path,
                cleanup_error,
            )


def run_agent(
    *,
    now: datetime | None = None,
    state_path: Path | None = None,
) -> None:
    now = now or datetime.now(TIMEZONE)
    state_path = state_path or STATE_FILE
    local_date = now.astimezone(TIMEZONE).date().isoformat()
    if (
        not PORTFOLIO
        and not PORTFOLIO_PRIVATE_INPUTS["activity"]
        and not PORTFOLIO_ACTIVITY_FILE.is_file()
    ):
        raise ValueError("Configura la cartera privada antes de ejecutar el agente.")
    reports = collect_reports(report_date=now.astimezone(TIMEZONE).date())
    activity_path = PORTFOLIO_ACTIVITY_FILE
    transaction_path = os.getenv("PORTFOLIO_TRANSACTIONS_CSV")
    if transaction_path and activity_path.is_file():
        raise ValueError(
            "Usa PORTFOLIO_TRANSACTIONS_CSV o portfolio_activity.json, no ambos."
        )
    assets = PORTFOLIO
    if transaction_path:
        transactions = load_portfolio_transactions(Path(transaction_path))
        assets = portfolio_assets_from_transactions(transactions)
    elif activity_path.is_file() or PORTFOLIO_PRIVATE_INPUTS["activity"]:
        activities = load_portfolio_activity(activity_path)
        transactions = portfolio_transactions_from_activity(activities)
        if not assets:
            assets = portfolio_assets_from_transactions(transactions)
    else:
        transactions = []
    portfolio = fetch_portfolio(assets)
    enrich_reports_with_rsi14(reports)
    state = load_agent_state(state_path, local_date)
    floor_statuses = build_floor_statuses(
        reports,
        portfolio,
        now,
        last_manual_shot_quincena=state.get("last_manual_shot_quincena"),
    )
    limit_floor_manual_shots(floor_statuses)
    chart_data = collect_chart_data(
        reports,
        portfolio,
        transactions,
        risk_only=True,
    )
    risk_data = chart_data.risk_metrics
    price_alerts = find_price_alerts(
        portfolio,
        reports,
        state,
        now,
        floor_statuses=floor_statuses,
    )
    dip_candidates = buy_the_dip_candidates(
        reports,
        portfolio,
        now,
        BUY_THE_DIP_SCORE_THRESHOLD,
        floor_statuses=floor_statuses,
    )
    dip_alerts = find_dip_candidate_alerts(
        portfolio,
        reports,
        state,
        now,
        floor_statuses=floor_statuses,
    )
    floor_alerts = find_floor_alerts(
        floor_statuses,
        state,
    )
    rotation_alerts = find_rotation_alerts(
        portfolio,
        reports,
        chart_data.portfolio_calendar_returns,
        state,
        now,
    )
    sell_alerts = find_sell_alerts(
        portfolio,
        reports,
        floor_statuses,
        state,
        now,
    )
    alerts = [
        *price_alerts,
        *dip_alerts,
        *floor_alerts,
        *rotation_alerts,
        *sell_alerts,
    ]
    if alerts and send_price_alerts(alerts):
        for alert in alerts:
            if alert["category"] == "dip_candidate":
                state["dip_candidates"][alert["ticker"]] = {
                    "last_score": alert["score"],
                    "sent_at": now.astimezone(TIMEZONE).isoformat(),
                }
                continue
            if alert["category"] == "price_floor":
                state["floor_alerts_today"][alert["ticker"]] = {
                    "zone": alert["zone"],
                    "action_code": alert["action_code"],
                    "sent_at": now.astimezone(TIMEZONE).isoformat(),
                }
                if alert["action_code"] == "manual_shot":
                    state["last_manual_shot_quincena"] = alert["fortnight_key"]
                continue
            if alert["category"] == "rotation_signal":
                state["rotation_alerts"][alert["ticker"]] = {"active": True}
                continue
            if alert["category"] in {"partial_sale", "thesis_sale"}:
                state["sell_alerts"][alert["ticker"]] = {
                    "active": True,
                    "mode": alert["mode"],
                }
                continue
            state["alerts"][alert["ticker"]] = {
                "last_alerted_pct": alert["daily_change_pct"],
                "sent_at": now.astimezone(TIMEZONE).isoformat(),
                "name": alert["name"],
                "current_price_eur": alert["current_price_eur"],
                "category": alert["category"],
            }
        floor_statuses = build_floor_statuses(
            reports,
            portfolio,
            now,
            last_manual_shot_quincena=state.get("last_manual_shot_quincena"),
        )
        dip_candidates = buy_the_dip_candidates(
            reports,
            portfolio,
            now,
            BUY_THE_DIP_SCORE_THRESHOLD,
            floor_statuses=floor_statuses,
        )
    save_agent_state(state_path, state)
    analyze_portfolio(
        reports,
        portfolio,
        now_utc=now.astimezone(timezone.utc),
        send_telegram=True,
        require_market_open=True,
        deterministic_signals={
            "dip_candidates": dip_candidates,
            "price_floors": floor_statuses,
            "portfolio_risk_metrics": risk_data,
        },
    )


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    run_agent()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
