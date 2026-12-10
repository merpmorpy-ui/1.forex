import argparse
import time

from sqlalchemy import text

from app.database import get_engine
from app.data_sources.forex.biquote import BIQUOTE_INTERVALS, BiquoteApiError, BiquoteProvider


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Import public live forex candles from biquote; no account or API key is required."
    )
    parser.add_argument("--timeframe", choices=sorted(BIQUOTE_INTERVALS), default="H1")
    parser.add_argument("--count", type=int, default=100, help="Initial candles per enabled pair (maximum 1000).")
    parser.add_argument("--watch", action="store_true", help="Keep polling candle updates until Ctrl+C.")
    parser.add_argument("--interval-seconds", type=float, default=60, help="Polling interval when --watch is enabled (minimum 10).")
    args = parser.parse_args()
    if not 1 <= args.count <= 1000:
        parser.error("--count must be between 1 and 1000")
    if args.interval_seconds < 10:
        parser.error("--interval-seconds must be at least 10")

    engine = get_engine()
    with engine.begin() as connection:
        connection.execute(
            text("""INSERT INTO data_sources (source_name, source_type)
                   VALUES ('biquote_public', 'forex_api')
                   ON CONFLICT (source_name) DO NOTHING""")
        )
        source_id = connection.execute(
            text("SELECT source_id FROM data_sources WHERE source_name = 'biquote_public'")
        ).scalar_one()
        pairs = connection.execute(
            text("SELECT pair_id, symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")
        ).mappings().all()

    if not pairs:
        raise SystemExit("No enabled currency pairs are configured in PostgreSQL.")

    def import_cycle(provider: BiquoteProvider, count: int) -> tuple[int, int, int]:
        inserted_total = 0
        duplicate_total = 0
        failures = 0
        for pair in pairs:
            try:
                candles = provider.fetch_candles(pair["symbol"], args.timeframe, count)
            except BiquoteApiError as exc:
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
                inserted = result.rowcount or 0
            else:
                inserted = 0
            inserted_total += inserted
            duplicate_total += len(records) - inserted
            print(f"{pair['symbol']}: received {len(records)} completed candles; stored {inserted} new rows.")
        return inserted_total, duplicate_total, failures

    try:
        with BiquoteProvider() as provider:
            count = args.count
            while True:
                cycle_started = time.monotonic()
                inserted, duplicates, failures = import_cycle(provider, count)
                print(f"biquote cycle: {inserted} inserted, {duplicates} duplicates skipped.")
                if not args.watch:
                    return 1 if failures == len(pairs) else 0
                count = min(args.count, 2)
                time.sleep(max(0.0, args.interval_seconds - (time.monotonic() - cycle_started)))
    except KeyboardInterrupt:
        print("biquote candle polling stopped.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
