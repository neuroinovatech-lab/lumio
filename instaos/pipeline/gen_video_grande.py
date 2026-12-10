"""
gen_video_grande.py
Gera o roteiro COMPLETO palavra por palavra do vídeo grande.

Problema do pipeline antigo: copiava apenas o campo `locucao` da estratégia
(2-3 frases de orientação) — não chamava Gemini para expandir.

Este script:
  1. Calcula duração exata de cada capítulo via timecodes
  2. Traduz duração → palavras (120 palavras/minuto, ritmo conversacional de quem grava)
  3. Chama Gemini por capítulo pedindo locução COMPLETA com contagem mínima
  4. Salva .md único com script pronto para gravar
"""

import json, re, time, os, sys
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import ia  # texto -> Claude pela assinatura; cai no Gemini se falhar
import maquina  # caminhos e chave por máquina
import dono  # quem é o dono deste Lumio (dono/dono.json, fora do git)

from pathlib import Path
from google import genai

GEMINI_KEY   = maquina.chave_gemini()  # env GEMINI_API_KEY ou Configurações; nunca no código
if len(sys.argv) < 3:
    sys.exit("Uso: python gen_video_grande.py ESTRATEGIA.json PASTA_SAIDA")
STRATEGY     = sys.argv[1]
OUT_DIR      = Path(sys.argv[2])
TODAY        = time.strftime("%Y-%m-%d")
WPM          = 120   # palavras por minuto, ritmo conversacional PT-BR


def _perfil_neutro() -> str:
    """Quem grava, montado com o dono.json (vale quando não há dono/textos/VIDEO_GRANDE_PERFIL.txt)."""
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
        partes.append(f"TEMA DO CANAL: {d['nicho']}.")
    partes.append("TOM: íntimo, coloquial, baseado em experiência real. Usa 'a gente', exemplos do cotidiano. "
                  "NUNCA linguagem técnica fria. Valida a dor sem dramatizar. Fala como conversa, não como palestra.")
    partes.append(f"FORMATO DO CANAL: YouTube. {quem} fala diretamente para a câmera, sem script visível.")
    return "\n\n".join(partes)


def _sobre() -> str:
    """Título da seção do perfil: A CRIADORA quando o nome começa com Dra., senão O CRIADOR."""
    return "A CRIADORA" if (dono.get("nome") or "").startswith("Dra") else "O CRIADOR"


def _quem() -> str:
    return dono.get("nome_curto") or dono.get("nome") or "o criador"


def _regras_neutras() -> str:
    return (
        "REGRAS:\n"
        f"- Escreva na PRIMEIRA PESSOA como se fosse {_quem()} falando\n"
        "- Use 'a gente', 'eu', 'você', linguagem coloquial e calorosa\n"
        "- Inclua exemplos do cotidiano e/ou experiência pessoal de quem fala\n"
        "- Desenvolva cada ponto com profundidade — não apenas mencione, EXPLIQUE e EXEMPLIFIQUE\n"
        "- Varie o ritmo: use perguntas retóricas, pausas dramáticas, momentos de validação\n"
        "- Para capítulos longos (>2min): divida internamente com micro-transições naturais\n"
        "- NÃO use bullet points, títulos, numeração — apenas texto corrido como se estivesse falando\n"
        "- NÃO use linguagem técnica/acadêmica\n"
        "- Termine o segmento com uma transição natural para o próximo capítulo (exceto no último)"
    )


# Perfil de quem grava: dono/textos/VIDEO_GRANDE_PERFIL.txt palavra por palavra; sem ele, o neutro.
CREATOR_CTX = dono.texto("VIDEO_GRANDE_PERFIL", _perfil_neutro())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def tc_to_sec(tc: str) -> int:
    """'5:30' → 330 segundos."""
    parts = tc.strip().split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + int(parts[1])
    return int(parts[0])


