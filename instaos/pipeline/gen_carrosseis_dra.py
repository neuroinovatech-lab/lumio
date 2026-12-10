# -*- coding: utf-8 -*-
"""
Gera os carrosséis da semana nos 7 estilos do motor carousel-dra (PNG pronto para postar).
Substitui o gen_carrosseis_via_gemini.py (estilos antigos A/B/C em PPTX).

Tudo que é do dono do perfil (voz, nicho, público, exemplos, textos fixos) vem da pasta do dono:
dono/textos/CARROSSEL_*.txt, palavra por palavra. Sem o arquivo, vale um texto neutro montado
com os campos do dono.json (ver dono.py).

O Gemini escreve o roteiro de cada ideia no formato de um estilo; o motor da skill
(zero-one/skills/carousel-dra/scripts/carrossel.py) renderiza os slides 1080x1350.

Uso:
  python gen_carrosseis_dra.py ESTRATEGIA.json PASTA_CARROSSEIS [N=7]

Saída:
  PASTA_CARROSSEIS/NN_estilo_slug/01.png ... + _previa.jpg + roteiro.json
  ../carousels.json  ({"jobs": [...], "formato": "png"})
"""
import json, os, re, sys, glob, importlib.util, copy, unicodedata
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import ia  # texto -> Claude pela assinatura; cai no Gemini se falhar
import maquina  # caminhos e chave por máquina
import dono  # quem é o dono do perfil (fora do git)

from pathlib import Path

GEMINI_KEY = maquina.chave_gemini()  # env GEMINI_API_KEY ou Configurações; nunca no código
MODELO = "gemini-2.5-flash"
SKILL = maquina.pasta_skill_carrossel()

_spec = importlib.util.spec_from_file_location("carrossel", SKILL / "scripts" / "carrossel.py")
carrossel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(carrossel)

# Semana com 7 estilos, um por dia, sem repetir (decisão dele, 07/12/2026).
# O 7º dia é o "noite": post de serviço que liga o tema da ideia à avaliação.
ROTACAO = ["manifesto", "perguntas", "ilustrado", "editorial", "condensado", "respostas", "noite"]
FOTO = {"manifesto": "dra_sofa_luz_quente.jpg", "perguntas": "dra_sofa_luz_quente.jpg",
        "ilustrado": "dra_mesa_papeis.jpg", "editorial": "dra_mesa_papeis.jpg",
        "condensado": "dra_mesa_papeis.jpg", "noite": "dra_jaleco_retrato.jpg", "respostas": "dra_jaleco_retrato.jpg"}
ICONES = ", ".join(carrossel.ICONES)

# ───────────── textos do dono ─────────────
# Cada bloco abaixo tem um texto NEUTRO (só com os campos do dono.json). Se o dono tiver o
# arquivo dono/textos/<CHAVE>.txt, vale o arquivo, palavra por palavra. «MARCAS» são trocadas
# pelos campos do dono, nos dois casos (o texto do arquivo pode usar as mesmas marcas).


def _campos():
    d = dono.carregar()
    nome = d.get("nome_curto") or d.get("nome") or ""
    arroba = d.get("arroba") or ""
    if d.get("nome") and arroba:
        quem = f"{d['nome']} (@{arroba})"
    else:
        quem = d.get("nome") or (f"@{arroba}" if arroba else "o dono do perfil")
    publico = d.get("publico") or "quem segue o perfil"
    return {
        "QUEM": quem,
        "NOME": nome or "o dono do perfil",
        "PROFISSAO": f": {d['profissao']}" if d.get("profissao") else "",
        "NUNCA": f" (NUNCA chame de {d['nunca_chamar_de']})" if d.get("nunca_chamar_de") else "",
        "NICHO": d.get("nicho") or "o tema do perfil",
        "PUBLICO": publico,
        "SERVICO": d.get("servico") or "o serviço oferecido no perfil",
        "SERIE": serie(),
        "BOTAO": botao_noite(),
        "ICONES": ICONES,
    }


