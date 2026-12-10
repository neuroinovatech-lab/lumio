# -*- coding: utf-8 -*-
"""Atualização do Lumio instalado (Mac da Dra, Mac do Fernando...) a partir do GitHub.

Como funciona:
  - Cada versão publicada é um commit no ramo `main` do repositório no GitHub (público: sem código nenhum).
  - O Lumio instalado guarda qual versão está rodando em `instaos/.versao_instalada`.
  - `status()` pergunta ao GitHub qual é a última (no máximo a cada 12 h, ou quando pedem)
    e devolve o que mudou desde a instalada (os títulos dos commits).
  - `aplicar()` baixa o pacote da versão nova, confere tudo (caminhos, sintaxe do Python,
    pacotes do requirements) ANTES de mexer em qualquer arquivo, troca só o código,
    guarda a versão anterior em `.atualizacao_anterior/` e sai do processo: o launchd
    (KeepAlive) liga o servidor de novo já com o código novo.

O que NUNCA muda numa atualização: dados, bancos, logs, logins, chaves e configurações
locais. Eles não estão no repositório e, mesmo que aparecessem no pacote, são pulados.

Se o repositório for privado, o código de leitura do GitHub (token) fica só em `atualizacao_config.json` (fora do git)
e não sai em status, log ou tela.

No Windows de desenvolvimento (pasta zero-one) isto fica desligado: lá o código é a fonte.
"""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import io
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent          # .../instaos
RAIZ = BASE.parent                               # .../Lumio (instalado) ou .../artifacts (dev)
CFG_PATH = BASE / "atualizacao_config.json"
VERSAO_PATH = BASE / ".versao_instalada"
MANIFESTO_PATH = BASE / ".manifesto_instalado.json"
CACHE_PATH = BASE / ".atualizacao_cache.json"
ANTERIOR = RAIZ / ".atualizacao_anterior"

# Repositório (público) onde cada versão é publicada. Pode ser trocado no atualizacao_config.json
# ou pela variável LUMIO_ATUALIZACAO_REPO. Repositório privado: precisa do código de atualização.
REPO_PADRAO = os.getenv("LUMIO_ATUALIZACAO_REPO", "neuroinovatech-lab/lumio")  # onde o Lumio publica as versões novas
RAMO_PADRAO = "main"
API = os.getenv("LUMIO_ATUALIZACAO_API", "https://api.github.com")  # trocado só em teste
INTERVALO_S = 12 * 3600

# Nunca sobrescrever nem apagar (mesmo que venha no pacote). Relativo à RAIZ.
PROTEGIDOS = [
    ".git", ".git/*", ".venv", ".venv/*", ".atualizacao_*", ".atualizacao_*/*",
    "instaos/ig_scrape_out/*", "instaos/logs/*", "instaos/backup/*", "instaos/chrome_profile*",
    "instaos/insights_sessoes/*", "instaos/carousel_output/*",
    "instaos/lumio_settings.json", "instaos/ia_config.json", "instaos/meta_config.json",
    "instaos/atualizacao_config.json", "instaos/saved_users.json", "instaos/.service_token",
    "instaos/dono", "instaos/dono/*",
    "instaos/.admin_senha", "instaos/.versao_instalada", "instaos/.manifesto_instalado.json",
    "instaos/.atualizacao_cache.json", "instaos/cookie*.txt", "*cookies*",
    "instaos/scheduled_tasks/rotina.json", "instaos/scheduled_tasks/logs/*",
    "tools/cliproxy/config.yaml", "tools/cliproxy/cli-proxy-api", "tools/cliproxy/cli-proxy-api.exe",
    "*.sqlite3", "*.sqlite3-*", "*.db", "*.log", "*/__pycache__/*", "*.pyc", ".DS_Store",
]

_lock = threading.Lock()
_estado = {"aplicando": False, "etapa": "", "erro": None}


class ErroAtualizacao(Exception):
    pass


