# -*- coding: utf-8 -*-
"""ia — motor de texto do Lumio.

Texto (estratégia, carrosséis, roteiros, relatório) vai para o CLAUDE pela
ASSINATURA da pessoa que usa o Lumio, sem chave de API. O caminho é o
CLIProxyAPI local (zero-one/tools/cliproxy), que fala com a conta logada por
OAuth em ~/.cli-proxy-api/.

O Claude não assiste vídeo. Para transcrever reels sem API, transcricao_local.py junta
o Whisper local (fala) com quadros do vídeo mandados ao Claude como imagem (claude_texto(imagens=)).
O vídeo inteiro só vai para o Gemini no modo "gemini".

Uso: troque `genai.Client(api_key=K)` por `ia.cliente(K)`. O objeto devolvido
tem a mesma cara (`.models.generate_content(model=, contents=, config=)` e
`.files`). Chamada só de texto vai para o Claude. Chamada com arquivo vai para
o Gemini. Se o Claude falhar (conta desconectada, cota 429, proxy fora), cai
no Gemini e registra em logs/ia_uso.jsonl.

⚠️ A porta 8317 não pode ser exposta: quem alcança, gasta a assinatura.
"""
from __future__ import annotations

import datetime as _dt
import glob
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent
CFG_PATH = BASE / "ia_config.json"
USO_PATH = BASE / "logs" / "ia_uso.jsonl"
sys.path.insert(0, str(BASE))
import maquina  # noqa: E402  (o que muda entre o Windows dele e o Mac da Dra)
PROXY_DIR = maquina.pasta_cliproxy()
PROXY_EXE = maquina.exe_cliproxy()
AUTH_DIR = Path(os.path.expanduser("~/.cli-proxy-api"))
HOST, PORTA = "127.0.0.1", 8317
URL = f"http://{HOST}:{PORTA}/v1/chat/completions"
CHAVE = os.getenv("CLIPROXY_KEY", "sk-local")
TIMEOUT = 900  # estratégia longa demora; o proxy não tem streaming aqui

MODELOS = {
    "sonnet": "claude-sonnet-5-5",
    "opus": "claude-opus-5-5",
    "haiku": "claude-haiku-5-5",
}
# Quando o modelo pedido é recusado pelo conector ("does not support this model": o
# CLIProxyAPI se apresenta como uma versão antiga do Claude Code), usa o anterior da mesma
# família. NÃO falsificar a versão do cliente para passar: esperar o conector atualizar.
RESERVA = {"claude-opus-5-5": "claude-opus-5", "claude-sonnet-5-5": "claude-sonnet-5"}
_recusado = {}  # modelo -> quando foi recusado (evita pedir de novo a cada chamada)

PADRAO = {"motor": "claude", "modelo": "opus", "cair_no_gemini": True}

JSON_SISTEMA = ("Responda APENAS com JSON válido, no formato que o pedido descreve. Sem markdown, sem cercas ```, "
                "sem texto antes ou depois. Português do Brasil com todos os acentos.")


class ClaudeFalhou(RuntimeError):
    pass


# ── configuração ──────────────────────────────────────────────────────────────

def config() -> dict:
    try:
        return {**PADRAO, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
    except Exception:
        return dict(PADRAO)


def salvar_config(**mud) -> dict:
    c = config()
    c.update({k: v for k, v in mud.items() if k in PADRAO and v is not None})
    if c["motor"] not in ("claude", "gemini"):
        c["motor"] = "claude"
    if c["modelo"] not in MODELOS:
        c["modelo"] = "opus"
    CFG_PATH.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
    return c


def _registrar(**kw):
    try:
        USO_PATH.parent.mkdir(exist_ok=True)
        kw["quando"] = _dt.datetime.now().isoformat(timespec="seconds")
        with USO_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(kw, ensure_ascii=False) + "\n")
    except Exception:
        pass


def uso_recente(n=8) -> list:
    try:
        linhas = USO_PATH.read_text(encoding="utf-8").splitlines()[-n:]
        return [json.loads(l) for l in reversed(linhas)]
    except Exception:
        return []


# ── proxy e conta ─────────────────────────────────────────────────────────────

def _porta_aberta() -> bool:
    try:
        with socket.create_connection((HOST, PORTA), timeout=1):
            return True
    except OSError:
        return False


_lock_proxy = threading.Lock()


