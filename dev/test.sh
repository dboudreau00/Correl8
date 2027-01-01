#!/bin/bash
# Run tests: dev/test.sh [pytest arguments]. Waits for one of four places, so several runs cannot swamp the machine.
cd "$(dirname "$0")/.." || exit 1
. "${CORREL8_VENV:-$HOME/venvs/correl8}/bin/activate"
export PYTHONDONTWRITEBYTECODE=1
for _ in $(seq 600); do
  for n in 1 2 3 4; do
    exec 9>"/tmp/correl8-test-$n.lock"
    flock -n 9 && exec nice -n 10 timeout "${LIMIT:-300}" python -m pytest -p no:cacheprovider --tb=short "$@"
  done
  sleep 0.5
done
echo "no free place to run tests"; exit 1