def parse_duration(timecode: str) -> int:
    """'2:00-5:00' → 180 segundos."""
    if "-" in timecode:
        a, b = timecode.split("-")
        return tc_to_sec(b.strip()) - tc_to_sec(a.strip())
    return 60  # fallback


def words_needed(seconds: int) -> int:
    return max(60, round(seconds / 60 * WPM))


def slugify(text: str) -> str:
    t = text.lower()
    for a, b in [("á","a"),("à","a"),("ã","a"),("â","a"),("ä","a"),
                 ("é","e"),("è","e"),("ê","e"),("ë","e"),
                 ("í","i"),("ì","i"),("î","i"),("ï","i"),
                 ("ó","o"),("ò","o"),("õ","o"),("ô","o"),("ö","o"),
                 ("ú","u"),("ù","u"),("û","u"),("ü","u"),("ç","c")]:
        t = t.replace(a, b)
    t = re.sub(r"[^a-z0-9\s-]", "", t)
    t = re.sub(r"\s+", "-", t.strip())
    return t[:70]


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------

def build_chapter_prompt(vg: dict, cap: dict, dur_sec: int, words: int) -> str:
    title       = vg.get("title", "")
    tema        = vg.get("tema_central", "")
    hook        = vg.get("hook", "")
    cap_num     = cap.get("num", "?")
    cap_titulo  = cap.get("titulo", "")
    timecode    = cap.get("timecode", "")
    locucao_ref = cap.get("locucao", "")
    beats       = cap.get("beats", [])
    audio_note  = cap.get("audio_note", "")

    beats_txt = "\n".join(f"  • {b}" for b in beats)

    return (
        "IDIOMA: PT-BR.\n\n"
        "Você é roteirista especialista em vídeos longos para YouTube.\n"
        "Domina psicologia comportamental, storytelling emocional e copywriting.\n\n"
        "=============================\n"
        f"SOBRE {_sobre()}\n"
        "=============================\n"
        f"{CREATOR_CTX}\n\n"
        "=============================\n"
        "CONTEXTO DO VÍDEO\n"
        "=============================\n"
        f"Título: {title}\n"
        f"Tema: {tema}\n"
        f"Hook de abertura do vídeo: {hook}\n\n"
        "=============================\n"
        f"CAPÍTULO {cap_num}: {cap_titulo}\n"
        "=============================\n"
        f"Timecode: {timecode}\n"
        f"Duração deste segmento: {dur_sec} segundos\n"
        f"Palavras necessárias: MÍNIMO {words} palavras ({dur_sec//60}min{dur_sec%60:02d}s a 120 palavras/minuto)\n\n"
        f"Orientação temática: {locucao_ref}\n\n"
        f"Pontos a cobrir:\n{beats_txt}\n"
        + (f"\nNota de produção: {audio_note}\n" if audio_note else "")
        + "\n"
        "=============================\n"
        "O QUE VOCÊ DEVE ENTREGAR\n"
        "=============================\n"
        + dono.texto("VIDEO_GRANDE_ENTREGA",
                     f"Escreva SOMENTE a locução completa que {_quem()} vai falar neste segmento.").rstrip("\n") + "\n"
        f"O texto deve ter NO MÍNIMO {words} palavras — suficiente para preencher {dur_sec} segundos em ritmo conversacional.\n\n"
        + dono.texto("VIDEO_GRANDE_REGRAS", _regras_neutras()).rstrip("\n") + "\n\n"
        "Retorne APENAS o texto da locução. Sem introdução, sem comentário, sem título de seção."
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    with open(STRATEGY, "r", encoding="utf-8") as f:
        strategy = json.load(f)

    vg = strategy.get("video_grande")
    if not vg:
        print("❌ Estratégia não tem campo 'video_grande'")
        sys.exit(1)

    title       = vg.get("title", "video_grande")
    duracao_alvo = vg.get("duracao_alvo", "")
    hook        = vg.get("hook", "")
    capitulos   = vg.get("capitulos", [])
    broll_list  = vg.get("broll_list", [])
    thumbnail   = vg.get("thumbnail_brief", "")
    legenda     = vg.get("legenda", "")
    cta         = vg.get("cta", "")
    slug        = slugify(title)

    print(f"🎥 Vídeo Grande: {title}")
    print(f"   Duração alvo: {duracao_alvo} | {len(capitulos)} capítulos\n")

    client = ia.cliente(GEMINI_KEY, "video-grande")

    # Gerar locução de cada capítulo
    chapters_out = []
    total_words  = 0

    for cap in capitulos:
        num      = cap.get("num", "?")
        titulo   = cap.get("titulo", f"Cap {num}")
        timecode = cap.get("timecode", "")
        beats    = cap.get("beats", [])
        audio    = cap.get("audio_note", "")

        dur_sec  = parse_duration(timecode)
        words    = words_needed(dur_sec)

        print(f"  [{num}/7] {titulo}")
        print(f"         {timecode} = {dur_sec}s → mínimo {words} palavras")

        prompt = build_chapter_prompt(vg, cap, dur_sec, words)

        locucao_full = ""
        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=prompt
                )
                locucao_full = (getattr(resp, "text", "") or "").strip()
                if locucao_full:
                    break
            except Exception as e:
                print(f"         ⚠️  tentativa {attempt+1}: {e}")
                time.sleep(2)

        if not locucao_full:
            locucao_full = f"[ERRO: locução não gerada para Cap {num}]"

        wc = len(locucao_full.split())
        total_words += wc
        print(f"         ✅ {wc} palavras (~{wc//WPM}min{(wc%WPM*60//WPM):02d}s)")

        chapters_out.append({
            "num":      num,
            "titulo":   titulo,
            "timecode": timecode,
            "dur_sec":  dur_sec,
            "locucao":  locucao_full,
            "beats":    beats,
            "audio":    audio,
        })

        time.sleep(1.5)

    # Calcular duração real estimada
    total_sec = total_words * 60 // WPM
    total_min = total_sec // 60
    total_rem = total_sec % 60
    print(f"\n📊 Total: {total_words} palavras → ~{total_min}:{total_rem:02d} estimado")

    # Montar .md
    cap_sections = ""
    for c in chapters_out:
        beats_md = "\n".join(f"{i+1}. {b}" for i, b in enumerate(c["beats"]))
        audio_md = f"\n> 🎵 *Produção: {c['audio']}*" if c["audio"] else ""
        cap_sections += f"""
### Cap. {c['num']} — {c['titulo']} `[{c['timecode']}]`

**Locução:**

{c['locucao']}

**Beats / referência de produção:**
{beats_md}{audio_md}

---"""

    broll_md = "\n".join(f"{i+1}. {b}" for i, b in enumerate(broll_list))

    md = f"""# 🎥 Vídeo Grande — {title}

> **Tema central:** {vg.get('tema_central', '')}
> **Duração alvo:** {duracao_alvo} | Estimado com este roteiro: ~{total_min}:{total_rem:02d}
> **Hook de abertura:** {hook}

---

## Roteiro por Capítulo
{cap_sections}

## B-Roll — Lista de Cenas

{broll_md}

---

## Thumbnail Brief

{thumbnail}

---

## Legenda do Post (Feed)

{legenda}

**CTA:** {cta}

---
*Gerado por gen_video_grande.py · {TODAY}*
"""

    out_path = OUT_DIR / f"video_grande_{slug}.md"
    out_path.write_text(md, encoding="utf-8")
    print(f"\n✅ Script salvo: {out_path}")
    print(f"   Tamanho: {out_path.stat().st_size:,} bytes")

    # Copiar para pasta de entrega
    delivery = Path(os.environ["LUMIO_PASTA_ENTREGA"]) if os.environ.get("LUMIO_PASTA_ENTREGA") else None
    if delivery and delivery.exists():
        import shutil
        dest = delivery / f"video_grande_{slug}.md"
        shutil.copy(out_path, dest)
        print(f"   Copiado: {dest}")


if __name__ == "__main__":
    main()
