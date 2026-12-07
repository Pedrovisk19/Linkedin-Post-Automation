#!/usr/bin/env bash
# Provisiona o LinkedIn Daily em um VPS Ubuntu (24.04+) com systemd.
# Uso: sudo bash deploy/vps-setup.sh
# Variáveis opcionais: APP_DIR=/opt/linkedin-daily SERVICE_USER=deploy

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-/opt/linkedin-daily}"
SERVICE_USER="${SERVICE_USER:-deploy}"
SERVICE_NAME="linkedin-daily"

echo "==> 1/6 Dependências do sistema"
apt-get update -qq
apt-get install -y -qq python3 python3-venv rsync >/dev/null

echo "==> 2/6 Usuário de serviço (${SERVICE_USER})"
id -u "$SERVICE_USER" >/dev/null 2>&1 || useradd --system --create-home --shell /bin/bash "$SERVICE_USER"

echo "==> 3/6 Código em ${APP_DIR}"
mkdir -p "$APP_DIR"
rsync -a \
  --exclude ".venv" --exclude ".env" --exclude "__pycache__" \
  --exclude ".pytest_cache" --exclude "data/linkedin.db" \
  "$SCRIPT_DIR/.." "$APP_DIR/"

echo "==> Normalizando permissões (Windows/OneDrive → Linux)"
chown -R "$SERVICE_USER":"$SERVICE_USER" "$APP_DIR"
find "$APP_DIR" -type d -exec chmod 755 {} +
find "$APP_DIR" -type f -exec chmod u+rw {} +

echo "==> 4/6 Ambiente virtual + dependências"
cd "$APP_DIR"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip --quiet
.venv/bin/pip install -r requirements.txt --quiet

echo "==> 5/6 Configuração (.env)"
if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  echo ">>> ATENÇÃO: preencha ${APP_DIR}/.env com as credenciais"
  echo ">>> (GROQ_API_KEY, TAVILY_API_KEY, DISCORD_*, LINKEDIN_*) antes de iniciar."
  echo ">>> Depois rode: sudo systemctl restart ${SERVICE_NAME}"
fi
chmod 600 "$APP_DIR/.env" 2>/dev/null || true
chown -R "$SERVICE_USER":"$SERVICE_USER" "$APP_DIR"

echo "==> 6/6 Serviço systemd"
sed "s|__APP_DIR__|${APP_DIR}|g; s|__SERVICE_USER__|${SERVICE_USER}|g" \
  "$SCRIPT_DIR/linkedin-daily.service" > "/etc/systemd/system/${SERVICE_NAME}.service"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME" || true
systemctl status "$SERVICE_NAME" --no-pager || true

echo ""
echo "Pronto! Comandos úteis:"
echo "  sudo journalctl -u ${SERVICE_NAME} -f          # logs ao vivo"
echo "  sudo systemctl restart ${SERVICE_NAME}         # após editar o .env"
echo "  sudo systemctl disable --now ${SERVICE_NAME}   # desligar"
