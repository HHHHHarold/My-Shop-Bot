#!/usr/bin/env bash
# Installe ou met à jour le bot Vinted sur un serveur Ubuntu.
# Usage (en root) :
#   curl -fsSL https://raw.githubusercontent.com/HHHHHarold/My-Shop-Bot/main/deploy/installer.sh | bash
set -euo pipefail

DEPOT="https://github.com/HHHHHarold/My-Shop-Bot.git"
DOSSIER="/opt/my-shop-bot"
UTILISATEUR="vintedbot"

echo "== Installation des outils =="
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git python3 python3-venv >/dev/null

id "$UTILISATEUR" >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin "$UTILISATEUR"

echo "== Récupération du code =="
git config --global --add safe.directory "$DOSSIER"
if [ -d "$DOSSIER/.git" ]; then
  # Toujours la version principale, même si le serveur avait été installé depuis une autre branche.
  git -C "$DOSSIER" fetch -q origin +refs/heads/main:refs/remotes/origin/main
  git -C "$DOSSIER" checkout -q -B main origin/main
else
  git clone -q "$DEPOT" "$DOSSIER"
fi

echo "Version : $(git -C "$DOSSIER" log -1 --format="%h %s")"

python3 -m venv "$DOSSIER/.venv"
"$DOSSIER/.venv/bin/pip" install -q --upgrade pip
"$DOSSIER/.venv/bin/pip" install -q -r "$DOSSIER/requirements.txt"

if [ ! -f "$DOSSIER/.env" ]; then
  echo
  echo "== Connexion à Telegram =="
  echo "(le jeton ne s'affiche pas pendant que tu le colles, c'est normal)"
  read -rsp "Colle ton jeton Telegram puis Entrée : " JETON < /dev/tty; echo
  read -rp  "Écris ton identifiant de chat puis Entrée : " CHAT < /dev/tty
  umask 077
  printf 'TELEGRAM_BOT_TOKEN=%s\nTELEGRAM_CHAT_ID=%s\nDB_PATH=%s/vinted.db\n' \
    "$JETON" "$CHAT" "$DOSSIER" > "$DOSSIER/.env"
fi
chown -R "$UTILISATEUR":"$UTILISATEUR" "$DOSSIER"
chmod 600 "$DOSSIER/.env"

cat > /etc/systemd/system/vinted-bot.service <<UNIT
[Unit]
Description=Bot Vinted Telegram
After=network-online.target
Wants=network-online.target

[Service]
User=$UTILISATEUR
WorkingDirectory=$DOSSIER
ExecStart=$DOSSIER/.venv/bin/python -m bot.serveur
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable -q vinted-bot
systemctl restart vinted-bot
sleep 3
echo
if systemctl is-active -q vinted-bot; then
  echo "✅ Le bot tourne. Tu dois recevoir « Bot Vinted démarré » sur Telegram."
else
  echo "❌ Le bot ne démarre pas. Voici les dernières lignes du journal :"
  journalctl -u vinted-bot -n 20 --no-pager
fi
