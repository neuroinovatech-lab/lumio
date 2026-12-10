# -*- coding: utf-8 -*-
"""Peças comuns das tarefas agendadas (Windows: Agendador de Tarefas; Mac: launchd).

Sem caminho fixo de máquina: tudo sai desta pasta, de variável de ambiente ou de maquina.py.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

AQUI = Path(__file__).resolve().parent
SERVER_DIR = AQUI.parent
sys.path.insert(0, str(SERVER_DIR))
import maquina  # noqa: E402

LUMIO_URL = maquina.URL
LOG_DIR = Path(os.getenv("LUMIO_LOG_TAREFAS", str(AQUI / "logs")))
LOG_DIR.mkdir(parents=True, exist_ok=True)


def criar_log(prefixo: str):
    arq = LOG_DIR / f"{prefixo}_{datetime.now().strftime('%Y-%m-%d')}.log"

    def log(msg):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] {msg}"
        print(line, flush=True)
        with open(arq, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    return log


def http(method, path, data=None, timeout=120, log=print):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    tok = maquina.token_servico()
    if tok:
        headers["X-Service-Token"] = tok
    req = urllib.request.Request(LUMIO_URL + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        log(f"ERRO HTTP {e.code} em {path}: {e.read()[:300].decode('utf-8', 'replace')}")
        return None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        log(f"ERRO HTTP em {path}: {e}")
        return None


def lumio_no_ar() -> bool:
    try:
        urllib.request.urlopen(LUMIO_URL, timeout=5)
        return True
    except Exception:
        return False


def subir_lumio(log) -> bool:
    """Sobe o Lumio em segundo plano se não estiver no ar (sem janela no Windows; no Mac,
    desligado do terminal). No Mac, o normal é o launchd já manter o servidor de pé."""
    if lumio_no_ar():
        log("Lumio já está no ar")
        return True
    log("Lumio fora do ar. Subindo em segundo plano...")
    agente = Path.home() / "Library" / "LaunchAgents" / "com.lumio.servidor.plist"
    if maquina.MAC and agente.exists():
        # no Mac quem cuida do servidor é o launchd: só pede para ele ligar
        subprocess.run(["launchctl", "kickstart", f"gui/{os.getuid()}/com.lumio.servidor"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for i in range(90):
            time.sleep(1)
            if lumio_no_ar():
                log(f"Lumio no ar após {i + 1}s (launchd)")
                return True
        log("O launchd não ligou o Lumio em 90s; tentando direto")
    cmd = [maquina.python_lumio(), "-m", "uvicorn", "server:app",
           "--host", maquina.HOST, "--port", str(maquina.PORTA)]
    extra = {}
    if maquina.WINDOWS:
        extra["creationflags"] = 0x00000008 | maquina.SEM_JANELA  # DETACHED_PROCESS | CREATE_NO_WINDOW
    else:
        extra["start_new_session"] = True
    subprocess.Popen(cmd, cwd=str(SERVER_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **extra)
    for i in range(90):
        time.sleep(1)
        if lumio_no_ar():
            log(f"Lumio no ar após {i + 1}s")
            return True
    log("ERRO: o Lumio não subiu em 90s")
    return False


def esperar_job(jid, log, limite_s, intervalo_s=30, rotulo="rodando"):
    """Devolve o status final do job ('done', 'error', ...) ou 'timeout'."""
    inicio = time.time()
    while time.time() - inicio < limite_s:
        time.sleep(intervalo_s)
        s = http("GET", f"/api/job/{jid}", log=log)
        if not s:
            continue
        status = s.get("status", "running")
        if status != "running":
            log(f"FIM: status={status} ({int(time.time() - inicio)}s)")
            return status
        log(f"... {rotulo} ({int(time.time() - inicio)}s)")
    return "timeout"
