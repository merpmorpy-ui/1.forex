import argparse
import time

from sqlalchemy import text

from app.database import get_engine
from app.data_sources.forex.oanda_practice import (
    OANDA_GRANULARITY,
    OandaApiError,
    OandaProvider,
    get_oanda_environment,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Import midpoint forex candles from OANDA practice or live pricing.")
    parser.add_argument("--timeframe", choices=sorted(OANDA_GRANULARITY), default="H1")
    parser.add_argument("--count", type=int, default=500, help="Candles per enabled pair (maximum 5000).")
    parser.add_argument("--watch", action="store_true", help="Keep polling for candle updates until Ctrl+C.")
    parser.add_argument("--interval-seconds", type=float, default=60, help="Polling interval when --watch is enabled (minimum 10).")
    args = parser.parse_args()
    if not 1 <= args.count <= 5000:
        parser.error("--count must be between 1 and 5000")
    if args.interval_seconds < 10:
        parser.error("--interval-seconds must be at least 10")

    try:
        environment = get_oanda_environment()
        provider_context = OandaProvider()
    except OandaApiError as exc:
        raise SystemExit(str(exc)) from exc

    engine = get_engine()
    source_name = f"oanda_{environment}"
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO data_sources (source_name, source_type)
                   VALUES (:source_name, 'forex_api')
                   ON CONFLICT (source_name) DO NOTHING"""
            ), {"source_name": source_name}
        )
        source_id = connection.execute(
            text("SELECT source_id FROM data_sources WHERE source_name = :source_name"),
            {"source_name": source_name},
        ).scalar_one()
        pairs = connection.execute(
            text("SELECT pair_id, symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")
        ).mappings().all()

    if not pairs:
        raise SystemExit("No enabled currency pairs are configured in PostgreSQL.")

    def import_cycle(count: int) -> tuple[int, int, int, int]:
        inserted_total = 0
        duplicate_total = 0
        incomplete_total = 0
        failures = 0
        for pair in pairs:
            try:
                candles = provider_context.fetch_candles(pair["symbol"], args.timeframe, count)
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
        return inserted_total, duplicate_total, incomplete_total, failures

    try:
        with provider_context:
            count = args.count
            while True:
                cycle_started = time.monotonic()
                inserted, duplicates, incomplete, failures = import_cycle(count)
                print(
                    f"Done: {inserted} inserted, {duplicates} duplicates skipped, "
                    f"{incomplete} still-forming candles retained as non-final."
                )
                if not args.watch:
                    return 1 if failures == len(pairs) else 0
                count = min(args.count, 2)
                time.sleep(max(0.0, args.interval_seconds - (time.monotonic() - cycle_started)))
    except KeyboardInterrupt:
        print("OANDA candle polling stopped.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
