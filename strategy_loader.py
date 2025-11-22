import logging
import pandas as pd
from config_loader import load_config

log = logging.getLogger(__name__)

class StrategyLoader:
    def __init__(self):
        self.strategies = {}

    def load_from_excel(self):
        df = load_config("strategy_config")
        if df is None:
            log.warning("⚠️ No strategy config loaded. Using default 'momentum'.")
            self.strategies['momentum'] = {'indicator': 'RSI', 'period': 14, 'buy_threshold': 30.0, 'sell_threshold': 70.0, 'timeframe': '5min'}
            return

        if df.empty:
            log.warning("⚠️ Empty strategy_config sheet. Using default 'momentum'.")
            self.strategies['momentum'] = {'indicator': 'RSI', 'period': 14, 'buy_threshold': 30.0, 'sell_threshold': 70.0, 'timeframe': '5min'}
            return

        # Loop over rows to load multiple strategies
        for _, row in df.iterrows():
            strategy_name = row.get('parameter')
            if pd.isna(strategy_name) or not strategy_name.strip():
                continue  # Skip empty or invalid rows
            self.strategies[strategy_name] = {
                'indicator': row.get('indicator', 'RSI'),
                'period': int(row.get('period', 14)) if not pd.isna(row.get('period')) else 14,
                'buy_threshold': float(row.get('buy_threshold', 30)) if not pd.isna(row.get('buy_threshold')) else 30,
                'sell_threshold': float(row.get('sell_threshold', 70)) if not pd.isna(row.get('sell_threshold')) else 70,
                'timeframe': row.get('timeframe', '5min')
            }
        log.info(f"✅ Loaded {len(self.strategies)} strategies from Excel.")

    def summary(self):
        for name, params in self.strategies.items():
            log.info(f"📊 STRATEGY: {name}")
            for key, val in params.items():
                log.info(f"  {key} : {val}")