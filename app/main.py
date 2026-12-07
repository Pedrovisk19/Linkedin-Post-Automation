"""Ponto de entrada do LinkedIn Daily.

Comandos disponíveis:

    python -m app.main                        # verificação do ambiente
    python -m app.main check                  # idem
    python -m app.main generate --topic "..." # gera um post (tema específico)
    python -m app.main generate               # gera um post (tema aleatório)
    python -m app.main research               # pesquisa tecnológica (Tavily)
    python -m app.main curate                 # pesquisa + curadoria do dia
    python -m app.main submit [--topic "..."] [--no-wait]  # pipeline completo + Discord
    python -m app.main send --post-id 3 [--no-wait]        # (re)envia um post pendente
    python -m app.main bot                    # daemon: processa os botões de decisão
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import secrets
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

from app import discord_bot, scheduler as scheduler_module
from app.agent import PostGenerationError, generate_post, pick_random_topic
from app.config import get_settings
from app.content import GeneratedPost
from app.curator import CurationError, CuratedTopic, curate
from app.database import get_post, mark_linkedin_published, save_generated_post
from app.linkedin import (
    DEFAULT_REDIRECT_URI,
    LinkedInError,
    OAUTH_SCOPES,
    build_authorization_url,
    exchange_code,
    fetch_member_urn,
    publish_post,
    refresh_access_token,
)
from app.research import ResearchError, research

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RECENT_POSTS_FILE = DATA_DIR / "recent_posts.json"
MAX_RECENT_POSTS = 10


def configure_output() -> None:
    """Garante saída UTF-8 no Windows (evita caracteres quebrados)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def configure_discord_logging() -> None:
    """Logs visíveis para os comandos que conversam com o Discord."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


# ---------------------------------------------------------------------------
# Histórico editorial (diversidade) — sidecar JSON até existir o banco
# ---------------------------------------------------------------------------


def load_recent_topics(path: Path = RECENT_POSTS_FILE) -> list[str]:
    """Carrega os temas dos posts recentes (usado no critério de diversidade)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []

    topics: list[str] = []
    for item in data:
        if isinstance(item, dict) and item.get("topic"):
            topics.append(str(item["topic"]))
        elif isinstance(item, str) and item.strip():
            topics.append(item)
    return topics