# ── configuração ─────────────────────────────────────────────────────────────
def desenvolvimento() -> bool:
    """True no Windows dele (zero-one/web/artifacts/instaos): lá não se atualiza nada."""
    if os.getenv("LUMIO_ATUALIZACAO_TESTE"):
        return False
    return RAIZ.name == "artifacts" and RAIZ.parent.name == "web"


def _cfg() -> dict:
    try:
        c = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    except Exception:
        c = {}
    c.setdefault("repo", REPO_PADRAO)
    c.setdefault("ramo", RAMO_PADRAO)
    return c


def _salvar_cfg(c: dict):
    tmp = CFG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CFG_PATH)
    try:
        os.chmod(CFG_PATH, 0o600)
    except Exception:
        pass


def versao_instalada() -> str:
    try:
        return VERSAO_PATH.read_text(encoding="utf-8").strip()
    except Exception:
        return ""


# ── GitHub ───────────────────────────────────────────────────────────────────
def _req(url: str, token: str, aceita: str = "application/vnd.github+json", timeout: int = 30):
    cab = {"Accept": aceita, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "lumio-atualizador"}
    if token:  # repositório público não precisa de código
        cab["Authorization"] = f"Bearer {token}"
    r = urllib.request.Request(url, headers=cab)
    try:
        return urllib.request.urlopen(r, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise ErroAtualizacao("O código de atualização não vale mais (ou foi digitado errado). Gere um novo e cole em Configurações › Atualizações.")
        if e.code == 403 and e.headers.get("X-RateLimit-Remaining") == "0":
            raise ErroAtualizacao("O GitHub pediu para esperar um pouco antes de conferir de novo. Tente daqui a uma hora.")
        if e.code in (403, 404):
            raise ErroAtualizacao("Não achei o repositório do Lumio no GitHub (ou ele é privado e falta o código de atualização).")
        raise ErroAtualizacao(f"O GitHub respondeu com erro {e.code}. Tente de novo mais tarde.")
    except urllib.error.URLError:
        raise ErroAtualizacao("Sem internet (ou o GitHub não respondeu). Tente de novo mais tarde.")


def _json(url: str, token: str):
    with _req(url, token) as r:
        return json.loads(r.read().decode("utf-8"))


def _titulo(msg: str) -> str:
    return (msg or "").strip().splitlines()[0][:200] if msg else ""


def _novidades(repo: str, token: str, local: str, remoto: str, ramo: str) -> list:
    """Títulos das versões entre a instalada e a nova (mais nova primeiro)."""
    commits = None
    if local:
        try:
            d = _json(f"{API}/repos/{repo}/compare/{local}...{remoto}", token)
            commits = d.get("commits") or []
        except ErroAtualizacao:
            commits = None  # versão local sumiu do histórico: mostra as últimas
    if commits is None:
        commits = list(reversed(_json(f"{API}/repos/{repo}/commits?sha={ramo}&per_page=10", token)))
    out = []
    for c in reversed(commits):
        cm = c.get("commit") or {}
        t = _titulo(cm.get("message", ""))
        if not t or t.lower().startswith(("merge ", "wip")):
            continue
        out.append({"titulo": t, "data": ((cm.get("committer") or {}).get("date") or "")[:10]})
    return out[:30]


# ── status ───────────────────────────────────────────────────────────────────
def status(forcar: bool = False) -> dict:
    base = {"desenvolvimento": desenvolvimento(), "aplicando": _estado["aplicando"],
            "etapa": _estado["etapa"], "erro_aplicar": _estado["erro"],
            "versao_instalada": versao_instalada()[:7]}
    if base["desenvolvimento"]:
        return {**base, "configurado": False,
                "msg": "Este é o computador de desenvolvimento: o código daqui é a fonte das atualizações."}
    c = _cfg()
    if not c.get("repo"):
        return {**base, "configurado": False, "repo": ""}
    base.update({"configurado": True, "repo": c["repo"], "com_codigo": bool(c.get("token"))})

    try:
        cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    agora = time.time()
    if not forcar and cache.get("local") == versao_instalada() and agora - cache.get("em", 0) < INTERVALO_S:
        return {**base, **cache.get("res", {})}

    try:
        ult = _json(f"{API}/repos/{c['repo']}/commits/{c['ramo']}", c.get("token", ""))
        remoto = ult["sha"]
        local = versao_instalada()
        res = {"versao_nova": remoto[:7], "sha_novo": remoto,
               "verificado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "erro": None}
        if local == remoto:
            res.update(tem_nova=False, novidades=[])
        else:
            res.update(tem_nova=True, novidades=_novidades(c["repo"], c.get("token", ""), local, remoto, c["ramo"]))
    except ErroAtualizacao as e:
        res = {"tem_nova": False, "novidades": [], "erro": str(e),
               "verificado_em": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        CACHE_PATH.write_text(json.dumps({"em": agora, "local": versao_instalada(), "res": res},
                                         ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return {**base, **res}


def configurar(token: str, repo: str | None = None) -> dict:
    if desenvolvimento():
        return {"ok": False, "erro": "Este é o computador de desenvolvimento: não precisa de código de atualização."}
    token = (token or "").strip()
    if not token:
        return {"ok": False, "erro": "Cole o código de atualização."}
    c = _cfg()
    repo = (repo or c.get("repo") or "").strip().strip("/")
    if not repo or "/" not in repo:
        return {"ok": False, "erro": "Falta o nome do repositório (dono/lumio)."}
    try:
        _json(f"{API}/repos/{repo}/commits/{c['ramo']}", token)
    except ErroAtualizacao as e:
        return {"ok": False, "erro": str(e)}
    c.update(token=token, repo=repo)
    _salvar_cfg(c)
    try:
        CACHE_PATH.unlink()
    except Exception:
        pass
    return {"ok": True}


def desligar() -> dict:
    c = _cfg()
    c.pop("token", None)
    _salvar_cfg(c)
    try:
        CACHE_PATH.unlink()
    except Exception:
        pass
    return {"ok": True}


# ── aplicar ──────────────────────────────────────────────────────────────────
def _protegido(rel: str) -> bool:
    return any(fnmatch.fnmatch(rel, p) for p in PROTEGIDOS)


def _extrair(dados: bytes, destino: Path) -> Path:
    """Extrai o .tar.gz do GitHub com cuidado: nada fora da pasta, nada de link."""
    with tarfile.open(fileobj=io.BytesIO(dados), mode="r:gz") as tar:
        membros = tar.getmembers()
        if not membros:
            raise ErroAtualizacao("O pacote da versão nova veio vazio.")
        topo = membros[0].name.split("/")[0]
        for m in membros:
            nome = m.name
            if nome.startswith("/") or ".." in Path(nome).parts or nome.split("/")[0] != topo:
                raise ErroAtualizacao("O pacote da versão nova tem um caminho estranho. Nada foi trocado.")
            if not (m.isfile() or m.isdir()):
                continue  # links e especiais: ignorados
            alvo = destino / nome
            if m.isdir():
                alvo.mkdir(parents=True, exist_ok=True)
                continue
            alvo.parent.mkdir(parents=True, exist_ok=True)
            f = tar.extractfile(m)
            with open(alvo, "wb") as out:
                shutil.copyfileobj(f, out)
            if m.mode & 0o111:
                os.chmod(alvo, 0o755)
    return destino / topo


def _arquivos(raiz: Path) -> list:
    out = []
    for p in raiz.rglob("*"):
        if p.is_file():
            rel = p.relative_to(raiz).as_posix()
            if not _protegido(rel):
                out.append(rel)
    return sorted(out)


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 16), b""):
            h.update(bloco)
    return h.hexdigest()


def _etapa(txt: str):
    _estado["etapa"] = txt


def _aplicar(sha: str) -> dict:
    c = _cfg()
    _etapa("Baixando a versão nova")
    with _req(f"{API}/repos/{c['repo']}/tarball/{sha}", c.get("token", ""), timeout=180) as r:
        dados = r.read()

    with tempfile.TemporaryDirectory(prefix="lumio_atualiza_", dir=str(RAIZ)) as tmp:
        novo = _extrair(dados, Path(tmp))
        if not (novo / "instaos" / "server.py").exists():
            raise ErroAtualizacao("O pacote não parece ser o Lumio (falta instaos/server.py). Nada foi trocado.")
        arquivos_novos = _arquivos(novo)

        _etapa("Conferindo o código novo")
        for rel in arquivos_novos:
            if rel.endswith(".py"):
                try:
                    py_compile.compile(str(novo / rel), cfile=os.path.join(tmp, "_chk.pyc"), doraise=True)
                except py_compile.PyCompileError as e:
                    raise ErroAtualizacao(f"A versão nova tem um erro em {rel}. Nada foi trocado.") from e

        req_novo, req_atual = novo / "requirements.txt", RAIZ / "requirements.txt"
        if req_novo.exists() and (not req_atual.exists() or _sha256(req_novo) != _sha256(req_atual)):
            _etapa("Instalando pacotes novos do Python")
            p = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(req_novo)],
                               capture_output=True, text=True, timeout=1800)
            if p.returncode != 0:
                raise ErroAtualizacao("Não consegui instalar os pacotes novos do Python. Nada foi trocado. "
                                      + (p.stderr or "")[-300:])

        _etapa("Trocando os arquivos")
        anterior = versao_instalada() or "desconhecida"
        if ANTERIOR.exists():
            shutil.rmtree(ANTERIOR, ignore_errors=True)
        guarda = ANTERIOR / anterior[:12]
        trocados = novos_n = removidos = 0
        for rel in arquivos_novos:
            a, b = novo / rel, RAIZ / rel
            if b.exists():
                if _sha256(a) == _sha256(b):
                    continue
                (guarda / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(b, guarda / rel)
                trocados += 1
            else:
                novos_n += 1
            b.parent.mkdir(parents=True, exist_ok=True)
            tmpb = b.with_name(b.name + ".novo")
            shutil.copy2(a, tmpb)
            os.replace(tmpb, b)

        # Só apaga o que a atualização anterior instalou e que saiu da versão nova.
        try:
            antigos = set(json.loads(MANIFESTO_PATH.read_text(encoding="utf-8")))
        except Exception:
            antigos = set()
        for rel in sorted(antigos - set(arquivos_novos)):
            b = RAIZ / rel
            if b.is_file() and not _protegido(rel):
                (guarda / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(b), str(guarda / rel))
                removidos += 1

        MANIFESTO_PATH.write_text(json.dumps(arquivos_novos, ensure_ascii=False), encoding="utf-8")
        VERSAO_PATH.write_text(sha + "\n", encoding="utf-8")
        try:
            CACHE_PATH.unlink()
        except Exception:
            pass
    return {"trocados": trocados, "novos": novos_n, "removidos": removidos, "versao": sha[:7]}


def aplicar(reiniciar: bool = True) -> dict:
    if desenvolvimento():
        return {"ok": False, "erro": "Este é o computador de desenvolvimento: aqui não se atualiza."}
    if not _lock.acquire(blocking=False):
        return {"ok": False, "erro": "A atualização já está acontecendo."}
    try:
        st = status(forcar=True)
        if st.get("erro"):
            return {"ok": False, "erro": st["erro"]}
        if not st.get("tem_nova"):
            return {"ok": True, "nada": True, "msg": "O Lumio já está na versão mais nova."}
        _estado.update(aplicando=True, erro=None)
        try:
            r = _aplicar(st["sha_novo"])
        except ErroAtualizacao as e:
            _estado.update(aplicando=False, etapa="", erro=str(e))
            return {"ok": False, "erro": str(e)}
        except Exception as e:  # nunca deixar o servidor num estado estranho sem avisar
            _estado.update(aplicando=False, etapa="", erro=f"Falha inesperada: {e}")
            return {"ok": False, "erro": f"Falha inesperada na atualização: {e}"}
        _etapa("Reiniciando o Lumio")
        if reiniciar:
            # O launchd (KeepAlive) liga de novo em poucos segundos, já com o código novo.
            threading.Timer(1.5, lambda: os._exit(0)).start()
        return {"ok": True, **r, "reiniciando": reiniciar}
    finally:
        _lock.release()
