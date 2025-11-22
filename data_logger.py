# data_logger.py (Complete updated file)
import logging
import queue
import threading
import time
import polars as pl
from pathlib import Path
from queue import Queue

# ✅ NEW IMPORT
from config_loader import load_config

# Set up logging for this module
log = logging.getLogger(__name__)


class ParquetDataLogger:
    """
    Consumes 1-second bars from a queue and saves them to Parquet files
    in batches. Column order is dynamically controlled by 'tick_fields' sheet.
    Now saves to per-symbol Parquet files with appending.
    """

    def __init__(self, save_queue: Queue, save_path: Path, batch_size: int = 1000):
        """
        Initializes the data logger.

        Args:
            save_queue: The queue to GET 1-second bars FROM.
            save_path: The directory path where Parquet files will be saved (now per-symbol).
            batch_size: How many bars to collect before writing to disk (per symbol).
        """
        self.save_queue = save_queue
        self.save_dir = save_path
        self.batch_size = batch_size
        self.symbol_batches = {}  # dict[symbol] = list of bar_records
        self._stop_event = threading.Event()
        self.last_flush = time.time()  # For time-based partial flushes

        # --- ✅ DYNAMIC COLUMN LOADING ---
        try:
            # 1. Load your 'tick_fields' sheet
            df = load_config("tick_fields")

            # 2. Filter for rows where 'Include' is TRUE
            df['Include'] = df['Include'].astype(str).str.lower().isin(['true', '1', 'yes'])
            included_df = df[df['Include'] == True]

            # 3. Get the list of final columns. THIS LIST PRESERVES YOUR SORTED ORDER.
            self.final_columns = list(included_df['Label (Final Column)'])

            # 4. Map the bar_data keys (from aggregator) to the final column names
            # This is needed because 'ts' from bar becomes 'ts_epoch', etc.
            # UPDATED: Removed 'open', 'high', 'low', 'volume' to prevent null columns
            self.bar_data_map = {
                'token': 'token',
                'ts_human': 'ts_human',
                'base_symbol': 'base_symbol',
                'expiry_dt': 'expiry_dt',
                'strike_price': 'strike_price',
                'option_type': 'option_type',
                'open': 'open',  # Added to fix error
                'high': 'high',  # Added for completeness (add to Excel if needed)
                'low': 'low',    # Added for completeness
                'close': 'close',
                'open_interest': 'open_interest',
                'day_volume': 'day_volume',
                'bid_price': 'bid_price',
                'ask_price': 'ask_price',
                'bid_quantity': 'bid_quantity',
                'ask_quantity': 'ask_quantity',
                'trading_symbol': 'trading_symbol',
                'instrument_type': 'instrument_type',
                'ts': 'ts_epoch',  # <-- Key rename
                'tick_count': 'tick_count',
                'last_tick_time': 'last_tick_time'
            }
            log.info(
                f"ParquetDataLogger initialized. Will save {len(self.final_columns)} columns in your specified order (per-symbol appending).")
            log.debug(f"Columns: {self.final_columns}")

        except Exception as e:
            log.error(f"FATAL: Could not load 'tick_fields'. Error: {e}")
            # Failsafe in case Excel is missing
            self.final_columns = ['token', 'ts_epoch', 'close']
            self.bar_data_map = {'token': 'token', 'ts': 'ts_epoch', 'close': 'close'}
        # --- END DYNAMIC COLUMN LOADING ---

    def _flush_symbol(self, symbol: str):
        """Appends the current batch for a symbol to its Parquet file."""
        if symbol not in self.symbol_batches or not self.symbol_batches[symbol]:
            return

        try:
            batch = self.symbol_batches[symbol]
            df = pl.DataFrame(batch)

            # ✅ NEW: Add any missing columns from final_columns as null (robustness fix)
            missing_cols = [col for col in self.final_columns if col not in df.columns]
            for col in missing_cols:
                df = df.with_columns(pl.lit(None).alias(col))

            # Now select safely (all columns present, some may be null)
            df = df.select(self.final_columns)

            path = self.save_dir / f"{symbol}.parquet"
            if path.exists():
                existing = pl.read_parquet(path)
                combined = pl.concat([existing, df], how="vertical")
            else:
                combined = df

            combined.write_parquet(path)
            log.debug(f"Appended {len(batch)} bars to {path}")
            self.symbol_batches[symbol] = []
        except Exception as e:
            log.error(f"Error appending batch for {symbol}: {e}")

    def run(self):
        """The main loop for the data logger thread."""
        log.info("Data logger thread started. Consuming bars for saving...")

        while not self._stop_event.is_set():
            try:
                # bar_data contains keys like 'close', 'ts', 'token'
                bar_data = self.save_queue.get(block=True, timeout=1.0)

                symbol = bar_data.get('trading_symbol')
                if not symbol:
                    log.debug(f"Skipping bar without trading_symbol: {bar_data}")
                    continue

                if symbol not in self.symbol_batches:
                    self.symbol_batches[symbol] = []

                # --- ✅ DYNAMIC ROW CREATION ---
                bar_record = {}
                # Loop through the map: {'ts': 'ts_epoch', 'close': 'close'}
                for bar_key, final_label in self.bar_data_map.items():
                    # Only add columns that are in our 'Include' list
                    if final_label in self.final_columns:
                        # Get the value (e.g., bar_data.get('ts'))
                        # and save it as the label (e.g., bar_record['ts_epoch'] = ...)
                        bar_record[final_label] = bar_data.get(bar_key)

                # --- ENRICHMENT FIELDS ---
                # This is where you would add 'ts_human', 'base_symbol', etc.
                # Example:
                # if 'ts_human' in self.final_columns and 'ts_epoch' in bar_record:
                #    bar_record['ts_human'] = datetime.fromtimestamp(bar_record['ts_epoch']).strftime('%Y-%m-%d %H:%M:%S')

                self.symbol_batches[symbol].append(bar_record)
                # --- END DYNAMIC ROW CREATION ---

                if len(self.symbol_batches[symbol]) >= self.batch_size:
                    self._flush_symbol(symbol)
                    self.last_flush = time.time()

                self.save_queue.task_done()

            except queue.Empty:
                now = time.time()
                if now - self.last_flush > 60:  # Flush partial batches every 60s
                    for symbol in list(self.symbol_batches.keys()):
                        self._flush_symbol(symbol)
                    self.last_flush = now
                continue
            except Exception as e:
                log.error(f"Error in logger run loop: {e}")

        # --- Shutdown sequence ---
        log.info("Data logger stop signal received. Flushing remaining bars...")
        for symbol in list(self.symbol_batches.keys()):
            self._flush_symbol(symbol)
        log.info(f"Data logger stopped. Final data saved to {self.save_dir}")

    def stop(self):
        """Signals the logger thread to stop."""
        self._stop_event.set()