def garantir_proxy() -> bool:
    """Sobe o CLIProxyAPI se não estiver de pé. Só escuta em 127.0.0.1 (config.yaml)."""
    if _porta_aberta():
        return True
    if not PROXY_EXE.exists():
        return False
    with _lock_proxy:
        if _porta_aberta():
            return True
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        subprocess.Popen([str(PROXY_EXE), "-config", "config.yaml"], cwd=str(PROXY_DIR),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=flags)
        for _ in range(20):
            time.sleep(0.5)
            if _porta_aberta():
                return True
    return False


def contas() -> list:
    """Contas Claude conectadas (só e-mail e validade; o token nunca sai daqui)."""
    out = []
    for f in sorted(glob.glob(str(AUTH_DIR / "claude-*.json"))):
        try:
            d = json.load(open(f, encoding="utf-8"))
            out.append({"email": d.get("email") or Path(f).stem[7:], "desativada": bool(d.get("disabled")),
                        "atualizada": d.get("last_refresh")})
        except Exception:
            pass
    return out


_login = {"proc": None, "inicio": 0.0}


def conectar() -> dict:
    """Abre o login da conta Claude no navegador. A PESSOA faz o login; nada de senha passa por aqui."""
    if not PROXY_EXE.exists():
        return {"ok": False, "erro": f"CLIProxyAPI não encontrado em {PROXY_DIR}"}
    p = _login.get("proc")
    if p and p.poll() is None:
        return {"ok": True, "msg": "O login já está aberto no navegador."}
    flags = 0x08000000 if sys.platform == "win32" else 0
    _login["proc"] = subprocess.Popen([str(PROXY_EXE), "-claude-login", "-config", "config.yaml"],
                                      cwd=str(PROXY_DIR), stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                      creationflags=flags)
    _login["inicio"] = time.time()
    _teste["quando"] = 0  # força novo teste depois do login
    return {"ok": True, "msg": "Abri a página de login do Claude no navegador. Entre com a conta e autorize."}


_teste = {"quando": 0.0, "ok": False, "erro": ""}


def testar(forcar=False) -> dict:
    """Chamada mínima de verdade: /v1/models responde mesmo com token vencido, então não serve."""
    if not forcar and time.time() - _teste["quando"] < 300:
        return dict(_teste)
    ok, erro = False, ""
    if not garantir_proxy():
        erro = "O conector do Claude (CLIProxyAPI) não subiu."
    else:
        try:
            _chamar([{"role": "user", "content": "Responda só: ok"}], MODELOS["haiku"], 8, None)
            ok = True
        except ClaudeFalhou as e:
            erro = str(e)
    _teste.update(quando=time.time(), ok=ok, erro=erro)
    return dict(_teste)


def status(forcar=False) -> dict:
    p = _login.get("proc")
    login_aberto = bool(p and p.poll() is None and time.time() - _login["inicio"] < 600)
    t = testar(forcar)
    return {"config": config(), "proxy": _porta_aberta(), "contas": contas(),
            "conectado": t["ok"], "erro": t["erro"], "login_aberto": login_aberto,
            "modelos": MODELOS, "uso": uso_recente()}


# ── chamada ───────────────────────────────────────────────────────────────────

def _erro_legivel(code: int, corpo: str) -> str:
    if code == 429:
        return "Limite de uso da assinatura Claude atingido (429). Espere um pouco."
    if code in (401, 403) or "expired" in corpo or "authentication" in corpo or "auth_unavailable" in corpo:
        return "A conta Claude precisa ser conectada de novo (login vencido)."
    return f"Claude respondeu HTTP {code}: {corpo[:200]}"


def _chamar(mensagens, modelo_id, max_tokens, temperatura):
    payload = {"model": modelo_id, "max_tokens": max_tokens, "messages": mensagens}
    if temperatura is not None:
        payload["temperature"] = max(0.0, min(1.0, float(temperatura)))
    req = urllib.request.Request(URL, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + CHAVE})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            dados = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise ClaudeFalhou(_erro_legivel(e.code, e.read().decode("utf-8", "replace")))
    except (urllib.error.URLError, TimeoutError, socket.timeout) as e:
        raise ClaudeFalhou(f"O conector do Claude não respondeu ({e}).")
    esc = (dados.get("choices") or [{}])[0]
    texto = ((esc.get("message") or {}).get("content") or "").strip()
    uso = dados.get("usage") or {}
    return texto, esc.get("finish_reason") or "", uso.get("prompt_tokens", 0), uso.get("completion_tokens", 0)


def _limpar_json(t: str) -> str:
    t = t.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, re.S)
    return m.group(1) if m else t


