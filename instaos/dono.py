# -*- coding: utf-8 -*-
"""Quem é o dono deste Lumio (a Dra, o Fernando...). Tudo que é pessoal mora aqui, fora do git.

Pasta do dono (padrão `instaos/dono/`, ou a variável LUMIO_DONO_DIR):

  dono/dono.json      nome, @, profissão, nicho, público, concorrentes, cores
  dono/fotos/         fotos usadas nos carrosséis
  dono/textos/*.txt   blocos de texto dos prompts escritos para este dono, palavra por palavra
                      (ex.: VOZ_CARROSSEL.txt). Sem o arquivo, o código usa um texto neutro
                      montado com os campos do dono.json.

O repositório (público) só tem `dono.example.json`. Cada computador tem a sua pasta `dono/`.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

BASE = Path(__file__).resolve().parent
EXEMPLO = BASE / "dono.example.json"

# Campos que o dono pode ter. O valor aqui é o que vale quando o dono.json não diz nada.
CAMPOS = {
    "arroba": "",              # sem @. Ex.: "dra.mariasouza"
    "nome": "",                # Ex.: "Dra. Maria Souza"
    "nome_curto": "",          # Ex.: "Dra. Maria"
    "chamada": "",             # como as telas chamam o dono. Ex.: "Dra", "Fernando" (vazio = nome_curto)
    "saudacao": "",            # "Bom dia, <saudacao>." na Semana atual (vazio = primeiro nome)
    "genero": "",              # "f" ou "m": "da Dra"/"dela" ou "do Fernando"/"dele"
    "exemplo_tema": "",        # exemplo de tema de carrossel mostrado na tela
    "nome_assinatura": "",     # Ex.: "Maria Souza" (assinatura dos carrosséis)
    "estudio": "",             # Ex.: "Estúdio da Dra. Maria" (vazio = "Estúdio de <nome_curto>")
    "profissao": "",           # Ex.: "médica dermatologista"
    "nunca_chamar_de": "",     # Ex.: "esteticista"
    "registro": "",            # Ex.: "Dra. Fulana · Médica · CRM-XX 0000" (rodapé dos carrosséis)
    "nicho": "",               # Ex.: "cuidados com a pele"
    "publico": "",             # Ex.: "mulheres de 25 a 45 anos"
    "servico": "",             # o que o dono oferece. Ex.: "consulta dermatológica"
    "frase_assinatura": "",    # frase da carta/fechamento
    "prefixo_arquivos": "",    # nome nos arquivos exportados. Vazio = derivado do nome
    "cor": "#8E1F1F",          # cor do dono nos gráficos
    "concorrentes": [],        # [{"user","nome","desc","papel":"referência|concorrente","cor"}]
}

_lock = threading.Lock()
_cache: dict = {"chave": None, "dados": None}


def pasta() -> Path:
    v = os.getenv("LUMIO_DONO_DIR")
    return Path(os.path.expanduser(v)) if v else BASE / "dono"


def caminho_json() -> Path:
    return pasta() / "dono.json"


def pasta_fotos() -> Path:
    return pasta() / "fotos"


def _ler(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def carregar() -> dict:
    """Dados do dono (com os padrões preenchidos). Relê sozinho se o arquivo mudar."""
    p = caminho_json()
    try:
        chave = (str(p), p.stat().st_mtime_ns)
    except OSError:
        chave = (str(p), None)
    with _lock:
        if _cache["chave"] == chave and _cache["dados"] is not None:
            return dict(_cache["dados"])
        bruto = _ler(p) if chave[1] is not None else {}
        d = {k: (list(v) if isinstance(v, list) else v) for k, v in CAMPOS.items()}
        d.update({k: v for k, v in bruto.items() if k in CAMPOS and v not in (None,)})
        d["arroba"] = (d.get("arroba") or "").strip().lstrip("@")
        if not d["nome_curto"]:
            d["nome_curto"] = d["nome"]
        if not d["nome_assinatura"]:
            d["nome_assinatura"] = re.sub(r"^(Dra?\.|Dr\.)\s*", "", d["nome"]).strip()
        if not d["chamada"]:
            d["chamada"] = d["nome_curto"]
        if d["genero"] not in ("f", "m"):
            d["genero"] = "f" if d["nome"].startswith("Dra") else "m"
        if not d["estudio"]:
            d["estudio"] = f"Estúdio de {d['nome_curto']}" if d["nome_curto"] else "Lumio"
        if not d["prefixo_arquivos"]:
            base = d["nome_assinatura"].split(" ")[0] if d["nome_assinatura"] else (d["arroba"] or "Lumio")
            d["prefixo_arquivos"] = re.sub(r"[^\w-]", "", base) or "Lumio"
        d["concorrentes"] = [c for c in (d.get("concorrentes") or []) if isinstance(c, dict) and c.get("user")]
        for c in d["concorrentes"]:
            c["user"] = c["user"].strip().lstrip("@")
        _cache.update(chave=chave, dados=d)
        return dict(d)


def get(campo: str, padrao=""):
    v = carregar().get(campo)
    return v if v not in (None, "", []) else padrao


def configurado() -> bool:
    return bool(carregar().get("arroba"))


def arroba() -> str:
    """@ do dono, sem o @."""
    return carregar()["arroba"]


def concorrentes() -> list:
    return carregar()["concorrentes"]


def monitorados() -> list:
    """O dono e os perfis que ele acompanha (é a lista que a rotina diária lê)."""
    out = [arroba()] if arroba() else []
    for c in concorrentes():
        if c["user"] not in out:
            out.append(c["user"])
    return out


def cores() -> dict:
    d = carregar()
    out = {}
    if d["arroba"]:
        out[d["arroba"]] = d.get("cor") or CAMPOS["cor"]
    for c in d["concorrentes"]:
        if c.get("cor"):
            out[c["user"]] = c["cor"]
    return out


def texto(chave: str, padrao: str = "") -> str:
    """Bloco de prompt escrito para este dono (dono/textos/<chave>.txt), palavra por palavra.
    Sem o arquivo, devolve `padrao` (o texto neutro que o código montou)."""
    p = pasta() / "textos" / f"{chave}.txt"
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return padrao


def contexto() -> str:
    """Parágrafo curto sobre o dono para os prompts (quando a tela não manda outro)."""
    d = carregar()
    partes = []
    if d["nome"] or d["profissao"]:
        partes.append(", ".join(x for x in (d["nome"], d["profissao"]) if x) + ".")
    if d["nunca_chamar_de"]:
        partes.append(f"NUNCA chame de {d['nunca_chamar_de']}.")
    if d["nicho"]:
        partes.append(f"Fala sobre {d['nicho']}.")
    if d["publico"]:
        partes.append(f"Público: {d['publico']}.")
    if d["servico"]:
        partes.append(f"Oferece: {d['servico']}.")
    return " ".join(partes)


def publico_api() -> dict:
    """O que a tela recebe (nada aqui é segredo, mas só vai o necessário)."""
    d = carregar()
    return {**d, "configurado": bool(d["arroba"]), "pasta": str(pasta()),
            "contexto": texto("CONTEXTO", contexto()),
            "tem_fotos": pasta_fotos().exists() and any(pasta_fotos().iterdir()),
            "textos_proprios": sorted(p.stem for p in (pasta() / "textos").glob("*.txt"))
            if (pasta() / "textos").exists() else []}


def salvar(novos: dict) -> dict:
    """Grava os campos editáveis vindos da tela de Configurações (os textos/ e fotos/ não)."""
    atual = _ler(caminho_json())
    for k in CAMPOS:
        if k in novos:
            v = novos[k]
            if k == "concorrentes":
                v = [{kk: str(c.get(kk, "")).strip() for kk in ("user", "nome", "desc", "papel", "cor")
                      if str(c.get(kk, "")).strip()}
                     for c in (v or []) if isinstance(c, dict) and str(c.get("user", "")).strip()]
                for c in v:
                    c["user"] = c["user"].lstrip("@")
            elif isinstance(v, str):
                v = v.strip()
                if k == "arroba":
                    v = v.lstrip("@")
            atual[k] = v
    pasta().mkdir(parents=True, exist_ok=True)
    tmp = caminho_json().with_suffix(".tmp")
    tmp.write_text(json.dumps(atual, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, caminho_json())
    return {"ok": True, "dono": publico_api()}
