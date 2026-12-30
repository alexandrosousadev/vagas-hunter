#!/usr/bin/env bash
# Script de instalação do Vagas Hunter em uma VM Ubuntu ARM (Oracle Cloud Always Free).
# Uso:
#   git clone https://github.com/alexandrosousadev/vagas-hunter.git
#   cd vagas-hunter
#   bash deploy/oracle_setup.sh

set -e

echo "==> Atualizando pacotes do sistema..."
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip git ufw

echo "==> Criando ambiente virtual e instalando dependências..."
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

if [ ! -f .env ]; then
  cat <<'EOF' > .env
TURSO_DATABASE_URL=""
TURSO_AUTH_TOKEN=""
GROQ_API_KEY=""
GEMINI_API_KEY=""
CEREBRAS_API_KEY=""
OPENROUTER_API_KEY=""
LLM_PROVIDER="auto"
PORT="8000"
EOF
  echo "==> Arquivo .env criado! Edite com suas chaves: nano .env"
fi

echo "==> Criando serviço systemd (vagas-hunter.service)..."
APP_DIR="$(pwd)"
sudo tee /etc/systemd/system/vagas-hunter.service > /dev/null <<EOF
[Unit]
Description=Vagas Hunter (FastAPI + Auto Collector)
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/uvicorn app.web:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable vagas-hunter

echo "==> Liberando porta 8000 no UFW (lembre de liberar também na Security List da Oracle Cloud)..."
sudo ufw allow 8000/tcp || true

echo ""
echo "Pronto! Próximos passos:"
echo "  1. Edite suas chaves:  nano .env"
echo "  2. Inicie o serviço:   sudo systemctl start vagas-hunter"
echo "  3. Veja os logs:       sudo journalctl -u vagas-hunter -f"
echo "  4. Acesse em:          http://<IP-PUBLICO-DA-VM>:8000"
