#!/usr/bin/env bash
# Lancé par lancer.command : installe la dernière version si besoin, puis fait tourner le bot.
# Une mise à jour ratée ne bloque jamais le bot : il démarre avec la version déjà installée.
set -uo pipefail

DEPOT="HHHHHarold/My-Shop-Bot"

mettre_a_jour() (
  set -e
  actuelle="$(cat VERSION 2>/dev/null || true)"
  derniere="$(curl -fsSL --max-time 15 -H "Accept: application/vnd.github.sha" \
    "https://api.github.com/repos/$DEPOT/commits/main" | cut -c1-7)"
  [ -n "$derniere" ] || exit 1
  [ "$derniere" != "$actuelle" ] || exit 0

  echo "Nouvelle version trouvée, je l'installe…"
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  mkdir "$tmp/bot"
  curl -fsSL --max-time 60 "https://codeload.github.com/$DEPOT/tar.gz/$derniere" -o "$tmp/bot.tgz"
  tar -xzf "$tmp/bot.tgz" -C "$tmp/bot" --strip-components 1
  UV_CACHE_DIR="$PWD/.uv/cache" .uv/uv pip install -q --python .venv/bin/python \
    -r "$tmp/bot/requirements.txt"
  # La nouvelle version doit au moins se charger avant de remplacer l'ancienne.
  python="$PWD/.venv/bin/python"
  (cd "$tmp/bot" && "$python" -c "import bot.serveur")
  [ ! -f config.yaml ] || rm -f "$tmp/bot/config.yaml"  # tes réglages sont gardés
  cp -R "$tmp/bot/." .
  echo "$derniere" > VERSION
  echo "✅ Mis à jour."
)

principal() {
  export BOT_FICHIER_RELANCE="$PWD/.relance"
  while true; do
    rm -f "$BOT_FICHIER_RELANCE"
    mettre_a_jour  # surtout pas « mettre_a_jour || … » : bash y ignorerait « set -e »
    [ $? -eq 0 ] || echo "Pas de mise à jour possible pour l'instant, je garde la version actuelle."
    echo "Le bot tourne. Laisse cette fenêtre ouverte. Pour l'arrêter : Ctrl + C."
    caffeinate -i .venv/bin/python -m bot.serveur
    # Le bouton « Mettre à jour » de Telegram crée ce fichier avant d'arrêter le bot.
    [ -f "$BOT_FICHIER_RELANCE" ] || break
  done
}

principal "$@"; exit  # sur une seule ligne : ce fichier a pu être remplacé entre-temps
