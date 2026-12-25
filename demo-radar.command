#!/usr/bin/env bash
# Double-clic : ouvre la démo du radar, avec des données fictives et sans internet.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "Installe d'abord le bot (voir le README)."; exit 1
fi
(sleep 3 && open "http://127.0.0.1:8322") &
exec .venv/bin/python -m bot.radar lancer --demo --port 8322
