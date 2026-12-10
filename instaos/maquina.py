# -*- coding: utf-8 -*-
"""O que muda de um computador para outro (o Windows dele, o Mac da Dra).

Nenhum caminho aqui é fixo de uma máquina: tudo vem de variável de ambiente,
de arquivo local que fica fora do git (lumio_settings.json) ou é achado a partir
desta pasta. Funciona nos dois jeitos de organizar as pastas:

  zero-one/web/artifacts/instaos  +  zero-one/skills/carousel-dra  +  zero-one/tools/cliproxy
  lumio/instaos                   +  lumio/skills/carousel-dra     +  lumio/tools/cliproxy
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"
# No Windows, abre processo filho sem janela de console. Nos outros sistemas não existe.
SEM_JANELA = 0x08000000 if WINDOWS else 0

HOST = os.getenv("LUMIO_HOST", "0.0.0.0")
PORTA = int(os.getenv("LUMIO_PORT", "8100"))
URL = os.getenv("LUMIO_URL", f"http://localhost:{PORTA}")


def _acima(n: int) -> Path | None:
    try:
        return BASE.parents[n]
    except IndexError:
        return None


def _primeira(var: str, *relativos: str) -> Path:
    """O que a variável de ambiente mandar; senão, a primeira pasta que existir subindo de
    instaos/ (1 nível = repositório lumio, 3 níveis = zero-one)."""
    if os.getenv(var):
        return Path(os.path.expanduser(os.getenv(var)))
    candidatas = []
    for n in (0, 2):  # parents[0] = pasta de cima; parents[2] = zero-one
        raiz = _acima(n)
        if raiz is not None:
            candidatas.append(raiz.joinpath(*relativos))
    for c in candidatas:
        if c.exists():
            return c
    return candidatas[0]


def pasta_skill_carrossel() -> Path:
    return _primeira("LUMIO_SKILL_CARROSSEL", "skills", "carousel-dra")


def pasta_cliproxy() -> Path:
    return _primeira("LUMIO_CLIPROXY_DIR", "tools", "cliproxy")


def exe_cliproxy() -> Path:
    return pasta_cliproxy() / ("cli-proxy-api.exe" if WINDOWS else "cli-proxy-api")


def python_lumio() -> str:
    """Python que roda o Lumio (o do ambiente atual, a não ser que mandem outro)."""
    return os.getenv("LUMIO_PYTHON") or sys.executable


def python_whisper() -> str:
    """No Windows dele o Whisper roda no env vtrans_clean (no env do Lumio a DLL do torch
    está quebrada). No Mac o faster-whisper fica no mesmo ambiente do Lumio."""
    if os.getenv("LUMIO_WHISPER_PY"):
        return os.getenv("LUMIO_WHISPER_PY")
    if WINDOWS:
        vtrans = Path.home() / "anaconda3" / "envs" / "vtrans_clean" / "python.exe"
        if vtrans.exists():
            return str(vtrans)
    return python_lumio()


def configuracoes() -> dict:
    try:
        with open(BASE / "lumio_settings.json", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def conta_scraping() -> str:
    """@ da conta do Instagram logada no Chrome do scraping (sem @). Fica em Configurações
    (lumio_settings.json, campo contaScraping) ou na variável LUMIO_CONTA_SCRAPING."""
    return (os.getenv("LUMIO_CONTA_SCRAPING") or configuracoes().get("contaScraping") or "").strip().lstrip("@")


def chave_gemini() -> str:
    """Chave do Gemini: variável GEMINI_API_KEY ou a salva em Configurações (lumio_settings.json).
    NUNCA escrever a chave no código nem em HTML exportado."""
    return (os.getenv("GEMINI_API_KEY") or configuracoes().get("geminiKey") or "").strip()


def token_servico() -> str:
    tok = os.getenv("LUMIO_SERVICE_TOKEN", "").strip()
    if tok:
        return tok
    p = BASE / ".service_token"
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


if __name__ == "__main__":
    print("sistema        ", sys.platform)
    print("skill carrossel", pasta_skill_carrossel(), pasta_skill_carrossel().exists())
    print("cliproxy       ", exe_cliproxy(), exe_cliproxy().exists())
    print("python lumio   ", python_lumio())
    print("python whisper ", python_whisper())
    print("host/porta     ", HOST, PORTA)
    print("chave gemini   ", "configurada" if chave_gemini() else "FALTA")