def _preencher(txt, campos=None):
    if "«" not in txt:
        return txt
    campos = campos if campos is not None else _campos()
    for k, v in campos.items():
        txt = txt.replace(f"«{k}»", v)
    return txt


def _texto(chave, neutro):
    """Bloco grande: o arquivo do dono como está (sem tirar espaço nem quebra de linha)."""
    return _preencher(dono.texto(chave, neutro))


def _texto_curto(chave, neutro):
    """Valor de uma linha (série, botão, público...): o arquivo do dono sem espaços nas pontas."""
    return (dono.texto(chave, "") or "").strip() or neutro


def serie():
    """Trilha do topo no estilo respostas quando o roteiro não traz "serie"."""
    nicho = dono.get("nicho", "").strip()
    return _texto_curto("CARROSSEL_SERIE", nicho[:1].upper() + nicho[1:])


def botao_noite():
    """Botão fixo da capa do estilo noite."""
    return _texto_curto("CARROSSEL_NOITE_BOTAO", "Saiba mais pelo link da bio")


def publico_padrao():
    """Público usado quando a ideia não traz um (Carrossel Visual)."""
    return _texto_curto("CARROSSEL_PUBLICO", dono.get("publico", ""))


VOZ_NEUTRA = """Você escreve carrosséis para «QUEM»«PROFISSAO»«NUNCA».
O perfil fala de «NICHO» para «PUBLICO».

VOZ (regra dura):
- O carrossel fala COM a pessoa que lê: "você", "seu/sua", "te". "A gente"/"nós" com moderação.
- Também vale o impessoal: "Quem...", "É comum...", "Tem dia que...", "Sabe quando...?", "Já reparou...?".
- NUNCA «NOME» narrando a própria vida ("eu sinto", "eu lembro", "comigo", "pra mim", "minha vida"). Isso é rejeitado.
- Tom próximo e validador, sem jargão técnico. Fale do jeito que quem lê fala.
- Frases curtas. Exemplos concretos do dia a dia de quem lê (casa, trabalho, família).

ACENTOS PORTUGUESES OBRIGATÓRIOS em tudo (você, não, já, também, diagnóstico, cérebro, estímulo...).
Texto sem acento é rejeitado automaticamente.

PROIBIDO: emoji, HTML, hashtags, número/porcentagem/estudo inventado (não cite pesquisa nenhuma),
telefone, preço, nome de outra pessoa.

MARCAÇÃO permitida dentro dos textos:
  **palavra**  = destaque colorido (1 a 4 palavras por bloco, no máximo 2 destaques por slide)
  ==palavra==  = segunda cor (use pouco)
  \\n           = quebra de linha
"""


def voz():
    return _texto("CARROSSEL_VOZ", VOZ_NEUTRA)


