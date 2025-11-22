import yaml
import logging
from pathlib import Path

# Determine project root from this file's location
# (E:\algo_trade\src\shoonyaalgotrader\utils\helpers.py)
try:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
except NameError:
    # Fallback if __file__ is not defined (e.g., interactive)
    PROJECT_ROOT = Path('17/src/shoonyaalgotrader/utils').resolve()

logger = logging.getLogger(__name__)


def load_yaml(config_path_relative: str) -> dict:
    """
    Loads a YAML configuration file from a path relative to the project root.
    """
    if not PROJECT_ROOT:
        logger.error("PROJECT_ROOT not set correctly in helpers.py")
        return {}

    config_file = PROJECT_ROOT / config_path_relative

    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            config = yaml.safe_load(f)
            if config:
                logger.debug(f"Successfully loaded YAML from: {config_file}")
                return config
            else:
                logger.warning(f"YAML file is empty: {config_file}")
                return {}

    except FileNotFoundError:
        logger.error(f"Configuration file not found at: {config_file}")
    except yaml.YAMLError as e:
        logger.error(f"Error parsing YAML file {config_file}: {e}")
    except Exception as e:
        logger.error(f"Unexpected error loading YAML {config_file}: {e}")

    return {}


if __name__ == "__main__":
    # Test function
    print(f"Project Root is: {PROJECT_ROOT}")
    print("\nTesting 'config.yaml' load:")
    config = load_yaml('config/config.yaml')
    if config:
        print("Config loaded successfully.")
        print(f"Found {len(config.get('trading_symbols', []))} trading symbol entries.")
        print(f"Index Map: {config.get('index_cname_map', 'Not Found')}")
    else:
        print("Failed to load config.yaml.")

    print("\nTesting 'credentials.yaml' load:")
    creds = load_yaml('config/credentials.yaml')
    if creds:
        print("Credentials loaded successfully.")
        print(f"User: {creds.get('user', 'Not Found')}")
    else:
        print("Failed to load credentials.yaml.")