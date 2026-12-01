from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from daily_report import (
    load_portfolio_activity,
    portfolio_assets_from_transactions,
    portfolio_transactions_from_activity,
)


DEFAULT_ACTIVITY_PATH = Path("portfolio_activity.json")
DEFAULT_OUTPUT_PATH = Path("private_portfolio_config.json")


def export_private_config(activity_path: Path, output_path: Path) -> int:
    activities = load_portfolio_activity(activity_path.resolve())
    transactions = portfolio_transactions_from_activity(activities)
    assets = portfolio_assets_from_transactions(transactions)
    if not activities or not assets:
        raise ValueError("El archivo local no contiene una cartera activa.")

    payload = {
        "portfolio": [
            {
                "name": asset.name,
                "ticker": asset.ticker,
                "shares": asset.shares,
                "investment_eur": asset.investment_eur,
                "currency": asset.currency,
            }
            for asset in assets
        ],
        "activity": [
            {
                "date": activity.trade_date.isoformat(),
                "action": activity.action,
                "ticker": activity.ticker,
                "name": activity.name,
                "asset_class": activity.asset_class,
                "currency": activity.currency,
                "shares": activity.shares,
                "price_eur": activity.price_eur,
                "amount_eur": activity.amount_eur,
                "fee_eur": activity.fee_eur,
                "tax_eur": activity.tax_eur,
            }
            for activity in activities
        ],
    }
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )
    return len(assets)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Exporta la cartera a un archivo local ignorado por Git."
    )
    parser.add_argument("--activity", type=Path, default=DEFAULT_ACTIVITY_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    args = parser.parse_args()
    try:
        count = export_private_config(args.activity, args.output)
    except (OSError, ValueError) as error:
        print(f"No se pudo exportar la cartera privada: {error}", file=sys.stderr)
        return 2
    print(
        f"Configuración privada guardada localmente ({count} posiciones); "
        "no se ha enviado a ningún servicio."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
