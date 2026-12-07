# Deploy — rodando o LinkedIn Daily sem a sua máquina

O projeto é **um único processo de longa duração com tráfego apenas de
saída** (Groq, Tavily, Discord, LinkedIn). Não precisa de porta de
entrada, domínio nem banco gerenciado — só de uma máquina sempre ligada
(ou container sempre ativo) com o `.env` preenchido.

Requisitos de rodar em produção: `python -m app.main schedule`
(agendador das 07:00 + bot do Discord conectado). O fuso horário vem do
`.env` (`TIMEZONE=America/Sao_Paulo`) — não é preciso configurar o fuso
do servidor.

---

## Opção 1 — VPS Ubuntu + systemd (recomendada)

Melhor custo/benefício e controle. Qualquer VPS serve: Hetzner (a partir
de ~€4/mês), DigitalOcean (~US$6), AWS Lightsail, Vultr, Contabo.

```bash
# 1. Crie o VPS (Ubuntu 24.04) e conecte via SSH
ssh root@SEU_IP

# 2. Copie o projeto para o servidor (da sua máquina)
scp -r C:/Users/pepeo/OneDrive/Desktop/linkedin-ai root@SEU_IP:/opt/linkedin-daily-src

# 3. No servidor: provisione tudo (código, venv, serviço systemd)
cd /opt/linkedin-daily-src
sudo bash deploy/vps-setup.sh

# 4. Preencha as credenciais no servidor
sudo nano /opt/linkedin-daily/.env

# 5. Reinicie para ler o .env e acompanhe os logs
sudo systemctl restart linkedin-daily
sudo journalctl -u linkedin-daily -f
```

O script cria o serviço `linkedin-daily` com **Restart=always** — se o
processo cair, o systemd religa; se o servidor reiniciar, o serviço volta
sozinho no boot.

**Comandos do dia a dia:**

```bash
sudo journalctl -u linkedin-daily -f        # logs ao vivo
sudo systemctl restart linkedin-daily       # após editar o .env
sudo systemctl stop linkedin-daily          # pausar
```

**Atualizar o código depois:** repita o `scp` + `vps-setup.sh` (o script
preserva `.env` e o banco), ou use `git pull` se versionar o projeto.

---

## Opção 2 — Docker (qualquer host sempre ligado: VPS, NAS, home server)

```bash
# Na máquina host, com docker + compose instalados:
cd linkedin-ai
cp .env.example .env   # → preencha as credenciais
docker compose up -d --build

docker compose logs -f                 # logs ao vivo
docker compose restart                 # após editar o .env
docker compose down                    # pausar
```

O `docker-compose.yml` já monta `./data` como volume (banco SQLite,
histórico e perfil persistem entre recriações) e usa
`restart: unless-stopped`.

---

## Opção 3 — PaaS sem servidor para administrar (Fly.io / Railway)

Plataformas que mantêm **processo sempre ativo** com volume persistente.
Atenção: o tier gratuito de *web services* (Render, Railway free) "dorme"
após inatividade — **não serve** para um agendador 24/7; use os planos
worker/always-on (~US$5/mês).

**Fly.io (CLI):**

```bash
fly launch --no-deploy          # crie o app; escolha região (gru = São Paulo)
fly volumes create linkedin-data --size 1
fly secrets set GROQ_API_KEY=... TAVILY_API_KEY=... \
  DISCORD_BOT_TOKEN=... DISCORD_CHANNEL_ID=... DISCORD_APPROVED_USER_ID=... \
  LINKEDIN_CLIENT_ID=... LINKEDIN_CLIENT_SECRET=... \
  LINKEDIN_ACCESS_TOKEN=... LINKEDIN_AUTHOR_URN=... \
  PUBLICATION_MODE=mock
fly deploy                      # usa o Dockerfile do projeto
```

**Railway (via GitHub):** conecte o repositório, defina o start command
`python -m app.main schedule`, adicione um volume em `/app/data` e as
variáveis no painel.

> Versione o projeto antes: `git init`, primeiro commit (o `.gitignore`
> já protege `.env` e o banco) e push para um repositório **privado**.

---

## ❌ Não recomendado (ainda): cron serverless (GitHub Actions, Cloud Run Jobs)

Rodar o pipeline uma vez por dia em job agendado **funciona**, mas quebra
a aprovação: após o job terminar, não há bot conectado, e os botões do
Discord ficam dormentes ("aplicativo não respondeu a tempo"). Só faça
sentido se trocarmos o fluxo de aprovação (ex.: slash-command). Para o
modelo atual, mantenha um processo sempre ativo.

---

## Notas de operação e segurança

- **Segredos:** o `.env` nunca vai para o Git nem dentro da imagem
  Docker (`Dockerfile`/`.dockerignore` já bloqueiam). No servidor,
  permissão `600` (o script aplica).
- **Fuso horário:** vem do `.env`; não configure o fuso do servidor.
- **Backup:** o estado vive em `data/linkedin.db` + `data/recent_posts.json`.
  No VPS, um cron de cópia simples já resolve:
  `0 6 * * * cp /opt/linkedin-daily/data/linkedin.db /opt/linkedin-daily/data/backup.db`
- **Reiniciar após editar o `.env`:** o processo lê as variáveis uma vez —
  reinicie o serviço/container (regra de ouro já conhecida).
- **Dependências novas:** `pip install -r requirements.txt` + restart.
