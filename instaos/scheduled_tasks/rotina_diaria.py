# -*- coding: utf-8 -*-
"""Rotina diária do Lumio (no Mac da Dra roda às 05:30 pelo launchd; serve no Windows também).

Roda sem o Claude Code: só Python e o próprio Lumio (http://localhost:8100).

O que roda em cada dia vem de scheduled_tasks/rotina.json (fora do git; se não existir, vale
o PADRAO abaixo). Etapas possíveis:
  perfis             atualiza números dos perfis (leve, sem IA)  = daily_atualizar_perfis.py
  scraping_completo  top reels + transcrição + gancho (pesado)    = weekly_scraping_completo.py
  semana_completa    estratégia, roteiros, vídeo grande, carrosséis, análise e Pacote
                     (o mesmo botão "Rodar semana completa" da Pipeline Semanal)
  auto_analise       "O que está funcionando" do perfil dela (HTML na pasta da semana que a
                     semana_completa acabou de gerar; o run-full não gera esse relatório)

Uso:
  python rotina_diaria.py              # roda o que estiver marcado para hoje
  python rotina_diaria.py --mostrar    # só diz o que rodaria hoje
  python rotina_diaria.py perfis       # roda só as etapas pedidas
"""
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _lumio import AQUI, SERVER_DIR, LUMIO_URL, criar_log, http, subir_lumio, maquina  # noqa: E402
import dono  # noqa: E402

DIAS = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]
PADRAO = {
    "todo_dia": ["perfis"],
    "semanal": {"dia": "domingo", "etapas": ["scraping_completo", "semana_completa", "auto_analise"]},
    "semana": {"my_username": "", "n_carrosseis": 7, "n_scripts": 7,
               "n_video_grande": 1, "include_analise": True, "include_pacote": True},
}
ETAPAS = ("perfis", "scraping_completo", "semana_completa", "auto_analise")
_semana = {"pasta": None}  # pasta exports/<semana> que a semana_completa usou nesta rodada
log = criar_log("rotina")


def config() -> dict:
    cfg = json.loads(json.dumps(PADRAO))
    arq = AQUI / "rotina.json"
    if arq.exists():
        try:
            cfg.update(json.loads(arq.read_text(encoding="utf-8")))
        except Exception as e:
            log(f"AVISO: rotina.json inválido ({e}); usando o padrão")
    return cfg


def etapas_de_hoje(cfg: dict) -> list:
    hoje = DIAS[dt.date.today().weekday()]
    etapas = list(cfg.get("todo_dia") or [])
    sem = cfg.get("semanal") or {}
    if sem.get("dia") == hoje:
        etapas += [e for e in sem.get("etapas") or [] if e not in etapas]
    return etapas


