"""
Gera roteiros de produção completos para os 7 reels da estratégia.
Formato profissional: timecoded, locução exata, visual, B-roll, áudio.
"""
import json, re, os, sys, time
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import ia  # texto -> Claude pela assinatura; cai no Gemini se falhar
import maquina  # caminhos e chave por máquina
import dono  # quem é o dono deste Lumio (dono/dono.json, fora do git)

from pathlib import Path
from google import genai

GEMINI_KEY = maquina.chave_gemini()  # env GEMINI_API_KEY ou Configurações; nunca no código
if len(sys.argv) < 3:
    sys.exit("Uso: python gen_full_scripts.py ESTRATEGIA.json PASTA_SAIDA [N]")
STRATEGY_PATH = sys.argv[1]
OUT_DIR = Path(sys.argv[2])
TODAY = time.strftime("%Y-%m-%d")
N_LIMIT = int(sys.argv[3]) if len(sys.argv) > 3 else 999

def _perfil_neutro() -> str:
    """Quem grava, montado com o dono.json (vale quando não há dono/textos/ROTEIRO_PERFIL.txt)."""
    d = dono.carregar()
    nome = d["nome"] or "O criador"
    quem = d["nome_curto"] or nome
    abre = f"{nome} — {d['profissao']}." if d["profissao"] else f"{nome}."
    if d["nunca_chamar_de"]:
        abre += f" NUNCA chame de {d['nunca_chamar_de']}."
    partes = [abre]
    if d["publico"]:
        partes.append(f"PÚBLICO: {d['publico']}.")
    if d["nicho"]:
        partes.append(f"TEMAS CENTRAIS: {d['nicho']}.")
    partes.append("TOM: empático, direto, baseado em experiência real. Usa linguagem acessível ('a gente', "
                  "exemplos do cotidiano), nunca linguagem técnica fria ou jargão acadêmico. "
                  "Valida a dor sem dramatizar.")
    partes.append(f"CANAL: Instagram Reels. {quem} grava os próprios vídeos falando para a câmera. "
                  "Sem equipe, sem estúdio — ambientes naturais, luz natural, autenticidade acima de perfeição.")
    return "\n\n".join(partes)


def _linha(chave: str, padrao: str) -> str:
    """Uma linha do prompt escrita para o dono (dono/textos/<chave>.txt), com a quebra de linha no fim."""
    return dono.texto(chave, padrao).rstrip("\n") + "\n"


# Perfil de quem grava: dono/textos/ROTEIRO_PERFIL.txt palavra por palavra; sem ele, o neutro.
PROMPT_CONTEXT = dono.texto("ROTEIRO_PERFIL", _perfil_neutro())


