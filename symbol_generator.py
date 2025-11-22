# symbol_generator.py (Updated: "OPTION" logic removed, only "CE" and "PE" are supported)
import pandas as pd
import math
import logging
from config_loader import load_config
from shoonya_api_connector import ShoonyaAPI

log = logging.getLogger(__name__)


def format_expiry(expiry_date_str, fmt="%d%b%y"):
    """Convert Excel expiry date (e.g. 2025-11-25) to NFO format (25NOV25)."""
    try:
        expiry_date = pd.to_datetime(expiry_date_str)
        return expiry_date.strftime(fmt).upper()
    except Exception:
        return str(expiry_date_str).upper()


def generate_trading_symbols(api: ShoonyaAPI):
    """
    Fully Excel-driven symbol generator using provided API instance.
    - Reads all config values from algo_config_master.xlsx
    - Fetches live spot from Shoonya
    - Generates Option/Future/Equity symbols
    - Maps Shoonya tokens using searchscrip()
    """
    log.info("🧩 Starting symbol generation (Excel-driven + live token mapping)")

    # --- Load Excel configuration
    all_cfg = load_config()
    if all_cfg is None:
        raise FileNotFoundError("❌ Excel configuration could not be loaded.")

    project_cfg = all_cfg["project_config"]
    symbol_cfg = all_cfg["symbol_config"]

    project_cfg.columns = project_cfg.columns.str.strip().str.lower()
    symbol_cfg.columns = symbol_cfg.columns.str.strip().str.lower()

    # --- Extract feed symbol list
    feed_row = project_cfg.loc[project_cfg["parameter"].str.lower().str.strip() == "feed_symbol_key"]
    if feed_row.empty:
        raise ValueError("❌ 'feed_symbol_key' not found in project_config sheet.")
    feed_value = str(feed_row.iloc[0]["value"]).strip("[]").replace("'", "")
    feed_list = [x.strip() for x in feed_value.split(",") if x.strip()]
    log.info(f"Feed symbol keys to process: {feed_list}")

    # --- Load expiry format (optional)
    fmt_row = project_cfg.loc[project_cfg["parameter"].str.lower().str.strip() == "option_expiry_format"]
    expiry_fmt = "%d%b%y" if fmt_row.empty else str(fmt_row.iloc[0]["value"])

    # --- Filter relevant symbol config rows
    col_key = "variable_name" if "variable_name" in symbol_cfg.columns else "parameter"
    symbol_cfg[col_key] = symbol_cfg[col_key].astype(str).str.strip()
    filtered_symbols = symbol_cfg[symbol_cfg[col_key].isin(feed_list)]

    if filtered_symbols.empty:
        raise ValueError("❌ No matching entries in symbol_config for feed_symbol_key list")

    # --- Build underlying spot map from spot/equity rows
    spot_map = {}
    for _, spot_row in symbol_cfg.iterrows():
        opt_type = str(spot_row.get('option_types', '')).upper()
        if opt_type in ["SPOT", "EQUITY"]:
            base_symbol = spot_row.get('symbol', '').upper()
            token_symbol = str(int(spot_row.get('token_symbol', 0)))
            exchange = spot_row.get('underlying_exchange', 'NSE')
            spot_map[base_symbol] = (token_symbol, exchange)

    # --- Symbol generation loop
    generated_rows = []
    spot_cache = {}

    def safe_float(v, default=0.0):
        try:
            return float(v)
        except Exception:
            return default

    def safe_int(v, default=0):
        try:
            return int(float(v))
        except Exception:
            return default

    for _, row in filtered_symbols.iterrows():
        try:
            variable_name = row.get(col_key)
            base_symbol = row.get('symbol', '').upper()
            opt_type = str(row.get('option_types', '')).upper()
            underlying_exchange = row.get('underlying_exchange', 'NSE')
            token_symbol = str(row.get('token_symbol', '0')).split('.')[0]  # Remove .0
            expiry_date_str = row.get('expiry_dt')
            strike_gap = safe_float(row.get('strike_gap'))
            no_strikes = safe_int(row.get('no_strikes'))
            expiry_fmt_str = format_expiry(expiry_date_str, expiry_fmt)

            # For OPTION or FUTURE, use underlying spot from spot_map
            if opt_type in ["FUTURE", "CE", "PE"]:  # "OPTION" is removed
                if base_symbol in spot_map:
                    token_symbol, spot_exchange = spot_map[base_symbol]
                    underlying_exchange = 'NFO'  # Derivatives on NFO
                else:
                    log.warning(f"⚠️ No underlying spot config for {base_symbol} ({variable_name}). Skipping.")
                    continue
            else:
                spot_exchange = underlying_exchange

            # Fetch spot price
            spot_key = f"{spot_exchange}:{token_symbol}"
            if spot_key not in spot_cache:
                spot_data = api.get_quotes(exchange=spot_exchange, token=token_symbol)
                spot_price = safe_float(spot_data.get('lp') if spot_data else 0.0)
                if spot_price == 0.0 and spot_data:
                    log.warning(f"⚠️ Spot price 0 for {spot_key}. Full API response: {spot_data}")
                spot_cache[spot_key] = spot_price
                log.info(f"✅ Spot for {spot_key} = {spot_price}")
            spot_price = spot_cache[spot_key]

            log.info(f"Processing {variable_name} ({base_symbol}, {opt_type})")

            rows = []  # Temp list for this instrument

            # --- ###################################################### ---
            # --- MODIFIED LOGIC: Only "CE" and "PE" are supported    ---
            # --- ###################################################### ---
            if opt_type in ["CE", "PE"]:  # Main condition no longer includes "OPTION"
                if no_strikes > 0 and strike_gap > 0 and spot_price > 0:
                    atm_strike = math.floor(spot_price / strike_gap) * strike_gap
                    strikes = [atm_strike + i * strike_gap for i in range(-no_strikes, no_strikes + 1)]

                    # Determine which side to process
                    side_to_process = ''
                    if opt_type == "CE":
                        side_to_process = 'C'
                    elif opt_type == "PE":
                        side_to_process = 'P'

                    if side_to_process:  # Will be 'C' or 'P'
                        for strike in strikes:
                            # Format strike without .0 if integer
                            strike_str = str(int(strike)) if strike == int(strike) else str(strike)

                            tradingsymbol = f"{base_symbol}{expiry_fmt_str}{side_to_process}{strike_str}"
                            rows.append({
                                "variable_name": variable_name,
                                "trading_symbol": tradingsymbol,
                                "base_symbol": base_symbol,
                                "option_types": opt_type,
                                "expiry": expiry_fmt_str,
                                "strike_price": strike,
                                "exchange": underlying_exchange,
                                "spot_price": spot_price
                            })
                else:
                    log.warning(
                        f"⚠️ Invalid/missing params for options (no_strikes={no_strikes}, strike_gap={strike_gap}, spot={spot_price}) for {variable_name}; skipping.")

            # --- Futures
            elif opt_type == "FUTURE":
                tradingsymbol = f"{base_symbol}{expiry_fmt_str}F"
                rows.append({
                    "variable_name": variable_name,
                    "trading_symbol": tradingsymbol,
                    "base_symbol": base_symbol,
                    "option_types": "FUTURE",
                    "expiry": expiry_fmt_str,
                    "exchange": underlying_exchange,
                    "spot_price": spot_price
                })

            # --- Equity or Spot
            elif opt_type in ["EQUITY", "SPOT"]:
                tradingsymbol = f"{base_symbol}-EQ" if opt_type == "EQUITY" else base_symbol
                rows.append({
                    "variable_name": variable_name,
                    "trading_symbol": tradingsymbol,
                    "base_symbol": base_symbol,
                    "option_types": opt_type,
                    "expiry": None,
                    "exchange": underlying_exchange,
                    "spot_price": spot_price
                })

            else:
                # This will now skip "OPTION" as well as any other unknowns
                log.warning(f"⚠️ Unknown or unsupported option_types '{opt_type}' for {variable_name}, skipping.")
                continue

            generated_rows.extend(rows)

        except Exception as e:
            log.exception(f"Error processing {row.get('variable_name')}: {e}")

    # --- Resolve tokens using API
    resolved_rows = []
    for row in generated_rows:
        tradingsymbol = row["trading_symbol"]
        exchange = row.get("exchange", "NFO")
        try:
            token_data = api.searchscrip(exchange=exchange, searchtext=tradingsymbol)
            if token_data and "values" in token_data:
                match = next((v for v in token_data["values"] if v["tsym"] == tradingsymbol), None)
                if match:
                    row["token"] = match["token"]
                    log.info(f"Found token for {tradingsymbol}: {match['token']}")
            resolved_rows.append(row)
        except Exception as e:
            log.warning(f"⚠️ Could not resolve token for {tradingsymbol}: {e}")
            resolved_rows.append(row)

    df_out = pd.DataFrame(resolved_rows)
    log.info(f"✅ Generated {len(df_out)} total trading symbols.")
    log.info("💾 Saving generated symbols to data_sto/generated_symbols.xlsx")

    try:
        df_out.to_excel("data_sto/generated_symbols.xlsx", index=False)
    except Exception as e:
        log.warning(f"⚠️ Excel save failed: {e}")

    return df_out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    # For testing: Create API and login first
    api = ShoonyaAPI()
    if api.login():
        df = generate_trading_symbols(api)
        print("\nGenerated Trading Symbols:")
        print(df)