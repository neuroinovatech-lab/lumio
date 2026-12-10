"""
Tarefa AGENDADA: Atualizar Perfis (todo dia)
Roda scraping leve (so stats, sem Gemini, sem download).
Atualiza ig_items_all + profile_snapshots.

Windows: Agendador de Tarefas "Lumio_AtualizarPerfis_Diario".
Mac: chamada pela rotina_diaria.py (launchd, 05:30).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _lumio import criar_log, http, subir_lumio, esperar_job  # noqa: E402
import dono  # noqa: E402  (instaos/ já está no sys.path pelo _lumio)

USERS = dono.monitorados()  # o dono e os perfis que ele acompanha (dono/dono.json)
log = criar_log("daily")


def main():
    log("=" * 60)
    log(f"INICIO: Atualizar Perfis Diario para {len(USERS)} perfis")

    # Verifica se Lumio esta no ar — sobe se necessario
    if not subir_lumio(log):
        log("ERRO: Lumio nao esta rodando e nao consegui subir. Abortando.")
        sys.exit(1)

    # Cria job
    j = http("POST", "/api/job", log=log)
    if not j or "job_id" not in j:
        log("ERRO: Nao consegui criar job")
        sys.exit(1)
    jid = j["job_id"]
    log(f"Job criado: {jid}")

    # Dispara scraping de perfis
    r = http("POST", f"/api/profile/scrape/{jid}", {"users": USERS}, log=log)
    if not r or not r.get("ok"):
        log(f"ERRO: Falha ao iniciar scraping: {r}")
        sys.exit(1)
    log(f"Scraping iniciado para: {', '.join(USERS)}")

    # Aguarda conclusao (max 60min)
    status = esperar_job(jid, log, limite_s=3600, intervalo_s=30, rotulo="ainda rodando")
    if status == "timeout":
        log("TIMEOUT: 60min sem concluir")
        sys.exit(1)

    if status != "done":
        log(f"FALHOU: o scraping terminou com status={status}. Ver o Log do Lumio.")
        log("=" * 60)
        sys.exit(1)

    log("Atualizar Perfis concluido com sucesso")
    log("=" * 60)


if __name__ == "__main__":
    main()
