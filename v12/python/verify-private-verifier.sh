#!/bin/sh
# No engine, network, temporary executable, or writes in the source checkout.
set -eu
cd "$(dirname "$0")"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 tests/manager/test_private_verifier.py
