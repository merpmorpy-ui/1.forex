import argparse
import os

from sqlalchemy import text

from app.database import get_engine
from app.data_sources.forex.oanda_practice import OANDA_GRANULARITY, OandaApiError, OandaPracticeProvider


def main() -> int:
    parser = argparse.ArgumentParser(description="Import completed forex candles from an OANDA practice account.")
    parser.add_argument("--timeframe", choices=sorted(OANDA_GRANULARITY), default="H1")
    parser.add_argument("--count", type=int, default=500, help="Candles per enabled pair (maximum 5000).")
    args = parser.parse_args()
    if not 1 <= args.count <= 5000:
        parser.error("--count must be between 1 and 5000")
    if not os.getenv("OANDA_PRACTICE_TOKEN"):
        raise SystemExit("Set OANDA_PRACTICE_TOKEN in backend/.env first.")

    engine = get_engine()
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO data_sources (source_name, source_type)
                   VALUES ('oanda_practice', 'forex_api')
                   ON CONFLICT (source_name) DO NOTHING"""
            )
        )
        source_id = connection.execute(
            text("SELECT source_id FROM data_sources WHERE source_name = 'oanda_practice'")
        ).scalar_one()
        pairs = connection.execute(
            text("SELECT pair_id, symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")
        ).mappings().all()

    if not pairs:
        raise SystemExit("No enabled currency pairs are configured in PostgreSQL.")

    inserted_total = 0
    duplicate_total = 0
    incomplete_total = 0
    failures = 0
    with OandaPracticeProvider() as provider:
        for pair in pairs:
            try:
                candles = provider.fetch_candles(pair["symbol"], args.timeframe, args.count)
            except OandaApiError as exc:
                print(f"{pair['symbol']}: {exc}")
                failures += 1
                continue

            records = [
                {
                    "pair_id": pair["pair_id"], "source_id": source_id,
                    "candle_time": candle.timestamp, "timeframe": candle.timeframe,
                    "open": candle.open, "high": candle.high, "low": candle.low,
                    "close": candle.close, "is_final": candle.is_final,
                }
                for candle in candles
            ]
            if records:
                with engine.begin() as connection:
                    result = connection.execute(
                        text(
                            """INSERT INTO market_data
                               (pair_id, source_id, candle_time, timeframe, open, high, low, close, is_final)
                               VALUES (:pair_id, :source_id, :candle_time, :timeframe, :open, :high, :low, :close, :is_final)
                               ON CONFLICT (pair_id, source_id, timeframe, candle_time) DO NOTHING"""
                        ),
                        records,
                    )
                imported = result.rowcount or 0
            else:
                imported = 0
            inserted_total += imported
            duplicate_total += len(records) - imported
            incomplete_total += sum(not candle.is_final for candle in candles)
            print(f"{pair['symbol']}: received {len(candles)} candles; stored {imported} new rows.")

    print(
        f"Done: {inserted_total} inserted, {duplicate_total} duplicates skipped, "
        f"{incomplete_total} still-forming candles retained as non-final."
    )
    return 1 if failures == len(pairs) else 0


if __name__ == "__main__":
    raise SystemExit(main())
