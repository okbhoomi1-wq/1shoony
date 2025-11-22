import os
import sys
import pandas as pd


def validate_headers(df: pd.DataFrame, sheet_name: str):
    """
    Validate and auto-correct missing columns for each Excel sheet type.
    """

    # Define required columns for each known sheet
    expected_columns = {
        "project_config": ["parameter", "value"],
        "credentials": ["parameter", "value"],
        "strategy_config": ["parameter", "indicator", "period", "buy_threshold", "sell_threshold", "timeframe"],
        "risk_rules": ["parameter", "max_positions", "max_loss_per_day", "stop_loss_pct", "trailing_sl_pct"],
        "symbol_config": ["variable_name", "symbol", "underlying_exchange", "option_types", "token_symbol",
                          "nfo_base_symbol", "no_strikes", "Expiry_dt", "Strike_gap"],

        # This is the line that validates your sheet
        "tick_fields": ["Shoonya Parameter", "Label (Final Column)", "Include", "Full Name (Remarks)"],

        "NSE_symbols": ["symbol", "token", "exchange"],
        "NFO_symbols": ["symbol", "token", "exchange"],
        "BSE_symbols": ["symbol", "token", "exchange"],
    }

    # Determine which set to use
    required_columns = expected_columns.get(sheet_name, ["parameter", "value"])

    # Detect missing columns
    missing = [col for col in required_columns if col not in df.columns]
    if missing:
        print(f"⚠️ WARNING: Sheet '{sheet_name}' missing columns: {missing}")
        for col in missing:
            df[col] = None
    else:
        print(f"✅ Sheet '{sheet_name}' validated successfully.")

    return df


def load_config(sheet_name=None):
    """
    Loads configuration settings directly from Excel (.xlsx) file.
    """
    try:
        # ✅ Locate the Excel config dynamically
        current_dir = os.path.dirname(os.path.abspath(__file__))

        search_path = current_dir
        excel_path = None
        for _ in range(6):  # search up to 6 directory levels
            possible_path = os.path.join(search_path, "algo_config_master.xlsx")
            if os.path.exists(possible_path):
                excel_path = possible_path
                break
            search_path = os.path.dirname(search_path)

        if not excel_path:
            raise FileNotFoundError("❌ algo_config_master.xlsx not found in any parent 'config' folder.")

        print(f"🔍 Using Excel configuration at: {excel_path}")

        # ✅ Load a specific sheet
        if sheet_name:
            df = pd.read_excel(excel_path, sheet_name=sheet_name)

            # --- ✅ THIS IS THE FIX ---
            # Strip whitespace from headers to prevent errors
            df.columns = df.columns.str.strip()
            # --- END OF FIX ---

            df = validate_headers(df, sheet_name)
            print(f"✅ Loaded Excel sheet '{sheet_name}' successfully.")
            return df

        # ✅ Load and validate all sheets
        xls = pd.ExcelFile(excel_path)
        config_dict = {}
        for sheet in xls.sheet_names:
            df = pd.read_excel(excel_path, sheet_name=sheet)

            # --- ✅ THIS IS THE FIX (applied again) ---
            # Strip whitespace from headers to prevent errors
            df.columns = df.columns.str.strip()
            # --- END OF FIX ---

            df = validate_headers(df, sheet)
            config_dict[sheet] = df

        print(f"✅ Loaded all Excel sheets: {list(config_dict.keys())}")
        return config_dict

    except Exception as e:
        print(f"⚠️ ERROR loading Excel configuration: {e}", file=sys.stderr)
        return None