# Regras de formato de cada estilo. As que têm algo do dono têm versão neutra aqui e podem ser
# trocadas por dono/textos/CARROSSEL_ESTILO_<ESTILO>.txt. Perguntas e condensado não têm nada do dono.
REGRAS_NEUTRAS = {
"manifesto": """ESTILO MANIFESTO (reflexão em frases fortes, fundo creme dourado). 6 a 8 slides.
- Slide 1: {"tipo":"capa","blocos":[{"t":"titulo","txt":"... 3 a 5 linhas curtas com \\n, termina com **destaque.**"}]}
- Slides do meio: OU {"t":"frases","itens":[3 ou 4 frases de no máximo 60 caracteres]}
  OU {"t":"titulo"} curto + {"t":"par"} de até 120 caracteres. Uma ideia por slide. Frases que soam ditas em voz alta.
- Pode ter um slide com só {"t":"destaque","grande":true,"txt":"2 ou 3 palavras."}
- Último: {"tipo":"fechamento","blocos":[{"t":"titulo","txt":"Atenciosamente,"},{"t":"linha"},{"t":"titulo","txt":"carta curta de 3-5 linhas que fecha a ideia, com **destaque**"}]}
  A assinatura da carta NÃO é «NOME» contando a própria vida: é "alguém que...", "uma pessoa que...".
- Blocos permitidos: titulo, par, frases, destaque, linha.""",
"editorial": """ESTILO EDITORIAL (revista, papel creme, vinho). 6 a 8 slides. Campo "serie" no topo do JSON (2 a 4 palavras em caixa alta sobre o tema do perfil).
- Slide 1: {"tipo":"capa","rotulo":"TEMA EM CAIXA ALTA","kicker":"frase curta tipo 'Uma pergunta que se repete por aqui'","titulo":"pergunta em 1-2 linhas","titulo_grande":"1 ou 2 palavras EM CAIXA ALTA com ?","subtitulo":"até 90 caracteres"}
- Slides do meio: "rotulo" (2-3 palavras, caixa alta) + blocos: titulo (até 45 caracteres), par (até 230), linha, subtitulo (até 90), lista (3 a 5 itens de até 55), faixa (até 30 caracteres, frase de impacto), cards ([{"titulo","txt"}], 3 a 5).
- Último: {"tipo":"fechamento","rotulo":"PARA VOCÊ","blocos":[{"t":"par","txt":"..."},{"t":"linha"},{"t":"titulo","txt":"E você,\\n...?"}]}
- NÃO use o bloco estatistica nem cite estudo.""",
"ilustrado": """ESTILO ILUSTRADO (educativo acolhedor, pêssego, ícones em traço). 6 a 8 slides.
- Slide 1: {"tipo":"capa","kicker":"2 a 3 palavras que abrem o tema (ex.: 'Você e o/a')","titulo":"1 a 3 palavras (vira caixa alta gigante)","subtitulo":"pergunta de até 50 caracteres"}
- Slides do meio: "rotulo" (categoria em 1-3 palavras) + blocos: titulo (até 45 caracteres, com **1-2 palavras** em destaque), par (até 200), lista (até 3 itens curtos) OU numerada (até 4 itens de até 55), e TERMINA com destaque (até 70 caracteres).
- Cada slide do meio tem 1 bloco {"t":"icone","nome":"..."} escolhido entre: «ICONES».
- No último slide o destaque usa "cor":2 e é um convite ("Compartilhe com quem...", "Salve para lembrar...").""",
"respostas": """ESTILO RESPOSTAS ("Respondendo vocês": «NOME» responde dúvidas que chegam dos seguidores). 6 a 8 slides.
Escolha 3 dúvidas REAIS e comuns de «PUBLICO» sobre o tema da ideia (do jeito que um seguidor escreveria).
- Slide 1: {"tipo":"capa"} (os textos da capa são fixos, não escreva).
- Para cada dúvida, 1 ou 2 slides, com "numero" ("01", "02", "03") e "rotulo" (tema em 1 a 3 palavras):
  * slide da pergunta: {"numero":"01","rotulo":"...","pergunta":"a dúvida como o seguidor escreveria (até 90 caracteres, pode ser em primeira pessoa DELE)","blocos":[{"t":"destaque","txt":"resposta direta de «NOME», até 90 caracteres"},{"t":"par","txt":"explicação acolhedora, até 200 caracteres"}]}
  * opcional, slide de explicação: {"numero":"01","rotulo":"O que se sabe","blocos":[{"t":"titulo","txt":"afirmação de até 60 caracteres"},{"t":"par","txt":"até 200"},{"t":"faixa","txt":"frase forte de até 110 caracteres, SEM número"}]}
  * a terceira dúvida pode ser prática ("por onde começar?"): {"t":"titulo"} curto + {"t":"lista","itens":[3 ou 4 itens de até 70 caracteres]}
- Último: {"tipo":"fechamento","rotulo":"Perguntas de vocês","blocos":[{"t":"par","txt":"Toda semana chegam perguntas por aqui."},{"t":"titulo","txt":"frase de até 70 caracteres sobre a dúvida de uma ajudar outra"},{"t":"par","txt":"Qual pergunta você quer que eu responda na próxima?"}]}
- Campo "serie" no topo do JSON: "«SERIE»".""",
"noite": """ESTILO NOITE (post de SERVIÇO: como funciona, para quem é, o que esperar; fundo azul-noite). 5 a 7 slides.
Aqui «NOME» fala do próprio serviço («SERVICO»): pode usar "o atendimento", "a equipe", "comigo". Sem preço, telefone ou prazo inventado.
Ligue o TEMA da ideia ao serviço: por que esse tema importa para «PUBLICO» e como o serviço ajuda.
- Slide 1: {"tipo":"capa","rotulo":"até 22 caracteres","titulo":"pergunta em 2-3 linhas com \\n e **destaque**","subtitulo":"até 70 caracteres","botao":"«BOTAO»"}
- Slides do meio: {"numero":"1","rotulo":"1-2 palavras","blocos":[titulo (até 45 caracteres, com **destaque**), depois par (até 160) OU lista (3 itens de até 55) OU cards (2 a 3), e opcional caixa (até 60)]}
- Último: {"rotulo":"...","blocos":[titulo, par curto, {"t":"caixa","txt":"Fale comigo pelo link da bio."}]}""",
}