def slugify(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[áàãâä]", "a", text)
    text = re.sub(r"[éèêë]", "e", text)
    text = re.sub(r"[íìîï]", "i", text)
    text = re.sub(r"[óòõôö]", "o", text)
    text = re.sub(r"[úùûü]", "u", text)
    text = re.sub(r"[ç]", "c", text)
    text = re.sub(r"[^a-z0-9\s-]", "", text)
    text = re.sub(r"\s+", "-", text.strip())
    return text[:70]


def build_script_prompt(idea: dict) -> str:
    title  = idea.get("title", "")
    hook   = idea.get("hook", "")
    angle  = idea.get("angle", "")
    target = idea.get("target", "")
    beats  = idea.get("reel", {}).get("script_beats", [])
    dur    = idea.get("reel", {}).get("duration_sec", 60)
    notes  = idea.get("notes", "")

    beats_txt = "\n".join(f"  - {b}" for b in beats) if beats else ""
    quem = dono.get("nome_curto") or dono.get("nome") or "o criador"

    context_block = (
        "=============================\n"
        "SOBRE O CRIADOR\n"
        "=============================\n"
        f"{PROMPT_CONTEXT.strip()}\n\n"
    )

    return (
        "IDIOMA: PT-BR.\n\n"
        "Você é um dos melhores roteiristas de vídeos curtos do Brasil.\n"
        "Você estudou psicologia comportamental, copywriting de resposta direta e storytelling emocional.\n\n"
        "Sua missão: escrever um roteiro de PRODUÇÃO PROFISSIONAL para Instagram Reel.\n"
        "Roteiro completo como um diretor entregaria para um criador de conteúdo gravar.\n\n"
        + context_block +
        "=============================\n"
        "DADOS DA IDEIA\n"
        "=============================\n"
        f"Título: {title}\n"
        f"Gancho proposto: {hook}\n"
        f"Ângulo: {angle}\n"
        f"Público-alvo: {target}\n"
        f"Duração: {dur}s\n"
        + (f"Estrutura base:\n{beats_txt}\n" if beats_txt else "")
        + (f"Contexto estratégico: {notes}\n" if notes else "")
        + "\n"
        "=============================\n"
        "FORMATO DO ROTEIRO\n"
        "=============================\n"
        f"Adapte os timecodes e quantidade de blocos para {dur}s de duração:\n"
        "- 30-60s: 4-6 blocos compactos, cada um direto ao ponto\n"
        "- 90-180s: 8-14 blocos com desenvolvimento completo, exemplos e aprofundamento\n\n"
        "Cada bloco tem:\n"
        + _linha("ROTEIRO_LOCUCAO_FORMATO",
                 f"- **Locução** (obrigatório em TODOS): exatamente o que {quem} fala. Tom entre parênteses.") +
        "- **Visual** (quando agrega): close, b-roll, texto na tela. Opcional.\n"
        "- **Áudio** (quando muda o clima): música, efeito sonoro. Opcional.\n\n"
        "EXEMPLO DE BLOCO:\n"
        "**(0-3s — Gancho)**\n"
        "- **Locução:** (direto, câmera) 'Você trava antes de começar qualquer coisa?'\n"
        "- **Visual:** Pessoa paralisada no computador, várias abas abertas.\n"
        "- **Áudio:** Trilha de tensão que para abruptamente.\n\n"
        "**(3-8s — Problema)**\n"
        "- **Locução:** 'Isso tem nome. E provavelmente ninguém te contou.'\n\n"
        "=============================\n"
        "REGRAS DE OURO\n"
        "=============================\n"
        "- GANCHO: DOR, CONTRADIÇÃO ou REVELAÇÃO nos primeiros 3s. NUNCA 'Olá' ou 'Hoje vou falar'.\n"
        + _linha("ROTEIRO_LOCUCAO_REGRA",
                 f"- Locução: exatamente como {quem} fala, coloquial, 'a gente', sem jargão técnico.") +
        "- Visual e Áudio: só quando MUDAM a experiência emocional da cena.\n"
        "- Use parênteses para tom de voz, nunca colchetes.\n"
        "- Inclua momento espelho (público se reconhece), virada emocional, CTA natural.\n"
        "- CTA: natural, nunca genérico 'curtam e comentem'.\n\n"
        "Retorne APENAS o roteiro formatado. Sem introdução, sem explicação depois.\n"
    )


def build_md(idea: dict, script_body: str, index: int) -> str:
    title    = idea.get("title", "")
    hook     = idea.get("hook", "")
    angle    = idea.get("angle", "")
    target   = idea.get("target", "")
    dur_sec  = idea.get("reel", {}).get("duration_sec", 60)
    dur_lbl  = idea.get("reel", {}).get("duration_label", "")
    caption  = idea.get("carousel", {}).get("caption", "")
    cta_post = idea.get("carousel", {}).get("cta", "")

    return f"""# 🎬 Reel {index:02d} — {title}

> **Gancho:** {hook}
> **Ângulo:** {angle}
> **Público-alvo:** {target}
> **Duração:** {dur_lbl} ({dur_sec}s)

---

## Roteiro de Produção

{script_body.strip()}

---

## Caption do Post

{caption.strip() if caption else "_[sem caption na estratégia]_"}

**CTA do post:** {cta_post.strip() if cta_post else ""}

---
*Gerado por /pipeline-semanal · {TODAY}*
"""


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    with open(STRATEGY_PATH, "r", encoding="utf-8") as f:
        strategy = json.load(f)

    ideas = strategy.get("ideas", [])
    print(f"Carregando {len(ideas)} ideias...\n")

    client = ia.cliente(GEMINI_KEY, "roteiros")

    for i, idea in enumerate(ideas[:N_LIMIT], start=1):
        title = idea.get("title", f"ideia_{i}")
        slug  = slugify(title)
        filename = f"reel_{i:02d}_{slug}.md"
        out_path = OUT_DIR / filename

        print(f"[{i}/7] Gerando: {title}")
        print(f"       → {filename}")

        prompt = build_script_prompt(idea)

        try:
            resp   = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            script = getattr(resp, "text", "") or ""

            if not script.strip():
                print(f"       ⚠️  Gemini retornou vazio!")
                continue

            md_content = build_md(idea, script, i)
            out_path.write_text(md_content, encoding="utf-8")
            print(f"       ✅ Salvo ({len(script)} chars)")

        except Exception as e:
            print(f"       ❌ Erro: {e}")

        # Brief pause to avoid rate limiting
        if i < len(ideas):
            time.sleep(1.5)

    print("\n✅ Todos os scripts gerados!")
    print(f"   Pasta: {OUT_DIR}")


if __name__ == "__main__":
    main()
