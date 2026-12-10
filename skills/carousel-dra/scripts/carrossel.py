"""
Carrossel Instagram 4:5 em 7 estilos (manifesto, editorial, ilustrado, perguntas, condensado, respostas, noite).

Nome, @, registro e fotos são do dono do perfil: vêm da pasta do dono (dono.json + fotos/),
achada por LUMIO_DONO_DIR ou ao lado do Lumio. Sem dono, os slides saem sem assinatura.

Uso:
    python carrossel.py roteiro.json [pasta_saida]

O roteiro é um JSON:
{
  "estilo": "manifesto | editorial | ilustrado | perguntas | condensado | respostas | noite",
  "serie": "TEMA DA SÉRIE",               # editorial e respostas (trilha do topo)
  "slides": [
    {"tipo": "capa", "titulo": "...", "subtitulo": "...", "foto": "retrato.jpg", ...},   # foto da pasta fotos/ do dono
    {"rotulo": "SOBRECARGA", "numero": "02", "blocos": [ {"t": "titulo", "txt": "..."}, ... ]},
    ...
  ]
}

Marcação dentro dos textos:
    **palavra**  -> destaque na cor principal do estilo
    ==palavra==  -> destaque na cor secundária (verde-petróleo no ilustrado, amarelo no noite...)
    _palavra_    -> itálico
    \n           -> quebra de linha

Blocos: titulo, subtitulo, paragrafo, frases, lista, numerada, destaque, caixa, cards,
        faixa, estatistica, citacao, imagem, icone, espaco.

Saída: PNG 1080x1350 por slide (01.png, 02.png...) + _previa.jpg com todos lado a lado.
"""
import html, json, os, re, sys, tempfile, time, base64
from pathlib import Path

AQUI = Path(__file__).resolve().parent
SKILL = AQUI.parent
FONTES = SKILL / "assets" / "fonts"
W, H = 1080, 1350

# ───────────────────────────── dono do perfil ─────────────────────────────
# Nome, @, registro e fotos vêm da pasta do dono (fora do git), não do código.
# A skill roda solta, então acha a pasta sozinha (sem importar o instaos):
#   1) variável LUMIO_DONO_DIR
#   2) lumio/instaos/dono                  (skill em lumio/skills/carousel-dra)
#   3) zero-one/web/artifacts/instaos/dono (skill em zero-one/skills/carousel-dra)


def _pasta_dono():
    v = os.getenv("LUMIO_DONO_DIR")
    if v:
        return Path(os.path.expanduser(v))
    raiz = SKILL.parents[1]   # parents[0] = skills/, parents[1] = lumio/ ou zero-one/
    for c in (raiz / "instaos" / "dono", raiz / "web" / "artifacts" / "instaos" / "dono"):
        if c.exists():
            return c
    return None


