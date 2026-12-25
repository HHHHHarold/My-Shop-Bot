#!/usr/bin/env bash
# Installe ou met à jour le bot Vinted sur un Mac, dans ~/my-shop-bot, puis le lance.
# Tout reste dans ce dossier : le supprimer désinstalle le bot.
# Usage : curl -fsSL .../deploy/installer-mac.sh | bash -s -- ADRESSE_DU_SERVEUR
# L'adresse sert la première fois, à reprendre le jeton Telegram et les recherches.
set -euo pipefail

principal() {
  local serveur="${1:-}" depot="HHHHHarold/My-Shop-Bot"
  local dossier="$HOME/my-shop-bot" tmp
  export UV_INSTALL_DIR="$dossier/.uv" UV_NO_MODIFY_PATH=1
  export UV_PYTHON_INSTALL_DIR="$dossier/.uv/python" UV_CACHE_DIR="$dossier/.uv/cache"
  tmp="$(mktemp -d)"
  trap "rm -rf '$tmp'" EXIT

  if [ ! -f "$dossier/.env" ] && [ -z "$serveur" ]; then
    echo "❌ Il manque l'adresse du serveur à la fin de la ligne."; exit 1
  fi

  echo "== 1/4 Téléchargement du bot =="
  mkdir -p "$dossier"
  curl -fsSL "https://codeload.github.com/$depot/tar.gz/refs/heads/main" -o "$tmp/bot.tgz"
  # Tes réglages (config.yaml) sont gardés s'ils existent déjà.
  local garder=()
  [ ! -f "$dossier/config.yaml" ] || garder=(--exclude '*/config.yaml')
  tar -xzf "$tmp/bot.tgz" -C "$dossier" --strip-components 1 ${garder[@]+"${garder[@]}"}
  curl -fsSL -H "Accept: application/vnd.github.sha" \
    "https://api.github.com/repos/$depot/commits/main" 2>/dev/null | cut -c1-7 > "$dossier/VERSION" || true

  echo "== 2/4 Installation de Python (une à deux minutes la première fois) =="
  if [ ! -x "$dossier/.uv/uv" ]; then
    curl -fsSL https://github.com/astral-sh/uv/releases/latest/download/uv-installer.sh -o "$tmp/uv.sh"
    sh "$tmp/uv.sh" >/dev/null 2>&1
  fi
  cd "$dossier"
  [ -x .venv/bin/python ] || .uv/uv venv -q --managed-python --python 3.12 .venv
  .uv/uv pip install -q --python .venv/bin/python -r requirements.txt

  echo "== 3/4 Vinted accepte-t-il ce Mac ? =="
  if ! .venv/bin/python -m bot.main --verifier; then
    echo "❌ Vinted ne répond pas à ce Mac. Rien n'a été changé sur ton serveur."
    exit 1
  fi

  if [ ! -f .env ]; then
    echo "== 4/4 Récupération de tes recherches =="
    echo "J'arrête le bot du serveur, puis je copie ses réglages et tes recherches."
    echo "Tape le mot de passe du serveur (il ne s'affiche pas, c'est normal)."
    mkdir "$tmp/serveur"
    if ! ssh -n -o StrictHostKeyChecking=accept-new "root@$serveur" \
        'systemctl disable --now vinted-bot >/dev/null 2>&1 && tar -C /opt/my-shop-bot -cf - .env vinted.db' \
        | tar -xf - -C "$tmp/serveur"; then
      echo "❌ Je n'ai pas pu copier les réglages. Relance la même ligne pour réessayer."
      exit 1
    fi
    cp "$tmp/serveur/vinted.db" vinted.db
    # Le chemin de la base est celui du serveur : sur le Mac, elle est dans ce dossier.
    (umask 077; grep -v '^DB_PATH=' "$tmp/serveur/.env" > .env)
  fi

  cat > lancer.command <<'LANCEUR'
#!/usr/bin/env bash
# Double-clic pour lancer le bot (et le mettre à jour). Fermer la fenêtre l'arrête.
cd "$(dirname "$0")" && exec bash deploy/lancer-mac.sh
LANCEUR
  chmod +x lancer.command
  # Un seul bot à la fois : on arrête celui qui tournerait encore dans une autre fenêtre.
  pkill -f "python -m bot.serveur" 2>/dev/null && sleep 2 || true
  echo "✅ Installé. J'ouvre le bot dans une nouvelle fenêtre."
  echo "Tu peux fermer toutes les autres fenêtres du Terminal."
  open lancer.command
}

principal "$@"