def claude_texto(prompt: str, *, json_mode=False, temperatura=None, max_tokens=32000, origem="",
                 imagens=None) -> tuple:
    """(texto, truncado). Levanta ClaudeFalhou.

    imagens: lista de (rótulo, bytes JPEG). O Claude não assiste vídeo, mas enxerga quadros:
    cada imagem vai depois do seu rótulo (ex.: "Quadro em 0:03").
    """
    c = config()
    modelo_id = MODELOS.get(c["modelo"], MODELOS["opus"])
    if not garantir_proxy():
        raise ClaudeFalhou("O conector do Claude (CLIProxyAPI) não subiu.")
    conteudo = prompt
    if imagens:
        import base64
        conteudo = [{"type": "text", "text": prompt}]
        for rotulo, jpg in imagens:
            conteudo.append({"type": "text", "text": rotulo})
            conteudo.append({"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii")}})
    msgs = ([{"role": "system", "content": JSON_SISTEMA}] if json_mode else []) + [{"role": "user", "content": conteudo}]
    if modelo_id in RESERVA and time.time() - _recusado.get(modelo_id, 0) < 3600:
        modelo_id = RESERVA[modelo_id]
    t0 = time.time()
    try:
        try:
            texto, fim, tin, tout = _chamar(msgs, modelo_id, min(int(max_tokens or 32000), 64000), temperatura)
        except ClaudeFalhou as e:
            if "does not support this model" not in str(e) or modelo_id not in RESERVA:
                raise
            _recusado[modelo_id] = time.time()
            modelo_id = RESERVA[modelo_id]
            texto, fim, tin, tout = _chamar(msgs, modelo_id, min(int(max_tokens or 32000), 64000), temperatura)
    except ClaudeFalhou as e:
        _registrar(motor="claude", modelo=modelo_id, origem=origem, ok=False, erro=str(e))
        raise
    _registrar(motor="claude", modelo=modelo_id, origem=origem, ok=True, tokens_in=tin, tokens_out=tout,
               segundos=round(time.time() - t0, 1), truncado=fim == "length")
    return (_limpar_json(texto) if json_mode else texto), fim == "length"


# ── cliente com a cara do google.genai ────────────────────────────────────────

def _so_texto(contents):
    if isinstance(contents, str):
        return contents
    if isinstance(contents, (list, tuple)) and all(isinstance(x, str) for x in contents):
        return "\n\n".join(contents)
    return None


class _Modelos:
    def __init__(self, pai):
        self._pai = pai

    def generate_content(self, model=None, contents=None, config=None, **kw):
        pai = self._pai
        prompt = _so_texto(contents)
        cfg = globals()["config"]()
        if prompt is not None and cfg["motor"] == "claude":
            json_mode = getattr(config, "response_mime_type", None) == "application/json"
            temp = getattr(config, "temperature", None)
            maxt = getattr(config, "max_output_tokens", None) or 32000
            try:
                texto, trunc = claude_texto(prompt, json_mode=json_mode, temperatura=temp,
                                            max_tokens=maxt, origem=pai.origem)
                fr = "MAX_TOKENS" if trunc else "STOP"
                return SimpleNamespace(text=texto, candidates=[SimpleNamespace(finish_reason=fr)], motor="claude")
            except ClaudeFalhou as e:
                if not (cfg.get("cair_no_gemini") and pai.gemini_key):
                    raise
                print(f"[ia] Claude falhou ({e}). Usando Gemini nesta chamada.", file=sys.stderr, flush=True)
        r = pai._gemini().models.generate_content(model=model or "gemini-2.5-flash", contents=contents,
                                                  config=config, **kw)
        if prompt is not None:
            _registrar(motor="gemini", modelo=model, origem=pai.origem, ok=True)
        return r


class Cliente:
    def __init__(self, gemini_key=None, origem=""):
        self.gemini_key = gemini_key
        self.origem = origem or Path(sys.argv[0]).stem
        self._g = None
        self.models = _Modelos(self)

    def _gemini(self):
        if self._g is None:
            if not self.gemini_key:
                raise ClaudeFalhou("Claude indisponível e sem chave do Gemini para cair.")
            from google import genai
            self._g = genai.Client(api_key=self.gemini_key)
        return self._g

    @property
    def files(self):  # upload de vídeo: sempre Gemini
        return self._gemini().files


def cliente(gemini_key=None, origem="") -> Cliente:
    return Cliente(gemini_key, origem)