def _script(nome: str, *args) -> bool:
    """Roda uma das tarefas agendadas e devolve True se terminou bem."""
    p = subprocess.run([maquina.python_lumio(), str(AQUI / nome), *args], cwd=str(SERVER_DIR),
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return p.returncode == 0


def perfis() -> bool:
    return _script("daily_atualizar_perfis.py")


def scraping_completo() -> bool:
    # sem gerar estratégia aqui: a semana_completa gera a dela em seguida
    p = subprocess.run([maquina.python_lumio(), "-c",
                        "import weekly_scraping_completo as w; w.main(gerar_estrategia=False)"],
                       cwd=str(AQUI), env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return p.returncode == 0


def semana_completa(cfg: dict) -> bool:
    """Dispara /api/weekly/run-full e acompanha pelo WebSocket (é por lá que o Lumio avisa o fim
    de cada etapa; o /api/job desse tipo de trabalho não muda de status)."""
    from websockets.sync.client import connect

    j = http("POST", "/api/job", log=log)
    if not j or "job_id" not in j:
        log("ERRO: não consegui criar o job da semana")
        return False
    jid = j["job_id"]
    corpo = dict(cfg.get("semana") or {})
    corpo.setdefault("prompt_context", maquina.configuracoes().get("strContext", ""))
    if not str(corpo.get("my_username") or "").strip():
        corpo["my_username"] = dono.arroba()  # vazio na rotina = o dono deste Lumio
    corpo.setdefault("source", "top")
    corpo["week_date"] = dt.date.today().isoformat()
    ws_url = LUMIO_URL.replace("http://", "ws://").replace("https://", "wss://") + f"/ws/{jid}"
    tok = maquina.token_servico()
    with connect(ws_url, additional_headers={"X-Service-Token": tok} if tok else None,
                 open_timeout=30, max_size=None) as ws:
        r = http("POST", f"/api/weekly/run-full/{jid}", corpo, log=log)
        if not r:
            return False
        _semana["pasta"] = r.get("out_dir") or None
        log(f"Semana completa iniciada ({corpo['week_date']}): {r.get('out_dir', '')}")
        erros = []
        limite = dt.datetime.now() + dt.timedelta(hours=3)
        while dt.datetime.now() < limite:
            try:
                msg = json.loads(ws.recv(timeout=600))
            except TimeoutError:
                log("... semana ainda rodando")
                continue
            tipo = msg.get("type")
            if tipo in ("step", "step_start"):
                log(f"  etapa: {msg.get('name') or msg.get('step')}")
            elif tipo == "step_error":
                erros.append(f"{msg.get('step')}: {msg.get('msg')}")
                log(f"  ERRO na etapa {msg.get('step')}: {msg.get('msg')}")
            elif tipo == "log":
                log(f"  {msg.get('msg')}")
            elif tipo == "done":
                for d in msg.get("deliverables") or []:
                    log(f"  entrega: {d.get('name')} ({d.get('size_kb')} KB)")
                log("Semana completa terminou" + (f" com {len(erros)} erro(s)" if erros else " sem erros"))
                return not erros
            elif tipo == "error":
                log(f"ERRO FATAL na semana: {msg.get('msg')}")
                return False
        log("TIMEOUT: a semana passou de 3 horas")
        return False


def auto_analise(cfg: dict) -> bool:
    user = ((cfg.get("semana") or {}).get("my_username") or dono.arroba()).lstrip("@")
    hoje = dt.date.today()
    meses = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
    # mesma pasta da semana que acabou de ser gerada (aparece em "Documentos da semana");
    # rodando sozinha, vai na pasta de hoje, que é a week_date que a rotina manda ao run-full
    pasta = Path(_semana["pasta"]) if _semana["pasta"] else SERVER_DIR / "ig_scrape_out" / "exports" / hoje.isoformat()
    saida = pasta / f"Auto_Analise_{user.replace('.', '_')}_{hoje.day:02d}{meses[hoje.month - 1]}{hoje.year}.html"
    saida.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run([maquina.python_lumio(), "-m", "pipeline.auto_analysis", user, str(saida)],
                       cwd=str(SERVER_DIR), env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    if p.returncode == 0:
        log(f"  auto-análise: {saida.name}")
    return p.returncode == 0


def main():
    cfg = config()
    pedidas = [a for a in sys.argv[1:] if not a.startswith("--")]
    etapas = pedidas or etapas_de_hoje(cfg)
    desconhecidas = [e for e in etapas if e not in ETAPAS]
    if desconhecidas:
        sys.exit(f"Etapa desconhecida: {', '.join(desconhecidas)}. Use: {', '.join(ETAPAS)}")
    if "--mostrar" in sys.argv:
        print(f"Hoje ({DIAS[dt.date.today().weekday()]}): {', '.join(etapas) or 'nada'}")
        return

    log("=" * 60)
    log(f"ROTINA: {', '.join(etapas) or 'nada para hoje'}")
    if not etapas:
        return
    if not subir_lumio(log):
        sys.exit(1)

    falhas = []
    for e in etapas:
        if e in falhas:
            continue
        log(f"--- {e} ---")
        try:
            ok = {"perfis": perfis, "scraping_completo": scraping_completo,
                  "semana_completa": lambda: semana_completa(cfg),
                  "auto_analise": lambda: auto_analise(cfg)}[e]()
        except Exception as ex:
            log(f"ERRO em {e}: {ex}")
            ok = False
        if not ok:
            falhas.append(e)
            # semana sem dados novos sairia com dados velhos: não segue
            if e == "scraping_completo" and "semana_completa" in etapas:
                log("Scraping completo falhou: a semana completa NÃO vai rodar com dados velhos.")
                falhas.append("semana_completa")
    log(f"FIM DA ROTINA: {'tudo certo' if not falhas else 'falhou: ' + ', '.join(falhas)}")
    log("=" * 60)
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
