#!/bin/sh
set -eu

script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
if [ "$#" -eq 0 ] && command -v systemctl >/dev/null 2>&1 &&
    systemctl --user is-active --quiet bestclash-local.service; then
    systemctl --user stop bestclash-local.service
fi
exec python3 -B "$script_dir/scripts/serve_local.py" --stop "$@"
