#!/bin/sh
set -eu

script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
if ! command -v mihomo >/dev/null 2>&1 && [ -x "$HOME/.local/bin/mihomo" ]; then
    PATH="$HOME/.local/bin:$PATH"
    export PATH
fi
exec python3 -B "$script_dir/scripts/serve_local.py" "$@"
