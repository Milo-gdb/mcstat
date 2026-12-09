#!/usr/bin/env bash
# uninstall.sh — retire le lien mcstat de ~/.local/bin.
# Les données (~/.local/share/mcstat) et le clone sont conservés.
set -euo pipefail

rm -f "$HOME/.local/bin/mcstat"
echo "mcstat retiré de ~/.local/bin"
echo "conservés : ~/.local/share/mcstat (historique, config) et ce clone"
