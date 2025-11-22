import sys
import os
import time
import queue
import threading
import logging
import datetime
from pathlib import Path
from queue import Queue
import pandas as pd
import polars as pl
import numpy as np

src_path = os.path.join(os.path.dirname(__file__), "src")
sys.path.append(src_path)

from config_loader import load_config
from shoonya_api_connector import ShoonyaAPI
from symbol_generator import generate_trading_symbols
from bar_aggregator import BarAggregator
from risk_manager import RiskManager
from strategy_loader import StrategyLoader
from data_logger import ParquetDataLogger
from strategies import *

# Global enrichment map (used by OI Imbalance)
token_to_info = {}

def run_application():
    log = logging.getLogger(__name__)
    log.info("MULTI-STRATEGY PARALLEL SYSTEM STARTED")

    all_cfg = load_config()
    if not all_cfg:
        log.critical("Excel config missing!")
        return

    project_cfg = all_cfg["project_config"]

    def get_param(df, key, default):
        row = df.loc[df["parameter"] == key]
        return row.iloc[0]["value"] if not row.empty else default

    bar_interval = int(get_param(project_cfg, "bar_interval_seconds", 1))
    no_bar_batch = int(get_param(project_cfg, "no_bar_batch", 50))
    historical_bars = int(get_param(project_cfg, "historical_bars", 10))
    data_storage_path = get_param(project_cfg, "data_storage_path", "data_sto/live_feeds")

    # NEW: Multiple active strategies
    active_strategies_raw = get_param(project_cfg, "active_strategies", "momentum")
    active_strategies = [s.strip() for s in active_strategies_raw.split(",") if s.strip()]
    log.info(f"ACTIVE STRATEGIES → {', '.join(active_strategies)}")

    tick_queue = Queue(maxsize=20000)
    api = ShoonyaAPI(tick_queue=tick_queue)
    if not api.login():
        return
    log.info("API Login Success")

    symbol_df = generate_trading_symbols(api=api)
    if symbol_df.empty:
        return

    # Build token_to_info with no_itm_st / no_otm_st
    global token_to_info
    token_to_info = {}
    for _, row in symbol_df.iterrows():
        t = str(row.get('token'))
        if pd.notna(t):
            token_to_info[t] = {
                'trading_symbol': row.get('trading_symbol'),
                'base_symbol': row.get('base_symbol'),
                'expiry_dt': row.get('expiry'),
                'strike_price': row.get('strike_price'),
                'option_type': row.get('option_types'),
                'no_itm_st': int(row.get('no_itm_st', 0)),
                'no_otm_st': int(row.get('no_otm_st', 0))
            }

    if not api.start_websocket():
        return

    tokens = [f"{r['exchange']}|{int(r['token'])}" for _, r in symbol_df.iterrows() if pd.notna(r.get('token'))]
    api.subscribe_to_tokens(tokens)

    risk = RiskManager(api=api)
    risk.load_from_excel()

    strategy_loader = StrategyLoader()
    strategy_loader.load_from_excel()

    bar_queue = Queue(maxsize=5000)
    save_queue = Queue(maxsize=10000)

    live_dir = Path(data_storage_path) / f"LiveFeed-{datetime.datetime.now():%Y-%m-%d}"
    live_dir.mkdir(parents=True, exist_ok=True)

    aggregator = BarAggregator(tick_queue, bar_queue, bar_interval_seconds=bar_interval,
                               enrichment_map=token_to_info, api=api)
    threading.Thread(target=aggregator.run, daemon=True).start()

    data_logger = ParquetDataLogger(save_queue, save_path=live_dir, batch_size=no_bar_batch)
    threading.Thread(target=data_logger.run, daemon=True).start()

    symbol_buffers = {row['trading_symbol']: [] for _, row in symbol_df.iterrows()}
    if historical_bars > 0:
        for _, row in symbol_df.iterrows():
            sym = row['trading_symbol']
            path = live_dir / f"{sym}.parquet"
            if path.exists():
                df = pl.read_parquet(path).sort("ts_epoch").tail(historical_bars)
                symbol_buffers[sym].extend(df.to_dicts())

    # ===================================================================
    # MULTI-STRATEGY PARALLEL EXECUTION
    # ===================================================================
    def strategy_worker(strategy_name):
        params = strategy_loader.strategies.get(strategy_name, {})
        log.info(f"Strategy Thread STARTED → {strategy_name.upper()}")
        while True:
            try:
                bar = bar_queue.get(timeout=5)
                symbol = bar.get('trading_symbol')
                symbol_buffers[symbol].append(bar)

                # Keep buffer clean
                if len(symbol_buffers[symbol]) > 500:
                    symbol_buffers[symbol] = symbol_buffers[symbol][-500:]

                df = pd.DataFrame(symbol_buffers[symbol])
                option_type = df.iloc[-1].get('option_type', '')

                buy, sell = False, False

                if strategy_name == 'momentum':
                    buy, sell = rsi_strategy(df, params)
                elif strategy_name == 'time_value_strategy':
                    base = df.iloc[-1].get('base_symbol')
                    underlying_spot = symbol_buffers.get(base, [{}])[-1].get('close', 0)
                    if underlying_spot:
                        buy, sell = time_value_strategy(df, params, option_type, underlying_spot)
                elif strategy_name == 'oi_imbalance_strategy':
                    base = bar.get('base_symbol')
                    if base in ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'ITC']:
                        spot = bar.get('close', 0)
                        if spot:
                            buy_symbols, _ = oi_imbalance_strategy(symbol_buffers, token_to_info, base, spot)
                            for s in buy_symbols:
                                if risk.can_place_order(s, 'B'):
                                    log.info(f"[OI_IMBALANCE] BUY → {s}")
                                    api.place_order('B', s, quantity=1)

                # Execute signals
                if buy and risk.can_place_order(symbol, 'B'):
                    log.info(f"[{strategy_name.upper()}] BUY → {symbol}")
                    api.place_order('B', symbol, quantity=1)
                if sell and risk.can_place_order(symbol, 'S'):
                    log.info(f"[{strategy_name.upper()}] SELL → {symbol}")
                    api.place_order('S', symbol, quantity=1)

                save_queue.put(bar)
            except queue.Empty:
                continue
            except Exception as e:
                log.error(f"[{strategy_name}] Error: {e}")

    # Launch one thread per active strategy
    for strat in active_strategies:
        t = threading.Thread(target=strategy_worker, args=(strat,), daemon=True)
        t.start()
        time.sleep(0.1)  # tiny delay to avoid race

    log.info("ALL STRATEGIES RUNNING IN PARALLEL")
    log.info("Press Ctrl+C to stop")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("Shutting down...")
        aggregator.stop()
        data_logger.stop()
        log.info("Goodbye!")

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    run_application()