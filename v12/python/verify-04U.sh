#!/bin/sh
# Focused repaired gates, sequentially; each uses plain python3 -B and one worker.
# Keep both results visible even when the first gate fails.
set -u
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
status=0
sh "$here/verify-01l-design.sh" || status=1
sh "$here/verify-absolute-instance.sh" || status=1
exit "$status"
