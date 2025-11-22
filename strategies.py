import logging
import pandas as pd
import numpy as np

log = logging.getLogger(__name__)

# Existing strategies (keep unchanged)
def rsi_strategy(df, params):
    closes = df['close'].values
    delta = np.diff(closes)
    gain = np.where(delta > 0, delta, 0)
    loss = np.where(delta < 0, -delta, 0)
    avg_gain = np.mean(gain[-params['period']:])
    avg_loss = np.mean(loss[-params['period']:])
    rs = avg_gain / avg_loss if avg_loss != 0 else 0
    rsi = 100 - (100 / (1 + rs)) if rs != 0 else 100
    log.info(f"RSI: {rsi:.2f}")
    return rsi < params['buy_threshold'], rsi > params['sell_threshold']

def oi_strategy(df, params):
    period = params['period']
    prev_oi = df.iloc[-period - 1]['open_interest'] if len(df) > period else 0
    curr_oi = df.iloc[-1]['open_interest']
    oi_change = 0 if prev_oi == 0 else ((curr_oi - prev_oi) / prev_oi) * 100
    log.info(f"OI Change: {oi_change:.2f}%")
    return oi_change > params['buy_threshold'], oi_change < params['sell_threshold']

def time_value_strategy(df, params, option_type, underlying_spot):
    # Keep your working time_value_strategy here (unchanged)
    pass

# ===================================================================
# NEW: OI Imbalance Strategy – Buy entire CE or PE side based on total OI
# ===================================================================
def oi_imbalance_strategy(symbol_buffers, active_base, underlying_spot, token_to_info):
    """
    Compares total OI of CE vs PE around ATM using no_itm_st & no_otm_st from symbol_config.
    Returns list of symbols to BUY.
    """
    ce_oi = 0
    pe_oi = 0
    ce_symbols = []
    pe_symbols = []

    # Get all strikes for this underlying + expiry
    strikes = []
    expiry = None
    for sym, buffer in symbol_buffers.items():
        if not buffer:
            continue
        bar = buffer[-1]
        if bar.get('base_symbol') == active_base:
            expiry = bar.get('expiry_dt')
            strike = bar.get('strike_price')
            if strike is not None:
                strikes.append((sym, strike, bar.get('option_type'), bar.get('open_interest', 0)))

    if not strikes or expiry is None:
        return [], []

    # Find ATM strike
    atm_strike = min((s for _, s, _, _ in strikes), key=lambda x: abs(x - underlying_spot))

    # Get ITM/OTM counts from symbol_config (via token_to_info)
    no_itm = 0
    no_otm = 0
    for info in token_to_info.values():
        if info.get('base_symbol') == active_base:
            no_itm = int(info.get('no_itm_st', 0))
            no_otm = int(info.get('no_otm_st', 0))
            break

    # Strike gap (NIFTY=50, others usually 25 or 100)
    strike_gap = 50 if 'NIFTY' in active_base else 25

    # Count OI in range
    for sym, strike, opt_type, oi in strikes:
        dist = strike - atm_strike
        if opt_type == 'CE' and -no_itm * strike_gap <= dist <= no_otm * strike_gap:
            ce_oi += oi
            ce_symbols.append(sym)
        elif opt_type == 'PE' and -no_otm * strike_gap <= dist <= no_itm * strike_gap:
            pe_oi += oi
            pe_symbols.append(sym)

    log.info(f"OI Imbalance [{active_base}] | CE OI: {ce_oi:,} | PE OI: {pe_oi:,} | ATM: {atm_strike}")

    if ce_oi > pe_oi:
        log.info(f"→ CE dominant → BUY {len(ce_symbols)} CE contracts")
        return ce_symbols, []
    elif pe_oi > ce_oi:
        log.info(f"→ PE dominant → BUY {len(pe_symbols)} PE contracts")
        return [], pe_symbols
    else:
        log.info("→ Balanced OI – no signal")
        return [], []