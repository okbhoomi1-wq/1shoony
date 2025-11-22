import logging
import sys
import threading
import time
import json
import queue
import websocket
import pyotp
from queue import Queue
from NorenRestApiPy.NorenApi import NorenApi

# ✅ Import Excel-based loader
from config_loader import load_config

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

log = logging.getLogger(__name__)  # ADD THIS LINE FOR GLOBAL LOG

class ShoonyaAPI(NorenApi):
    """Wrapper class for the Shoonya API, managing REST and WebSocket."""

    def __init__(self, tick_queue: Queue = None):
        self._real_host = 'https://api.shoonya.com/NorenWClientTP/'
        self._real_ws = 'wss://api.shoonya.com/NorenWSTP/'
        super().__init__(host=self._real_host, websocket=self._real_ws)
        self.host = self._real_host
        self.websocket_url = self._real_ws
        self.api_key = ""
        self.access_token = None
        self.username = ""
        self.websocket_opened = False
        self.ws_started_event = threading.Event()
        self.wsapp = None
        self.ws_thread = None
        self.tick_queue = tick_queue
        self.last_message_time = time.time()  # NEW: Track last WebSocket message

        # --- NEW CODE: Load the Shoonya-to-Label mapping ---
        self.tick_key_map = self._load_tick_fields_map()
        if self.tick_key_map:
            print(f"  [Filter] Tick renaming enabled. Keeping {len(self.tick_key_map)} fields.")
        else:
            print("  [Filter] Tick filtering disabled. Keeping all fields.")
        # --- END NEW CODE ---

        print("✅ ShoonyaAPI connector initialized.")
        if self.tick_queue:
            print("  [Producer] Tick data will be placed on the provided queue.")

    # --- ADD THIS NEW HELPER METHOD ---
    def _load_tick_fields_map(self):
        """
        Loads the tick field mapping from Excel.
        Returns a dict: {'shoonya_key': 'our_label'}
        e.g., {'lp': 'last_price', 'oi': 'open_interest'}
        """
        try:
            df = load_config(sheet_name="tick_fields")

            # Convert 'Include' to boolean
            df['Include'] = df['Include'].astype(str).str.lower().isin(['true', '1', 'yes'])

            # Filter for rows where Include is True AND Shoonya Parameter is not 'CALCULATED' or 'ENRICHED'
            keep_df = df[
                (df['Include'] == True) &
                (~df['Shoonya Parameter'].isin(['CALCULATED', 'ENRICHED']))
                ]

            # Create a mapping dict
            key_map = dict(zip(keep_df['Shoonya Parameter'], keep_df['Label (Final Column)']))

            # Ensure essential fields are always present
            if 't' not in key_map: key_map['t'] = 'message_type'
            if 'tk' not in key_map: key_map['tk'] = 'token'

            return key_map

        except Exception as e:
            print(f"❌ Error loading 'tick_fields' sheet: {e}. Filtering will be disabled.", file=sys.stderr)
            return None  # Return None to disable filtering

    def login(self):
        """Logs into the Shoonya REST API using credentials from Excel config."""
        try:
            # Load credentials sheet from Excel
            creds_df = load_config(sheet_name="credentials")

            # Convert to dict (adjust col_key if needed)
            col_key = "parameter" if "parameter" in creds_df.columns else creds_df.columns[0]
            creds = dict(zip(creds_df[col_key], creds_df["value"]))

            print("▶️ Attempting API login using Excel credentials...")

            self.api_key = creds.get('api_secret')
            self.username = creds.get('user')
            password = creds.get('password')
            vendor_code = creds.get('vendor_code')
            totp_token = creds.get('totp_token')
            imei = creds.get('imei', 'abc1234')  # Use Excel value or default

            if not all([self.api_key, self.username, password, vendor_code, totp_token, imei]):
                print("❌ Missing credentials fields in Excel. Please check 'credentials' sheet.", file=sys.stderr)
                return False

            # Generate TOTP
            totp = pyotp.TOTP(totp_token).now()
            print(f"  Generated TOTP: {totp}")

            response = super().login(
                userid=self.username,
                password=password,
                twoFA=totp,
                vendor_code=vendor_code,
                api_secret=self.api_key,
                imei=imei
            )

            if response and response.get('stat') == 'Ok':
                print("✅ API Login Successful.")
                self.access_token = response.get('susertoken')
                print(f"  Access Token (first 5 chars): {self.access_token[:5]}...")
                return True
            else:
                print(f"❌ Login failed: {response}", file=sys.stderr)
                return False
        except Exception as e:
            print(f"❌ Error during login: {e}", file=sys.stderr)
            return False

    def start_websocket(self):
        """Starts the WebSocket connection in a background thread."""
        if self.ws_thread and self.ws_thread.is_alive():
            print("⚠️ WebSocket thread already running.", file=sys.stderr)
            return True

        self.ws_thread = threading.Thread(target=self._websocket_run_loop, daemon=True)
        self.ws_thread.start()
        print("▶️ Preparing manual WebSocket connection...")
        print("  [Thread] WebSocket thread started. Waiting up to 15 seconds for WebSocket to open and authenticate...")
        event_set = self.ws_started_event.wait(timeout=15.0)
        if not event_set or not self.websocket_opened:
            print("❌ WebSocket connection failed to open/authenticate.", file=sys.stderr)
            if self.wsapp:
                try:
                    self.wsapp.close()
                except Exception:
                    pass
            return False

        print("✅ WebSocket connection open and authenticated.")
        return True

    def _websocket_run_loop(self):
        """Runs the WebSocket loop."""
        print("  [Thread] WebSocket thread started.")
        self.wsapp = websocket.WebSocketApp(
            self.websocket_url,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close
        )
        try:
            self.wsapp.run_forever()
        except Exception as e:
            logging.exception("[Thread] Exception in WebSocket run_forever:")
            print(f"❌ [Thread] Exception: {e}", file=sys.stderr)
        finally:
            self.websocket_opened = False
            if not self.ws_started_event.is_set():
                self.ws_started_event.set()

    def _on_open(self, wsapp):
        """Callback when WebSocket opens."""
        print("  [WebSocket] Connection established. Sending authentication...")
        auth_message = {
            "t": "c",
            "uid": self.username,
            "actid": self.username,
            "susertoken": self.access_token,
            "source": "API"
        }
        wsapp.send(json.dumps(auth_message))

    # --- ENTIRE _on_message METHOD IS REPLACED ---
    def _on_message(self, wsapp, message):
        """Handles WebSocket messages."""
        self.last_message_time = time.time()  # NEW: Update on every message
        try:
            data = json.loads(message)
            msg_type = data.get('t')

            if msg_type == 'ck' and data.get('s') == 'OK':
                print("  [WebSocket] Authentication successful (received 'ck').")
                self.websocket_opened = True
                self.ws_started_event.set()

            elif msg_type in ['tk', 'tf']:
                if self.tick_queue:

                    # --- NEW RENAMING LOGIC ---
                    if self.tick_key_map is None:
                        # Filtering is disabled, send raw data (fallback)
                        filtered_data = data
                    else:
                        # Build a new, smaller dictionary with new labels
                        filtered_data = {}
                        for shoonya_key, our_label in self.tick_key_map.items():
                            if shoonya_key in data:
                                # Rename: e.g., filtered_data['last_price'] = data['lp']
                                filtered_data[our_label] = data[shoonya_key]
                    # --- END NEW LOGIC ---

                    # Ensure the essential keys are present if they weren't mapped
                    if 'message_type' not in filtered_data:
                        filtered_data['message_type'] = msg_type
                    if 'token' not in filtered_data:
                        filtered_data['token'] = data.get('tk')

                    try:
                        # Put the *filtered_data* on the queue
                        self.tick_queue.put_nowait(filtered_data)
                    except queue.Full:
                        logging.warning("[Producer] Tick queue full! Tick dropped.")
                else:
                    logging.info(f"[TICK] {data}")

        except Exception as e:
            logging.exception("[WebSocket] Error processing message:")
            print(f"❌ [WebSocket] Error: {e}", file=sys.stderr)

    def _on_error(self, wsapp, error):
        logging.error(f"[WebSocket] Error: {error}")
        self.websocket_opened = False
        if not self.ws_started_event.is_set():
            self.ws_started_event.set()

    def _on_close(self, wsapp, code, msg):
        logging.info(f"[WebSocket] Closed. Code: {code}, Msg: {msg}")
        self.websocket_opened = False
        if not self.ws_started_event.is_set():
            self.ws_started_event.set()

    def subscribe_to_tokens(self, token_list):
        """
        Subscribes to a list of formatted tokens (e.g., "NFO|52861")
        by sending a message over the manually managed WebSocket.
        """
        if not self.websocket_opened or not self.wsapp:
            print("❌ Cannot subscribe: WebSocket is not open or app not initialized.", file=sys.stderr)
            return
        if not token_list:
            print("⚠️ No tokens provided to subscribe to.", file=sys.stderr)
            return

        # Shoonya expects tokens joined by '#' in the 'k' field
        # Format: { "t": "t", "k": "NFO|TOKEN1#NFO|TOKEN2#..." }
        subscription_string = "#".join(token_list)
        sub_message = {
            "t": "t",  # 't' for Touchline feed
            "k": subscription_string
        }

        print(f"▶️ Sending subscription message for {len(token_list)} tokens...")
        try:
            self.wsapp.send(json.dumps(sub_message))
            print(f"✅ Subscription message sent.")
        except Exception as e:
            logging.exception("Exception during WebSocket send (subscribe):")
            print(f"❌ An exception occurred during subscribe send: {e}", file=sys.stderr)

    def get_token_for_symbol(self, exchange, symbol_name):
        """Searches the API for a symbol name and returns its token via REST."""
        try:
            self.host = self._real_host  # Ensure host is REST URL
            print(f"  Searching for token: {exchange}:{symbol_name}...")
            # Need to use the stored token from login for REST calls
            ret = self.searchscrip(exchange=exchange, searchtext=symbol_name)
            if not ret or ret.get('stat') != 'Ok':
                logging.error(f"searchscrip API call failed for {exchange}:{symbol_name}. Response: {ret}")
                return None
            for instrument in ret.get('values', []):
                if instrument.get('tsym') == symbol_name:
                    token = instrument.get('token')
                    print(f"  Found token for {symbol_name}: {token}")
                    return token
            logging.warning(f"Symbol '{symbol_name}' not found in search results for exchange {exchange}.")
            return None
        except Exception as e:
            logging.exception(f"Exception during get_token_for_symbol for {exchange}:{symbol_name}:")
            return None

    # NEW: Health check method
    def is_healthy(self):
        """Check if WebSocket is open and recently active."""
        now = time.time()
        return self.websocket_opened and (now - self.last_message_time < 15)

    # NEW: Reconnect method
    def reconnect(self):
        """Attempt to reconnect WebSocket if closed or unhealthy."""
        if self.websocket_opened:
            logging.warning("WebSocket appears open; closing first.")
            try:
                self.wsapp.close()
            except Exception as e:
                logging.error(f"Error closing WebSocket: {e}")

        logging.info("Attempting WebSocket reconnection...")
        if self.start_websocket():  # Reuse existing start method
            logging.info("✅ Reconnection successful.")
            return True
        else:
            logging.error("❌ Reconnection failed.")
            return False

    # NEW: Simple order placement wrapper
    def place_order(self, buy_sell, tradingsymbol, quantity=1, product_type='I', price=0, trigger_price=0, exchange='NFO'):
        """Place a basic intraday order. Extend as needed."""
        try:
            response = super().place_order(
                buy_or_sell=buy_sell,  # 'B' or 'S'
                product_type=product_type,
                exchange=exchange,
                tradingsymbol=tradingsymbol,
                quantity=quantity,
                discloseqty=0,
                price_type='MKT' if price == 0 else 'LMT',
                price=price,
                trigger_price=trigger_price,
                retention='DAY',
                remarks='Algo Order'
            )
            if response and response.get('stat') == 'Ok':
                log.info(f"✅ Order placed: {buy_sell} {quantity} {tradingsymbol}")
                return response
            else:
                log.error(f"❌ Order failed: {response}")
                return None
        except Exception as e:
            log.error(f"❌ Error placing order: {e}")
            return None