def record_recent_post(topic: str, category: str, path: Path = RECENT_POSTS_FILE) -> None:
    """Registra o tema curado no histórico, mantendo apenas os mais recentes."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = []
    if not isinstance(data, list):
        data = []

    data.append(
        {
            "topic": topic,
            "category": category,
            "date": datetime.now().date().isoformat(),
        }
    )
    data = data[-MAX_RECENT_POSTS:]
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------


def run_env_check() -> None:
    """Exibe o status atual do ambiente (.env, chaves e configurações)."""
    settings = get_settings()

    print("LinkedIn Daily — verificação do ambiente")
    print(f"  Modelo Groq:   {settings.groq_model}")
    print(f"  Fuso horário:  {settings.timezone}")
    print(f"  Agendamento:   {settings.post_hour:02d}:{settings.post_minute:02d}")
    print(f"  Modo:          {settings.publication_mode}")
    print(f"  Banco:         {settings.database_url}")
    print()

    checks = (
        ("GROQ_API_KEY", settings.groq_api_key),
        ("TAVILY_API_KEY", settings.tavily_api_key),
        ("DISCORD_BOT_TOKEN", settings.discord_bot_token),
        ("DISCORD_CHANNEL_ID", settings.discord_channel_id),
        ("DISCORD_APPROVED_USER_ID", settings.discord_approved_user_id),
        ("LINKEDIN_CLIENT_ID", settings.linkedin_client_id),
        ("LINKEDIN_CLIENT_SECRET", settings.linkedin_client_secret),
        ("LINKEDIN_ACCESS_TOKEN", settings.linkedin_access_token),
        ("LINKEDIN_AUTHOR_URN", settings.linkedin_author_urn),
    )
    for name, value in checks:
        status = "configurada" if value else "ausente"
        print(f"  {name:<26} {status}")

    print()


def run_generate(topic: str | None) -> int:
    """Gera um post educativo e imprime o resultado no terminal."""
    selected_topic = topic.strip() if topic and topic.strip() else pick_random_topic()

    print(f"Tema: {selected_topic}")
    print("Gerando post com o agente (PydanticAI + Groq)...\n")

    try:
        post = generate_post(selected_topic)
    except PostGenerationError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1

    print_post(post)
    return 0


def print_post(post: GeneratedPost) -> None:
    """Imprime o post gerado em formato legível no terminal."""
    line = "=" * 60
    print(line)
    print(post.title)
    print(f"Categoria: {post.category} | Tema: {post.topic}")
    print(line)
    print(post.hook)
    print()
    print(post.body)
    print()
    print(post.conclusion)
    print()
    print(f"Pergunta para discussão: {post.discussion_question}")
    print("Hashtags: " + " ".join(f"#{tag}" for tag in post.hashtags))
    print("Fontes:")
    for source in post.sources:
        print(f"  - {source}")
    print(line)


def run_research() -> int:
    """Executa a pesquisa tecnológica no Tavily e imprime as fontes."""
    print("Executando pesquisa tecnológica (Tavily)...\n")

    try:
        result = research()
    except ResearchError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1

    print(f"Consultas executadas: {result.queries_run} | Fontes válidas: {len(result.sources)}")
    if result.errors:
        print(f"Avisos ({len(result.errors)} consulta(s) com falha):")
        for error in result.errors:
            print(f"  - {error}")
    print()

    for source in result.sources:
        date = source.published_date or "sem data"
        kind = " [opinião]" if source.is_opinion else ""
        print(f"  [{source.category}] {source.title}{kind}")
        print(f"      {source.domain} | {date}")
        print(f"      {source.url}")
    print()
    return 0


def run_curate() -> int:
    """Executa pesquisa + curadoria e imprime o assunto escolhido do dia."""
    print("Executando pesquisa (Tavily) e curadoria (PydanticAI + Groq)...\n")

    try:
        result = research()
        print(f"Pesquisa concluída: {len(result.sources)} fontes válidas em {result.queries_run} consultas.\n")
        recent = load_recent_topics()
        chosen = curate(result, recent)
    except (ResearchError, CurationError) as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1

    print_curation(chosen)
    record_recent_post(chosen.topic, chosen.category)
    print("\nHistórico editorial atualizado em data/recent_posts.json (diversidade).")
    return 0


def print_curation(topic: CuratedTopic) -> None:
    """Imprime o resultado da curadoria em formato legível."""
    line = "=" * 60
    print(line)
    print(f"Tema escolhido: {topic.topic}")
    mode = "conteúdo atemporal" if topic.is_timeless else "novidade"
    print(f"Categoria: {topic.category} | Pontuação: {topic.relevance_score:.1f}/10 | {mode}")
    print(line)
    print(f"Justificativa: {topic.justification}")
    print()
    print(f"Resumo da descoberta: {topic.summary}")

    if topic.sources:
        print("\nFontes consultadas:")
        for source in topic.sources:
            date = source.published_date or "sem data"
            print(f"  - {source.title} ({source.domain}, {date})")
            print(f"    {source.url}")
    if topic.references:
        print("\nReferências para o conteúdo atemporal:")
        for reference in topic.references:
            print(f"  - {reference}")
    print(line)


def run_submit(topic: str | None, *, wait: bool = True, force: bool = False) -> int:
    """Pipeline completo: histórico → pesquisa → curadoria → geração → Discord.

    Delega a rotina unificada (`app.scheduler.run_daily_pipeline`), usada
    também pelo agendador — mesmo comportamento das 07:00. `force=True`
    ignora a guarda de ciclo (um post por dia), mas mantém as demais.
    """
    configure_output()
    outcome = scheduler_module.run_daily_pipeline(
        topic, wait=wait, force=force, log=print
    )
    return 1 if outcome.startswith(("failed:", "repeated")) else 0


def run_daily() -> int:
    """Executa a rotina diária manualmente, sem esperar pelas 07:00."""
    return run_submit(None, wait=True)


def run_schedule() -> int:
    """Inicia o daemon: agendador diário + bot do Discord conectado."""
    configure_output()
    configure_discord_logging()
    try:
        scheduler_module.run_scheduler()
    except scheduler_module.SchedulerError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    except Exception as exc:  # falhas de conexão/gateway são reportadas com clareza
        print(f"[erro] {exc}", file=sys.stderr)
        return 1


def run_send(post_id: int, *, wait: bool = True) -> int:
    """Envia (ou reenvia) um post pendente para o Discord."""
    configure_output()
    return _send_to_discord(post_id, wait=wait)


def _send_to_discord(post_id: int, *, wait: bool) -> int:
    configure_discord_logging()
    try:
        final_status = asyncio.run(discord_bot.send_and_wait(post_id, wait=wait))
    except discord_bot.DiscordError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        print(
            f"O post #{post_id} permanece pendente. Reenvie com "
            f"'python -m app.main send --post-id {post_id}'.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        print(
            f"\nAguardamento interrompido. O post #{post_id} permanece pendente — "
            "rode 'python -m app.main bot' para processar os botões."
        )
        return 0

    if final_status is None:
        print(
            f"Post #{post_id} enviado ao Discord (modo --no-wait). "
            "Rode 'python -m app.main bot' para processar os botões."
        )
        return 0

    badges = {
        "approved": "aprovado ✅ (publicação simulada)",
        "rejected": "rejeitado ❌",
    }
    print(f"Decisão registrada: post #{post_id} → {badges.get(final_status, final_status)}")
    return 0


def run_bot_command() -> int:
    """Inicia o daemon do bot (processa os cliques dos botões)."""
    configure_output()
    configure_discord_logging()
    try:
        discord_bot.run_bot()
    except discord_bot.DiscordError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1
    return 0


def run_linkedin_auth() -> int:
    """Fluxo OAuth 2.0 pelo terminal: autorização + troca de código por tokens."""
    configure_output()
    settings = get_settings()
    if not settings.linkedin_client_id or not settings.linkedin_client_secret:
        print(
            "[erro] LINKEDIN_CLIENT_ID / LINKEDIN_CLIENT_SECRET ausentes no .env.",
            file=sys.stderr,
        )
        return 1

    redirect_uri = settings.linkedin_redirect_uri or DEFAULT_REDIRECT_URI
    state = secrets.token_urlsafe(16)
    url = build_authorization_url(settings.linkedin_client_id, redirect_uri, state)

    print("1) No Developer Portal (aba Auth → Redirect URLs), cadastre EXATAMENTE")
    print("   esta URL (mesmo esquema, porta e caminho — correspondência exata):")
    print(f"   {redirect_uri}")
    print("\n2) Abra a URL abaixo, faça login e autorize os escopos:")
    print(f"   Escopos: {' '.join(OAUTH_SCOPES)}")
    print(f"   {url}")
    print("\n3) Após autorizar, o navegador irá para uma página que pode falhar")
    print("   ao carregar (esperado). Copie a URL completa do navegador e cole aqui:")
    try:
        pasted = input("\n> ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    parsed = urlparse(pasted)
    query = parse_qs(parsed.query)
    if query.get("state", [""])[0] != state:
        print("[erro] state inválido na URL colada — tente o fluxo novamente.", file=sys.stderr)
        return 1
    code = query.get("code", [""])[0]
    if not code:
        print("[erro] 'code' ausente na URL colada.", file=sys.stderr)
        return 1

    try:
        tokens = exchange_code(
            code,
            redirect_uri,
            client_id=settings.linkedin_client_id,
            client_secret=settings.linkedin_client_secret,
        )
    except LinkedInError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1

    print("\nPronto! Adicione ao .env (nunca commite estes valores):")
    print(f"LINKEDIN_ACCESS_TOKEN={tokens.access_token}")
    if tokens.expires_in:
        print(f"# expira em ~{tokens.expires_in // 86400} dias")
    if tokens.refresh_token:
        print(f"LINKEDIN_REFRESH_TOKEN={tokens.refresh_token}")

    try:
        author_urn = fetch_member_urn(tokens.access_token)
        print(f"LINKEDIN_AUTHOR_URN={author_urn}")
    except LinkedInError as exc:
        print(f"# LINKEDIN_AUTHOR_URN não obtido automaticamente ({exc}).")
        print("# Defina manualmente: LINKEDIN_AUTHOR_URN=urn:li:person:SEU_ID")
    print("\nDepois de preencher o .env, publique com PUBLICATION_MODE=live:")
    print("  python -m app.main publish --post-id N")
    return 0


def run_linkedin_refresh() -> int:
    """Renova o access token do LinkedIn via refresh token."""
    configure_output()
    settings = get_settings()
    if not settings.linkedin_refresh_token:
        print(
            "[erro] LINKEDIN_REFRESH_TOKEN ausente no .env — gere tokens com 'linkedin-auth'.",
            file=sys.stderr,
        )
        return 1
    if not settings.linkedin_client_id or not settings.linkedin_client_secret:
        print(
            "[erro] LINKEDIN_CLIENT_ID / LINKEDIN_CLIENT_SECRET ausentes no .env.",
            file=sys.stderr,
        )
        return 1

    try:
        tokens = refresh_access_token(
            settings.linkedin_refresh_token,
            client_id=settings.linkedin_client_id,
            client_secret=settings.linkedin_client_secret,
        )
    except LinkedInError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1

    print("Novo access token gerado. Atualize o .env:")
    print(f"LINKEDIN_ACCESS_TOKEN={tokens.access_token}")
    if tokens.expires_in:
        print(f"# expira em ~{tokens.expires_in // 86400} dias")
    if tokens.refresh_token and tokens.refresh_token != settings.linkedin_refresh_token:
        print(f"LINKEDIN_REFRESH_TOKEN={tokens.refresh_token}")
    return 0


def run_publish(post_id: int) -> int:
    """Publica no LinkedIn um post aprovado (real apenas em modo live)."""
    configure_output()
    settings = get_settings()

    with discord_bot.get_session_factory()() as session:
        record = get_post(session, post_id)
    if record is None:
        print(f"[erro] Post #{post_id} não encontrado no banco.", file=sys.stderr)
        return 1

    if settings.publication_mode != "live":
        print(
            f"[modo mock] PUBLICATION_MODE='{settings.publication_mode}': "
            "nada é publicado no LinkedIn."
        )
        print(
            "Para habilitar a publicação real: PUBLICATION_MODE=live + "
            "LINKEDIN_ACCESS_TOKEN e LINKEDIN_AUTHOR_URN preenchidos no .env."
        )
        return 0

    try:
        result = publish_post(record)
    except LinkedInError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1

    with discord_bot.get_session_factory()() as session:
        fresh = get_post(session, post_id)
        if fresh is None or mark_linkedin_published(session, fresh, result.urn) is None:
            print(
                f"[erro] Post #{post_id} já possui registro de publicação — nada feito.",
                file=sys.stderr,
            )
            return 1

    print(f"Post #{post_id} publicado no LinkedIn: {result.urn}")
    print(f"URL: https://www.linkedin.com/feed/update/{result.urn}/")

    try:
        updated = asyncio.run(discord_bot.refresh_message(post_id))
        if updated:
            print("Mensagem do Discord atualizada com o resultado.")
    except discord_bot.DiscordError as exc:
        print(f"[aviso] Não foi possível atualizar a mensagem no Discord: {exc}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Monta o parser de comandos da CLI."""
    parser = argparse.ArgumentParser(
        prog="linkedin-daily",
        description="Geração e aprovação de posts educativos para o LinkedIn.",
    )
    commands = parser.add_subparsers(dest="command", required=False)

    generate = commands.add_parser("generate", help="Gera um post educativo com o agente.")
    generate.add_argument(
        "--topic",
        "-t",
        default=None,
        help="Tema do post. Se omitido, um tema é sorteado.",
    )

    commands.add_parser("research", help="Executa a pesquisa tecnológica (Tavily).")
    commands.add_parser("curate", help="Executa pesquisa + curadoria do dia.")

    submit = commands.add_parser(
        "submit", help="Pipeline completo: pesquisa, curadoria, geração e envio ao Discord."
    )
    submit.add_argument("--topic", "-t", default=None, help="Gera diretamente com este tema (pula pesquisa e curadoria).")
    submit.add_argument(
        "--no-wait",
        action="store_true",
        help="Envia a mensagem e encerra sem aguardar a decisão.",
    )
    submit.add_argument(
        "--force",
        action="store_true",
        help="Ignora a guarda de um post por dia (as demais guardas continuam).",
    )

    send = commands.add_parser("send", help="Envia (ou reenvia) um post pendente ao Discord.")
    send.add_argument("--post-id", type=int, required=True, help="Id do post no banco.")
    send.add_argument("--no-wait", action="store_true", help="Envia e encerra sem aguardar.")

    commands.add_parser(
        "daily", help="Rotina diária manual (histórico → pesquisa → curadoria → geração → envio)."
    )
    commands.add_parser("schedule", help="Daemon: agendador diário (07:00) + bot do Discord.")
    commands.add_parser("bot", help="Daemon: processa os cliques dos botões de decisão.")

    commands.add_parser(
        "linkedin-auth",
        help="OAuth 2.0 do LinkedIn: gera tokens e o URN do membro para o .env.",
    )
    publish = commands.add_parser(
        "publish", help="Publica no LinkedIn um post aprovado (real apenas em modo live)."
    )
    publish.add_argument("--post-id", type=int, required=True, help="Id do post no banco.")

    commands.add_parser(
        "linkedin-refresh",
        help="Renova o LINKEDIN_ACCESS_TOKEN usando o LINKEDIN_REFRESH_TOKEN.",
    )

    commands.add_parser("check", help="Verifica o ambiente e as credenciais do .env.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Executa o comando informado (padrão: `check`)."""
    configure_output()
    args = build_parser().parse_args(argv)

    if args.command == "generate":
        return run_generate(args.topic)
    if args.command == "research":
        return run_research()
    if args.command == "curate":
        return run_curate()
    if args.command == "submit":
        return run_submit(args.topic, wait=not args.no_wait, force=args.force)
    if args.command == "send":
        return run_send(args.post_id, wait=not args.no_wait)
    if args.command == "daily":
        return run_daily()
    if args.command == "schedule":
        return run_schedule()
    if args.command == "bot":
        return run_bot_command()
    if args.command == "linkedin-auth":
        return run_linkedin_auth()
    if args.command == "linkedin-refresh":
        return run_linkedin_refresh()
    if args.command == "publish":
        return run_publish(args.post_id)
    if args.command in (None, "check"):
        run_env_check()
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
