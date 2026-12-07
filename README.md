# LinkedIn Daily 🤖📰

**Uma automação em Python que cria e publica conteúdo no LinkedIn por você — todo dia, no seu estilo, com sua aprovação final.**

Ela pesquisa os assuntos de tecnologia mais relevantes do dia, escolhe o melhor tema com um "curador editorial" de IA, escreve um post educativo **no seu estilo** (definido por você num arquivo de perfil), revisa o texto e manda tudo pra você aprovar com **um clique no Discord**. Só depois da sua aprovação — e nunca antes disso — o post é publicado no **seu** LinkedIn.

> 🔒 **Nada é publicado automaticamente.** O modo de publicação começa em `mock` (simulação). Publicar de verdade exige aprovação explícita sua via botões no Discord **e** ativação manual do modo `live` no `.env`.

---

## 📋 Índice

- [Por que essa automação existe](#-por-que-essa-automação-existe)
- [Como funciona (o fluxo de um dia)](#-como-funciona-o-fluxo-de-um-dia)
- [O que você precisa antes de instalar](#-o-que-você-precisa-antes-de-instalar)
- [Instalação completa, passo a passo](#-instalação-completa-passo-a-passo)
  - [Passo 1 — Baixar e preparar o projeto](#passo-1--baixar-e-preparar-o-projeto)
  - [Passo 2 — Chave do Groq (a IA que escreve)](#passo-2--chave-do-groq-a-ia-que-escreve)
  - [Passo 3 — Chave do Tavily (a pesquisa)](#passo-3--chave-do-tavily-a-pesquisa)
  - [Passo 4 — Bot do Discord (a porta de aprovação)](#passo-4--bot-do-discord-a-porta-de-aprovação)
  - [Passo 5 — Personalizar com o SEU perfil](#passo-5--personalizar-com-o-seu-perfil)
  - [Passo 6 — Gerar e aprovar seu primeiro post](#passo-6--gerar-e-aprovar-seu-primeiro-post)
  - [Passo 7 — Ligar a rotina diária](#passo-7--ligar-a-rotina-diária)
  - [Passo 8 — Conectar o SEU LinkedIn e publicar de verdade](#passo-8--conectar-o-seu-linkedin-e-publicar-de-verdade)
- [Comandos disponíveis](#-comandos-disponíveis)
- [Variáveis de ambiente](#-variáveis-de-ambiente)
- [Segurança: o que impede publicação errada](#-segurança-o-que-impede-publicação-errada)
- [Rodar 24/7 sem sua máquina ligada](#-rodar-247-sem-sua-máquina-ligada)
- [Testes](#-testes)
- [Estrutura do projeto](#-estrutura-do-projeto)
- [Roadmap](#-roadmap)

---

## 🎯 Por que essa automação existe

Manter presença no LinkedIn como profissional de tecnologia exige **consistência**: postar regularmente é o que gera alcance, networking e oportunidades. O problema é que isso consome horas por semana — pesquisar assuntos, escolher o tema certo, escrever bem, não repetir tema, e ainda assim postar na hora certa.

Essa automação resolve exatamente isso:

| Você faz | A automação faz |
| --- | --- |
| ✅ Aprova (ou rejeita) cada post com 1 clique | 🔍 Pesquisa os assuntos de tecnologia do dia |
| ✍️ Personaliza seu estilo 1 vez no arquivo de perfil | 🧠 Escolhe o tema mais relevante (curadoria por 6 critérios) |
| 🔄 Atualiza o perfil quando quiser | ✍️ Escreve o post no SEU estilo e revisa o texto |
| | 💬 Envia pra você aprovar no Discord, com botões |
| | 📅 Roda todo dia sozinha, no horário que você configurar |
| | 🔗 Publica no seu LinkedIn (só quando você mandar) |

**Postura editorial:** o agente escreve como você, mas **nunca inventa** experiências, métricas ou fatos que você não viveu. Posts podem ser técnicos e impessoais ou reflexivos e pessoais — o que ele escrever precisa ser verdadeiro ou claramente educativo, com fontes citadas.

---

## ⚙️ Como funciona (o fluxo de um dia)

```text
 ┌──────────────┐   ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
 │  1. PESQUISA  │→ │  2. CURADORIA │→ │  3. CONTEÚDO  │→ │  4. EDIÇÃO    │
 │  Tavily busca │  │  IA escolhe   │  │  IA escreve   │  │  revisão no   │
 │  as notícias  │  │  o melhor     │  │  no SEU       │  │  schema       │
 │  de tech      │  │  tema do dia  │  │  estilo       │  │  editorial    │
 └──────────────┘   └──────────────┘   └──────────────┘   └──────────────┘
                                                                    │
 ┌──────────────┐   ┌──────────────┐   ┌──────────────┐            │
 │  7. LINKEDIN  │← │  6. SUA       │← │  5. DISCORD   │←───────────┘
 │  publica      │  │  APROVAÇÃO    │  │  post com     │
 │  (só se você  │  │  ✅/❌ com     │  │  botões e     │
 │  aprovou e    │  │  1 clique     │  │  fontes       │
 │  modo live)   │  └──────────────┘   └──────────────┘
 └──────────────┘
```

Detalhes que tornam o sistema robusto:

- **Guarda de ciclo** — se já foi gerado um post hoje, o agendador não gera outro (protege contra reinícios e duplicidade).
- **Diversidade** — temas dos últimos 10 posts (banco + histórico) são evitados; nada de postar 3x sobre o mesmo assunto.
- **Guarda anti-repetição** — título já registrado → não envia.
- **Fallback atemporal** — sem notícias boas no dia? A curadoria sugere conteúdo educativo atemporal em vez de forçar um post ruim. **Nenhum post é inventado para cumprir horário.**
- **Fontes por índice** — o agente só cita fontes da lista pesquisada; é estruturalmente impossível ele inventar referências.

---

## ✅ O que você precisa antes de instalar

| Item | Para quê | Onde conseguir |
| --- | --- | --- |
| Python **3.12+** | Rodar o projeto | [python.org](https://www.python.org/downloads/) |
| Uma conta no **Groq** | A IA que escreve os posts (gratuito) | [console.groq.com](https://console.groq.com/keys) |
| Uma conta no **Tavily** | A pesquisa de assuntos (gratuito) | [app.tavily.com](https://app.tavily.com/) |
| Um servidor no **Discord** | O canal onde você aprova os posts | [discord.com](https://discord.com/) — você provavelmente já tem |
| Uma conta no **LinkedIn** | Para publicar (a sua mesma!) | Só necessário no Passo 8 |
| 15–30 minutos | Configuração única | ☕ |

> 💡 Os dois primeiros passos de publicação funcionam **sem nada do LinkedIn** — você pode gerar, revisar e aprovar posts no Discord antes de conectar sua conta.

---

## 🚀 Instalação completa, passo a passo

### Passo 1 — Baixar e preparar o projeto

**Windows (PowerShell):**

```powershell
# Clone o repositório
git clone https://github.com/Pedrovisk19/Linkedin-Post-Automation.git
cd Linkedin-Post-Automation

# Crie e ative o ambiente virtual
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Instale as dependências
pip install -r requirements.txt

# Crie o arquivo de configuração
Copy-Item .env.example .env
```

> ⚠️ Se o PowerShell bloquear a ativação do venv, rode
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` e tente de novo.
> No **Git Bash**, use `source .venv/Scripts/activate`.

**Linux / macOS:**

```bash
git clone https://github.com/Pedrovisk19/Linkedin-Post-Automation.git
cd Linkedin-Post-Automation
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Passo 2 — Chave do Groq (a IA que escreve)

1. Acesse <https://console.groq.com/keys> (conta gratuita).
2. **Create API Key** → dê um nome (ex.: `linkedin-daily`) → copie a chave.
3. Abra o arquivo `.env` do projeto e preencha:

```env
GROQ_API_KEY=gsk_sua_chave_aqui
```

> O modelo padrão é `openai/gpt-oss-120b`. Você pode trocar por qualquer
> modelo disponível no Groq via `GROQ_MODEL`.

### Passo 3 — Chave do Tavily (a pesquisa)

1. Acesse <https://app.tavily.com/> (plano gratuito com 1.000 buscas/mês).
2. Copie sua API key.
3. Preencha no `.env`:

```env
TAVILY_API_KEY=tvly-sua_chave_aqui
```

### Passo 4 — Bot do Discord (a porta de aprovação)

O Discord é o **painel de aprovação**: é lá que você recebe o post pronto e decide com dois botões (✅ Aprovar / ❌ Rejeitar). Só o usuário que você configurar consegue aprovar.

1. Acesse o [Discord Developer Portal](https://discord.com/developers/applications) → **New Application** → nome (ex.: `LinkedIn Daily`).
2. Aba **Bot** → **Reset Token** → copie o token (aparece **uma única vez**) → preencha no `.env`:
   ```env
   DISCORD_BOT_TOKEN=seu_token_aqui
   ```
3. **Não precisa de intents privilegiados** — os botões funcionam com os intents padrão.
4. Aba **OAuth2 → URL Generator**: marque `bot` e, em *Bot Permissions*, selecione `Send Messages` + `Embed Links`. Copie a URL gerada, abra no navegador e **convide o bot para o seu servidor**.
5. No Discord, ative o **Modo desenvolvedor**: Configurações → Avançado → Modo desenvolvedor.
6. Clique com o **botão direito** no canal onde quer receber os posts → **Copiar ID do canal**:
   ```env
   DISCORD_CHANNEL_ID=1234567890
   ```
7. Clique com o **botão direito** no seu nome de usuário → **Copiar ID do usuário**:
   ```env
   DISCORD_APPROVED_USER_ID=1234567890
   ```
   > 🔐 **Este é o seu crachá de aprovador.** Ninguém além desse usuário consegue clicar nos botões.

### Passo 5 — Personalizar com o SEU perfil

Edite **`data/profile.md`** — é aqui que você define quem a IA é quando escreve:

```markdown
## Identidade

- Nome: SEU NOME
- Cargo: SEU CARGO (ex.: Desenvolvedor Backend)
- Trajetória: 2 frases sobre seu caminho
- Idioma: Português do Brasil   ← ou o idioma dos seus posts

## Foco profissional (em evolução)

- Backend Engineering
- Python
- ...(os assuntos sobre os quais VOCÊ quer postar)

## Experiências que posso compartilhar

- Estudos e experimentos pessoais
- ...

## O que não compartilhar

- Informações confidenciais de empregadores
- ...
```

> 📝 O arquivo é **relido a cada geração** — mudou seu foco de carreira? Atualize aqui e os próximos posts já saem no contexto novo. Seções `Identidade` e `Foco profissional` são obrigatórias; o sistema recusa rodar com perfil vazio.

### Passo 6 — Gerar e aprovar seu primeiro post

Com o venv ativado e o `.env` preenchido:

```powershell
# Testa se tudo está configurado
python -m app.main check

# Pipeline completo: pesquisa → curadoria → geração → envia ao Discord
# (o terminal fica aguardando você clicar em Aprovar/Rejeitar)
python -m app.main submit
```

No Discord vai chegar uma mensagem com: categoria, tema, motivo da escolha, **texto completo do post**, hashtags, fontes e data. Clique em **✅ Aprovar** ou **❌ Rejeitar**.

> 💡 Dica: prefere enviar e decidir depois? Use `python -m app.main submit --no-wait` e, mais tarde, rode `python -m app.main bot` — o daemon processa os cliques nos botões (inclusive de mensagens antigas).

No modo padrão (`mock`), aprovar **não publica nada** — é um ensaio geral perfeito para calibrar o estilo. Leia 2–3 posts gerados, ajuste o `data/profile.md`, gere de novo, até o tom ficar com a sua cara.

### Passo 7 — Ligar a rotina diária

```powershell
# Roda o ciclo completo agora (pesquisa → geração → Discord → aguarda decisão)
python -m app.main daily

# Daemon: dispara todo dia no horário configurado e fica conectado
python -m app.main schedule
```

O horário é configurado no `.env`:

```env
TIMEZONE=America/Sao_Paulo
POST_HOUR=7      # 07:00
POST_MINUTE=0
```

> Enquanto o daemon `schedule` estiver rodando, os posts do dia chegam no Discord na hora marcada — sempre esperando a sua aprovação.

### Passo 8 — Conectar o SEU LinkedIn e publicar de verdade

Só faça este passo quando estiver satisfeito com os posts do ensaio. A automação usa a **API oficial** do LinkedIn (OAuth 2.0 + Posts API) — sem Selenium, sem cookies de navegador, sem risco de bloqueio.

1. Acesse <https://www.linkedin.com/developer/apps> → **Create app** → preencha os dados e vincule uma página do LinkedIn que você administra (verificação por captcha).
2. Na aba **Products**, adicione:
   - **Share on LinkedIn** — permissão `w_member_social` (postar em seu nome);
   - **Sign In with LinkedIn using OpenID Connect** — para descobrir o ID da sua conta.
3. Aba **Auth** → **Redirect URLs** → cadastre **exatamente**:
   ```
   http://localhost:8080/callback
   ```
   (o valor precisa casar ao pé da letra com `LINKEDIN_REDIRECT_URI` do `.env`).
4. Aba **Auth** → copie **Client ID** e **Client Secret** para o `.env`:
   ```env
   LINKEDIN_CLIENT_ID=...
   LINKEDIN_CLIENT_SECRET=...
   ```
5. Rode o assistente de autorização:
   ```powershell
   python -m app.main linkedin-auth
   ```
   Ele abre a página de consentimento do LinkedIn (escopos `openid profile w_member_social`), você aprova, cola o redirect de volta no terminal — e ele imprime três valores para colar no `.env`:
   ```env
   LINKEDIN_ACCESS_TOKEN=...
   LINKEDIN_REFRESH_TOKEN=...
   LINKEDIN_AUTHOR_URN=urn:li:person:XXXX
   ```
6. Agora, **e só agora**, ative a publicação real:
   ```env
   PUBLICATION_MODE=live
   ```
7. Publique um post aprovado:
   ```powershell
   python -m app.main publish --post-id 1
   ```

A partir daí, o fluxo é: **post chega no Discord → você aprova → post publicado no seu LinkedIn.** Sem duplicatas, sem posts fantasma, sem publicação sem sua palavra.

> ⏱️ **Token expira?** O access token do LinkedIn dura ~60 dias. Se a publicação falhar com 401, rode `python -m app.main linkedin-auth` de novo.

---

## 🧰 Comandos disponíveis

| Comando | O que faz |
| --- | --- |
| `python -m app.main` / `check` | Verifica ambiente e credenciais. |
| `generate` | Gera um post de um tema (aleatório ou `--topic "..."`). |
| `research` | Lista as fontes do dia (Tavily). |
| `curate` | Pesquisa + escolhe o assunto do dia. |
| `submit` | **Pipeline completo** → pesquisa, gera e envia ao Discord (aguarda decisão). `--no-wait` envia e encerra. |
| `send --post-id 3` | Reenvia um post pendente salvo no banco. |
| `bot` | Daemon que processa os cliques nos botões do Discord. |
| `daily` | Roda a rotina diária completa agora (sem agendar). |
| `schedule` | **Daemon principal**: agenda o disparo diário + bot conectado. |
| `linkedin-auth` | Assistente OAuth do LinkedIn (gera tokens e URN). |
| `publish --post-id 1` | Publica um post aprovado (real somente com `live`). |

---

## 🔧 Variáveis de ambiente

Todas em `.env` (criado a partir de `.env.example`), centralizadas em `app/config.py`:

| Variável | Uso |
| --- | --- |
| `GROQ_API_KEY` / `GROQ_MODEL` | IA de geração de conteúdo. |
| `TAVILY_API_KEY` | Pesquisa de assuntos e fontes. |
| `DISCORD_BOT_TOKEN` / `DISCORD_CHANNEL_ID` | Bot e canal de aprovação. |
| `DISCORD_APPROVED_USER_ID` | **Único** usuário autorizado a aprovar/rejeitar. |
| `LINKEDIN_CLIENT_ID` / `LINKEDIN_CLIENT_SECRET` | Credenciais do app no Developer Portal. |
| `LINKEDIN_ACCESS_TOKEN` / `LINKEDIN_REFRESH_TOKEN` | Tokens OAuth (gerados por `linkedin-auth`). |
| `LINKEDIN_AUTHOR_URN` | URN do membro (`urn:li:person:{id}`). |
| `LINKEDIN_API_VERSION` | Versão da Posts API (`YYYYMM`; padrão `202611`). |
| `LINKEDIN_REDIRECT_URI` | URL de callback OAuth (padrão `http://localhost:8080/callback`). |
| `TIMEZONE`, `POST_HOUR`, `POST_MINUTE` | Horário do disparo diário. |
| `DATABASE_URL` | String de conexão SQLite. |
| `PUBLICATION_MODE` | `mock` (padrão — nada é publicado) ou `live`. |

---

## 🛡️ Segurança: o que impede publicação errada

Um post **só** vai para o LinkedIn se **todas** estas condições forem verdadeiras:

- ✅ `PUBLICATION_MODE=live` está **explicitamente** configurado (o padrão é mock);
- ✅ o post foi aprovado por **você** no Discord (status `approved` no banco);
- ✅ o aprovador registrado é exatamente o `DISCORD_APPROVED_USER_ID`;
- ✅ o post nunca foi publicado antes (sem duplicatas — verificado também na camada de banco);
- ✅ o conteúdo não está vazio;
- ✅ as credenciais existem e o URN é um `urn:li:person:*`.

Qualquer falha → o post **não** é publicado. Erros comuns têm tratamento dedicado: `401` → reautorize (`linkedin-auth`); `403` → confira o produto/escopo no Developer Portal; `429` → limite diário atingido; `5xx` → retry manual com `publish --post-id N`. Tokens nunca aparecem em logs. E o `.env` está no `.gitignore` — **nunca** commite segredos.

---

## ☁️ Rodar 24/7 sem sua máquina ligada

A rotina precisa de um processo vivo no horário do post. Para hospedar em nuvem/VPS, veja o **[DEPLOY.md](DEPLOY.md)**: script de provisionamento systemd para VPS Ubuntu, `Dockerfile` + `docker-compose.yml` e guia para Fly.io/Railway — incluindo as pegadinhas dos tiers gratuitos e por que cron serverless quebra a aprovação por botões.

---

## 🧪 Testes

```powershell
pytest
```

Cobertura de configuração, agentes, curadoria, banco de dados, bot do Discord, LinkedIn e agendador.

---

## 🗂️ Estrutura do projeto

```text
Linkedin-Post-Automation/
├── app/
│   ├── main.py            # CLI (todos os comandos da tabela acima)
│   ├── config.py          # configuração centralizada do ambiente
│   ├── agent.py           # agente de IA (PydanticAI + Groq) e prompts
│   ├── research.py        # pesquisa de assuntos (Tavily)
│   ├── curator.py         # curadoria editorial + fallback atemporal
│   ├── content.py         # schema do post (GeneratedPost)
│   ├── profile.py         # contexto pessoal (data/profile.md)
│   ├── editor.py          # revisão e refinamento
│   ├── discord_bot.py     # aprovação no Discord (embed + botões)
│   ├── linkedin.py        # API oficial: OAuth 2.0 + Posts API
│   ├── scheduler.py       # rotina diária (APScheduler)
│   ├── database.py        # engine, sessões e operações (SQLAlchemy 2)
│   └── models/            # tabelas (posts + ciclo de aprovação)
├── prompts/               # prompts de sistema dos agentes
├── data/
│   └── profile.md         # SEU perfil editorial — edite com seus dados
├── tests/                 # testes automatizados (pytest)
├── .env.example           # modelo de variáveis de ambiente
├── DEPLOY.md              # guia para rodar 24/7 (VPS, Docker, nuvem)
└── README.md
```

---

## 🗺️ Roadmap

- [x] Estrutura inicial do projeto
- [x] Agente de conteúdo (PydanticAI + Groq)
- [x] Pesquisa (Tavily) e curadoria editorial
- [x] Identidade editorial e contexto pessoal (`data/profile.md`)
- [x] Persistência (SQLAlchemy 2) + aprovação via Discord
- [x] Publicação real via API oficial do LinkedIn (opt-in)
- [x] Rotina diária agendada (APScheduler + guardas de ciclo)
- [ ] Editor de conteúdo e refinamento (opcional)
