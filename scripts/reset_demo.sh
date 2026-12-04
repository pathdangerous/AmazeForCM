#!/usr/bin/env bash
r="$(cd "$(dirname "$0")/.." && pwd)"; PYTHONPATH="$r/.runtime/baseline-packages:$r" exec "$r/.runtime/python/cpython-3.14-linux-x86_64-gnu/bin/python3.14" "$r/scripts/reset_demo.py" "$@"
