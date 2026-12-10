"""
Tarefa AGENDADA: Scraping Semanal Completo (todo Domingo)
Roda scraping pesado com Gemini (top reels + transcricao + hook analysis).
Depois gera nova estrategia da semana automaticamente.

Windows: Agendador de Tarefas "Lumio_ScrapingSemanal_Completo".
Mac: chamada pela rotina_diaria.py no dia da semana configurado.
"""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _lumio import SERVER_DIR, criar_log, http, subir_lumio, esperar_job, maquina  # noqa: E402

import dono  # noqa: E402

USERS = dono.monitorados()  # o dono e os perfis que ele acompanha (dono/dono.json)
GEN_STRATEGY = SERVER_DIR / "pipeline" / "gen_strategy_standalone.py"
log = criar_log("weekly")


def main(gerar_estrategia=True):
    log("=" * 60)
    log("INICIO: Scraping Semanal Completo" + (" + Estrategia" if gerar_estrategia else ""))

    # Verifica Lumio no ar — sobe se necessario
    if not subir_lumio(log):
        log("ERRO: Lumio nao subiu. Abortando.")
        sys.exit(1)

    # ETAPA 1: Scraping completo com Gemini
    log("[1/2] Scraping completo com Gemini (top reels + transcricao + hook)...")
    j = http("POST", "/api/job", log=log)
    if not j or "job_id" not in j:
        log("ERRO: Nao consegui criar job")
        sys.exit(1)
    jid = j["job_id"]
    log(f"Job criado: {jid}")

    chave = maquina.chave_gemini()  # env GEMINI_API_KEY ou Configurações
    if not chave:
        log("AVISO: sem chave do Gemini. A coleta roda, mas sem transcrição e sem análise do gancho "
            "dos vídeos (isso usa o Gemini). Para ligar: colar a chave em Configurações.")
    payload = {
        "users": USERS,
        "top_n_reels": 5,
        "days": 14,
        "limit_cards": 40,
        "scroll_rounds": 40,
        "with_gemini": bool(chave),
        "gemini_api_key": chave,
        "download_videos": True,
        "username": "@" + dono.arroba(),
        "headless": False,
    }
    r = http("POST", f"/api/scrape/{jid}", payload, log=log)
    if not r:
        log("ERRO: Falha ao iniciar scraping completo")
        sys.exit(1)

    # Aguarda conclusao do scraping (max 2h)
    status = esperar_job(jid, log, limite_s=7200, intervalo_s=60, rotulo="scraping rodando")
    if status == "timeout":
        log("TIMEOUT: scraping passou de 2h")
        sys.exit(1)
    if status != "done":
        log(f"FALHOU: scraping terminou com status={status} — estrategia NAO gerada (seria com dados velhos)")
        sys.exit(1)
    log("Scraping completo concluido")

    if not gerar_estrategia:
        log("=" * 60)
        return

    # ETAPA 2: Gerar estrategia nova
    log("[2/2] Gerando nova estrategia...")
    try:
        result = subprocess.run(
            [maquina.python_lumio(), str(GEN_STRATEGY)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
            cwd=str(SERVER_DIR), env={**os.environ, "PYTHONIOENCODING": "utf-8"}
        )
        log(f"gen_strategy stdout: {result.stdout[-500:]}")
        if result.returncode != 0:
            log(f"ERRO gen_strategy: {result.stderr[-300:]}")
        else:
            log("Estrategia gerada com sucesso")
    except Exception as e:
        log(f"ERRO ao rodar gen_strategy: {e}")

    log("Scraping Semanal Completo concluido")
    log("=" * 60)


if __name__ == "__main__":
    main()