REGRAS_FIXAS = {
"perguntas": """ESTILO PERGUNTAS (uma pergunta numerada por slide, creme com vinho e mostarda). 6 ou 7 slides.
- Slide 1: {"tipo":"capa","titulo":"1 palavra-tema curta (até 10 letras)","subtitulo":"pergunta de até 40 caracteres"}
- 4 ou 5 slides: {"numero":"01","pergunta":"Você ...? (até 50 caracteres, com **1-2 palavras**)","blocos":[2 ou 3 {"t":"par"} de até 160 caracteres, e por último {"t":"destaque"} de até 100 caracteres]}
- Último: {"tipo":"fechamento","titulo":"Agora me conta:","perguntas":["2 perguntas de até 70 caracteres para a pessoa responder nos comentários"]}""",
"condensado": """ESTILO CONDENSADO (relações e vida real, barra terracota, títulos enormes). 5 a 7 slides.
- Slide 1: {"tipo":"capa","titulo":"2 a 4 palavras","subtitulo":"até 60 caracteres"}
- Slides do meio: {"numero":"02",...} + blocos começando com titulo (até 50 caracteres, frase completa com ponto final), depois par (até 200, com **destaque**) OU lista com itens {"titulo":"...","txt":"..."} (3 a 5) OU cards (3 a 4) e opcional faixa (até 30 caracteres).
- Último slide do meio termina com {"t":"caixa","titulo":"Agora me conta:","txt":"pergunta de até 110 caracteres"}.""",
}


def regras(estilo):
    if estilo in REGRAS_FIXAS:
        return REGRAS_FIXAS[estilo]
    return _texto(f"CARROSSEL_ESTILO_{estilo.upper()}", REGRAS_NEUTRAS[estilo])


# Os estilos que existem (a página Carrossel Visual confere o nome por aqui).
REGRAS = {e: None for e in ROTACAO}

# Chaves que não são texto de slide: ficam como estão no esqueleto do exemplo.
_ESTRUTURA = {"t", "tipo", "estilo", "nome", "cor", "grande", "numero", "fundo"}


