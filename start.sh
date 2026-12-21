#!/bin/sh
# Mac / Linux: sh start.sh
cd "$(dirname "$0")" || exit 1
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Install Python 3.11 or newer from python.org"; exit 1; }
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -q -r requirements.txt && .venv/bin/python main.py "${1:-scan}" ${2:+"$2"}
