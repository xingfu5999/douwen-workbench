#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 scripts/fetch_news.py --config config.horizon.json --hours 24 --output data/latest_news.json
