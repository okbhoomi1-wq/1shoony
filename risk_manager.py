import logging
from config_loader import load_config

log = logging.getLogger(__name__)


class RiskManager:
    def __init__(self, api=None):
        self.rules = {}
        self.api = api  # Pass API to query positions

    def load_from_excel(self):
        df = load_config("risk_rules")
        if df is None:
            log.warning("⚠️ No risk rules loaded. Using defaults.")
            self.rules['conservative'] = {'max_positions': 2, 'max_loss_per_day': 5000, 'stop_loss_pct': 0.5,
                                          'trailing_sl_pct': 0.2}
            return

        # Handle multi-column: set index to 'parameter', dict of rows
        if 'parameter' in df.columns:
            df = df.set_index('parameter')
            self.rules = df.to_dict(orient='index')
            # Convert to proper types
            for profile in self.rules:
                self.rules[profile]['max_positions'] = int(self.rules[profile].get('max_positions', 2))
                self.rules[profile]['max_loss_per_day'] = float(self.rules[profile].get('max_loss_per_day', 5000))
                self.rules[profile]['stop_loss_pct'] = float(self.rules[profile].get('stop_loss_pct', 0.5))
                self.rules[profile]['trailing_sl_pct'] = float(self.rules[profile].get('trailing_sl_pct', 0.2))
        else:
            log.warning("⚠️ No 'parameter' column in risk_rules. Skipping.")
        log.info(f"✅ Loaded {len(self.rules)} risk rules from Excel.")

    def can_place_order(self, symbol, buy_sell):
        """Check if order can be placed based on rules."""
        profile = 'conservative'  # Use first profile; extend for multiples
        if not self.api:
            log.warning("⚠️ No API for position check. Assuming OK.")
            return True

        # Query open positions (using Shoonya API)
        positions = self.api.get_positions()

        # Handle None or error response
        if positions is None:
            log.warning(f"⚠️ get_positions() returned None for {symbol}. Assuming 0 open positions.")
            open_count = 0
        else:
            try:
                # Assume positions is list of dicts; if dict with 'values', extract
                if isinstance(positions, dict) and 'values' in positions:
                    pos_list = positions.get('values', [])
                else:
                    pos_list = positions if isinstance(positions, list) else []

                # Filter open positions
                open_count = len([p for p in pos_list if p.get('stat') == 'Ok' and int(p.get('openqty', 0)) > 0])
            except Exception as e:
                log.error(f"❌ Error parsing positions for {symbol}: {e}. Assuming 0.")
                open_count = 0

        if open_count >= self.rules[profile]['max_positions']:
            log.warning(f"❌ Max positions reached ({open_count}/{self.rules[profile]['max_positions']}) for {symbol}.")
            return False

        # Add daily loss check if implemented (query P&L via API)
        # For now, assume OK
        return True

    def summary(self):
        log.info("RISK CONFIGURATION:")
        for profile, rule in self.rules.items():
            log.info(f"  {profile}: {rule}")