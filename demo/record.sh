#!/usr/bin/env bash
# Connected Nursery Tank demo runner, off camera:  ./record.sh check | dry | rec [A|B|C|D|E|cards]
exec python3 "$(dirname "$0")/record.py" "$@"
