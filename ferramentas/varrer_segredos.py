# -*- coding: utf-8 -*-
"""Procura segredos nos arquivos que iriam para o git. Sai com erro se achar algum.

Roda sozinho antes de cada commit (ferramentas/hooks/pre-commit) e pode ser rodado à mão:
    python ferramentas/varrer_segredos.py          # arquivos que o git acompanharia
    python ferramentas/varrer_segredos.py --tudo   # todos os arquivos da pasta

Nunca imprime o segredo inteiro: só o arquivo, a linha e o começo.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
try:
    sys.stdout.reconfigure(encoding="utf-8")  # console do Windows
except Exception:
    pass

PADROES = [
    ("chave Google/Gemini", re.compile(r"AIza[0-9A-Za-z_\-]{20,}")),
    ("chave Anthropic", re.compile(r"sk-ant-[0-9A-Za-z_\-]{20,}")),
    ("chave OpenAI", re.compile(r"sk-(?:proj-)?[0-9A-Za-z]{32,}")),
    ("token GitHub", re.compile(r"gh[pousr]_[0-9A-Za-z]{30,}")),
    ("chave privada", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("token OAuth Google", re.compile(r"ya29\.[0-9A-Za-z_\-]{20,}")),
    ("refresh/access token", re.compile(r'"(?:refresh_token|access_token|id_token)"\s*:\s*"[^"]{12,}"')),
    ("cookie de sessão do Instagram", re.compile(r"sessionid[\"'\s:=]+[0-9]{5,}%3A")),
    ("senha escrita no código",
     re.compile(r"""(?i)\b(?:senha|password|passwd|pwd|default_pw|secret)\w*\s*[:=]\s*["'](?![{$<])[^"'\s]{4,}["']""")),
]

# Arquivos que podem ter "password" de propósito (formulário de login, campo type=password).
IGNORAR_LINHA = re.compile(r'type=["\']password["\']|placeholder=|getElementById|\.type\s*=')

BINARIO = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ttf", ".otf", ".woff", ".woff2", ".ico",
           ".pdf", ".zip", ".mp4", ".mp3", ".sqlite3", ".pptx"}

PROIBIDOS = re.compile(r"(^|/)(lumio_settings\.json|ia_config\.json|\.service_token|\.admin_senha|"
                       r"saved_users\.json|cookie[^/]*\.txt|config\.yaml|[^/]+\.sqlite3|claude-[^/]+\.json)$")


def arquivos(tudo: bool):
    if not tudo:
        try:
            out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=REPO,
                                 capture_output=True, check=True).stdout.decode("utf-8")
            return [REPO / p for p in out.split("\0") if p]
        except Exception:
            pass
    return [p for p in REPO.rglob("*") if p.is_file() and ".git" not in p.parts]


def main():
    achados = []
    for p in arquivos("--tudo" in sys.argv):
        rel = p.relative_to(REPO).as_posix()
        if rel.startswith("ferramentas/varrer_segredos"):
            continue
        if PROIBIDOS.search(rel):
            achados.append((rel, 0, "arquivo que nunca pode ir para o git", ""))
            continue
        if p.suffix.lower() in BINARIO:
            continue
        try:
            texto = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for n, linha in enumerate(texto.splitlines(), 1):
            for nome, rx in PADROES:
                m = rx.search(linha)
                if m and not (nome == "senha escrita no código" and IGNORAR_LINHA.search(linha)):
                    achados.append((rel, n, nome, m.group(0)[:10] + "…"))
    if achados:
        print("SEGREDO ENCONTRADO — nada de commit até resolver:\n")
        for rel, n, nome, ini in achados:
            print(f"  {rel}:{n}  {nome}  {ini}")
        sys.exit(1)
    print("Nenhum segredo encontrado.")


if __name__ == "__main__":
    main()
