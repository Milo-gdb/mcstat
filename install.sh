#!/usr/bin/env bash
# install.sh — installe mcstat + mc-bots sur une nouvelle machine.
# Usage : git clone <repo> && cd mcstat && ./install.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

for cmd in python3 node npm; do
    command -v "$cmd" >/dev/null || { echo "erreur : $cmd requis" >&2; exit 1; }
done

# deps node du daemon de bots (mineflayer)
(cd mc-bots && npm ci --omit=dev)

# mcstat dans ~/.local/bin
mkdir -p "$HOME/.local/bin"
ln -sf "$PWD/mcstat.py" "$HOME/.local/bin/mcstat"

echo "OK — mcstat -> $HOME/.local/bin/mcstat (version $(python3 -c 'import mcstat; print(mcstat.__version__)' 2>/dev/null || echo '?'))"
command -v mcstat >/dev/null || echo "note : ajoute ~/.local/bin à ton PATH si besoin"
