#!/bin/sh
set -eu
export PYTHONDONTWRITEBYTECODE=1
python3 -B -m unittest discover -s tests -t . -v
