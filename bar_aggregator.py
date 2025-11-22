import logging
import queue
import threading
from queue import Queue
import time
import datetime

# NEW import
from config_loader import load_config

log = logging.getLogger(__name__)


def get_bar_settings():
    """
    Load bar interval and batch size from Excel project_config sheet.
    """
    cfg = load_config("project_config")
    if cfg is None:
        log.warning("⚠️ Could not load Excel config. Using default settings.")
        return 1, 50

    # Excel has columns: parameter | value
    def get_value(param_name, default):
        row = cfg.loc[cfg["parameter"] == param_name]
        if not row.empty:
            return int(row.iloc[0]["value"])
        log.warning(f"⚠️ Parameter '{param_name}' not found in project_config. Using default={default}")
        return default

    bar_interval = get_value("bar_interval_seconds", 1)
    no_bar_batch = get_value("no_bar_batch", 50)
    log.info(f"✅ Loaded bar settings: interval={bar_interval}s, batch={no_bar_batch}")
    return bar_interval, no_bar_batch


class BarAggregator:
    """
    Consumes raw ticks from one queue and produces OHLC bars
    at a specified interval (e.g., 1-second, 60-second).
    Runs in its own thread.
    """

    def __init__(self, tick_queue: Queue, bar_queue: Queue, bar_interval_seconds: int = 1, enrichment_map: dict = None,
                 api=None):
        """
        Initializes the aggregator.
        """
        self.tick_queue = tick_queue
        self.bar_queue = bar_queue
        self.bar_interval_seconds = bar_interval_seconds
        self.instrument_bars = {}  # Holds the "in-progress" bar for each token
        self.last_snapshots = {}  # Per-token last known snapshot fields (OI, day_volume, etc.)
        self.last_bar_time = {}  # Track last flushed bar time per token for gap filling
        self._stop_event = threading.Event()
        self.enrichment_map = enrichment_map or {}
        self.api = api
        self.last_tick_time = time.time() - 20
        self.reconnect_backoff = 5
        log.info(f"BarAggregator initialized. Bar Interval: {self.bar_interval_seconds}s. Waiting for raw ticks...")
        log.info(f"BarAggregator initialized with {len(self.enrichment_map)} enrichment mappings.")

    def _enrich_bar(self, bar, token):
        """Helper to enrich bar and add ts_human."""
        token_str = str(token)
        if token_str in self.enrichment_map:
            bar.update(self.enrichment_map[token_str])  # Merge dict
        if 'ts' in bar:
            bar['ts_human'] = datetime.datetime.fromtimestamp(bar['ts']).strftime('%Y-%m-%d %H:%M:%S')

    def _process_tick(self, tick_data: dict):
        """
        Processes a single raw tick to build/update a bar.
        This is the core logic of the aggregator.
        """
        self.last_tick_time = time.time()  # Update on every valid tick
        try:
            # 1. CAPTURE RENAMED FIELDS
            token = tick_data.get('token')

            price_str = tick_data.get('close')
            feed_time_sec_str = tick_data.get('last_tick_time')

            oi_str = tick_data.get('open_interest')
            bp_str = tick_data.get('bid_price')
            sp_str = tick_data.get('ask_price')
            bq_str = tick_data.get('bid_quantity')
            sq_str = tick_data.get('ask_quantity')
            v_str = tick_data.get('day_volume')

            # Data Validation
            if not token or not price_str:
                log.debug(f"Skipping invalid tick: {tick_data}")
                return
            feed_time_sec = int(feed_time_sec_str) if feed_time_sec_str else int(time.time())

            price = float(price_str)

            # 2. CONVERT NEW FIELDS
            def safe_int(val, default=0):
                try:
                    return int(val) if val is not None else default
                except ValueError:
                    return default

            def safe_float(val, default=0.0):
                try:
                    return float(val) if val is not None else default
                except ValueError:
                    return default

            bp = safe_float(bp_str)
            sp = safe_float(sp_str)
            bq = safe_int(bq_str)
            sq = safe_int(sq_str)

            # NEW: Get last known snapshots or use tick's if present
            last_snapshot = self.last_snapshots.get(token, {})
            oi = safe_int(oi_str, last_snapshot.get('open_interest', 0))
            day_volume = safe_int(v_str, last_snapshot.get('day_volume', 0))

            # 3. DETERMINE BAR START TIME
            bar_start_time = feed_time_sec - (feed_time_sec % self.bar_interval_seconds)

            # 4. INITIALIZE NEW BAR IF NEEDED
            if token not in self.instrument_bars:
                self.instrument_bars[token] = {
                    'ts': bar_start_time,
                    'token': token,
                    'open': price,
                    'high': price,
                    'low': price,
                    'close': price,
                    'last_tick_time': feed_time_sec,
                    'tick_count': 1,
                    'open_interest': oi,
                    'bid_price': bp,
                    'ask_price': sp,
                    'bid_quantity': bq,
                    'ask_quantity': sq,
                    'day_volume': day_volume
                }
                self.last_bar_time[token] = bar_start_time
            else:
                current_bar = self.instrument_bars[token]
                if bar_start_time > current_bar['ts']:
                    # Flush the completed bar
                    self._enrich_bar(current_bar, token)
                    log.debug(f"Flushing bar for {token} @ {current_bar['ts']}")
                    self.bar_queue.put(current_bar.copy())

                    # Start new bar
                    current_bar['ts'] = bar_start_time
                    current_bar['open'] = price
                    current_bar['high'] = price
                    current_bar['low'] = price
                    current_bar['close'] = price
                    current_bar['last_tick_time'] = feed_time_sec
                    current_bar['tick_count'] = 1
                    self.last_bar_time[token] = bar_start_time
                else:
                    # Update existing bar
                    current_bar['close'] = price
                    current_bar['high'] = max(current_bar.get('high', price), price)
                    current_bar['low'] = min(current_bar.get('low', price), price)
                    current_bar['last_tick_time'] = feed_time_sec
                    current_bar['tick_count'] += 1

                # Always update snapshots (from last tick)
                current_bar['open_interest'] = oi
                current_bar['bid_price'] = bp
                current_bar['ask_price'] = sp
                current_bar['bid_quantity'] = bq
                current_bar['ask_quantity'] = sq
                current_bar['day_volume'] = day_volume

            # NEW: Update last snapshot for future use
            self.last_snapshots[token] = {
                'open_interest': oi,
                'bid_price': bp,
                'ask_price': sp,
                'bid_quantity': bq,
                'ask_quantity': sq,
                'day_volume': day_volume
            }

        except Exception:
            log.exception(f"Unexpected error in _process_tick:")

    def _flush_stale_bars(self, current_epoch_time: int):
        """
        Flushes bars that haven't received a tick in a while and creates carry-over bars for missed intervals.
        This ensures bars are produced every interval, forward-filling last known values (e.g., OI, price).
        """
        for token, bar in list(self.instrument_bars.items()):
            last_time = self.last_bar_time.get(token, bar['ts'] - self.bar_interval_seconds)
            next_expected = last_time + self.bar_interval_seconds
            last_snapshot = self.last_snapshots.get(token, {})
            while next_expected <= current_epoch_time:
                if next_expected < bar['ts']:
                    # Fill historical gap
                    close_val = bar.get('close', 0.0)
                    gap_bar = {
                        'ts': next_expected,
                        'token': token,
                        'open': close_val,  # Carry previous close as open for gap
                        'high': close_val,
                        'low': close_val,
                        'close': close_val,
                        'last_tick_time': bar.get('last_tick_time', next_expected),
                        'tick_count': 0,
                        'open_interest': max(last_snapshot.get('open_interest', bar.get('open_interest', 0)),
                                             bar.get('open_interest', 0)),
                        'bid_price': last_snapshot.get('bid_price', bar.get('bid_price', 0.0)),
                        'ask_price': last_snapshot.get('ask_price', bar.get('ask_price', 0.0)),
                        'bid_quantity': last_snapshot.get('bid_quantity', bar.get('bid_quantity', 0)),
                        'ask_quantity': last_snapshot.get('ask_quantity', bar.get('ask_quantity', 0)),
                        'day_volume': max(last_snapshot.get('day_volume', bar.get('day_volume', 0)),
                                          bar.get('day_volume', 0))
                    }
                    self._enrich_bar(gap_bar, token)
                    log.debug(f"Filling historical gap bar for {token} @ {next_expected}")
                    self.bar_queue.put(gap_bar)
                elif next_expected == bar['ts']:
                    # Flush current if stale
                    self._enrich_bar(bar, token)
                    log.debug(f"Flushing stale bar for {token} @ {bar['ts']}")
                    self.bar_queue.put(bar.copy())

                    # Create next carry-over in-place
                    next_ts = next_expected + self.bar_interval_seconds
                    close_val = bar['close']
                    bar['ts'] = next_ts
                    bar['open'] = close_val  # Carry close as new open
                    bar['high'] = close_val
                    bar['low'] = close_val
                    bar['close'] = close_val
                    bar['tick_count'] = 0
                    # Carry and max snapshots
                    bar['open_interest'] = max(last_snapshot.get('open_interest', bar['open_interest']),
                                               bar['open_interest'])
                    bar['day_volume'] = max(last_snapshot.get('day_volume', bar['day_volume']), bar['day_volume'])
                    # Bids/asks carry as-is
                    self._enrich_bar(bar, token)

                self.last_bar_time[token] = next_expected
                next_expected += self.bar_interval_seconds

    def run(self):
        """The main loop for the aggregator thread."""
        log.info("Aggregator thread started. Consuming ticks...")
        last_reconnect_attempt = 0  # Track to avoid spam

        while not self._stop_event.is_set():
            try:
                tick_data = self.tick_queue.get(block=True, timeout=0.5)  # Reduce timeout for faster flushes
                self._process_tick(tick_data)
                self.tick_queue.task_done()

            except queue.Empty:
                now = time.time()

                # Health check before flushing
                if self.api and not self.api.is_healthy():
                    log.warning("WebSocket unhealthy (closed or no messages recently). Skipping flush.")
                elif now - self.last_tick_time > 15:
                    log.warning("No fresh ticks for 15+ seconds. System may be disconnected.")
                    if self.api and now - last_reconnect_attempt > self.reconnect_backoff:
                        if self.api.reconnect():
                            last_reconnect_attempt = now
                            self.last_tick_time = now  # Reset after success
                        else:
                            time.sleep(self.reconnect_backoff)  # Backoff on failure
                else:
                    # Only flush if healthy
                    self._flush_stale_bars(current_epoch_time=int(now))

                continue
            except Exception as e:
                log.exception("Error in aggregator run loop:")
                time.sleep(1)

        # On stop, flush all remaining bars
        log.info("Aggregator stop signal received. Flushing remaining bars...")
        for bar in self.instrument_bars.values():
            self._enrich_bar(bar, bar['token'])  # Ensure final enrichment
            self.bar_queue.put(bar)
        self.instrument_bars.clear()
        log.info("Aggregator thread stopped.")

    def stop(self):
        """Signals the aggregator thread to stop."""
        self._stop_event.set()