def _esqueleto(o):
    """Exemplo sem conteúdo: mantém as chaves e os tipos de bloco, troca cada texto pelo tamanho dele."""
    if isinstance(o, dict):
        return {k: (v if k in _ESTRUTURA else _esqueleto(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [_esqueleto(x) for x in o]
    if isinstance(o, str):
        linhas = "\n".join(f"[{len(x)} caracteres]" for x in o.split("\n"))
        return linhas + (" com **destaque**" if "**" in o else "") + (" e ==segunda cor==" if "==" in o else "")
    return o


def _exemplo_neutro(estilo):
    # Esqueleto já pronto (só estrutura, sem conteúdo de ninguém): é o que vai no repositório público.
    pronto = SKILL / "exemplos" / "esqueletos" / f"{estilo}.json"
    if pronto.exists():
        return json.dumps(json.loads(pronto.read_text(encoding="utf-8")), ensure_ascii=False)
    p = SKILL / "exemplos" / f"{estilo}.json"
    if not p.exists():
        return '{"estilo":"' + estilo + '","slides":[...]}'
    ex = json.loads(p.read_text(encoding="utf-8"))
    for s in ex["slides"]:
        s.pop("foto", None)
        s["blocos"] = [b for b in s.get("blocos", []) if b.get("t") not in ("estatistica", "citacao", "imagem")]
        if not s["blocos"]:
            s.pop("blocos")
    return json.dumps(_esqueleto(ex), ensure_ascii=False)


def exemplo(estilo):
    """Exemplo de formato do estilo: o carrossel real do dono (dono/textos/CARROSSEL_EXEMPLO_<ESTILO>.txt)
    ou, sem ele, o esqueleto do exemplo da skill (só a estrutura, sem o conteúdo)."""
    return dono.texto(f"CARROSSEL_EXEMPLO_{estilo.upper()}", "") or _exemplo_neutro(estilo)


def prompt(idea, estilo, feedback=""):
    car = idea.get("carousel") or {}
    slides_sug = "\n".join(f"- {x.get('headline','')}: {x.get('body','')}" for x in (car.get("slides") or [])[:10])
    fb = f"\n\nCORRIJA NESTA VERSÃO: {feedback}" if feedback else ""
    return f"""{voz()}

{regras(estilo)}

EXEMPLO DE FORMATO (outro tema; copie a ESTRUTURA, não o conteúdo):
{exemplo(estilo)}

BRIEFING DA IDEIA (é só briefing: reescreva tudo na voz acima):
Título: {idea.get('title','')}
Ângulo: {idea.get('angle','')}
Gancho: {idea.get('hook','')}
Público: {idea.get('target','')}
Notas: {idea.get('notes','')}
Sugestão de slides da estratégia:
{slides_sug}{fb}

Responda APENAS o JSON, com "estilo":"{estilo}"."""


# ───────────── validação ─────────────
SEM_ACENTO = ["voce", "nao", "ja", "ate", "tambem", "diagnostico", "estimulo", "cerebro", "silencio",
              "comparacao", "alivio", "panico", "estrategia", "voces", "sao", "entao", "porem", "rapido"]
PRIMEIRA = [r"\beu sinto\b", r"\beu sou\b", r"\beu tenho\b", r"\beu lembro\b", r"\beu vivi\b", r"\beu passei\b",
            r"\beu descobri\b", r"\bpra mim\b", r"\bpara mim\b", r"\bcomigo\b", r"\bme sinto\b", r"\bminha vida\b"]
# termos em inglês que escapam do modelo (os que o dono usa de propósito ficam fora da lista)
INGLES = ["after", "before", "mindset", "feeling", "self", "care", "work", "life", "the", "and", "with", "trigger",
          "insight", "overthinking", "overload", "deadline", "home", "office", "happy", "sorry", "okay", "ok",
          "hyperfoco", "hyperfocus", "literales"]
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2705\u274C]")


def textos(r, pular=()):
    out = []
    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k not in ("t", "tipo", "estilo", "nome", "cor", "grande", "foto", "botao") + tuple(pular):  # botão do noite = texto fixo do dono
                    walk(v)
        elif isinstance(o, list):
            for x in o: walk(x)
        elif isinstance(o, str):
            out.append(o)
    walk(r)
    return "\n".join(out)


def _sem_acento(t):
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def validar(r, estilo):
    if r.get("estilo") != estilo:
        r["estilo"] = estilo
    sl = r.get("slides") or []
    if not (5 <= len(sl) <= 9):
        return f"tem {len(sl)} slides; precisa de 5 a 9"
    t = textos(r)
    low = t.lower()
    if not re.search(r"[ãõéáíóúêôâàç]", low):
        return "texto sem nenhum acento"
    ruins = [w for w in SEM_ACENTO if re.search(r"\b" + w + r"\b", low)]
    if ruins:
        return f"palavras sem acento: {ruins[:5]}"
    # no "respostas" a pergunta é do SEGUIDOR: pode ser em primeira pessoa
    low_voz = textos(r, ("pergunta",)).lower() if estilo == "respostas" else low
    pp = [p for p in PRIMEIRA if re.search(p, low_voz)]
    if pp and estilo != "noite":   # no noite o dono fala do próprio serviço ("comigo")
        return _texto_curto("CARROSSEL_ERRO_PRIMEIRA_PESSOA", "voz em primeira pessoa (use 'você', não 'eu')")
    if EMOJI.search(t):
        return "tem emoji"
    if re.search(r"</?(b|i|br|p|em|strong|span)\b", low):
        return "tem HTML"
    if re.search(r"\d+\s?%", t):
        return "tem porcentagem (não cite números/estudos)"
    if t.count("**") % 2:
        return "marcação ** desbalanceada"
    validos = {"titulo", "subtitulo", "par", "paragrafo", "frases", "lista", "numerada", "destaque", "caixa", "cards",
               "faixa", "linha", "espaco", "icone"}
    for i, s in enumerate(sl, 1):
        for b in s.get("blocos", []) or []:
            if b.get("t") not in validos:
                return f"slide {i}: bloco '{b.get('t')}' não permitido"
            if b.get("t") == "icone" and b.get("nome") not in carrossel.ICONES:
                b["nome"] = "rabisco"
    nunca = dono.get("nunca_chamar_de", "").strip().lower()
    if nunca and (nunca in low or _sem_acento(nunca) in low):
        return _texto_curto("CARROSSEL_ERRO_NUNCA_CHAMAR", f"chamou {_campos()['NOME']} de {nunca}")
    estranhos = sorted({c for c in t if not (c.isascii() or (c.isalpha() and ord(c) < 0x250) or c in "“”‘’–—…ºª°")})
    if estranhos:   # já saiu "Camuflagem 社会的"
        return f"caracteres que não são do português: {''.join(estranhos[:5])}"
    ing = [w for w in INGLES if re.search(r"\b" + w + r"\b", low)]
    if ing:
        return f"palavra em inglês: {ing[:3]} (escreva tudo em português)"
    return None


def foto_do_estilo(estilo):
    """Foto da capa: a do estilo (FOTO), se o dono tiver; senão a primeira foto do dono; senão nenhuma."""
    pasta = dono.pasta_fotos()
    if (pasta / FOTO[estilo]).is_file():
        return FOTO[estilo]
    if pasta.is_dir():
        fotos = sorted(p.name for p in pasta.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
        if fotos:
            return fotos[0]
    return None


def pos_processar(r, estilo):
    foto = foto_do_estilo(estilo)
    for s in r["slides"]:
        if s.get("tipo") in ("capa", "fechamento") and estilo in ("perguntas",) or s.get("tipo") == "capa":
            if foto:
                s.setdefault("foto", foto)
        if estilo == "noite" and s.get("tipo") == "capa":
            s["botao"] = botao_noite()   # texto fixo do dono
        if estilo == "respostas" and s.get("tipo") == "capa":   # capa fixa
            n_perg = len({x.get("numero") for x in r["slides"] if x.get("numero")}) or 3
            nomes = {1: "Uma pergunta que chegou", 2: "Duas perguntas que chegaram", 3: "Três perguntas que chegaram",
                     4: "Quatro perguntas que chegaram"}
            s.update(titulo="Respondendo vocês", subtitulo=nomes.get(n_perg, "Perguntas que chegaram") + " por aqui…",
                     destaque="E as respostas.")
    if estilo == "respostas":
        r.setdefault("serie", serie())
    return r


def slugify(t, n=40):
    t = t.lower()
    for a, b in zip("áàâãéêíóôõúç", "aaaaeeiooouc"):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:n]


def gerar_um(client, cfg, idea, estilo, pasta, tentativas=5):
    feedback = ""
    melhor = None
    for k in range(tentativas):
        try:
            resp = client.models.generate_content(model=MODELO, contents=prompt(idea, estilo, feedback), config=cfg)
            txt = re.sub(r"^\s*```(?:json)?|```\s*$", "", (resp.text or "").strip())
            r = json.loads(txt)
            if isinstance(r, list):
                r = {"estilo": estilo, "slides": r}
        except Exception as e:
            feedback = "o JSON veio inválido"
            print(f"      tentativa {k+1}: JSON inválido ({str(e)[:60]})")
            continue
        err = validar(r, estilo)
        if err:
            feedback = err
            print(f"      tentativa {k+1}: {err}")
            continue
        r = pos_processar(r, estilo)
        carrossel.render(r, pasta, verbose=False)
        apertados = [i + 1 for i, a in enumerate(carrossel.render.ajustes) if a is not None and a < 0.72]
        melhor = r
        if not apertados:
            return r, carrossel.render.ajustes
        feedback = f"os slides {apertados} ficaram com texto demais e a letra ficou pequena. Encurte esses slides (ou divida em dois)."
        print(f"      tentativa {k+1}: texto longo nos slides {apertados}, encurtando")
    gerar_um.ultimo_erro = feedback
    if melhor:
        return melhor, carrossel.render.ajustes
    return None, None


def gerar_avulso(tema: str, estilo: str, pasta, texto: str = "") -> dict:
    """Um carrossel a partir de um tema (e, opcional, o texto do dono). Usado pela página Carrossel Visual."""
    if estilo not in REGRAS:
        raise ValueError(f"estilo desconhecido: {estilo}")
    from google import genai
    from google.genai import types as gt
    client = ia.cliente(GEMINI_KEY, "carrosseis")
    cfg = gt.GenerateContentConfig(response_mime_type="application/json", temperature=0.8, max_output_tokens=16384)
    base = dono.texto("CARROSSEL_AVULSO_BASE", "Use este texto como base, mantendo as ideias e o jeito de falar do autor:").rstrip("\n") + "\n"
    idea = {"title": tema, "angle": "", "hook": "", "target": publico_padrao(),
            "notes": (base + texto) if texto else ""}
    r, aj = gerar_um(client, cfg, idea, estilo, Path(pasta))
    if not r:
        raise RuntimeError("o texto não passou na revisão em 5 tentativas (último motivo: "
                           f"{getattr(gerar_um, 'ultimo_erro', '') or 'desconhecido'}). Tente de novo ou mude o tema.")
    return {"roteiro": r, "ajustes": aj}


def main():
    if len(sys.argv) < 3:
        print(__doc__); sys.exit(1)
    estrategia, pasta = sys.argv[1], Path(sys.argv[2])
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 7
    pasta.mkdir(parents=True, exist_ok=True)
    ideas = json.loads(Path(estrategia).read_text(encoding="utf-8")).get("ideas", [])
    if len(ideas) < n:
        print(f"ERRO: estratégia tem só {len(ideas)} ideias, precisa de {n}"); sys.exit(1)

    from google import genai
    from google.genai import types as gt
    client = ia.cliente(GEMINI_KEY, "carrosseis")
    cfg = gt.GenerateContentConfig(response_mime_type="application/json", temperature=0.8, max_output_tokens=16384)

    jobs = []
    for i, idea in enumerate(ideas[:n], 1):
        estilo = ROTACAO[(i - 1) % len(ROTACAO)]
        titulo = idea.get("title", f"ideia {i}")
        nome = f"{i:02d}_{estilo}_{slugify(titulo)}"
        destino = pasta / nome
        print(f"[{i}/{n}] {estilo:10s} {titulo[:60]}")
        r, aj = gerar_um(client, cfg, idea, estilo, destino)
        if not r:
            print("      ERRO: não consegui gerar este carrossel"); continue
        rel = f"{pasta.name}/{nome}"
        jobs.append({"idx": i, "style": estilo, "style_used": estilo, "title": titulo,
                     "dir": rel, "file": f"{rel}/_previa.jpg", "capa": f"{rel}/01.png",
                     "slides": len(r["slides"]), "formato": "png"})
        print(f"      OK: {len(r['slides'])} slides  ajuste mínimo={min(a for a in aj if a) if any(aj) else '-'}")

    out = pasta.parent / "carousels.json"
    out.write_text(json.dumps({"jobs": jobs, "formato": "png", "motor": "carousel-dra v2"}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[OK] {len(jobs)}/{n} carrosséis em {pasta}")
    print(f"[OK] {out}")
    if len(jobs) < n:
        sys.exit(1)


if __name__ == "__main__":
    main()
