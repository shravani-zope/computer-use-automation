#!/usr/bin/env bash
set -euo pipefail

uv run cua serve &
pid=$!
trap 'kill $pid 2>/dev/null || true' EXIT
sleep 0.6

echo "== replay success =="
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json --input member_id=10001

echo "== replay not found =="
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json --input member_id=99999 || true

echo "== replay locked =="
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json --input member_id=10002 || true

echo "== replay interstitial =="
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json --input member_id=10001 --input interstitial=1