def _ler_dono(pasta):
    if pasta is None:
        return {}
    try:
        d = json.loads((pasta / "dono.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


DONO_DIR = _pasta_dono()
DONO = _ler_dono(DONO_DIR)
_arroba = str(DONO.get("arroba") or "").strip().lstrip("@")
ARROBA = f"@{_arroba}" if _arroba else ""
NOME = str(DONO.get("nome_assinatura") or "").strip() or \
    re.sub(r"^(Dra?\.|Dr\.)\s*", "", str(DONO.get("nome") or "")).strip()
CRM = str(DONO.get("registro") or "").strip()


def _serie_padrao():
    """Trilha do estilo respostas quando o roteiro não traz "serie": dono/textos/CARROSSEL_SERIE.txt,
    senão o nicho do dono com inicial maiúscula."""
    if DONO_DIR is not None:
        try:
            return (DONO_DIR / "textos" / "CARROSSEL_SERIE.txt").read_text(encoding="utf-8").strip()
        except OSError:
            pass
    nicho = str(DONO.get("nicho") or "").strip()
    return nicho[:1].upper() + nicho[1:]


SERIE = _serie_padrao()

# Fotos: primeiro as do dono; depois a pasta antiga da skill (só para não quebrar quem ainda tem).
PASTAS_FOTOS = ([DONO_DIR / "fotos"] if DONO_DIR is not None else []) + [SKILL / "assets" / "fotos"]
FOTOS = next((p for p in PASTAS_FOTOS if p.is_dir()), PASTAS_FOTOS[0])


def achar_foto(nome):
    """Caminho da foto (absoluto, ou procurada nas pastas de fotos). None se não existir."""
    if not nome:
        return None
    p = Path(nome)
    if p.is_absolute():
        return p if p.exists() else None
    for pasta in PASTAS_FOTOS:
        if (pasta / nome).exists():
            return pasta / nome
    return None

# ───────────────────────────── fontes ─────────────────────────────
_FACES = [
    ("Anton", "Anton-Regular.ttf", 400, "normal"),
    ("EB Garamond", "EBGaramond-Regular.ttf", 400, "normal"),
    ("EB Garamond", "EBGaramond-Medium.ttf", 500, "normal"),
    ("EB Garamond", "EBGaramond-SemiBold.ttf", 600, "normal"),
    ("EB Garamond", "EBGaramond-Italic.ttf", 400, "italic"),
    ("EB Garamond", "EBGaramond-MediumItalic.ttf", 500, "italic"),
    ("Oswald", "Oswald-Regular.ttf", 400, "normal"),
    ("Oswald", "Oswald-Bold.ttf", 700, "normal"),
    ("Poppins", "Poppins-Regular.ttf", 400, "normal"),
    ("Poppins", "Poppins-Medium.ttf", 500, "normal"),
    ("Poppins", "Poppins-SemiBold.ttf", 600, "normal"),
    ("Poppins", "Poppins-Bold.ttf", 700, "normal"),
    ("Poppins", "Poppins-ExtraBold.ttf", 800, "normal"),
    ("Poppins", "Poppins-Black.ttf", 900, "normal"),
    ("Montserrat", "Montserrat-Medium.ttf", 500, "normal"),
    ("Montserrat", "Montserrat-SemiBold.ttf", 600, "normal"),
    ("Montserrat", "Montserrat-Bold.ttf", 700, "normal"),
    ("Montserrat", "Montserrat-ExtraBold.ttf", 800, "normal"),
    ("Montserrat", "Montserrat-Black.ttf", 900, "normal"),
    ("Manrope", "Manrope-VariableFont_wght.ttf", "200 800", "normal"),
    ("Playfair Display", "playfair-display.regular.ttf", 400, "normal"),
    ("Playfair Display", "playfair-display.bold.ttf", 700, "normal"),
    ("Playfair Display", "playfair-display.italic.ttf", 400, "italic"),
    ("Libre Baskerville", "LibreBaskerville-Bold.ttf", 700, "normal"),
    ("Libre Baskerville", "LibreBaskerville-Italic.ttf", 400, "italic"),
]


def _font_css():
    out = []
    for fam, arq, peso, estilo in _FACES:
        p = FONTES / arq
        if p.exists():
            out.append(f"@font-face{{font-family:'{fam}';src:url('{p.as_uri()}');font-weight:{peso};font-style:{estilo};}}")
    return "\n".join(out)


# Fraunces (estilo perguntas) vem do Google Fonts; se não carregar, cai na Libre Baskerville.
GOOGLE = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,600;0,9..144,700;0,9..144,800;0,9..144,900;1,9..144,600;1,9..144,700&display=block">'

# ───────────────────────────── texto ─────────────────────────────

def md(txt):
    if txt is None:
        return ""
    s = html.escape(str(txt))
    s = re.sub(r"\*\*(.+?)\*\*", r'<b class="d">\1</b>', s, flags=re.S)
    s = re.sub(r"==(.+?)==", r'<b class="d2">\1</b>', s, flags=re.S)
    s = re.sub(r"(?<![\w/])_(.+?)_(?![\w])", r"<i>\1</i>", s, flags=re.S)
    return s.replace("\n", "<br>")


def foto_uri(nome):
    if not nome:
        return ""
    p = achar_foto(nome)
    if p is None:
        onde = str(nome) if Path(nome).is_absolute() else " nem em ".join(str(x) for x in PASTAS_FOTOS)
        raise FileNotFoundError(f"foto não encontrada: '{nome}' (procurei em {onde}). "
                                f"Ponha a foto em {PASTAS_FOTOS[0]} ou tire o campo \"foto\" do roteiro.")
    mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


# ───────────────────────────── ícones em traço (estilo ilustrado) ─────────────────────────────
ICONES = {
    "megafone": '<path d="M40 95 L40 125 L62 125 L120 155 L120 65 L62 95 Z"/><path d="M62 125 L72 165 L88 165 L80 128"/><path d="M140 85 q18 25 0 50"/><path d="M155 70 l18 -14 M158 110 h22 M155 150 l18 14"/>',
    "lupa": '<circle cx="85" cy="85" r="48"/><path d="M120 120 L165 165"/><path d="M60 75 h50 M60 92 h40"/><rect x="20" y="120" width="60" height="62" rx="4"/><path d="M32 140 h36 M32 156 h28"/>',
    "folha": '<path d="M40 160 C40 80 110 40 170 40 C170 110 120 160 40 160 Z"/><path d="M40 160 C80 120 120 90 160 50"/><path d="M75 128 l-6 -24 M100 105 l-4 -26 M125 82 l-2 -22"/>',
    "balanca": '<path d="M100 30 V170 M60 170 h80 M40 60 h120"/><path d="M40 60 L18 120 h44 Z"/><path d="M160 60 L138 120 h44 Z"/><path d="M14 120 q26 22 52 0 M134 120 q26 22 52 0"/>',
    "espiral": '<path d="M100 100 m-8 0 a8 8 0 1 1 16 0 a16 16 0 1 1 -32 0 a26 26 0 1 1 52 0 a36 36 0 1 1 -72 0 a46 46 0 1 1 92 0"/><path d="M20 160 q40 -20 80 0 t80 0"/>',
    "ondas": '<ellipse cx="100" cy="110" rx="80" ry="26"/><ellipse cx="100" cy="110" rx="52" ry="16"/><ellipse cx="100" cy="110" rx="24" ry="7"/>',
    "coracao": '<path d="M100 165 C40 120 25 90 40 65 C55 40 90 45 100 72 C110 45 145 40 160 65 C175 90 160 120 100 165 Z"/><path d="M60 75 q10 -10 22 -6"/>',
    "cerebro": '<path d="M100 40 C70 30 45 50 50 75 C30 85 32 115 52 122 C50 145 75 160 100 150 C125 160 150 145 148 122 C168 115 170 85 150 75 C155 50 130 30 100 40 Z"/><path d="M100 40 V150 M75 70 q15 10 0 25 M125 70 q-15 10 0 25 M70 115 q15 -5 25 8 M130 115 q-15 -5 -25 8"/>',
    "livro": '<path d="M100 55 C80 40 45 40 25 48 V160 C45 152 80 152 100 167 C120 152 155 152 175 160 V48 C155 40 120 40 100 55 Z"/><path d="M100 55 V167"/>',
    "relogio": '<circle cx="100" cy="100" r="62"/><path d="M100 60 V100 L128 116"/>',
    "casa": '<path d="M30 100 L100 40 L170 100"/><path d="M50 85 V165 H150 V85"/><path d="M88 165 V125 H112 V165"/>',
    "mao": '<path d="M70 170 V95 q0 -14 12 -14 q12 0 12 14 V60 q0 -14 12 -14 q12 0 12 14 V95 q0 -12 12 -12 q12 0 12 12 v15 q0 -10 10 -10 q10 0 10 12 v30 q0 40 -40 58 Z"/>',
    "rabisco": '<path d="M30 150 C60 60 90 170 110 100 C125 50 150 80 140 120 C130 160 95 130 120 95 C140 70 175 90 175 130"/>',
}


def icone_svg(nome, cor="#B04A18", cor2="#2C6B66"):
    corpo = ICONES.get(nome, ICONES["rabisco"])
    return (f'<svg viewBox="0 0 200 200" fill="none" stroke="{cor}" stroke-width="4.5" stroke-linecap="round" '
            f'stroke-linejoin="round">{corpo}<path d="M10 190 q50 -18 100 -4 t80 -6" stroke="{cor2}" stroke-width="3.5"/></svg>')


SETA_DIREITA = '<svg viewBox="0 0 40 16" width="34" height="14" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M2 8 H36 M29 2 L37 8 L29 14"/></svg>'
MAO_ARRASTE = ('<svg viewBox="0 0 64 64" width="60" height="60" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">'
               '<rect x="4" y="8" width="38" height="22" rx="11"/><path d="M14 19 H32 M27 14 L32 19 L27 24"/>'
               '<path d="M30 60 L22 46 q-3 -6 3 -8 q4 -1 7 4 L34 44 V26 q0 -5 5 -5 q5 0 5 5 V38 q0 -4 4.5 -4 q4.5 0 4.5 4 v2 q0 -3.5 4 -3.5 q4 0 4 4 V50 q0 6 -4 10"/></svg>')
SELO = '<svg viewBox="0 0 24 24" width="22" height="22"><circle cx="12" cy="12" r="11" fill="#3897F0"/><path d="M7 12.5 l3.2 3.2 L17 9" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round"/></svg>'

# ───────────────────────────── blocos ─────────────────────────────

APELIDOS = {"par": "paragrafo", "p": "paragrafo", "h1": "titulo", "sub": "subtitulo", "num": "numerada", "hr": "linha"}


def bloco(b, estilo):
    t = APELIDOS.get(b.get("t"), b.get("t"))
    if t == "titulo":
        return f'<h1 class="titulo">{md(b["txt"])}</h1>'
    if t == "subtitulo":
        return f'<p class="subtitulo">{md(b["txt"])}</p>'
    if t == "paragrafo":
        return f'<p class="par">{md(b["txt"])}</p>'
    if t == "frases":
        return '<div class="frases">' + "".join(f'<p>{md(x)}</p>' for x in b["itens"]) + "</div>"
    if t == "lista":
        itens = []
        for x in b["itens"]:
            if isinstance(x, dict):
                itens.append(f'<li><b class="li-t">{md(x.get("titulo"))}</b><span class="li-d">{md(x.get("txt"))}</span></li>')
            else:
                itens.append(f"<li>{md(x)}</li>")
        cls = "lista lista-t" if any(isinstance(x, dict) for x in b["itens"]) else "lista"
        return f'<ul class="{cls}">' + "".join(itens) + "</ul>"
    if t == "numerada":
        return '<ol class="numerada">' + "".join(
            f'<li><span class="n">{i}</span><span class="nt">{md(x)}</span></li>' for i, x in enumerate(b["itens"], 1)) + "</ol>"
    if t == "destaque":
        cor = " d-2" if b.get("cor") == 2 else ""
        tam = " d-grande" if b.get("grande") else ""
        return f'<p class="destaque{cor}{tam}">{md(b["txt"])}</p>'
    if t == "caixa":
        tit = f'<div class="caixa-t">{md(b.get("titulo"))}</div>' if b.get("titulo") else ""
        return f'<div class="caixa">{tit}<p>{md(b.get("txt"))}</p></div>'
    if t == "cards":
        return '<div class="cards">' + "".join(
            f'<div class="card"><b class="card-t">{md(c.get("titulo"))}</b> <span>{md(c.get("txt"))}</span></div>' for c in b["itens"]) + "</div>"
    if t == "faixa":
        return f'<div class="faixa">{md(b["txt"])}</div>'
    if t == "estatistica":
        barras = "".join(
            f'<div class="barra"><div class="barra-r">{md(x["rotulo"])}</div><div class="barra-trilho"><div class="barra-v" style="width:{float(x["valor"])}%"></div></div></div>'
            for x in b.get("barras", []))
        sub = f'<div class="est-sub">{md(b.get("sobre"))}</div>' if b.get("sobre") else ""
        fonte = f'<div class="est-fonte">{md(b.get("fonte"))}</div>' if b.get("fonte") else ""
        return f'<div class="est">{sub}<div class="est-v">{md(b["valor"])}</div><p class="est-l">{md(b.get("legenda"))}</p>{barras}{fonte}</div>'
    if t == "citacao":
        return f'<p class="citacao">{md(b["txt"])}</p>'
    if t == "imagem":
        return f'<div class="imagem"><img src="{foto_uri(b["src"])}"></div>'
    if t == "icone":
        return f'<div class="icone">{icone_svg(b.get("nome", "rabisco"))}</div>'
    if t == "espaco":
        return f'<div style="height:{int(b.get("px", 40))}px"></div>'
    if t == "linha":
        return '<hr class="linha">'
    raise ValueError(f"bloco desconhecido: {t}")


def blocos(s, estilo):
    return "".join(bloco(b, estilo) for b in s.get("blocos", []) if b.get("t") != "icone")


def icones(s):
    return "".join(bloco(b, None) for b in s.get("blocos", []) if b.get("t") == "icone")


# ───────────────────────────── CSS ─────────────────────────────
BASE_CSS = """
*{margin:0;padding:0;box-sizing:border-box}
html,body{width:1080px;height:1350px;overflow:hidden;-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
.slide{width:1080px;height:1350px;position:relative;overflow:hidden}
.conteudo{position:absolute;display:flex;flex-direction:column;font-size:calc(var(--k,1) * 1px)}
.conteudo > *{flex:0 0 auto}
b.d,b.d2{font-weight:inherit}
.imagem img{width:100%;height:100%;object-fit:cover;display:block}
"""

CSS = {}

# 1) MANIFESTO — creme dourado com luz desfocada, serifa elegante grande
CSS["manifesto"] = """
.slide{background:
  radial-gradient(circle at 12% 8%, rgba(255,255,255,.95) 0, rgba(255,255,255,0) 22%),
  radial-gradient(circle at 92% 14%, rgba(222,184,128,.55) 0, rgba(222,184,128,0) 20%),
  radial-gradient(circle at 78% 92%, rgba(214,170,110,.45) 0, rgba(214,170,110,0) 26%),
  radial-gradient(circle at 6% 70%, rgba(255,250,238,.9) 0, rgba(255,250,238,0) 24%),
  radial-gradient(circle at 55% 45%, rgba(255,252,244,.8) 0, rgba(255,252,244,0) 45%),
  linear-gradient(160deg,#FFFAEE 0%,#FBEBCB 58%,#FDF3E0 100%);
  color:#1A0B05;font-family:'Playfair Display',serif}
.bokeh{position:absolute;inset:-60px;filter:blur(18px);opacity:.8}
.bokeh i{position:absolute;border-radius:50%;background:radial-gradient(circle,rgba(255,255,255,.95),rgba(255,245,225,.25) 70%)}
.bokeh i:nth-child(2n){background:radial-gradient(circle,rgba(236,196,128,.55),rgba(236,196,128,0) 72%)}
.conteudo{left:72px;right:66px;top:130px;bottom:200px;justify-content:flex-start;gap:calc(var(--k)*34px)}
.titulo{font-weight:400;font-size:calc(var(--k)*96px);line-height:1.02;letter-spacing:-1.5px}
.titulo b.d,.frases b.d,.par b.d,.destaque b.d{color:#C2620C;font-weight:700}
.par{font-size:calc(var(--k)*52px);line-height:1.12;letter-spacing:-.6px}
.subtitulo{font-size:calc(var(--k)*40px);line-height:1.2}
.frases p{font-size:calc(var(--k)*62px);line-height:1.08;letter-spacing:-.8px;padding:calc(var(--k)*30px) 0;border-top:2px solid rgba(160,120,70,.28)}
.frases p:first-child{border-top:0;padding-top:0}
.destaque{font-size:calc(var(--k)*76px);line-height:1.04;letter-spacing:-1px;padding-top:calc(var(--k)*26px);border-top:2px solid rgba(160,120,70,.28)}
.destaque b.d,.destaque{font-weight:700}
.destaque{color:#1A0B05}
.d-grande{font-size:calc(var(--k)*120px);color:#C2620C}
.conteudo > .destaque:first-child{border-top:0;padding-top:0}
.fechamento .conteudo{justify-content:center}
.linha{border:0;border-top:3px solid rgba(160,120,70,.45);width:220px}
.lista{list-style:none}.lista li{font-size:calc(var(--k)*50px);line-height:1.12;padding:calc(var(--k)*20px) 0;border-top:2px solid rgba(160,120,70,.28)}
.lista li:first-child{border-top:0}
.assin{position:absolute;left:72px;bottom:70px;font-family:'Playfair Display',serif}
.assin .n{font-weight:700;font-size:30px;letter-spacing:-.3px}
.assin .a{font-family:'Montserrat';font-weight:600;font-size:15px;letter-spacing:4px;color:#8B7355;margin-top:6px}
/* capa */
.capa .foto{position:absolute;inset:0;background-size:cover;background-position:70% center}
.capa .foto:after{content:'';position:absolute;inset:0;background:linear-gradient(90deg,#FCF2DE 0%,rgba(252,242,222,.92) 30%,rgba(252,242,222,.35) 52%,rgba(252,242,222,0) 70%)}
.capa .conteudo{right:42%;top:120px;bottom:200px;justify-content:center}
.capa .titulo{font-size:calc(var(--k)*112px)}
"""

# 2) EDITORIAL — papel creme, Garamond vinho, trilha no topo e paginação
CSS["editorial"] = """
.slide{background:linear-gradient(180deg,#F7EBDD 0%,#F4E7D8 100%);color:#3C2418;font-family:'EB Garamond',serif}
.trilha{position:absolute;left:70px;right:70px;top:58px;padding-bottom:18px;border-bottom:2px solid #C9A48A;
  font-family:'Montserrat';font-weight:600;font-size:17px;letter-spacing:1.6px;color:#8E4A2C;text-transform:uppercase}
.trilha span{color:#5A2A22}
.rodape{position:absolute;left:70px;right:70px;bottom:52px;padding-top:18px;border-top:2px solid #C9A48A;display:flex;justify-content:space-between;align-items:center;
  font-family:'Montserrat';font-weight:600;font-size:19px;color:#6B4636}
.rodape .mao{color:#B07A5A;transform:scale(.6)}
.conteudo{left:72px;right:250px;top:170px;bottom:150px;gap:calc(var(--k)*30px)}
.conteudo.largo{right:72px}
.titulo{font-weight:500;font-size:calc(var(--k)*68px);line-height:1.12;color:#722532;letter-spacing:-.3px}
.titulo b.d{font-weight:600}
.subtitulo{font-weight:500;font-size:calc(var(--k)*56px);line-height:1.15;color:#722532}
.par{font-size:calc(var(--k)*35px);line-height:1.32}
.par b.d{color:#722532;font-weight:600}
.par b.d2{color:#B45A2C;font-weight:600}
.linha{border:0;border-top:3px solid #B98A6E;width:120px;margin:calc(var(--k)*12px) 0}
.destaque{font-weight:500;font-size:calc(var(--k)*52px);line-height:1.2;color:#722532}
.lista{list-style:none}
.lista li{font-size:calc(var(--k)*33px);line-height:1.3;padding:calc(var(--k)*16px) 0 calc(var(--k)*16px) 70px;position:relative}
.lista li:before{content:'';position:absolute;left:0;top:calc(var(--k)*36px);width:44px;border-top:2px solid #8E4A2C}
.cards{display:flex;flex-direction:column;border-left:6px solid #8E4A2C;background:#F1E1CF;box-shadow:6px 8px 18px rgba(80,40,20,.15)}
.card{font-size:calc(var(--k)*33px);padding:calc(var(--k)*20px) 30px;border-bottom:1.5px solid #D9BCA5}
.card:last-child{border-bottom:0}
.card-t{color:#722532;font-weight:600}
.faixa{background:#722532;color:#F7EBDD;font-size:calc(var(--k)*46px);font-weight:500;padding:calc(var(--k)*30px) 32px;box-shadow:6px 8px 14px rgba(80,40,20,.2)}
.caixa{border:2px solid #722532;padding:calc(var(--k)*26px) 32px}
.caixa-t{font-size:calc(var(--k)*40px);color:#722532;font-weight:600;margin-bottom:8px}
.caixa p{font-size:calc(var(--k)*31px);line-height:1.3}
.est-sub{font-family:'Montserrat';font-weight:700;font-size:calc(var(--k)*19px);letter-spacing:1.2px;color:#B45A2C;text-transform:uppercase;margin-bottom:calc(var(--k)*30px)}
.est-v{font-size:calc(var(--k)*170px);line-height:.95;color:#722532;font-weight:500;letter-spacing:-4px}
.est-l{font-size:calc(var(--k)*35px);line-height:1.3;margin:calc(var(--k)*12px) 0 calc(var(--k)*30px)}
.barra{margin-bottom:calc(var(--k)*24px);max-width:720px}
.barra-r{font-family:'Montserrat';font-weight:700;font-size:calc(var(--k)*17px);letter-spacing:1px;text-transform:uppercase;margin-bottom:8px}
.barra-trilho{height:14px;background:#E2CFC0;box-shadow:inset 0 1px 2px rgba(0,0,0,.12)}
.barra-v{height:100%;background:#722532}
.barra:nth-of-type(2n) .barra-v{background:#B45A2C}
.est-fonte{font-size:calc(var(--k)*19px);color:#8A6C5C;margin-top:calc(var(--k)*24px);line-height:1.35}
.citacao{font-size:calc(var(--k)*20px);color:#8A6C5C;line-height:1.35}
.imagem{position:absolute;right:70px;top:190px;width:330px;height:680px;padding:14px;background:#EFE1D2;border:1.5px solid #D2B49E;border-radius:18px;box-shadow:6px 10px 20px rgba(80,40,20,.15)}
.imagem img{border-radius:6px}
/* fechamento vinho */
.vinho{background:#722532;color:#F7EBDD}
.vinho .trilha{color:#F2DCCB;border-color:rgba(247,235,221,.45)}.vinho .trilha span{color:#F7EBDD}
.vinho .rodape{color:#F2DCCB;border-color:rgba(247,235,221,.45)}
.vinho .titulo,.vinho .destaque,.vinho .par b.d{color:#F7EBDD}
.vinho .par{color:#F2DCCB}.vinho .linha{border-color:#D8A99A}
.vinho .conteudo{right:72px;justify-content:center;gap:calc(var(--k)*54px)}
/* capa */
.capa{background:#F7EBDD}
.capa .foto{position:absolute;right:0;top:0;width:62%;height:100%;background-size:cover;background-position:center}
.capa .foto:after{content:'';position:absolute;inset:0;background:linear-gradient(90deg,#F7EBDD 0%,rgba(247,235,221,.85) 22%,rgba(247,235,221,0) 55%)}
.capa .onda{position:absolute;left:0;right:0;bottom:0;height:300px}
.capa .conteudo{left:52px;right:330px;top:140px;bottom:300px;gap:calc(var(--k)*26px)}
.capa .kicker{font-family:'Montserrat';font-weight:700;font-size:calc(var(--k)*21px);letter-spacing:.5px;color:#722532;text-transform:uppercase}
.capa .trilha{border:0;left:52px}
.capa .titulo{font-family:'Montserrat';font-weight:600;font-size:calc(var(--k)*58px);line-height:1.18;color:#3A1A14;letter-spacing:-1px}
.capa .titulo-g{font-family:'Montserrat';font-weight:800;font-size:calc(var(--k)*104px);line-height:1;color:#722532;letter-spacing:-3px}
.capa .subtitulo{font-family:'Montserrat';font-weight:500;font-size:calc(var(--k)*34px);line-height:1.3;color:#3A1A14}
"""

# 3) ILUSTRADO — aquarela pêssego, sans pesada, laranja + verde-petróleo, ícone em traço
CSS["ilustrado"] = """
.slide{background:
  radial-gradient(ellipse at 100% 0%, rgba(240,178,130,.55) 0, rgba(240,178,130,0) 38%),
  radial-gradient(ellipse at 0% 100%, rgba(240,170,120,.5) 0, rgba(240,170,120,0) 35%),
  radial-gradient(ellipse at 95% 92%, rgba(150,190,180,.35) 0, rgba(150,190,180,0) 30%),
  linear-gradient(180deg,#FBEBDD 0%,#F9E6D5 100%);
  color:#2E160A;font-family:'Manrope',sans-serif}
.papel{position:absolute;left:0;right:0;bottom:0;height:170px}
.rotulo{position:absolute;left:78px;top:64px;font-family:'Manrope';font-weight:800;font-size:25px;letter-spacing:.8px;text-transform:uppercase;color:#2E160A}
.rotulo:after{content:'';display:block;width:66px;border-top:4px solid #B04A18;margin-top:14px;border-radius:3px}
.conteudo{left:78px;right:78px;top:160px;bottom:300px;gap:calc(var(--k)*28px)}
.titulo{font-weight:800;font-size:calc(var(--k)*88px);line-height:1.02;letter-spacing:-2.5px}
.titulo b.d,.destaque b.d{color:#B04A18}
.titulo b.d2{color:#2C6B66}
.par{font-weight:500;font-size:calc(var(--k)*36px);line-height:1.3;color:#2E160A}
.par b.d{color:#B04A18;font-weight:800}.par b.d2{color:#2C6B66;font-weight:800}
.destaque{font-weight:800;font-size:calc(var(--k)*43px);line-height:1.15;color:#B04A18;letter-spacing:-.5px;
  padding-bottom:calc(var(--k)*16px);background:linear-gradient(90deg,#B04A18,#B04A18) left bottom/52% 4px no-repeat}
.destaque.d-2{color:#2C6B66;background-image:linear-gradient(90deg,#2C6B66,#2C6B66)}
.d-grande{font-size:calc(var(--k)*60px)}
.lista{list-style:none}.lista li{font-weight:500;font-size:calc(var(--k)*33px);line-height:1.28;padding:calc(var(--k)*6px) 0 calc(var(--k)*6px) 56px;position:relative}
.lista li:before{content:'';position:absolute;left:0;top:calc(var(--k)*24px);width:34px;border-top:4px solid #B04A18;border-radius:3px}
.numerada{list-style:none;display:flex;flex-direction:column;gap:calc(var(--k)*22px)}
.numerada li{display:flex;gap:30px;align-items:flex-start;position:relative}
.numerada .n{flex:0 0 54px;height:54px;border-radius:50%;background:#B04A18;color:#FBEBDD;font-weight:800;font-size:30px;display:flex;align-items:center;justify-content:center}
.numerada li:not(:last-child):after{content:'';position:absolute;left:26px;top:60px;bottom:calc(var(--k)*-20px);border-left:3px dotted #B04A18}
.numerada .nt{font-weight:500;font-size:calc(var(--k)*34px);line-height:1.25;padding-top:4px}
.caixa{background:rgba(255,255,255,.45);border:3px solid #2C6B66;border-radius:22px;padding:calc(var(--k)*26px) 34px}
.caixa-t{font-weight:800;font-size:calc(var(--k)*38px);color:#2C6B66;margin-bottom:8px}.caixa p{font-weight:500;font-size:calc(var(--k)*32px);line-height:1.3}
.icone{position:absolute;right:80px;bottom:120px;width:240px;height:240px;opacity:.95}
.conteudo.com-icone{bottom:390px}
.icone svg{width:100%;height:100%;position:relative}
.icone:before{content:'';position:absolute;inset:-30px;border-radius:50%;background:radial-gradient(circle at 40% 45%,rgba(240,180,140,.45),rgba(150,190,180,.25) 55%,rgba(0,0,0,0) 72%)}
.rodape{position:absolute;left:78px;right:78px;bottom:52px;display:flex;justify-content:space-between;align-items:center;font-family:'Manrope';font-weight:700;font-size:23px;color:#2E160A}
.rodape .pg{display:flex;gap:14px;align-items:center}
/* capa */
.capa .foto{position:absolute;left:0;right:0;bottom:0;height:62%;background-size:cover;background-position:center 30%}
.capa .foto:after{content:'';position:absolute;inset:0;background:linear-gradient(180deg,#FBEBDD 0%,rgba(251,235,221,0) 30%)}
.capa .conteudo{top:56px;bottom:54%;gap:calc(var(--k)*12px)}
.capa .kicker{font-family:'Montserrat';font-weight:900;font-size:calc(var(--k)*62px);line-height:1;color:#2E160A;letter-spacing:-1px;text-transform:uppercase}
.capa .titulo{font-family:'Montserrat';font-weight:900;font-size:calc(var(--k)*175px);line-height:.88;letter-spacing:-6px;text-transform:uppercase;
  background:linear-gradient(180deg,#3A1A0C 0%,#3A1A0C 45%,#C0581E 46%,#A8441A 100%);-webkit-background-clip:text;color:transparent}
.capa .subtitulo{font-weight:700;font-size:calc(var(--k)*40px);line-height:1.15;color:#2E160A;max-width:600px;margin-top:10px}
.capa .rodape{color:#fff;text-shadow:0 1px 6px rgba(0,0,0,.4)}
"""

# 4) PERGUNTAS — creme, pergunta numerada no topo, serifa grossa vinho + mostarda
CSS["perguntas"] = """
.slide{background:#F5EDD6;color:#8F1407;font-family:'Fraunces','Libre Baskerville',serif}
.topo{position:absolute;left:0;right:0;top:0;height:330px;border-bottom:8px solid #D08A1A;display:flex;align-items:center;padding:0 60px 0 66px}
.topo .num{font-family:'Fraunces','Libre Baskerville',serif;font-weight:700;font-size:84px;color:#D08A1A;align-self:flex-start;margin-top:70px;margin-right:30px;line-height:1}
.topo .q{font-weight:800;font-size:calc(var(--kq,1)*66px);line-height:1.22;text-transform:uppercase;letter-spacing:.5px;color:#8F1407;text-align:center;flex:1}
.topo .q b.d{color:#D08A1A}
.conteudo{left:88px;right:96px;top:420px;bottom:180px;gap:calc(var(--k)*40px)}
.conteudo.sem-topo{top:110px}
.titulo{font-weight:800;font-size:calc(var(--k)*64px);line-height:1.15;text-transform:uppercase}
.titulo b.d{color:#D08A1A}
.par{font-weight:700;font-size:calc(var(--k)*40px);line-height:1.18;letter-spacing:-.3px}
.par b.d{color:#D08A1A}
.destaque{font-weight:700;font-style:italic;font-size:calc(var(--k)*40px);line-height:1.18;color:#D08A1A;letter-spacing:-.3px}
.lista{list-style:none}.lista li{font-weight:700;font-size:calc(var(--k)*38px);line-height:1.2;padding:calc(var(--k)*10px) 0 calc(var(--k)*10px) 46px;position:relative}
.lista li:before{content:'';position:absolute;left:0;top:calc(var(--k)*28px);width:22px;height:22px;border-radius:50%;background:#D08A1A}
.caixa{border:4px solid #D08A1A;padding:calc(var(--k)*28px) 36px}
.caixa-t{font-weight:800;font-size:calc(var(--k)*42px);text-transform:uppercase;margin-bottom:10px}.caixa p{font-weight:700;font-size:calc(var(--k)*36px);line-height:1.2}
.assin{position:absolute;left:88px;bottom:62px;font-family:'Playfair Display',serif;color:#3A1A10}
.assin .n{font-weight:700;font-size:27px;display:flex;gap:10px;align-items:center}
.assin .a{font-family:'Montserrat';font-weight:600;font-size:13px;letter-spacing:2px;margin-top:4px;color:#5E3A2A}
.mao{position:absolute;right:70px;bottom:56px;color:#2A140C;transform:scale(1.25)}
/* capa e fechamento com foto */
.foto-cheia{position:absolute;inset:0;background-size:cover;background-position:center}
.foto-cheia:after{content:'';position:absolute;inset:0;background:linear-gradient(180deg,rgba(60,25,5,.15) 0%,rgba(60,25,5,0) 40%,rgba(40,15,0,.35) 100%)}
.capa .titulo-g,.fecha .titulo-g{position:absolute;left:0;right:0;top:20px;text-align:center;font-family:'Anton';font-size:calc(var(--kt,1)*250px);line-height:1;color:#fff;letter-spacing:-2px;text-transform:uppercase}
.capa .sub{position:absolute;left:30px;top:560px;width:560px;font-weight:800;font-size:76px;line-height:1.08;color:#D86A12;text-shadow:0 2px 12px rgba(0,0,0,.25)}
.capa .assin,.fecha .assin{color:#fff}.capa .assin .a,.fecha .assin .a{color:#F3E2CC}
.capa .mao,.fecha .mao{color:#fff}
.fecha .titulo-g{font-size:calc(var(--kt,1)*150px);top:80px}
.fecha .perg{position:absolute;left:80px;right:80px;top:290px;text-align:center;color:#fff;font-weight:800;font-size:46px;line-height:1.2;text-shadow:0 2px 14px rgba(0,0,0,.45)}
.fecha .perg p{margin-bottom:34px}
.fecha .foto-cheia{top:46%}
.fecha{background:#3A2416}
.fecha .foto-cheia:before{content:'';position:absolute;left:0;right:0;top:0;height:30%;background:linear-gradient(180deg,#3A2416,rgba(58,36,22,0));z-index:1}
"""

# 5) CONDENSADO — barra terracota, títulos condensados enormes, serifa no corpo
CSS["condensado"] = """
.slide{background:linear-gradient(170deg,#FAE8D4 0%,#F7DEC6 60%,#F3D2B4 100%);color:#2E1A10;font-family:'EB Garamond',serif}
.barra-v{position:absolute;left:0;top:0;width:34px;height:62%;background:#C3613A}
.num{position:absolute;left:90px;top:46px;font-family:'EB Garamond';font-weight:500;font-size:44px;color:#C3613A}
.num:after{content:'';display:block;width:210px;border-top:2.5px solid #C3613A;margin-top:4px}
.conteudo{left:90px;right:80px;top:150px;bottom:110px;gap:calc(var(--k)*26px)}
.titulo{font-family:'Oswald';font-weight:700;font-size:calc(var(--k)*96px);line-height:1.02;text-transform:uppercase;color:#3C1A0A;letter-spacing:-.5px;
  padding-bottom:calc(var(--k)*22px);border-bottom:2.5px solid #C3613A}
.titulo b.d{color:#C3613A}
.par{font-size:calc(var(--k)*37px);line-height:1.25}
.par b.d{color:#C3613A;font-weight:500}.par i{color:#5A3A2A}
.destaque{font-size:calc(var(--k)*40px);line-height:1.2;color:#C3613A;font-weight:600}
.lista{list-style:none;display:flex;flex-direction:column}
.lista li{font-size:calc(var(--k)*33px);line-height:1.2;padding:calc(var(--k)*16px) 0 calc(var(--k)*16px) 26px;border-left:6px solid #C3613A;margin-bottom:calc(var(--k)*14px);position:relative}
.lista li:after{content:'';position:absolute;left:-6px;right:20%;bottom:calc(var(--k)*-8px);border-bottom:1.5px solid rgba(195,97,58,.35)}
.lista-t .li-t{display:block;color:#C3613A;font-weight:600;font-size:calc(var(--k)*38px)}
.lista-t .li-d{display:block}
.cards{display:flex;flex-direction:column;gap:calc(var(--k)*14px)}
.card{background:rgba(232,166,128,.32);border-left:8px solid #C3613A;padding:calc(var(--k)*16px) 26px;font-size:calc(var(--k)*31px);line-height:1.22}
.card-t{color:#2E1A10;font-weight:600}
.faixa{display:inline-block;align-self:flex-start;background:#C3613A;color:#FAE8D4;font-weight:600;font-size:calc(var(--k)*36px);padding:calc(var(--k)*10px) 20px}
.caixa{border:2.5px solid #C3613A;border-radius:10px;padding:calc(var(--k)*22px) 28px;background:rgba(250,232,212,.5)}
.caixa-t{font-size:calc(var(--k)*46px);color:#C3613A;font-weight:600;margin-bottom:6px}.caixa p{font-size:calc(var(--k)*30px);line-height:1.25}
.citacao{font-style:italic;font-size:calc(var(--k)*24px);color:#5A3A2A}
.rodape{position:absolute;left:90px;bottom:40px;font-family:'EB Garamond';font-size:24px;color:#3C1A0A}
/* capa */
.capa{background:#F8EBD7}
.capa .barra-v{top:140px;height:520px}
.capa .conteudo{top:120px;bottom:660px;gap:calc(var(--k)*30px)}
.capa .titulo{font-size:calc(var(--k)*170px);line-height:.95;border:0;padding:0}
.capa .subtitulo{font-size:calc(var(--k)*40px);line-height:1.2;color:#C3613A}
.capa .foto{position:absolute;left:52px;right:52px;top:720px;height:500px;background-size:cover;background-position:center 35%}
.capa .assin{position:absolute;left:52px;bottom:52px;font-family:'Playfair Display',serif;color:#2E1A10}
.capa .assin .n{font-weight:700;font-size:26px;display:flex;gap:8px;align-items:center}.capa .assin .a{font-family:'Montserrat';font-weight:600;font-size:12px;letter-spacing:2px;margin-top:3px}
.capa .next{position:absolute;right:52px;bottom:50px;display:flex;align-items:center;gap:8px;font-family:'Oswald';font-weight:700;font-size:26px;color:#3C1A0A}
.capa .next b{background:#C3613A;color:#FAE8D4;padding:2px 30px 2px 14px;clip-path:polygon(0 0,82% 0,100% 50%,82% 100%,0 100%)}
.capa .next i{display:inline-block;width:6px;height:30px;background:#C3613A;margin-right:-2px}
"""

# 6) NOITE — azul-noite, Poppins, números amarelos, etiqueta coral (posts de serviço/avaliação)
CSS["noite"] = """
.slide{background:
  radial-gradient(ellipse at 100% 0%, rgba(84,52,190,.55) 0, rgba(84,52,190,0) 45%),
  radial-gradient(ellipse at 0% 100%, rgba(100,40,170,.45) 0, rgba(100,40,170,0) 40%),
  #0E1237;color:#fff;font-family:'Poppins',sans-serif}
.conteudo{left:80px;right:80px;top:90px;bottom:200px;gap:calc(var(--k)*30px)}
.num-g{font-weight:900;font-size:calc(var(--k)*230px);line-height:.82;color:#FFD23F;letter-spacing:-6px;margin-bottom:calc(var(--k)*10px)}
.pill{align-self:flex-start;background:#F25F6B;color:#fff;font-weight:700;font-size:calc(var(--k)*19px);letter-spacing:3px;text-transform:uppercase;padding:calc(var(--k)*8px) 22px;border-radius:40px}
.titulo{font-weight:800;font-size:calc(var(--k)*64px);line-height:1.08;letter-spacing:-1.5px}
.titulo b.d,.destaque b.d{color:#FFD23F}
.par{font-weight:400;font-size:calc(var(--k)*31px);line-height:1.45;color:#E4E4F2}
.par b.d{color:#fff;font-weight:700}
.par b.d2{background:#FFD23F;color:#0E1237;font-weight:700;padding:0 8px;border-radius:4px}
.destaque{font-weight:900;font-size:calc(var(--k)*150px);line-height:.95;color:#FFD23F;letter-spacing:-5px}
.lista{list-style:none}.lista li{font-size:calc(var(--k)*30px);line-height:1.45;color:#E4E4F2;padding:calc(var(--k)*8px) 0 calc(var(--k)*8px) 36px;position:relative}
.lista li:before{content:'';position:absolute;left:4px;top:calc(var(--k)*24px);width:11px;height:11px;border-radius:50%;background:#FFD23F}
.lista li b.d{color:#fff;font-weight:700}
.caixa{background:rgba(255,255,255,.07);border-left:5px solid #FFD23F;border-radius:6px 16px 16px 6px;padding:calc(var(--k)*26px) 32px}
.caixa-t{font-weight:700;font-size:calc(var(--k)*30px);margin-bottom:6px}.caixa p{font-size:calc(var(--k)*27px);line-height:1.45;color:#E4E4F2}
.cards{display:flex;gap:28px}
.card{flex:1;background:#fff;color:#1A1A2E;border-radius:22px;padding:calc(var(--k)*30px) 30px;font-size:calc(var(--k)*27px);line-height:1.4}
.card:nth-child(2){background:#FFD23F}
.card-t{display:block;color:#4B2BD6;font-weight:700;margin-bottom:12px}.card:nth-child(2) .card-t{color:#1A1A2E}
.numerada{list-style:none;display:flex;flex-direction:column;gap:calc(var(--k)*20px)}
.numerada li{display:flex;gap:26px;align-items:flex-start}
.numerada .n{flex:0 0 60px;height:60px;border-radius:50%;background:#FFD23F;color:#0E1237;font-weight:800;font-size:30px;display:flex;align-items:center;justify-content:center}
.numerada .nt{font-size:calc(var(--k)*30px);line-height:1.4;color:#E4E4F2;padding-top:8px}
.imagem{height:calc(var(--k)*480px);border-radius:26px;overflow:hidden;box-shadow:0 20px 50px rgba(0,0,0,.35)}
.rodape{position:absolute;left:80px;right:80px;bottom:56px;display:flex;justify-content:space-between;align-items:flex-end}
.rodape .a{font-weight:700;font-size:21px}.rodape .c{font-weight:400;font-size:18px;color:#B8B8D0;margin-top:2px}
.rodape .pg{font-weight:700;font-size:21px;display:flex;gap:8px;align-items:center}.rodape .pg svg{color:#FFD23F}
/* capa */
.capa .foto{position:absolute;right:0;top:0;width:58%;height:100%;background-size:cover;background-position:center top}
.capa .foto:after{content:'';position:absolute;inset:0;background:linear-gradient(90deg,#0E1237 0%,#0E1237 8%,rgba(14,18,55,.55) 35%,rgba(14,18,55,0) 62%),linear-gradient(0deg,#0E1237 0%,rgba(14,18,55,0) 32%)}
.capa .conteudo{right:42%;top:80px;bottom:240px;justify-content:center}
.capa .titulo{font-size:calc(var(--k)*82px);line-height:1.05}
.capa .par{font-size:calc(var(--k)*34px)}
.botao{align-self:flex-start;background:#fff;color:#0E1237;font-weight:700;font-size:calc(var(--k)*26px);padding:calc(var(--k)*14px) 34px;border-radius:40px}
"""


# 7) RESPOSTAS — "Respondendo vocês": capa com foto e serifa vermelha/amarela; dentro, papel creme,
#    trilha "PERGUNTA 01 / RÓTULO", pergunta em Garamond vinho, resposta com barra vinho, dado em faixa vinho.
#    Referência: DgmsnE8Mug4 (06/12/2026).
CSS["respostas"] = """
.slide{background:#F7EDE2;color:#4A2A20;font-family:'Montserrat',sans-serif}
.trilha{position:absolute;left:62px;right:62px;top:54px;padding-bottom:26px;border-bottom:2px solid #D7A985;
  font-family:'Montserrat';font-weight:600;font-size:21px;letter-spacing:2.2px;color:#3A2418;text-transform:uppercase}
.rodape{position:absolute;left:62px;right:62px;bottom:50px;padding-top:26px;border-top:2px solid #D7A985;display:flex;justify-content:space-between;
  font-family:'Montserrat';font-weight:600;font-size:20px;color:#3A2418}
.conteudo{left:62px;right:62px;top:170px;bottom:150px;gap:calc(var(--k)*34px)}
.q{font-family:'EB Garamond',serif;font-weight:500;font-size:calc(var(--k)*70px);line-height:1.12;color:#7A2032;letter-spacing:-.3px}
.titulo{font-family:'EB Garamond',serif;font-weight:600;font-size:calc(var(--k)*100px);line-height:1.04;color:#7A2032;letter-spacing:-1px}
.titulo b.d{color:#B4602C}
.destaque{font-family:'EB Garamond',serif;font-weight:600;font-size:calc(var(--k)*62px);line-height:1.14;color:#5C1724;
  border-left:7px solid #7A2032;padding-left:calc(var(--k)*30px)}
.par{font-weight:500;font-size:calc(var(--k)*40px);line-height:1.42;color:#4A2A20}
.par b.d{color:#7A2032;font-weight:700}
.linha{border:0;border-top:3px solid #D7A985;width:120px}
.faixa{background:#7A2032;color:#FBF1E6;font-family:'EB Garamond',serif;font-weight:600;font-size:calc(var(--k)*52px);line-height:1.22;padding:calc(var(--k)*46px) 36px}
.citacao{font-family:'Montserrat';font-weight:700;font-size:calc(var(--k)*24px);letter-spacing:1.4px;color:#B4602C;text-transform:uppercase;line-height:1.4}
.lista{list-style:none;display:flex;flex-direction:column;gap:calc(var(--k)*18px)}
.lista li{font-weight:500;font-size:calc(var(--k)*40px);line-height:1.38;padding-left:56px;position:relative}
.lista li:before{content:'';position:absolute;left:0;top:calc(var(--k)*28px);width:30px;border-top:2.5px solid #B4602C}
.caixa{border:2.5px solid #7A2032;padding:calc(var(--k)*26px) 32px}
.caixa-t{font-family:'EB Garamond',serif;font-weight:600;font-size:calc(var(--k)*44px);color:#7A2032;margin-bottom:8px}
.caixa p{font-weight:500;font-size:calc(var(--k)*34px);line-height:1.38}
/* fechamento vinho */
.vinho{background:#7A2032;color:#FBF1E6}
.vinho .trilha,.vinho .rodape{color:#F4DCCB;border-color:rgba(251,241,230,.4)}
.vinho .conteudo{justify-content:center;gap:calc(var(--k)*44px)}
.vinho .par{color:#F4DCCB}
.vinho .titulo,.vinho .destaque{color:#FBF1E6;border-color:#FBF1E6}
/* capa com foto */
.capa{background:#2B2A1A}
.capa .foto{position:absolute;inset:0;background-size:cover;background-position:62% center}
.capa .foto:after{content:'';position:absolute;inset:0;background:
  linear-gradient(90deg,rgba(25,22,10,.62) 0%,rgba(25,22,10,.35) 42%,rgba(25,22,10,0) 64%),
  linear-gradient(180deg,rgba(255,248,236,.9) 0%,rgba(255,248,236,.55) 16%,rgba(255,248,236,0) 28%),
  linear-gradient(0deg,rgba(20,14,8,.7) 0%,rgba(20,14,8,0) 30%)}
.capa .titulo-g{position:absolute;left:56px;right:56px;top:70px;font-family:'Fraunces','Libre Baskerville',serif;font-weight:900;
  font-size:calc(var(--kt,1)*150px);line-height:.92;color:#8F1418;text-transform:uppercase;letter-spacing:-1px}
.capa .conteudo{left:56px;right:56px;top:420px;bottom:170px;justify-content:flex-end;gap:calc(var(--k)*40px)}
.capa .c-sub{font-family:'Fraunces','Libre Baskerville',serif;font-weight:800;font-size:calc(var(--k)*66px);line-height:1.06;color:#fff;text-transform:uppercase;max-width:520px;text-shadow:0 2px 14px rgba(0,0,0,.35)}
.capa .c-dest{font-family:'Fraunces','Libre Baskerville',serif;font-weight:900;font-size:calc(var(--k)*124px);line-height:.95;padding-bottom:.14em;color:#FFD54A;text-transform:uppercase;text-shadow:0 2px 16px rgba(0,0,0,.35)}
.capa .assin{position:absolute;left:56px;bottom:52px;color:#fff}
.capa .assin .n{font-family:'Playfair Display',serif;font-weight:700;font-size:34px}
.capa .assin .a{font-family:'Montserrat';font-weight:600;font-size:16px;letter-spacing:1px;margin-top:6px;color:#F3E6D6}
.capa .pg{position:absolute;right:56px;bottom:56px;font-family:'Montserrat';font-weight:600;font-size:20px;color:#fff}
"""

# ───────────────────────────── montagem por estilo ─────────────────────────────

def _bokeh():
    pts = [(8, 14, 180), (80, 6, 240), (62, 40, 140), (90, 70, 260), (20, 88, 200), (45, 75, 120), (30, 30, 90), (70, 95, 160)]
    return '<div class="bokeh">' + "".join(
        f'<i style="left:{x}%;top:{y}%;width:{r}px;height:{r}px"></i>' for x, y, r in pts) + "</div>"


def _assin(selo=False):
    if not (NOME or ARROBA):   # sem dono: sem assinatura
        return ""
    s = SELO if selo else ""
    return f'<div class="assin"><div class="n">{NOME} {s}</div><div class="a">{ARROBA.upper()}</div></div>'


def _pg(i, n):
    return f"{i:02d}/{n:02d}"


def slide_html(estilo, s, i, n, roteiro):
    tipo = s.get("tipo", "conteudo")
    corpo = blocos(s, estilo)
    foto = foto_uri(s.get("foto")) if s.get("foto") else ""
    cls = "slide"

    if estilo == "manifesto":
        if tipo == "capa":
            cls += " capa"
            f = f'<div class="foto" style="background-image:url({foto})"></div>' if foto else ""
            corpo = corpo or f'<h1 class="titulo">{md(s.get("titulo"))}</h1>'
            return cls, f'{_bokeh()}{f}<div class="conteudo">{corpo}</div>{_assin()}'
        if tipo == "fechamento":
            cls += " fechamento"
        return cls, f'{_bokeh()}<div class="conteudo">{corpo}</div>{_assin()}'

    if estilo == "editorial":
        serie = roteiro.get("serie", "")
        trilha = f'<div class="trilha">{md(serie)} &nbsp;/&nbsp; <span>{md(s.get("rotulo", ""))}</span></div>'
        rod = f'<div class="rodape"><span>{ARROBA}</span><span class="mao">{MAO_ARRASTE}</span><span>{i:02d} / {n:02d}</span></div>'
        if tipo == "capa":
            cls += " capa"
            f = f'<div class="foto" style="background-image:url({foto})"></div>' if foto else ""
            onda = ('<svg class="onda" viewBox="0 0 1080 300" preserveAspectRatio="none"><path d="M0 120 C300 300 700 60 1080 230 L1080 300 L0 300 Z" fill="#722532"/>'
                    '<path d="M0 90 C320 260 720 30 1080 200" fill="none" stroke="#E9CDB8" stroke-width="10"/></svg>')
            trilha_capa = f'<div class="trilha">{md(serie)} &nbsp;/&nbsp; <span>{md(s.get("rotulo", ""))}</span></div>'
            txt = (f'<div class="kicker">{md(s.get("kicker"))}</div>' if s.get("kicker") else "") + \
                  f'<h1 class="titulo">{md(s.get("titulo"))}</h1>' + \
                  (f'<div class="titulo-g">{md(s.get("titulo_grande"))}</div>' if s.get("titulo_grande") else "") + \
                  (f'<p class="subtitulo">{md(s.get("subtitulo"))}</p>' if s.get("subtitulo") else "")
            rod_capa = f'<div class="rodape" style="border:0;color:#F7EBDD"><span>{ARROBA}</span><span class="mao" style="color:#F7EBDD">{MAO_ARRASTE}</span><span>01 / {n:02d}</span></div>'
            return cls, f'{f}{trilha_capa}<div class="conteudo">{txt}</div>{onda}{rod_capa}'
        if tipo == "fechamento" or s.get("fundo") == "vinho":
            cls += " vinho"
        tem_img = any(b.get("t") == "imagem" for b in s.get("blocos", []))
        larg = "" if tem_img else " largo"
        return cls, f'{trilha}<div class="conteudo{larg}">{corpo}</div>{rod}'

    if estilo == "ilustrado":
        papel = ('<svg class="papel" viewBox="0 0 1080 170" preserveAspectRatio="none">'
                 '<path d="M0 60 C120 30 220 80 360 55 C520 25 640 85 800 50 C920 25 1000 60 1080 40 L1080 170 L0 170 Z" fill="#F2C7A4" opacity=".75"/>'
                 '<path d="M0 95 C160 70 300 115 470 90 C640 65 760 112 920 85 C990 75 1040 88 1080 80 L1080 170 L0 170 Z" fill="#F7DCC4"/>'
                 '<path d="M480 120 C620 70 760 140 1000 60" fill="none" stroke="#2C6B66" stroke-width="3" opacity=".8"/></svg>')
        seta = f'<span class="pg">{_pg(i, n)} {SETA_DIREITA}</span>' if i < n else f'<span class="pg">{_pg(i, n)}</span>'
        rod = f'<div class="rodape"><span>{ARROBA}</span>{seta}</div>'
        if tipo == "capa":
            cls += " capa"
            f = f'<div class="foto" style="background-image:url({foto})"></div>' if foto else ""
            txt = (f'<div class="kicker">{md(s.get("kicker"))}</div>' if s.get("kicker") else "") + \
                  f'<h1 class="titulo">{md(s.get("titulo"))}</h1>' + \
                  (f'<p class="subtitulo">{md(s.get("subtitulo"))}</p>' if s.get("subtitulo") else "")
            return cls, f'{f}<div class="conteudo">{txt}</div><div class="rodape"><span>{ARROBA}</span></div>'
        rot = f'<div class="rotulo">{md(s.get("rotulo"))}</div>' if s.get("rotulo") else ""
        ic = icones(s)
        cc = "conteudo com-icone" if ic else "conteudo"
        return cls, f'{papel}{rot}<div class="{cc}">{corpo}</div>{ic}{rod}'

    if estilo == "perguntas":
        mao = f'<span class="mao">{MAO_ARRASTE}</span>'
        if tipo == "capa":
            cls += " capa"
            return cls, (f'<div class="foto-cheia" style="background-image:url({foto})"></div>'
                         f'<div class="titulo-g">{md(s.get("titulo"))}</div><div class="sub">{md(s.get("subtitulo"))}</div>{_assin(True)}{mao}')
        if tipo == "fechamento":
            cls += " fecha"
            perg = "".join(f"<p>{md(x)}</p>" for x in s.get("perguntas", []))
            return cls, (f'<div class="foto-cheia" style="background-image:url({foto})"></div>'
                         f'<div class="titulo-g">{md(s.get("titulo", "Agora me conta:"))}</div><div class="perg">{perg}</div>{_assin(True)}')
        topo = ""
        cont_cls = "conteudo"
        if s.get("pergunta"):
            num = f'<div class="num">{md(s.get("numero", ""))}</div>' if s.get("numero") else ""
            topo = f'<div class="topo">{num}<div class="q">{md(s["pergunta"])}</div></div>'
        else:
            cont_cls += " sem-topo"
        return cls, f'{topo}<div class="{cont_cls}">{corpo}</div>{_assin(True)}{mao}'

    if estilo == "condensado":
        if tipo == "capa":
            cls += " capa"
            f = f'<div class="foto" style="background-image:url({foto})"></div>' if foto else ""
            txt = f'<h1 class="titulo">{md(s.get("titulo"))}</h1>' + (f'<p class="subtitulo">{md(s.get("subtitulo"))}</p>' if s.get("subtitulo") else "")
            nxt = '<div class="next"><i></i><i></i><i></i><b>NEXT</b></div>'
            return cls, f'<div class="barra-v"></div><div class="conteudo">{txt}</div>{f}{_assin(True)}{nxt}'
        num = f'<div class="num">{md(s.get("numero", f"{i:02d}"))}</div>'
        return cls, f'<div class="barra-v"></div>{num}<div class="conteudo">{corpo}</div><div class="rodape">{ARROBA}</div>'

    if estilo == "noite":
        rod = (f'<div class="rodape"><div><div class="a">{ARROBA}</div><div class="c">{CRM}</div></div>'
               f'<div class="pg">{i}/{n} {SETA_DIREITA if i < n else ""}</div></div>')
        topo = ""
        if s.get("numero"):
            topo += f'<div class="num-g">{md(s["numero"])}</div>'
        if s.get("rotulo"):
            topo += f'<div class="pill">{md(s["rotulo"])}</div>'
        if tipo == "capa":
            cls += " capa"
            f = f'<div class="foto" style="background-image:url({foto})"></div>' if foto else ""
            txt = topo + f'<h1 class="titulo">{md(s.get("titulo"))}</h1>' + \
                  (f'<p class="par">{md(s.get("subtitulo"))}</p>' if s.get("subtitulo") else "") + \
                  (f'<div class="botao">{md(s.get("botao"))}</div>' if s.get("botao") else "")
            return cls, f'{f}<div class="conteudo">{txt}</div>{rod}'
        return cls, f'<div class="conteudo">{topo}{corpo}</div>{rod}'

    if estilo == "respostas":
        rod = f'<div class="rodape"><span>{ARROBA}</span><span>{i:02d} / {n:02d}</span></div>'
        if tipo == "capa":
            cls += " capa"
            f = f'<div class="foto" style="background-image:url({foto})"></div>' if foto else ""
            bruto = str(s.get("titulo") or "Respondendo vocês")
            tit = md(bruto) if "\n" in bruto else md(bruto).replace(" ", "<br>", 1)
            txt = (f'<div class="c-sub">{md(s.get("subtitulo"))}</div>'
                   f'<div class="c-dest">{md(s.get("destaque", "E as respostas."))}</div>')
            assin = f'<div class="assin"><div class="n">{NOME}</div><div class="a">{ARROBA.upper()}</div></div>' \
                if (NOME or ARROBA) else ""
            return cls, f'{f}<div class="titulo-g">{tit}</div><div class="conteudo" data-kmax="1">{txt}</div>{assin}<div class="pg">01 / {n:02d}</div>'
        if s.get("numero"):
            esq = f'Pergunta {md(s["numero"])}'
        else:
            esq = md(roteiro.get("serie", SERIE))
        trilha = f'<div class="trilha">{esq} &nbsp;/&nbsp; {md(s.get("rotulo", ""))}</div>'
        if tipo == "fechamento" or s.get("fundo") == "vinho":
            cls += " vinho"
        q = f'<h2 class="q">{md(s["pergunta"])}</h2>' if s.get("pergunta") else ""
        return cls, f'{trilha}<div class="conteudo">{q}{corpo}</div>{rod}'

    raise ValueError(f"estilo desconhecido: {estilo}")


AJUSTE_JS = """
<script>
async function ajustar(){
  await document.fonts.ready;
  const KMAX = parseFloat(getComputedStyle(document.body).getPropertyValue('--kmax')) || 1.3;
  const fit = (el, varname, min, max) => {
    if(!el) return;
    const estoura = () => el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1;
    el.style.setProperty(varname, max); if(!estoura()) return;
    let lo = min, hi = max;
    for(let i = 0; i < 16; i++){ const m = (lo + hi) / 2; el.style.setProperty(varname, m.toFixed(3)); if(estoura()) hi = m; else lo = m; }
    el.style.setProperty(varname, lo.toFixed(3));
  };
  document.querySelectorAll('.conteudo').forEach(c => fit(c, '--k', 0.45, c.dataset.kmax ? parseFloat(c.dataset.kmax) : KMAX));
  document.querySelectorAll('.topo').forEach(t => {
    const q = t.querySelector('.q'); let k = 1;
    while(t.scrollHeight > t.clientHeight + 1 && k > 0.5){ k -= 0.02; q.style.setProperty('--kq', k.toFixed(2)); }
  });
  document.querySelectorAll('.titulo-g').forEach(t => {
    let k = 1;
    while(t.scrollWidth > t.clientWidth + 1 && k > 0.3){ k -= 0.02; t.style.setProperty('--kt', k.toFixed(2)); }
  });
  document.body.setAttribute('data-pronto', '1');
}
ajustar();
</script>
"""


def pagina(estilo, s, i, n, roteiro):
    cls, corpo = slide_html(estilo, s, i, n, roteiro)
    return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">{GOOGLE if estilo in ("perguntas", "respostas") else ""}'
            f'<style>{_font_css()}{BASE_CSS}{CSS[estilo]}</style></head>'
            f'<body><div class="{cls}">{corpo}</div>{AJUSTE_JS}</body></html>')


# ───────────────────────────── render ─────────────────────────────

def _driver():
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    o = Options()
    o.add_argument("--headless=new")
    o.add_argument("--hide-scrollbars")
    o.add_argument("--force-device-scale-factor=1")
    o.add_argument("--allow-file-access-from-files")
    o.add_argument(f"--user-data-dir={tempfile.mkdtemp(prefix='carrossel_')}")
    o.add_argument(f"--window-size={W},{H}")
    d = webdriver.Chrome(options=o)
    d.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {"width": W, "height": H, "deviceScaleFactor": 1, "mobile": False})
    return d


