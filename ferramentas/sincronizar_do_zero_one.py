# -*- coding: utf-8 -*-
"""Copia o código do Lumio do zero-one (onde ele é desenvolvido no Windows) para este repositório.

Só entra o que está na LISTA abaixo. Dados, vídeos, backups, logs, perfis do Chrome e
segredos nunca são copiados, mesmo que alguém crie um arquivo novo com esse nome.

Uso (no Windows dele):
    python ferramentas/sincronizar_do_zero_one.py            # zero-one em ~/Downloads/zero-one
    python ferramentas/sincronizar_do_zero_one.py D:/outro/zero-one
    python ferramentas/sincronizar_do_zero_one.py --conferir # só mostra o que mudaria

Depois: python ferramentas/varrer_segredos.py && git add -A && git commit
"""
from __future__ import annotations

import filecmp
import fnmatch
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
try:
    sys.stdout.reconfigure(encoding="utf-8")  # console do Windows
except Exception:
    pass

# origem (relativa ao zero-one) -> destino (relativo ao repositório)
PASTAS = {
    "web/artifacts/instaos": "instaos",
    "skills/carousel-dra": "skills/carousel-dra",
}

# O que entra, por pasta. Padrões no estilo fnmatch, relativos à pasta de origem.
LISTA = {
    "web/artifacts/instaos": [
        "server.py", "lumio.py", "ia.py", "maquina.py", "client_report.py",
        "editor_carrossel.py", "editor_pacote.html", "transcricao_local.py", "whisper_worker.py",
        "carousel_forge.py", "_launch_utf8.py", "meta_oficial.py", "testes_lumio.py",
        "atualizacao.py", "relatorio_conta.py", "dono.py", "dono.example.json",
        "index.html", "login.html", "admin-users.html",
        "design/DESIGN.md",
        "pipeline/auto_analysis.py", "pipeline/insights_scraper.py", "pipeline/analise_nicho.py",
        "pipeline/gen_carrosseis_dra.py", "pipeline/gen_full_scripts.py",
        "pipeline/gen_video_grande.py", "pipeline/gen_strategy_standalone.py",
        "pipeline/templates/analise_concorrencia_TEMPLATE.html",
        "scheduled_tasks/_lumio.py", "scheduled_tasks/daily_atualizar_perfis.py",
        "scheduled_tasks/weekly_scraping_completo.py", "scheduled_tasks/rotina_diaria.py",
        "vendor/*",
    ],
    "skills/carousel-dra": [
        # só fontes e modelos neutros: fotos, exemplos e textos do dono ficam na pasta dono/ de cada computador
        "scripts/carrossel.py", "assets/fonts/*", "exemplos/esqueletos/*.json",
    ],
}

# Mesmo que caia num padrão acima, isto NUNCA entra.
NUNCA = [
    "*.pyc", "*/__pycache__/*", "*.bak", "*.log", "*.sqlite3", "*.sqlite3-*", "*.db",
    "lumio_settings.json", "ia_config.json", "meta_config.json", "atualizacao_config.json",
    ".versao_instalada", ".manifesto_instalado.json", ".atualizacao_cache.json",
    "dono/*", ".service_token", ".admin_senha", "saved_users.json",
    "cookie*.txt", "*cookies*", "ig_scrape_out/*", "backup/*", "logs/*", "chrome_profile*",
    "insights_sessoes/*", "*.exe", "config.yaml", "*/.cli-proxy-api/*",
]

# Arquivos de código que existem no zero-one mas ficam fora DE PROPÓSITO (scripts antigos de
# uso único, com caminhos e datas fixos, e lançadores do Windows dele). Novos arquivos que não
# estejam nem na LISTA nem aqui aparecem como aviso, para alguém decidir.
FORA_DE_PROPOSITO = [
    "Iniciar InstaOS Web.bat", "_run-server.bat", "requirements.txt", "files.zip",
    "pacote_semanal_teste.html", "pacote_semanal_demo.html",
    "pipeline/gen_carousels.py", "pipeline/gen_carrosseis_via_gemini.py",
    "pipeline/gen_carrosseis_semana_dra.py", "pipeline/_gen_carousels_pipeline.py",
    "pipeline/build_report_2026-07-05.py", "pipeline/score_hooks_2026-07-05.py",
    "pipeline/converter_semanas_pptx.py", "pipeline/carousel_multi.py",
    "scheduled_tasks/backfill_legendas.py", "scheduled_tasks/*.bat", "scheduled_tasks/*.xml",
    "scripts/*.bak",
    "SKILL.md", "references/*", "assets/fotos/*", "exemplos/*",  # da skill: pessoais do dono, ficam fora do público
]


def _casa(rel: str, padroes) -> bool:
    return any(fnmatch.fnmatch(rel, p) for p in padroes)


def arquivos(origem: Path, padroes):
    for raiz, dirs, nomes in os.walk(origem):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "ig_scrape_out", "backup", "logs")
                   and not d.startswith("chrome_profile")]
        for n in nomes:
            rel = (Path(raiz) / n).relative_to(origem).as_posix()
            if _casa(rel, padroes) and not _casa(rel, NUNCA):
                yield rel


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    conferir = "--conferir" in sys.argv
    zero_one = Path(args[0] if args else os.getenv("LUMIO_ZERO_ONE", "~/Downloads/zero-one")).expanduser()
    if not (zero_one / "web" / "artifacts" / "instaos" / "server.py").exists():
        sys.exit(f"Não achei o Lumio em {zero_one}. Passe o caminho do zero-one.")

    novos = mudados = removidos = 0
    for src_rel, dst_rel in PASTAS.items():
        origem, destino = zero_one / src_rel, REPO / dst_rel
        quero = set(arquivos(origem, LISTA[src_rel]))
        for rel in sorted(quero):
            a, b = origem / rel, destino / rel
            if b.exists() and filecmp.cmp(a, b, shallow=False):
                continue
            print(("NOVO    " if not b.exists() else "MUDOU   ") + f"{dst_rel}/{rel}")
            novos += not b.exists()
            mudados += b.exists()
            if not conferir:
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(a, b)
        # o que saiu da origem sai daqui também
        if destino.exists():
            for rel in sorted(arquivos(destino, ["*"])):
                if rel not in quero and _casa(rel, LISTA[src_rel]):
                    print(f"REMOVIDO {dst_rel}/{rel}")
                    removidos += 1
                    if not conferir:
                        (destino / rel).unlink()
        # aviso: código novo no zero-one que ninguém decidiu se entra
        for rel in arquivos(origem, ["*.py", "*.html", "*.bat", "*.md", "*/*.py"]):
            if not _casa(rel, LISTA[src_rel]) and not _casa(rel, FORA_DE_PROPOSITO) \
                    and not _casa(rel, NUNCA) and not rel.startswith(("design/", "carousel_output/", "exemplos/")):
                print(f"AVISO   {src_rel}/{rel} não está na lista (entra ou fica fora?)")

    print(f"\n{novos} novo(s), {mudados} mudado(s), {removidos} removido(s)"
          + (" (só conferência, nada foi copiado)" if conferir else ""))
    if not conferir:
        print("Agora rode: python ferramentas/varrer_segredos.py")


if __name__ == "__main__":
    main()
