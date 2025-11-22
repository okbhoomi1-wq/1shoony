from setuptools import setup, find_packages

# Read README for long description (create README.md if missing)
try:
    with open('Rough_Temp/shoonyaalgotrader/README.md', 'r', encoding='utf-8') as f:
        long_description = f.read()
except FileNotFoundError:
    long_description = "Advanced Algo Trading System with Shoonya API."

setup(
    name="shoonyaalgotrader",
    version="0.1.0",
    author="Your Name",
    author_email="your.email@example.com",  # Optional
    description="Advanced Algo Trading System with Shoonya API Integration",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/yourusername/ShoonyaAlgoTrader",  # Optional
    packages=find_packages(where="src"),
    package_dir={"": "src"},
    install_requires=[
        "pyotp",
        "requests",
        "pandas",
        "numpy",
        "matplotlib",
        "pytz",
        "pyyaml",
    ],
    extras_require={
        "dev": ["pytest", "black", "flake8"],
        "trading": ["backtrader", "ta-lib"],
    },
    python_requires=">=3.8",
    license="MIT",  # SPDX expression (replaces old classifiers)
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: Developers",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Topic :: Software Development :: Libraries :: Python Modules",
    ],
    entry_points={
        "console_scripts": [
            "shoonya-login=src.api.shoonya_api_connector:main",  # CLI: shoonya-login
        ],
    },
)