def render(roteiro, saida, verbose=True):
    """Renderiza e devolve a lista de PNGs. render.ajustes guarda o fator de ajuste de cada slide
    (abaixo de 0,75 = texto longo demais para o slide)."""
    estilo = roteiro["estilo"]
    if estilo not in CSS:
        raise ValueError(f"estilo '{estilo}' não existe. Use: {', '.join(CSS)}")
    saida = Path(saida)
    saida.mkdir(parents=True, exist_ok=True)
    slides = roteiro["slides"]
    n = len(slides)
    tmp = Path(tempfile.mkdtemp(prefix="carrossel_html_"))
    d = _driver()
    pngs, ajustes = [], []
    try:
        for i, s in enumerate(slides, 1):
            h = tmp / f"{i:02d}.html"
            h.write_text(pagina(estilo, s, i, n, roteiro), encoding="utf-8")
            d.get(h.as_uri())
            for _ in range(100):
                if d.execute_script("return document.body.getAttribute('data-pronto')") == "1":
                    break
                time.sleep(0.1)
            time.sleep(0.2)
            shot = d.execute_cdp_cmd("Page.captureScreenshot", {"format": "png", "clip": {"x": 0, "y": 0, "width": W, "height": H, "scale": 1}})
            p = saida / f"{i:02d}.png"
            p.write_bytes(base64.b64decode(shot["data"]))
            pngs.append(p)
            k = d.execute_script("const c=document.querySelector('.conteudo');return c?getComputedStyle(c).getPropertyValue('--k'):''")
            ajustes.append(float(k) if k else None)
            aviso = "  (texto apertado: considere dividir este slide)" if k and float(k) < 0.75 else ""
            if verbose:
                print(f"[{i}/{n}] {p.name}  ajuste={k or '-'}{aviso}")
    finally:
        d.quit()
    for velho in saida.glob("*.png"):
        if velho not in pngs:
            velho.unlink()
    _previa(pngs, saida / "_previa.jpg")
    (saida / "roteiro.json").write_text(json.dumps(roteiro, ensure_ascii=False, indent=1), encoding="utf-8")
    render.ajustes = ajustes
    return pngs


def _previa(pngs, destino):
    from PIL import Image
    tw, th, cols = 432, 540, 4
    rows = (len(pngs) + cols - 1) // cols
    sh = Image.new("RGB", (cols * tw, rows * th), "white")
    for k, p in enumerate(pngs):
        im = Image.open(p).convert("RGB").resize((tw, th))
        sh.paste(im, ((k % cols) * tw, (k // cols) * th))
    sh.save(destino, quality=88)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    rot = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = sys.argv[2] if len(sys.argv) > 2 else str(Path(sys.argv[1]).with_suffix(""))
    render(rot, out)
    print("Pronto:", out)
