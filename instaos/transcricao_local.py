# -*- coding: utf-8 -*-
"""Transcrição de reels sem API paga.

Três modos (o botão "Preencher transcripts" escolhe):
  - "fala":    Whisper local (GPU) transcreve a fala. O Claude da assinatura lê o texto e faz
               resumo + análise do gancho. Sem a parte VISUAL.
  - "visual":  Whisper + 8 quadros do vídeo (ffmpeg). O Claude da assinatura vê os quadros,
               casa com a fala pelo tempo e escreve VISUAL/AUDIO + análise do gancho.
  - "gemini":  o caminho antigo (vídeo inteiro no Gemini 2.5 Flash, chave de API).

Se o Claude falhar (login vencido, 429), cai no Gemini quando há chave e o
"cair no Gemini" está ligado em Configurações. A saída tem o mesmo formato do
lumio.gemini_analyze_video: {"transcript", "hook_analysis"}.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import ia

BASE = Path(__file__).resolve().parent
# No Windows dele o Whisper roda no vtrans_clean (no openvoice_gpu2, env do Lumio, a DLL do
# torch está quebrada). No Mac fica no mesmo ambiente do Lumio. Ver maquina.python_whisper().
import maquina  # noqa: E402
PY_WHISPER = maquina.python_whisper()
WORKER = BASE / "whisper_worker.py"
N_QUADROS = 12
_SEM_JANELA = maquina.SEM_JANELA

MODOS = {
    "fala": "Só fala (Whisper + Claude, sem API)",
    "visual": "Fala + visual (Whisper + quadros no Claude, sem API)",
    "gemini": "Vídeo no Gemini (chave de API)",
}


def _mmss(s: float) -> str:
    m, s = divmod(int(s), 60)
    return f"{m}:{s:02d}"


def whisper(mp4: str, tmp: str) -> dict:
    """{"duracao": s, "trechos": [{"ini","fim","texto"}]}"""
    out = os.path.join(tmp, "whisper.json")
    p = subprocess.run([PY_WHISPER, str(WORKER), mp4, out], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900, creationflags=_SEM_JANELA)
    # O torch/CUDA às vezes sai com 0xC0000409 no fim mesmo tendo gravado: vale o arquivo.
    if os.path.exists(out) and os.path.getsize(out) > 2:
        with open(out, encoding="utf-8") as f:
            return json.load(f)
    raise RuntimeError(f"Whisper falhou (saída {p.returncode}): {(p.stderr or p.stdout or '')[-300:]}")


def _agrupar(trechos: list) -> list:
    """Junta os pedaços curtos do Whisper em frases e tira repetição seguida (o Whisper às vezes
    repete a mesma frase várias vezes em trecho com música/barulho)."""
    blocos, atual, ultimo = [], "", ""
    for t in trechos:
        txt = t["texto"].strip()
        if not txt or txt == ultimo:
            continue
        ultimo = txt
        atual = f"{atual} {txt}".strip()
        if txt[-1:] in ".?!…" or len(atual) > 220:
            blocos.append(atual)
            atual = ""
    if atual:
        blocos.append(atual)
    return blocos


def quadros(mp4: str, duracao: float, tmp: str, n: int = N_QUADROS) -> list:
    """[(segundo, bytes JPEG)]: o primeiro em 0,5 s (o gancho), o resto espalhado pelo vídeo."""
    if duracao <= 0:
        return []
    tempos = [min(0.5, duracao / 2)] + [duracao * (i + 0.5) / (n - 1) for i in range(n - 1)]
    saida = []
    for i, t in enumerate(tempos):
        jpg = os.path.join(tmp, f"q{i:02d}.jpg")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", mp4,
                        "-frames:v", "1", "-vf", "scale=720:-2", "-q:v", "5", jpg],
                       capture_output=True, timeout=60, creationflags=_SEM_JANELA)
        if os.path.exists(jpg) and os.path.getsize(jpg) > 500:
            saida.append((t, Path(jpg).read_bytes()))
    return saida


_ANALISE = (
    "TAREFA B) ANÁLISE DO GANCHO: identifique o gancho (o que prende nos primeiros segundos), "
    "as palavras de impacto e dê uma nota de 0 a 10.\n"
    "TAREFA C) RESUMO: 2 a 4 frases objetivas, estilo editorial, sem emojis.\n"
)
_CAMPOS = ('  "summary": "2 a 4 frases objetivas.",\n  "hook": "...",\n  "power_words": ["..."],\n'
           '  "nota": 0,\n  "porque": "...",\n  "melhorias": ["..."]\n')


def _prompt_fala(trechos: list) -> str:
    fala = "\n".join(f"[{_mmss(t['ini'])}] {t['texto']}" for t in trechos)
    return ("Você é analista de conteúdo de Instagram. Abaixo está a FALA de um reel, transcrita com "
            "o tempo de cada trecho. Você não vê o vídeo: analise só pelo que é dito.\n\n"
            + _ANALISE + "\nFormato de saída (JSON):\n{\n" + _CAMPOS + "}\n\nFALA:\n" + fala)


def _prompt_visual(trechos: list, tempos: list) -> str:
    fala = "\n".join(f"[{_mmss(t['ini'])}–{_mmss(t['fim'])}] {t['texto']}" for t in trechos) or "(sem fala)"
    return ("Você é analista de conteúdo de Instagram. O vídeo é um reel. Você recebe a FALA transcrita "
            f"com o tempo de cada trecho e {len(tempos)} QUADROS do vídeo, cada um com o seu tempo "
            f"({', '.join(_mmss(t) for t in tempos)}).\n\n"
            "TAREFA A) TRANSCRIÇÃO EM ROTEIRO: no campo 'transcript', blocos assim:\n"
            "VISUAL: <descrição curta da cena>. Se houver TEXTO NA TELA (título, legenda), copie literal entre aspas.\n"
            "AUDIO: <fala literal daquele trecho>\n"
            "Separe cada par VISUAL/AUDIO com \\n\\n. Use os quadros mais próximos do tempo da fala para "
            "descrever a cena. Mantenha a fala literal. Não invente cena que nenhum quadro mostra.\n"
            + _ANALISE + "\nFormato de saída (JSON):\n{\n  \"transcript\": \"...\",\n" + _CAMPOS
            + "}\n\nFALA:\n" + fala)


def _montar_analise(d: dict) -> str:
    """Mesmo texto que o lumio.gemini_analyze_video monta, para o resto do sistema não notar diferença."""
    partes = []
    if d.get("summary"):
        partes.append("RESUMO DO VÍDEO:\n" + str(d["summary"]).strip())
    if d.get("hook"):
        partes.append("ANÁLISE DO GANCHO:\nGancho: " + str(d["hook"]).strip())
    if d.get("power_words"):
        partes.append("Palavras-chave: " + ", ".join(str(p) for p in d["power_words"]))
    try:
        if d.get("nota") is not None:
            partes.append(f"Nota do gancho: {int(float(d['nota']))}/10")
    except (TypeError, ValueError):
        pass
    if d.get("porque"):
        partes.append("Por que funciona: " + str(d["porque"]).strip())
    if d.get("melhorias"):
        partes.append("Possíveis melhorias:\n" + "\n".join(f"- {m}" for m in d["melhorias"]))
    return "\n\n".join(partes).strip()


def _gemini(mp4: str, gemini_key: str) -> dict:
    import lumio
    os.environ.setdefault("GEMINI_API_KEY", gemini_key)
    return lumio.gemini_analyze_video(lumio.gemini_client_from_env(), mp4)


def analisar(mp4: str, modo: str, gemini_key: str = "", tmp: str = "", log=print) -> dict:
    """{"transcript", "hook_analysis", "motor"}. Levanta erro se nada der certo."""
    if modo == "gemini":
        r = _gemini(mp4, gemini_key)
        return {**r, "motor": "gemini"}

    w = whisper(mp4, tmp)
    trechos = w.get("trechos") or []
    log(f"   whisper: {len(trechos)} trechos, {w.get('duracao', 0):.0f}s")
    try:
        if modo == "visual":
            qs = quadros(mp4, w.get("duracao") or 0, tmp)
            if not qs:
                raise RuntimeError("não consegui tirar os quadros do vídeo (ffmpeg)")
            texto, _ = ia.claude_texto(_prompt_visual(trechos, [t for t, _ in qs]), json_mode=True,
                                       max_tokens=8000, origem="transcricao-visual",
                                       imagens=[(f"Quadro em {_mmss(t)}", jpg) for t, jpg in qs])
            d = json.loads(texto)
            return {"transcript": str(d.get("transcript") or "").strip(),
                    "hook_analysis": _montar_analise(d), "motor": "claude+whisper"}

        # modo "fala"
        transcript = "\n\n".join(f"AUDIO: {b}" for b in _agrupar(trechos))
        if not trechos:
            return {"transcript": "AUDIO: (sem fala: só música ou texto na tela)", "hook_analysis": "",
                    "motor": "whisper"}
        texto, _ = ia.claude_texto(_prompt_fala(trechos), json_mode=True, max_tokens=4000,
                                   origem="transcricao-fala")
        return {"transcript": transcript, "hook_analysis": _montar_analise(json.loads(texto)),
                "motor": "claude+whisper"}
    except (ia.ClaudeFalhou, json.JSONDecodeError) as e:
        if not (gemini_key and ia.config().get("cair_no_gemini")):
            raise
        log(f"   Claude falhou ({e}); usando o Gemini neste reel")
        return {**_gemini(mp4, gemini_key), "motor": "gemini"}
