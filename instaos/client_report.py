"""
client_report.py — Lumio Intelligence
Generates a professional standalone HTML "Pauta Semanal" editorial dashboard
for the owner of this Lumio (dono/dono.json, fora do git).

The HTML IS the full client deliverable. Works offline, double-click to open.
No downloads, no server, no API calls.

Usage:
    from client_report import generate_client_report
    path = generate_client_report(strategy, carousel_results, "output.html", "2026-04-14")
"""

from __future__ import annotations
import json
import os
from datetime import datetime, timedelta
from typing import Optional
from html.entities import codepoint2name as _codepoint2name

import dono  # quem é o dono deste Lumio (dono/dono.json, fora do git)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _week_range(week_start: str) -> tuple[str, str]:
    """Return (DD/MM, DD/MM/YYYY) for start and end of week."""
    dt = datetime.strptime(week_start, "%Y-%m-%d")
    end = dt + timedelta(days=6)
    return dt.strftime("%d/%m"), end.strftime("%d/%m/%Y")


def _day_label(week_start: str, offset: int) -> tuple[str, str]:
    """Return ('SEG', '14/04') for day at given offset from week_start."""
    days_pt = ["SEG", "TER", "QUA", "QUI", "SEX", "SAB", "DOM"]
    dt = datetime.strptime(week_start, "%Y-%m-%d") + timedelta(days=offset)
    return days_pt[offset], dt.strftime("%d/%m")


def _esc(text: str) -> str:
    """HTML-escape a string."""
    if not text:
        return ""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def _ent(text: str) -> str:
    """HTML-escape e acentos como entidades nomeadas (Est&uacute;dio), como o HTML escrito à mão."""
    return "".join(f"&{_codepoint2name[ord(c)]};" if ord(c) > 127 and ord(c) in _codepoint2name else c
                   for c in _esc(text))


def _arroba() -> str:
    """@ do dono, já escapado para HTML."""
    return "@" + _esc(dono.arroba())


def _primeiro_nome() -> str:
    """Como o pacote chama o dono ("Ana" de "Dra. Ana"): nome curto sem Dr./Dra., primeira palavra."""
    import re as _re
    nome = _re.sub(r"^(Dra?\.|Dr\.)\s*", "", dono.get("nome_curto") or dono.get("nome") or "").strip()
    return nome.split(" ")[0] if nome else ""


def _assinatura_slide() -> str:
    """Assinatura do slide final (estilo B): dono/textos/CLIENTE_ASSINATURA_SLIDE.txt (HTML), ou nome + frase."""
    nome, frase = dono.get("nome_assinatura"), dono.get("frase_assinatura")
    neutro = ", ".join(_esc(x) for x in (nome, frase) if x)
    return dono.texto("CLIENTE_ASSINATURA_SLIDE", neutro).strip()


def _esc_nl(text: str) -> str:
    """HTML-escape + preserve line breaks."""
    return _esc(text).replace("\n", "<br>")


_ICON_PATHS = {
    "calendar": '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
    "book": '<path d="M2 4h7a3 3 0 0 1 3 3v13a2 2 0 0 0-2-2H2zM22 4h-7a3 3 0 0 0-3 3v13a2 2 0 0 1 2-2h8z"/>',
    "reel": '<rect x="6" y="2" width="12" height="20" rx="2"/><path d="M10.5 9.5v5l4-2.5z"/>',
    "carousel": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M8 4v16"/>',
    "video": '<rect x="2" y="5" width="15" height="14" rx="2"/><path d="M17 10l5-3v10l-5-3"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21c.8-4 4-6 8-6s7.2 2 8 6"/>',
    "compass": '<circle cx="12" cy="12" r="10"/><path d="M16.2 7.8l-2.1 6.3-6.3 2.1 2.1-6.3z"/>',
    "camera": '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/>',
    "type": '<path d="M4 7V4h16v3M9 20h6M12 4v16"/>',
    "message": '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    "list": '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    "file": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
    "headphones": '<path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/>',
    "folder": '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>',
    "chevron": '<path d="M6 9l6 6 6-6"/>',
    "arrow": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>',
}


def _ic(name: str, cls: str = "ic") -> str:
    """SVG line-art inline (estilo Lucide). Nunca emoji."""
    return f'<svg class="{cls}" viewBox="0 0 24 24" aria-hidden="true">{_ICON_PATHS[name]}</svg>'


def _sec_to_label(seconds: int) -> str:
    """Convert seconds to human label like '90s' or '2:30'."""
    if seconds < 60:
        return f"{seconds}s"
    m, s = divmod(seconds, 60)
    if s == 0:
        return f"{m}min"
    return f"{m}:{s:02d}"


def _estimate_timecodes(beats: list, duration_sec: int) -> list[str]:
    """Estimate timecodes for each beat given total duration."""
    n = len(beats)
    if n == 0:
        return []
    step = duration_sec / n
    result = []
    for i in range(n):
        t = int(i * step)
        m, s = divmod(t, 60)
        result.append(f"{m}:{s:02d}")
    return result


def _embed_files(html: str, root_dir: str) -> str:
    """Replace relative carrosseis/ and scripts/ hrefs with inline base64 data URIs.
    Makes the HTML fully self-contained — no external files needed.
    root_dir: folder that contains carrosseis/ and scripts/ subfolders.
    """
    import base64, re as _re

    MIME = {
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "md":   "text/plain;charset=utf-8",
    }

    def replace_href(m):
        rel  = m.group(1)               # "carrosseis/foo.pptx" or "scripts/bar.md"
        ext  = rel.rsplit(".", 1)[-1].lower()
        fname = rel.rsplit("/", 1)[-1]
        mime = MIME.get(ext)
        if not mime:
            return m.group(0)
        abs_path = os.path.join(root_dir, rel.replace("/", os.sep))
        if not os.path.exists(abs_path):
            return m.group(0)
        with open(abs_path, "rb") as _f:
            b64 = base64.b64encode(_f.read()).decode("ascii")
        return f'href="data:{mime};base64,{b64}" download="{fname}"'

    return _re.sub(r'href="((?:carrosseis|scripts)/[^"]+)"', replace_href, html)


ESTILOS_DRA = {   # carousel-dra v2 — os estilos que ela usa hoje
    "manifesto": "Manifesto — frases curtas e fortes, tom de reflexão. O estilo de melhor resultado dela.",
    "editorial": "Editorial — tom de revista, para temas com ciência e explicação.",
    "ilustrado": "Ilustrado — educativo e acolhedor, com ícones e estratégias práticas.",
    "perguntas": "Perguntas — uma pergunta por slide; fecha pedindo comentário.",
    "condensado": "Condensado — relações e vida real, com listas e cartões.",
    "respostas": "Respondendo vocês — ela responde dúvidas que chegam dos seguidores.",
    "noite": "Noite — post de serviço (avaliação, como funciona, contato).",
}


def _style_label(style: str) -> str:
    if (style or "").lower() in ESTILOS_DRA:
        return {"respostas": "Respondendo vocês"}.get(style.lower(), style.capitalize())
    style = (style or "A").upper()
    labels = {"A": "Listra", "B": "Numerado", "C": "Denso"}
    return labels.get(style, style)


def _style_criteria(style: str) -> str:
    if (style or "").lower() in ESTILOS_DRA:
        return ESTILOS_DRA[style.lower()]
    style = (style or "A").upper()
    criteria = {
        "A": "Listra — frase de impacto + explicação curta. Bom para reflexão.",
        "B": "Numerado — conteúdo em lista, passo a passo.",
        "C": "Denso — texto mais longo, para explicar com calma.",
    }
    return criteria.get(style, f"Estilo {style}")


def _slides_png(cr: dict, root_dir: str) -> list:
    """Slides prontos (PNG) de um carrossel v2, como JPEG 720px em data URI."""
    import base64, glob, io
    pasta = os.path.join(root_dir or "", (cr.get("dir") or "").replace("/", os.sep))
    if not cr.get("dir") or not os.path.isdir(pasta):
        return []
    try:
        from PIL import Image
    except ImportError:
        return []
    out = []
    for p in sorted(glob.glob(os.path.join(pasta, "[0-9][0-9].png"))):
        im = Image.open(p).convert("RGB")
        im.thumbnail((720, 900))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=82, optimize=True, progressive=True)
        out.append("data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode("ascii"))
    return out


# ---------------------------------------------------------------------------
# slide renderer — exact CSS matching carousel_multi.py PPTX output
# ---------------------------------------------------------------------------

def _render_slide_html(slide_dict: dict, style: str, idx: int, total: int, idea_dict: dict = None) -> str:
    """
    Render one carousel slide as HTML (270x338px container).
    Ignores the 'visual' field entirely.
    """
    headline = slide_dict.get("headline") or slide_dict.get("titulo") or slide_dict.get("title") or ""
    body = slide_dict.get("body") or slide_dict.get("texto") or slide_dict.get("content") or ""
    style = (style or "A").upper()
    is_cover = idx == 0
    is_last = idx == total - 1
    # For style C: intro is idx==1
    is_intro = (idx == 1)

    if style == "A":
        if is_cover:
            # CAPA: headline = big bold text, body = subtitle/keyword
            return f"""<div style="width:100%;height:100%;background:#F5E6C8;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;">
  <div style="position:absolute;left:18px;top:8%;width:3px;height:72%;background:#64381F;border-radius:2px;"></div>
  <div style="position:absolute;left:30px;top:8%;right:10px;bottom:14px;display:flex;flex-direction:column;justify-content:center;">
    <div style="font-size:8px;font-weight:700;color:#64381F;opacity:.45;letter-spacing:.12em;text-transform:uppercase;margin-bottom:10px;">CAPA</div>
    <div style="font-size:15px;font-weight:700;color:#64381F;line-height:1.35;margin-bottom:10px;">{_esc(headline)}</div>
    <div style="font-size:9.5px;color:#000;line-height:1.5;font-style:italic;">{_esc(body)}</div>
  </div>
  <div style="position:absolute;bottom:7px;left:30px;font-size:6px;color:#1B1B1B;font-style:italic;">{_arroba()}</div>
</div>"""
        elif is_last:
            # CTA
            return f"""<div style="width:100%;height:100%;background:#F5E6C8;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;">
  <div style="position:absolute;left:18px;top:8%;width:3px;height:72%;background:#64381F;border-radius:2px;"></div>
  <div style="position:absolute;left:30px;top:8%;right:10px;bottom:14px;display:flex;flex-direction:column;justify-content:center;gap:10px;">
    <div style="font-size:8px;font-weight:700;color:#64381F;opacity:.45;letter-spacing:.12em;text-transform:uppercase;">CTA</div>
    <div style="font-size:12px;color:#000;line-height:1.55;">{_esc(headline)}</div>
    <div style="font-size:13px;font-weight:700;color:#CD7F13;line-height:1.35;font-style:italic;">{_esc(body) if body else 'Salve e compartilhe!'}</div>
  </div>
  <div style="position:absolute;bottom:7px;left:30px;font-size:6px;color:#1B1B1B;font-style:italic;">{_arroba()}</div>
</div>"""
        else:
            # INTERNO: headline = citação, body = explicação
            num = f"{idx:02d}"
            return f"""<div style="width:100%;height:100%;background:#F5E6C8;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;">
  <div style="position:absolute;left:18px;top:8%;width:3px;height:72%;background:#64381F;border-radius:2px;"></div>
  <div style="position:absolute;left:30px;top:8%;right:10px;bottom:14px;display:flex;flex-direction:column;">
    <div style="font-size:8px;font-weight:700;color:#64381F;opacity:.45;letter-spacing:.12em;text-transform:uppercase;margin-bottom:8px;">{num}</div>
    <div style="font-size:12px;font-weight:700;color:#64381F;line-height:1.35;margin-bottom:9px;">{_esc(headline)}</div>
    <div style="font-size:9.5px;color:#333;line-height:1.55;overflow:hidden;display:-webkit-box;-webkit-line-clamp:9;-webkit-box-orient:vertical;">{_esc(body)}</div>
  </div>
  <div style="position:absolute;bottom:7px;left:30px;font-size:6px;color:#1B1B1B;font-style:italic;">{_arroba()}</div>
</div>"""

    elif style == "B":
        if is_cover:
            # CAPA bg #F6EDD6, gold stripe, gold title, italic brown subtitle
            return f"""<div style="width:100%;height:100%;background:#F6EDD6;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;display:flex;flex-direction:column;justify-content:center;padding:28px 22px;">
  <div style="position:absolute;left:9px;top:25%;width:3px;height:62%;background:#CD7F13;border-radius:2px;"></div>
  <div style="font-size:18px;font-weight:700;color:#CD7F13;line-height:1.25;margin-bottom:10px;padding-left:14px;">{_esc(headline)}</div>
  <div style="font-size:11px;font-style:italic;color:#64381F;line-height:1.4;padding-left:14px;">{_esc(body)}</div>
  <div style="position:absolute;bottom:7px;left:22px;font-size:6px;font-style:italic;color:#333;">{_arroba()}</div>
</div>"""
        elif is_last:
            # CTA bg #F6EDD6
            return f"""<div style="width:100%;height:100%;background:#F6EDD6;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;display:flex;flex-direction:column;justify-content:center;padding:22px 20px;align-items:flex-start;">
  <div style="font-size:13px;color:#333;line-height:1.6;margin-bottom:16px;">{_esc(headline)}</div>
  <div style="font-size:14px;font-weight:700;font-style:italic;color:#CD7F13;margin-bottom:16px;">{_esc(body) if body else 'Salva e compartilha!'}</div>
  <div style="height:3px;width:60px;background:#CD7F13;margin-bottom:8px;"></div>
  <div style="font-size:9px;font-style:italic;color:#64381F;">{_assinatura_slide()}</div>
  <div style="position:absolute;bottom:7px;left:20px;font-size:5px;font-style:italic;color:#333;">{_arroba()}</div>
</div>"""
        else:
            # NUMERADO: cream header, gold bar, big number, body with stripe
            num = f"{idx:02d}"
            return f"""<div style="width:100%;height:100%;background:#F7ECE4;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;">
  <div style="position:absolute;top:0;left:0;right:0;height:28%;background:#F6EDD6;"></div>
  <div style="position:absolute;top:28%;left:0;right:0;height:3px;background:#CD7F13;"></div>
  <div style="position:absolute;top:3%;left:10px;font-size:17px;font-weight:700;color:#CD7F13;line-height:1;">{num}</div>
  <div style="position:absolute;top:7%;left:40px;right:8px;font-size:10px;font-weight:700;color:#64381F;line-height:1.3;">{_esc(headline)}</div>
  <div style="position:absolute;left:11px;top:38%;width:2px;height:48%;background:#CD7F13;border-radius:2px;"></div>
  <div style="position:absolute;top:32%;left:40px;right:8px;bottom:14px;font-size:10px;color:#4A2E15;line-height:1.55;overflow:hidden;display:-webkit-box;-webkit-line-clamp:8;-webkit-box-orient:vertical;">{_esc(body)}</div>
  <div style="position:absolute;bottom:4px;left:40px;font-size:5px;font-style:italic;color:#64381F;">{_arroba()}</div>
</div>"""

    else:  # Style C "Denso"
        if is_cover:
            # CAPA: mixed text, gold + brown + dark, subtitle small
            parts = headline.split(":", 1) if ":" in headline else [headline, ""]
            main_text = parts[0].strip()
            sub_text = parts[1].strip() if len(parts) > 1 else body
            return f"""<div style="width:100%;height:100%;background:#F6EDD6;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;">
  <div style="position:absolute;left:7px;top:13%;width:2px;height:74%;background:#64381F;border-radius:1px;"></div>
  <div style="position:absolute;left:18px;top:12%;right:10px;bottom:12px;display:flex;flex-direction:column;justify-content:center;gap:8px;">
    <div style="font-size:16px;font-weight:700;color:#CD7F13;line-height:1.25;">{_esc(main_text)}</div>
    {f'<div style="font-size:10px;color:#64381F;font-style:italic;line-height:1.4;">{_esc(sub_text)}</div>' if sub_text else ''}
    {f'<div style="font-size:9px;color:#151413;line-height:1.5;margin-top:6px;">{_esc(body)}</div>' if not sub_text and body else ''}
  </div>
  <div style="position:absolute;bottom:4px;left:14%;font-size:5px;color:#151413;font-style:italic;">{_arroba()}</div>
</div>"""
        elif is_intro:
            # INTRO: dense body text, headline as emphasis
            return f"""<div style="width:100%;height:100%;background:#F6EDD6;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;">
  <div style="position:absolute;left:7px;top:13%;width:2px;height:74%;background:#64381F;border-radius:1px;"></div>
  <div style="position:absolute;left:18px;top:10%;right:10px;bottom:12px;display:flex;flex-direction:column;gap:8px;">
    <div style="font-size:9.5px;font-weight:700;color:#64381F;line-height:1.3;margin-bottom:4px;">{_esc(headline)}</div>
    <div style="font-size:8.5px;color:#5A4030;line-height:1.6;overflow:hidden;display:-webkit-box;-webkit-line-clamp:12;-webkit-box-orient:vertical;">{_esc(body)}</div>
  </div>
  <div style="position:absolute;bottom:4px;left:14%;font-size:5px;color:#151413;font-style:italic;">{_arroba()}</div>
</div>"""
        elif is_last:
            # CTA with BANNER style — Anton title + body + gold bar
            return f"""<div style="width:100%;height:100%;background:#F6EDD6;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;">
  <div style="position:absolute;left:7px;top:13%;width:2px;height:74%;background:#64381F;border-radius:1px;"></div>
  <div style="position:absolute;left:18px;top:8%;right:10px;bottom:12px;display:flex;flex-direction:column;gap:8px;">
    <div style="font-family:'Anton','Arial Black',sans-serif;font-size:11px;font-weight:700;color:#64381F;text-align:center;letter-spacing:.05em;margin-bottom:6px;">{_esc(headline)}</div>
    <div style="height:2px;background:#CD7F13;width:100%;margin-bottom:8px;"></div>
    <div style="font-size:9px;color:#151413;line-height:1.6;overflow:hidden;display:-webkit-box;-webkit-line-clamp:10;-webkit-box-orient:vertical;">{_esc(body)}</div>
  </div>
  <div style="position:absolute;bottom:4px;left:14%;font-size:5px;color:#151413;font-style:italic;">{_arroba()}</div>
</div>"""
        else:
            # BANNER: Anton title at top, dense body mixed colors
            return f"""<div style="width:100%;height:100%;background:#F6EDD6;position:relative;overflow:hidden;font-family:Fraunces,Georgia,serif;">
  <div style="position:absolute;left:7px;top:13%;width:2px;height:74%;background:#64381F;border-radius:1px;"></div>
  <div style="position:absolute;left:18px;top:8%;right:10px;bottom:12px;display:flex;flex-direction:column;gap:6px;">
    <div style="font-family:'Anton','Arial Black',sans-serif;font-size:10px;font-weight:700;color:#64381F;text-align:center;letter-spacing:.05em;">{_esc(headline)}</div>
    <div style="height:1px;background:#CD7F13;opacity:.6;"></div>
    <div style="font-size:8.5px;color:#5A4030;line-height:1.6;overflow:hidden;display:-webkit-box;-webkit-line-clamp:12;-webkit-box-orient:vertical;">{_esc(body)}</div>
  </div>
  <div style="position:absolute;bottom:4px;left:14%;font-size:5px;color:#151413;font-style:italic;">{_arroba()}</div>
</div>"""


# ---------------------------------------------------------------------------
# main generator
# ---------------------------------------------------------------------------

def _md_inline(text: str) -> str:
    """Bold/italic inline markdown → HTML (applied AFTER html-escaping)."""
    import re as _re
    # roteiros .md trazem emoji nos títulos ("# 🎬 Reel 01"); a identidade visual não usa emoji
    text = _re.sub(r'[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]+\s?', '', text)
    text = _esc(text)
    text = _re.sub(r'\*\*\*(.*?)\*\*\*', r'<strong><em>\1</em></strong>', text)
    text = _re.sub(r'\*\*(.*?)\*\*', r'<strong>\1</strong>', text)
    text = _re.sub(r'\*(.*?)\*', r'<em>\1</em>', text)
    text = _re.sub(r'`(.*?)`', r'<code>\1</code>', text)
    return text


def _md_to_html(md_text: str) -> str:
    """Minimal markdown → HTML for script display in the HTML report."""
    import re as _re
    html_parts = []
    for line in md_text.split('\n'):
        stripped = line.rstrip()
        if stripped.startswith('#### '):
            html_parts.append(f'<h5 class="md-h4">{_md_inline(stripped[5:])}</h5>')
        elif stripped.startswith('### '):
            html_parts.append(f'<div class="md-section-hdr">{_md_inline(stripped[4:])}</div>')
        elif stripped.startswith('## '):
            html_parts.append(f'<h4 class="md-h2">{_md_inline(stripped[3:])}</h4>')
        elif stripped.startswith('# '):
            html_parts.append(f'<h3 class="md-h1">{_md_inline(stripped[2:])}</h3>')
        elif stripped.startswith('> '):
            html_parts.append(f'<div class="md-quote">{_md_inline(stripped[2:])}</div>')
        elif stripped.startswith('- ') or stripped.startswith('* '):
            html_parts.append(f'<div class="md-li">{_md_inline(stripped[2:])}</div>')
        elif _re.match(r'^\d+\.\s', stripped):
            rest = _re.sub(r'^\d+\.\s+', '', stripped)
            num  = _re.match(r'^(\d+)\.', stripped).group(1)
            html_parts.append(
                f'<div class="md-li-num"><span class="md-num">{num}.</span>'
                f'<span>{_md_inline(rest)}</span></div>'
            )
        elif stripped == '---':
            html_parts.append('<hr class="md-hr">')
        elif not stripped:
            html_parts.append('<div class="md-gap"></div>')
        elif stripped.startswith('**') and ')**' in stripped:
            # timecode block header like **(0-5s — Gancho)**
            html_parts.append(f'<div class="md-timecode">{_md_inline(stripped)}</div>')
        else:
            html_parts.append(f'<div class="md-p">{_md_inline(stripped)}</div>')
    return '\n'.join(html_parts)


def generate_client_report(
    strategy: dict,
    carousel_results: list,
    output_path: str,
    week_start: Optional[str] = None,
    drive_folder_url: Optional[str] = None,
    scripts_dir: Optional[str] = None,
    embed: bool = False,
) -> str:
    """
    Generate a standalone HTML editorial dashboard for the owner (dono/dono.json).

    Args:
        strategy:          Full strategy JSON (with ideas, meta, video_grande).
        carousel_results:  List of {style, slides:[{headline,body}], file, title}.
        output_path:       Where to save the HTML file.
        week_start:        "YYYY-MM-DD". If None, uses today.
        drive_folder_url:  Drive backup folder URL (shown in footer). None = dono/textos/CLIENTE_DRIVE_URL.txt
                           ("" = sem link).
        scripts_dir:       Path to scripts/ folder with reel_NN_slug.md files.

    Returns:
        output_path
    """
    import re as _re
    if drive_folder_url is None:
        drive_folder_url = dono.texto("CLIENTE_DRIVE_URL", "").strip()
    if week_start is None:
        week_start = datetime.today().strftime("%Y-%m-%d")
    if isinstance(carousel_results, dict):           # carousels.json vem como {"jobs": [...]}
        carousel_results = carousel_results.get("jobs", [])
    carousel_results = [c for c in (carousel_results or []) if isinstance(c, dict)]
    # pasta da semana (contém carrosseis/ e scripts/)
    week_root = os.path.dirname(os.path.abspath(output_path))
    if scripts_dir and os.path.isdir(scripts_dir):
        week_root = os.path.dirname(os.path.abspath(scripts_dir))
    for c in carousel_results:
        if c.get("formato") == "png":
            c["_imgs"] = _slides_png(c, week_root)

    week_s, week_e = _week_range(week_start)
    ideas = strategy.get("ideas", [])
    video_grande = strategy.get("video_grande", None)
    meta = strategy.get("meta", {})

    padded_ideas = (list(ideas) + [None] * max(0, 7 - len(ideas)))[:7]
    day_labels = [_day_label(week_start, i) for i in range(7)]
    generated_at = datetime.now().strftime("%d/%m/%Y %H:%M")

    # ── Load real .md scripts if scripts_dir provided ──
    scripts_content: dict = {}   # key: 0-based idea index; 'vg' for video_grande
    if scripts_dir:
        import glob as _glob
        for md_path in sorted(_glob.glob(os.path.join(scripts_dir, "reel_*.md"))):
            fname = os.path.basename(md_path)
            m = _re.match(r'reel_(\d+)_', fname)
            if m:
                idx = int(m.group(1)) - 1
                try:
                    with open(md_path, "r", encoding="utf-8") as _f:
                        scripts_content[idx] = _f.read()
                    scripts_content[f"file_{idx}"] = fname
                except Exception:
                    pass
        for md_path in _glob.glob(os.path.join(scripts_dir, "video_grande_*.md")):
            try:
                with open(md_path, "r", encoding="utf-8") as _f:
                    scripts_content["vg"] = _f.read()
                scripts_content["vg_file"] = os.path.basename(md_path)
            except Exception:
                pass

    html = _build_html(
        ideas=padded_ideas,
        carousels=carousel_results,
        video_grande=video_grande,
        meta=meta,
        day_labels=day_labels,
        week_s=week_s,
        week_e=week_e,
        generated_at=generated_at,
        drive_folder_url=drive_folder_url,
        scripts_content=scripts_content,
    )

    # ── Embed external files as base64 data URIs (--embed flag) ──
    if embed:
        # carrosseis/ e scripts/ moram na pasta da semana (pai de scripts_dir);
        # permite gerar o HTML em outra pasta sem perder o embed.
        root_dir = os.path.dirname(os.path.abspath(output_path))
        if scripts_dir and os.path.isdir(scripts_dir):
            root_dir = os.path.dirname(os.path.abspath(scripts_dir))
        html = _embed_files(html, root_dir)
        # editor de carrossel dentro do pacote: o dono edita e baixa os PNGs em alta sem o Lumio
        if any(c.get("formato") == "png" for c in carousel_results):
            try:
                import editor_carrossel as _edc
                html = _edc.embutir_no_pacote(html, week_root)
            except Exception as e:
                print(f"[pacote] editor de carrossel não entrou: {e}")

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    return output_path


# ---------------------------------------------------------------------------
# HTML builder — all sections assembled here
# ---------------------------------------------------------------------------

def _build_html(
    ideas, carousels, video_grande, meta,
    day_labels, week_s, week_e, generated_at, drive_folder_url="",
    scripts_content=None,
):
    n_carousels = len(carousels)
    n_reels = sum(1 for i in ideas if i and (i.get("reel") or i.get("hook")))
    has_vg = bool(video_grande)

    # ============================================================ SECTION: CALENDAR
    cal_html = _build_calendar(ideas, day_labels, video_grande)

    # ============================================================ SECTION: NARRATIVE ARC
    narrative_html = _build_narrative(ideas, video_grande)

    # ============================================================ SECTION: REELS
    reels_html = _build_reels(ideas, scripts_content=scripts_content or {})

    # ============================================================ SECTION: CAROUSELS
    carousels_html = _build_carousels(ideas, carousels)

    # ============================================================ SECTION: VIDEO GRANDE
    vg_html = _build_video_grande(
        video_grande,
        vg_md=scripts_content.get("vg") if scripts_content else None,
        vg_file=scripts_content.get("vg_file") if scripts_content else None,
    ) if has_vg else ""

    # ============================================================ NAV
    vg_nav = (
        '<button class="nav-tab" data-target="sec-video" onclick="navTo(\'sec-video\')">'
        + _ic("video") + 'V&iacute;deo grande</button>'
    ) if has_vg else ""

    vg_stat = (
        "<div class='pill'><span class='pill-val'>1</span><span class='pill-lbl'>v&iacute;deo grande</span></div>"
    ) if has_vg else ""

    ic_cal, ic_book, ic_reel, ic_car, ic_folder = (
        _ic("calendar"), _ic("book"), _ic("reel"), _ic("carousel"), _ic("folder")
    )

    # ============================================================ CSS
    css = _get_css()

    # ============================================================ JS
    js = _get_js()

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1.0">
  <title>Pauta Semanal &bull; {_arroba()} &bull; {_esc(week_s)}&ndash;{_esc(week_e)}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600;9..144,800;9..144,900&family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;0,6..72,600;1,6..72,400&family=Courier+Prime:wght@400;700&display=swap" rel="stylesheet">
  <style>{css}</style>
</head>
<body>

<!-- ═══════════ HEADER ═══════════ -->
<header class="hdr">
  <div class="wrap hdr-inner">
    <div class="eyebrow">Sua semana &middot; {_arroba()}</div>
    <h1 class="hdr-title">Semana de {_esc(week_s)} a {_esc(week_e)}</h1>
    <p class="hdr-sub">{_ent(_primeiro_nome()) + ", a" if _primeiro_nome() else "A"}qui est&aacute; tudo o que ficou pronto para esta semana. Este arquivo &eacute; seu: funciona sem internet e nada some daqui.</p>
    <div class="hdr-pills">
      <div class="pill"><span class="pill-val">{n_reels}</span><span class="pill-lbl">roteiros de reels</span></div>
      <div class="pill"><span class="pill-val">{n_carousels}</span><span class="pill-lbl">carross&eacute;is</span></div>
      {vg_stat}
      <div class="pill"><span class="pill-val">7</span><span class="pill-lbl">dias</span></div>
    </div>
  </div>
</header>

<!-- ═══════════ STICKY NAV ═══════════ -->
<nav class="snav" id="snav" aria-label="Se&ccedil;&otilde;es">
  <div class="wrap">
    <div class="snav-tabs">
      <button class="nav-tab active" data-target="sec-calendario" onclick="navTo('sec-calendario')">{ic_cal}Calend&aacute;rio</button>
      <button class="nav-tab" data-target="sec-narrativa" onclick="navTo('sec-narrativa')">{ic_book}Linha narrativa</button>
      <button class="nav-tab" data-target="sec-reels" onclick="navTo('sec-reels')">{ic_reel}Reels</button>
      <button class="nav-tab" data-target="sec-carrosseis" onclick="navTo('sec-carrosseis')">{ic_car}Carross&eacute;is</button>
      {vg_nav}
    </div>
  </div>
</nav>

<!-- ═══════════ MAIN ═══════════ -->
<main class="main">
<div class="wrap">

  <!-- 1 CALENDÁRIO -->
  <section class="sec scroll-sec" id="sec-calendario">
    <div class="sec-hdr">
      <div class="sec-num">1</div>
      <h2 class="sec-title">Sua semana, dia a dia</h2>
      <span class="sec-note">{_esc(week_s)} a {_esc(week_e)}</span>
    </div>
    <div class="cal-legend">
      <span><span class="cal-pip pip-orange"></span>carrossel</span>
      <span><span class="cal-pip pip-pink"></span>reel</span>
    </div>
    <div class="cal-grid">
      {cal_html}
    </div>
  </section>

  <div class="divider"></div>

  <!-- 2 LINHA NARRATIVA -->
  <section class="sec scroll-sec" id="sec-narrativa">
    <div class="sec-hdr">
      <div class="sec-num">2</div>
      <h2 class="sec-title">O fio da semana</h2>
      <span class="sec-note">como um tema leva ao outro</span>
    </div>
    {narrative_html}
  </section>

  <div class="divider"></div>

  <!-- 3 REELS -->
  <section class="sec scroll-sec" id="sec-reels">
    <div class="sec-hdr">
      <div class="sec-num">3</div>
      <h2 class="sec-title">Roteiros de reels</h2>
      <span class="sec-note">{n_reels} roteiros</span>
    </div>
    {reels_html}
  </section>

  <div class="divider"></div>

  <!-- 4 CARROSSÉIS -->
  <section class="sec scroll-sec" id="sec-carrosseis">
    <div class="sec-hdr">
      <div class="sec-num">4</div>
      <h2 class="sec-title">Carross&eacute;is</h2>
      <span class="sec-note">{n_carousels} {'prontos para postar' if any(c.get('formato') == 'png' for c in carousels) else 'prontos para abrir no Canva'}</span>
    </div>
    {carousels_html}
  </section>

  {'<div class="divider"></div>' if has_vg else ''}

  <!-- 5 VÍDEO GRANDE -->
  {vg_html}


</div>
</main>

<!-- ═══════════ FOOTER ═══════════ -->
<footer class="footer">
  <div class="wrap">
    <div class="footer-txt">Preparado pelo <strong>Lumio</strong> &middot; {_ent(dono.get("estudio", "Lumio"))} &middot; {_esc(generated_at)}</div>
    {'<div class="footer-drive"><a href="' + _esc(drive_folder_url) + '" target="_blank" rel="noopener">' + ic_folder + 'C&oacute;pia de tudo no Google Drive</a></div>' if drive_folder_url else ''}
  </div>
</footer>

<script>{js}</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Section builders
# ---------------------------------------------------------------------------

def _build_calendar(ideas, day_labels, video_grande):
    html = ""
    for i, (day_name, day_date) in enumerate(day_labels):
        idea = ideas[i] if i < len(ideas) else None
        is_sunday = i == 6
        is_empty = idea is None

        # extract fields from idea
        carousel_title = ""
        reel_hook = ""
        reel_dur = ""
        if idea:
            carousel_title = (
                idea.get("titulo_carrossel") or idea.get("title") or
                idea.get("titulo") or ""
            )
            reel = idea.get("reel") or {}
            if isinstance(reel, dict):
                reel_hook = (
                    reel.get("gancho") or reel.get("hook") or
                    idea.get("hook") or ""
                )
                dur_sec = reel.get("duration_sec") or reel.get("duracao_sec") or 0
                dur_lbl = reel.get("duration_label") or reel.get("duracao") or ""
                if dur_sec:
                    reel_dur = _sec_to_label(int(dur_sec))
                elif dur_lbl:
                    # extract number from "curto (30-60s)" etc.
                    import re
                    m = re.search(r'(\d+)s', dur_lbl)
                    reel_dur = m.group(0) if m else dur_lbl[:8]
            elif isinstance(reel, str):
                reel_hook = reel

        empty_cls = " cal-empty" if is_empty else ""
        scroll_to = f"carousel-{i}" if (not is_empty and carousel_title) else "sec-reels"

        pieces = []
        if carousel_title:
            short_title = carousel_title[:45] + ("…" if len(carousel_title) > 45 else "")
            pieces.append(
                f'<div class="cal-row cal-carousel">'
                f'<span class="cal-pip pip-orange"></span>'
                f'<span class="cal-rowtext">{_esc(short_title)}</span>'
                f'</div>'
            )
        if reel_hook:
            short_hook = reel_hook[:40] + ("…" if len(reel_hook) > 40 else "")
            dur_badge = f'<span class="cal-dur">{_esc(reel_dur)}</span>' if reel_dur else ""
            pieces.append(
                f'<div class="cal-row cal-reel">'
                f'<span class="cal-pip pip-pink"></span>'
                f'<span class="cal-rowtext">{_esc(short_hook)}</span>'
                f'{dur_badge}'
                f'</div>'
            )
        if is_empty:
            pieces.append('<div class="cal-empty-txt">Em breve</div>')
        if is_sunday and video_grande:
            pieces.append('<div class="cal-vg-badge">' + _ic("video") + 'V&iacute;deo grande</div>')

        html += f"""<a href="#{_esc(scroll_to)}" class="cal-day{empty_cls}">
  <div class="cal-day-name">{day_name}</div>
  <div class="cal-date">{day_date}</div>
  {''.join(pieces)}
</a>
"""
    return html


def _build_narrative(ideas, video_grande):
    steps = []
    real_ideas = [i for i in ideas if i]
    for idx, idea in enumerate(real_ideas):
        title = idea.get("title") or idea.get("titulo_carrossel") or f"Ideia {idx+1}"
        angle = idea.get("angle") or idea.get("angulo") or ""
        target = idea.get("target") or idea.get("publico") or ""
        steps.append((title, angle, target))

    if not steps:
        return '<div class="card card-empty">Nenhuma ideia disponível.</div>'

    steps_html = ""
    for i, (title, angle, target) in enumerate(steps):
        connector = ('<div class="arc-arrow">' + _ic("arrow") + '</div>') if i < len(steps) - 1 else ""
        steps_html += f"""<div class="arc-step">
  <div class="arc-step-num">{i+1:02d}</div>
  <div class="arc-step-body">
    <div class="arc-step-title">{_esc(title)}</div>
    {f'<div class="arc-step-angle">{_esc(angle)}</div>' if angle else ''}
    {('<div class="arc-step-target">' + _ic("user") + _esc(target) + '</div>') if target else ''}
  </div>
</div>{connector}
"""

    if video_grande:
        vg_title = video_grande.get("titulo") or video_grande.get("title") or "Vídeo Grande"
        steps_html += f"""<div class="arc-arrow">{_ic('arrow')}</div>
<div class="arc-step arc-step-vg">
  <div class="arc-step-num arc-step-num-vg">VG</div>
  <div class="arc-step-body">
    <div class="arc-step-title">{_esc(vg_title)}</div>
    <div class="arc-step-angle">Vídeo grande: o conteúdo que amarra a semana</div>
  </div>
</div>"""

    return f'<div class="arc-flow">{steps_html}</div>'


def _build_reels(ideas, scripts_content=None):
    html = ""
    reel_count = 0
    for ri, idea in enumerate(ideas):
        if idea is None:
            continue
        reel = idea.get("reel") or {}
        if isinstance(reel, str):
            reel = {"gancho": reel}

        # field extraction — supports both new (strategy_2026) and legacy key names
        title = (
            idea.get("title") or idea.get("titulo_carrossel") or
            reel.get("titulo") or reel.get("title") or f"Reel {reel_count+1:02d}"
        )
        hook = reel.get("gancho") or reel.get("hook") or idea.get("hook") or ""
        angle = idea.get("angle") or idea.get("angulo") or ""
        target = idea.get("target") or idea.get("publico") or ""
        dur_sec = reel.get("duration_sec") or reel.get("duracao_sec") or 60
        dur_lbl = reel.get("duration_label") or reel.get("duracao") or f"{dur_sec}s"
        beats = reel.get("script_beats") or reel.get("beats") or reel.get("roteiro") or []
        shots = reel.get("shots") or reel.get("planos") or []
        on_screen = reel.get("on_screen_text") or reel.get("textos_na_tela") or reel.get("textos") or []
        cta = reel.get("cta") or ""
        caption = reel.get("caption") or reel.get("legenda") or idea.get("caption_reel") or ""

        reel_count += 1
        is_first = reel_count == 1

        # timecodes
        timecodes = _estimate_timecodes(beats, int(dur_sec) if dur_sec else 60)

        # BEATS with timecodes
        beats_rows = ""
        if beats:
            for bi, beat in enumerate(beats):
                tc = timecodes[bi] if bi < len(timecodes) else ""
                beats_rows += (
                    f'<div class="beat-row">'
                    f'<span class="beat-tc">{_esc(tc)}</span>'
                    f'<span class="beat-num">{bi+1}.</span>'
                    f'<span class="beat-txt">{_esc(str(beat))}</span>'
                    f'</div>'
                )

        # SHOTS
        shots_html = ""
        if shots:
            items = "".join(f'<li>{_esc(str(s))}</li>' for s in shots)
            shots_html = (
                '<div class="reel-section-label">' + _ic("camera") + 'Como gravar (cenas)</div>'
                f'<ul class="shots-list">{items}</ul>'
            )

        # ON SCREEN TEXT
        textos_html = ""
        if on_screen:
            chips = "".join(f'<span class="text-chip">{_esc(str(t))}</span>' for t in on_screen)
            textos_html = (
                '<div class="reel-section-label">' + _ic("type") + 'Textos na tela</div>'
                f'<div class="text-chips">{chips}</div>'
            )

        cta_html = ""
        if cta:
            cta_html = (
                '<div class="reel-section-label">' + _ic("message") + 'Chamada final</div>'
                f'<div class="reel-cta">{_esc(cta)}</div>'
            )

        # meta pills
        meta_bits = []
        if angle:
            meta_bits.append('<span class="meta-bit">' + _ic("compass") + _esc(angle) + '</span>')
        if target:
            meta_bits.append('<span class="meta-bit">' + _ic("user") + _esc(target) + '</span>')
        meta_html = f'<div class="reel-meta">{"".join(meta_bits)}</div>' if meta_bits else ""

        # caption expandable
        cap_html = ""
        if caption:
            cap_id = f"rcap-{ri}"
            cap_html = (
                f'<button class="toggle-btn" onclick="toggleEl(\'{cap_id}\',this)">'
                + _ic("chevron") + '<span>Ver legenda do post</span></button>'
                f'<div class="toggle-body" id="{cap_id}">{_esc_nl(caption)}</div>'
            )

        open_attr = "open" if is_first else ""
        dur_display = _sec_to_label(int(dur_sec)) if dur_sec else dur_lbl

        # compute script filename (relative path — works when HTML is in delivery folder)
        import re as _re
        def _slug(t):
            t = t.lower()
            for a, b in [("á","a"),("à","a"),("ã","a"),("â","a"),("é","e"),("è","e"),("ê","e"),
                         ("í","i"),("ì","i"),("î","i"),("ó","o"),("ò","o"),("õ","o"),("ô","o"),
                         ("ú","u"),("ù","u"),("û","u"),("ç","c"),("'",""),("'",""),("'","")]:
                t = t.replace(a, b)
            t = _re.sub(r"[^a-z0-9\s-]", "", t)
            t = _re.sub(r"\s+", "-", t.strip())
            return t[:70]
        script_slug = _slug(title)
        script_file = (
            (scripts_content or {}).get(f"file_{ri}")
            or (scripts_content or {}).get(f"file_{reel_count - 1}")
            or f"reel_{reel_count:02d}_{script_slug}.md"
        )
        script_btn = (
            f'<a class="file-open-btn" href="scripts/{_esc(script_file)}" '
            'target="_blank" style="margin-left:auto;">' + _ic("file") + 'Abrir Script</a>'
        )

        # Full .md script content (if loaded from disk)
        full_md = (scripts_content or {}).get(ri) or (scripts_content or {}).get(reel_count - 1)
        if full_md:
            reel_body_html = (
                f'<div class="script-md">{_md_to_html(full_md)}</div>'
            )
        else:
            _gancho_part = f'<div class="reel-gancho">{_esc(hook)}</div>' if hook else ""
            _roteiro_part = ('<div class="reel-section-label">' + _ic("list") + 'Roteiro</div><div class="beats-block">' + beats_rows + '</div>') if beats_rows else ""
            reel_body_html = (
                _gancho_part
                + meta_html
                + _roteiro_part
                + shots_html + textos_html + cta_html + cap_html
            )

        html += f"""<details class="reel-card" {open_attr} id="reel-{ri}">
  <summary class="reel-summary">
    <span class="badge badge-ig">REEL {reel_count:02d}</span>
    <span class="reel-stitle">{_esc(title)}</span>
    <span class="badge badge-gold">{_esc(dur_display)}</span>
    {script_btn}
    <span class="reel-arr">{_ic('chevron')}</span>
  </summary>
  <div class="reel-body">
    {reel_body_html}
  </div>
</details>
"""
    if not html:
        html = '<div class="card-empty">Nenhum script disponível.</div>'
    return html


def _build_carousel_png(ci, cr, idea):
    """Carrossel v2: os slides prontos, em faixa, com ampliação ao clicar."""
    style = cr.get("style_used") or cr.get("style") or ""
    title = cr.get("title") or (idea.get("title") if idea else None) or f"Carrossel {ci+1}"
    imgs = cr.get("_imgs") or []
    thumbs = "".join(
        f'<button class="png-slide" type="button" onclick="abrirSlide(this)" '
        f'aria-label="Ampliar slide {si+1} de {len(imgs)}">'
        f'<img src="{src}" alt="Slide {si+1}" loading="lazy" width="720" height="900"></button>'
        for si, src in enumerate(imgs))
    if not thumbs:
        thumbs = '<div class="card-empty">Slides não encontrados na pasta da semana.</div>'
    caption = ""
    if idea:
        caption = ((idea.get("carousel") or {}).get("caption") or idea.get("caption") or idea.get("legenda") or "")
    cap_html = ""
    if caption:
        cap_id = f"ccap-{ci}"
        cap_html = (f'<button class="toggle-btn" onclick="toggleEl(\'{cap_id}\',this)">'
                    + _ic("chevron") + '<span>Legenda do post</span></button>'
                    f'<div class="toggle-body" id="{cap_id}">{_esc_nl(caption)}</div>')
    return f"""<div class="carousel-block scroll-sec" id="carousel-{ci}">
  <div class="carousel-hdr">
    <div style="flex:1;">
      <div class="carousel-badges">
        <span class="badge badge-ig">CARROSSEL {ci+1:02d}</span>
        <span class="badge badge-style">Estilo {_esc(_style_label(style))}</span>
        <span class="carousel-count">{len(imgs) or cr.get('slides') or ''} slides</span>
      </div>
      <div class="carousel-title">{_esc(title)}</div>
      <div class="carousel-criteria">{_esc(_style_criteria(style))}</div>
    </div>
  </div>
  <div class="png-strip">{thumbs}</div>
  <p class="png-nota">Clique num slide para ampliar. Os arquivos em alta (1080×1350) para postar ficam no Lumio, em Semana atual.</p>
  {cap_html}
</div>
"""


def _build_carousels(ideas, carousels):
    html = ""
    for ci, cr in enumerate(carousels):
        if cr.get("formato") == "png":
            html += _build_carousel_png(ci, cr, ideas[ci] if ci < len(ideas) else None)
            continue
        # determine style — priority: style_used > style > carousel_style_hint > round-robin
        style = (cr.get("style_used") or cr.get("style") or "").upper()
        idea = ideas[ci] if ci < len(ideas) else None
        if not style and idea:
            style = (
                (idea.get("carousel") or {}).get("carousel_style_hint") or ""
            ).upper()
        if not style:
            style = ["A", "B", "C"][ci % 3]

        title = cr.get("title") or (idea.get("title") if idea else None) or f"Carrossel {ci+1}"

        # direct PPTX file link (relative path — works when HTML is in same delivery folder)
        pptx_file = cr.get("file") or ""
        if pptx_file:
            pptx_btn = (
                f'<a class="file-open-btn" href="carrosseis/{_esc(pptx_file)}" '
                'target="_blank">' + _ic("download") + 'Abrir PPTX</a>'
            )
        else:
            pptx_btn = ""

        # get slides — cr["slides"] may be int count
        _raw_slides = cr.get("slides")
        if isinstance(_raw_slides, list):
            slides_data = _raw_slides
        else:
            slides_data = []
            if idea:
                slides_data = (idea.get("carousel") or {}).get("slides", [])

        # fallback if still empty — generate placeholder slides
        if not slides_data:
            count = _raw_slides if isinstance(_raw_slides, int) else 7
            for si in range(count):
                slides_data.append({"headline": f"Slide {si+1}", "body": ""})

        total = len(slides_data)
        n_int = _raw_slides if isinstance(_raw_slides, int) else total

        # get caption
        caption = ""
        if idea:
            caption = (
                (idea.get("carousel") or {}).get("caption") or
                idea.get("caption") or idea.get("legenda") or ""
            )

        # ── Text list of slides ─────────────────────────────────────────
        slide_rows = ""
        for si, slide in enumerate(slides_data):
            stype  = slide.get("_type") or ("capa" if si == 0 else ("cta" if si == total-1 else "slide"))
            hd     = slide.get("headline") or slide.get("title") or ""
            bd     = slide.get("body") or ""
            _tipo = {"capa": "capa", "cta": "final", "slide": ""}.get(str(stype).lower(), str(stype))
            type_badge = f'<span class="slt-type">{_esc(_tipo)}</span>' if _tipo else ""
            _slt_body = f'<div class="slt-body">{_esc(bd)}</div>' if bd else ""
            slide_rows += (
                f'<div class="slt-item">'
                f'<div class="slt-left"><span class="slt-num">{si+1:02d}</span>{type_badge}</div>'
                f'<div class="slt-content">'
                f'<div class="slt-headline">{_esc(hd)}</div>'
                f'{_slt_body}'
                f'</div></div>\n'
            )

        cap_html = ""
        if caption:
            cap_id = f"ccap-{ci}"
            cap_html = (
                f'<button class="toggle-btn" onclick="toggleEl(\'{cap_id}\',this)">'
                + _ic("chevron") + '<span>Legenda do post</span></button>'
                f'<div class="toggle-body" id="{cap_id}">{_esc_nl(caption)}</div>'
            )

        html += f"""<div class="carousel-block scroll-sec" id="carousel-{ci}">
  <div class="carousel-hdr">
    <div style="flex:1;">
      <div class="carousel-badges">
        <span class="badge badge-ig">CARROSSEL {ci+1:02d}</span>
        <span class="badge badge-style">Estilo {_esc(_style_label(style))}</span>
        <span class="carousel-count">{n_int} slides</span>
      </div>
      <div class="carousel-title">{_esc(title)}</div>
      <div class="carousel-criteria">{_esc(_style_criteria(style))}</div>
    </div>
    {f'<div style="flex-shrink:0;align-self:flex-start;">{pptx_btn}</div>' if pptx_btn else ""}
  </div>
  <div class="slide-text-list">{slide_rows}</div>
  {cap_html}
</div>
"""
    if not html:
        html = '<div class="card-empty">Nenhum carrossel disponível.</div>'
    return html


def _build_video_grande(vg, vg_md=None, vg_file=None):
    if not vg:
        return ""

    # If full .md script available, show it directly + keep metadata header
    if vg_md:
        title = vg.get("titulo") or vg.get("title") or "Vídeo Grande"
        dur   = vg.get("duracao") or vg.get("duration") or ""
        vg_file_btn = (
            '<a class="file-open-btn" href="scripts/' + _esc(vg_file) + '" '
            'target="_blank" style="margin-left:auto;">' + _ic("file") + 'Abrir Roteiro</a>'
        ) if vg_file else ""
        return f"""<section class="sec scroll-sec" id="sec-video">
  <div class="sec-hdr">
    <div class="sec-num">5</div>
    <h2 class="sec-title">V&iacute;deo grande</h2>
    <span class="sec-note">roteiro completo para gravar</span>
  </div>
  <div class="vg-card">
    <div class="vg-hdr">
      <div>
        <div class="vg-badges">
          <span class="badge badge-ig">{_ic('video')}V&Iacute;DEO GRANDE</span>
          {f'<span class="badge badge-gold">{_esc(dur)}</span>' if dur else ""}
        </div>
        <h3 class="vg-title">{_esc(title)}</h3>
      </div>
      {vg_file_btn}
    </div>
    <div class="script-md">{_md_to_html(vg_md)}</div>
  </div>
</section>"""

    title = vg.get("titulo") or vg.get("title") or "Vídeo Grande"
    dur = vg.get("duracao") or vg.get("duration") or ""
    hook = vg.get("hook") or vg.get("gancho") or ""
    chapters = vg.get("capitulos") or vg.get("chapters") or []
    broll = vg.get("broll") or vg.get("b_roll") or []
    thumb = vg.get("thumbnail") or {}
    legenda = vg.get("legenda") or vg.get("caption") or ""

    # chapters as accordion
    chapters_html = ""
    for chi, ch in enumerate(chapters):
        tc = ch.get("timecode") or ch.get("tempo") or f"{chi*3:02d}:00"
        cname = ch.get("nome") or ch.get("name") or ch.get("titulo") or f"Capítulo {chi+1}"
        locucao = ch.get("locucao") or ch.get("narration") or ""
        ch_beats = ch.get("beats") or []
        audio_note = ch.get("audio_note") or ch.get("nota_audio") or ""

        beats_chips = "".join(f'<span class="beat-chip">{_esc(str(b))}</span>' for b in ch_beats)
        chap_id = f"chap-{chi}"

        chapters_html += f"""<div class="chapter" id="{chap_id}">
  <button class="chapter-btn" onclick="toggleChap('{chap_id}')">
    <span class="timecode">{_esc(tc)}</span>
    <span class="chapter-name">{_esc(cname)}</span>
    <span class="chap-arr">{_ic('chevron')}</span>
  </button>
  <div class="chapter-body">
    {f'<div class="chapter-locucao">{_esc(locucao)}</div>' if locucao else ''}
    {f'<div class="beats-chips">{beats_chips}</div>' if beats_chips else ''}
    {('<div class="audio-note">' + _ic('headphones') + _esc(audio_note) + '</div>') if audio_note else ''}
  </div>
</div>
"""

    # b-roll grid
    broll_html = ""
    if broll:
        items = "".join('<div class="broll-item">' + _ic("image") + _esc(str(b)) + '</div>' for b in broll)
        broll_html = (
            f'<div class="subsection-label">Imagens de apoio (B-roll)</div>'
            f'<div class="broll-grid">{items}</div>'
        )

    # thumbnail
    thumb_html = ""
    if thumb:
        td = thumb.get("descricao") or thumb.get("description") or ""
        tt = thumb.get("texto") or thumb.get("text") or ""
        thumb_html = (
            f'<div class="thumb-card">'
            f'<div class="subsection-label">Capa do v&iacute;deo (miniatura)</div>'
            + (f'<div class="thumb-desc">{_esc(td)}</div>' if td else "")
            + (f'<div class="thumb-text">{_esc(tt)}</div>' if tt else "")
            + f'</div>'
        )

    # legenda
    leg_html = ""
    if legenda:
        leg_id = "vg-leg"
        leg_html = (
            f'<button class="toggle-btn" onclick="toggleEl(\'{leg_id}\',this)">'
            + _ic("chevron") + '<span>Legenda completa</span></button>'
            f'<div class="toggle-body" id="{leg_id}">{_esc_nl(legenda)}</div>'
        )

    return f"""<section class="sec scroll-sec" id="sec-video">
  <div class="sec-hdr">
    <div class="sec-num">5</div>
    <h2 class="sec-title">V&iacute;deo grande</h2>
  </div>
  <div class="vg-card">
    <div class="vg-top">
      <div class="vg-icon">{_ic('video')}</div>
      <div class="vg-topinfo">
        <span class="badge badge-gold" style="margin-bottom:8px">V&Iacute;DEO GRANDE</span>
        <h3 class="vg-title">{_esc(title)}</h3>
        {f'<span class="badge badge-style" style="margin-top:6px">{_esc(dur)}</span>' if dur else ''}
      </div>
    </div>
    {f'<div class="vg-hook">{_esc(hook)}</div>' if hook else ''}
    {f'<div class="subsection-label" style="margin-top:28px">Cap&iacute;tulos</div><div class="chapters-list">{chapters_html}</div>' if chapters_html else ''}
    {broll_html}
    {thumb_html}
    {leg_html}
  </div>
</section>
"""


def _build_arquivos(ideas, carousels, drive_folder_url):
    rows = ""
    for ci, cr in enumerate(carousels):
        style = (cr.get("style_used") or cr.get("style") or "A").upper()
        title = cr.get("title") or (ideas[ci].get("title") if ci < len(ideas) and ideas[ci] else f"Carrossel {ci+1}")
        _raw_slides = cr.get("slides")
        if isinstance(_raw_slides, list):
            n_slides = len(_raw_slides)
        elif isinstance(_raw_slides, int):
            n_slides = _raw_slides
        else:
            n_slides = 7

        pptx_file = cr.get("file") or ""
        if cr.get("formato") == "png":
            style = _style_label(cr.get("style_used") or cr.get("style") or "")
            n_slides = len(cr.get("_imgs") or []) or n_slides
            open_btn = (f'<a class="file-open-btn" href="#carousel-{ci}" '
                        f'onclick="navTo(\'carousel-{ci}\');return false;">' + _ic("carousel") + 'Ver slides</a>')
        elif pptx_file:
            open_btn = (
                f'<a class="file-open-btn" href="carrosseis/{_esc(pptx_file)}" '
                'target="_blank">' + _ic("download") + 'Abrir</a>'
            )
        elif drive_folder_url:
            open_btn = (
                f'<a class="drive-btn" href="{_esc(drive_folder_url)}" '
                'target="_blank" rel="noopener">' + _ic("folder") + 'Drive</a>'
            )
        else:
            open_btn = '<span class="txt-muted">—</span>'

        rows += f"""<tr>
  <td><span class="badge badge-ig" style="font-size:10px">CARROSSEL {ci+1:02d}</span></td>
  <td>{_esc(title)}</td>
  <td><span class="badge badge-style">Estilo {_esc(style)}</span></td>
  <td class="txt-center">{n_slides}</td>
  <td>{open_btn}</td>
</tr>
"""

    if not rows:
        return '<div class="card-empty">Nenhum arquivo disponível.</div>'

    return f"""<div class="table-wrap">
  <table class="files-table">
    <thead>
      <tr>
        <th>#</th>
        <th>Arquivo</th>
        <th>Estilo</th>
        <th class="txt-center">Slides</th>
        <th>Abrir</th>
      </tr>
    </thead>
    <tbody>{rows}</tbody>
  </table>
</div>"""


# ---------------------------------------------------------------------------
# CSS
# ---------------------------------------------------------------------------

def _get_css() -> str:
    return """
:root {
  --papel:#EFE6CC; --papel-2:#F7F0DD; --papel-3:#E5D7B7;
  --tinta:#1B1B1B; --tinta-2:rgba(27,27,27,.68); --tinta-3:rgba(27,27,27,.45);
  --linha:rgba(27,27,27,.14); --linha-2:rgba(27,27,27,.24);
  --vinho:#8E1F1F; --vinho-escuro:#741818;
  --ouro:#E0A017; --ouro-claro:#F0BD47; --ouro-escuro:#7A5600;
  --tijolo:#C96024; --salvia:#6E8B6B; --petroleo:#2E6B7A; --erro:#B0442A;
  --arco:linear-gradient(90deg,#E0A017,#F0BD47,#C96024,#B0442A,#6E8B6B,#2E6B7A);
  --titulo:"Fraunces",Georgia,serif;
  --leitura:"Newsreader",Georgia,"Times New Roman",serif;
  --dado:"Courier Prime","Courier New",monospace;
  --radius:14px;
  /* aliases legados */
  --gold:var(--ouro-escuro); --muted:var(--tinta-2); --text:var(--tinta);
}
*{box-sizing:border-box;margin:0;padding:0;}
html{font-size:17px;}
body{font-family:var(--leitura);color:var(--tinta);line-height:1.55;min-height:100vh;
  background-color:var(--papel);
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3'/%3E%3CfeColorMatrix type='saturate' values='0'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23n)' opacity='.08'/%3E%3C/svg%3E");}
h1,h2,h3,h4{font-family:var(--titulo);letter-spacing:-.02em;}
.mono{font-family:var(--dado);}
a{color:inherit;}
:focus-visible{outline:2px solid var(--vinho);outline-offset:2px;border-radius:6px;}
.ic{width:17px;height:17px;stroke:currentColor;fill:none;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0;vertical-align:-3px;}

.wrap{max-width:1140px;margin:0 auto;padding:0 24px;}

/* ─── HEADER (bloco escuro de destaque) ─── */
.hdr{position:relative;background:var(--tinta);color:#EFE6CC;padding:48px 0 44px;}
.hdr::after{content:"";position:absolute;left:0;right:0;bottom:0;height:5px;background:var(--arco);}
.hdr-inner{display:flex;flex-direction:column;gap:6px;}
.eyebrow{font-family:var(--dado);font-size:.72rem;font-weight:700;letter-spacing:.22em;text-transform:uppercase;color:var(--ouro-claro);}
.hdr-title{font-family:var(--titulo);font-size:clamp(30px,4vw,46px);font-weight:900;color:#EFE6CC;line-height:1.05;letter-spacing:-1px;margin-top:4px;}
.hdr-sub{font-size:1.05rem;color:rgba(239,230,204,.78);max-width:640px;margin:8px 0 22px;}
.hdr-pills{display:flex;flex-wrap:wrap;gap:10px;}
.pill{background:rgba(239,230,204,.07);border:1px solid rgba(239,230,204,.16);border-radius:12px;padding:12px 18px;min-width:110px;display:flex;flex-direction:column;gap:4px;}
.pill-val{font-family:var(--titulo);font-size:28px;font-weight:900;color:var(--ouro);line-height:1;}
.pill-lbl{font-size:.88rem;color:rgba(239,230,204,.75);}

/* ─── STICKY NAV ─── */
.snav{position:sticky;top:0;z-index:200;background:rgba(239,230,204,.97);border-bottom:1px solid var(--linha);}
.snav-tabs{display:flex;overflow-x:auto;scrollbar-width:none;gap:4px;}
.snav-tabs::-webkit-scrollbar{display:none;}
.nav-tab{display:inline-flex;align-items:center;gap:8px;padding:15px 16px;font-size:1rem;font-weight:500;color:var(--tinta-2);cursor:pointer;white-space:nowrap;
  border:none;border-bottom:3px solid transparent;background:none;font-family:var(--leitura);}
.nav-tab:hover{color:var(--tinta);}
.nav-tab.active{color:var(--tinta);font-weight:600;border-bottom-color:var(--vinho);}
.nav-tab.active .ic{color:var(--vinho);}

/* ─── MAIN ─── */
.main{padding:44px 0 90px;}
.scroll-sec{scroll-margin-top:64px;}
.sec-hdr{display:flex;align-items:center;gap:14px;margin-bottom:24px;flex-wrap:wrap;}
.sec-num{width:36px;height:36px;flex-shrink:0;border-radius:50%;background:var(--vinho);
  display:flex;align-items:center;justify-content:center;font-family:var(--titulo);font-weight:900;font-size:15px;color:#fff;}
.sec-title{font-size:1.65rem;font-weight:800;color:var(--tinta);}
.sec-note{margin-left:auto;font-family:var(--dado);font-size:.78rem;letter-spacing:.08em;color:var(--tinta-2);}
.divider{height:1px;background:var(--linha-2);margin:48px 0;}
.card-empty{background:var(--papel-2);border:1px dashed var(--linha-2);border-radius:var(--radius);padding:32px;text-align:center;color:var(--tinta-2);}

/* ─── BADGES ─── */
.badge{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:6px;font-family:var(--dado);font-size:.72rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;}
.badge .ic{width:14px;height:14px;}
.badge-ig{background:var(--vinho);color:#fff;}
.badge-gold{background:rgba(224,160,23,.2);color:var(--ouro-escuro);border:1px solid rgba(224,160,23,.45);}
.badge-style{background:var(--papel-3);color:var(--tinta);border:1px solid var(--linha);}
.txt-muted{color:var(--tinta-2);}
.txt-center{text-align:center;}

/* ─── CALENDAR ─── */
.cal-legend{display:flex;gap:18px;margin:-10px 0 14px;font-family:var(--dado);font-size:.74rem;letter-spacing:.08em;color:var(--tinta-2);}
.cal-legend > span{display:inline-flex;align-items:center;gap:6px;}
.cal-grid{display:grid;grid-template-columns:repeat(7,1fr);gap:10px;}
@media(max-width:960px){.cal-grid{grid-template-columns:repeat(4,1fr);}}
@media(max-width:540px){.cal-grid{grid-template-columns:repeat(2,1fr);}}
.cal-day{background:var(--papel-2);border:1px solid var(--linha);border-radius:12px;padding:14px 12px;
  cursor:pointer;text-decoration:none;color:inherit;display:block;transition:border-color .15s;}
.cal-day:hover{border-color:var(--vinho);}
.cal-day.cal-empty{opacity:.55;}
.cal-day-name{font-family:var(--dado);font-size:.7rem;font-weight:700;letter-spacing:.16em;color:var(--tinta-3);text-transform:uppercase;}
.cal-date{font-family:var(--titulo);font-size:1.45rem;font-weight:900;color:var(--tinta);line-height:1;margin:4px 0 10px;}
.cal-row{display:flex;align-items:flex-start;gap:7px;margin-bottom:7px;}
.cal-pip{width:8px;height:8px;border-radius:50%;flex-shrink:0;margin-top:6px;display:inline-block;}
.pip-orange{background:var(--ouro);}
.pip-pink{background:var(--vinho);}
.cal-rowtext{font-size:.84rem;color:var(--tinta);line-height:1.35;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;}
.cal-dur{font-family:var(--dado);font-size:.7rem;font-weight:700;color:var(--ouro-escuro);white-space:nowrap;margin-left:auto;padding-left:4px;}
.cal-empty-txt{font-size:.85rem;color:var(--tinta-3);font-style:italic;}
.cal-vg-badge{margin-top:8px;font-family:var(--dado);font-size:.68rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--petroleo);background:rgba(46,107,122,.12);border-radius:6px;padding:4px 8px;display:inline-flex;align-items:center;gap:5px;}
.cal-vg-badge .ic{width:13px;height:13px;}

/* ─── NARRATIVE ARC ─── */
.arc-flow{display:flex;flex-wrap:wrap;align-items:stretch;gap:8px;}
.arc-step{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--radius);padding:16px 18px;display:flex;gap:12px;align-items:flex-start;min-width:190px;max-width:250px;flex:1;}
.arc-step-vg{border:2px solid var(--ouro);background:rgba(224,160,23,.08);}
.arc-step-num{width:32px;height:32px;border-radius:50%;background:var(--vinho);display:flex;align-items:center;justify-content:center;font-family:var(--titulo);font-weight:900;font-size:12px;color:#fff;flex-shrink:0;margin-top:2px;}
.arc-step-num-vg{background:var(--ouro);color:var(--tinta);}
.arc-step-title{font-family:var(--titulo);font-size:.98rem;font-weight:600;color:var(--tinta);line-height:1.3;margin-bottom:6px;}
.arc-step-angle{font-size:.86rem;color:var(--tinta-2);line-height:1.45;margin-bottom:6px;}
.arc-step-target{font-size:.82rem;color:var(--petroleo);line-height:1.35;display:flex;gap:6px;}
.arc-step-target .ic{width:14px;height:14px;margin-top:2px;}
.arc-arrow{color:var(--tinta-3);align-self:center;flex-shrink:0;}

/* ─── REELS ─── */
.reel-card{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--radius);margin-bottom:12px;overflow:hidden;}
.reel-summary{list-style:none;cursor:pointer;padding:16px 20px;display:flex;align-items:center;gap:12px;flex-wrap:wrap;user-select:none;}
.reel-summary::-webkit-details-marker{display:none;}
.reel-stitle{font-family:var(--titulo);font-weight:600;font-size:1.08rem;color:var(--tinta);flex:1;min-width:160px;line-height:1.3;}
.reel-arr{color:var(--tinta-2);flex-shrink:0;display:inline-flex;transition:transform .15s;}
details.reel-card[open] .reel-arr{transform:rotate(180deg);}
.reel-body{padding:0 20px 22px;}
.reel-gancho{font-family:var(--titulo);font-size:1.12rem;font-weight:600;color:var(--vinho);line-height:1.4;
  padding:14px 18px;background:rgba(224,160,23,.12);border-left:4px solid var(--ouro);border-radius:0 10px 10px 0;margin-bottom:18px;}
.reel-meta{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px;}
.meta-bit{font-size:.88rem;color:var(--tinta-2);display:flex;align-items:flex-start;gap:6px;background:var(--papel);border:1px solid var(--linha);border-radius:10px;padding:6px 11px;line-height:1.4;}
.meta-bit .ic{width:15px;height:15px;margin-top:2px;color:var(--petroleo);}
.reel-section-label{display:flex;align-items:center;gap:7px;font-family:var(--dado);font-size:.74rem;font-weight:700;letter-spacing:.16em;text-transform:uppercase;color:var(--tinta-2);margin:20px 0 10px;}
.reel-section-label .ic{width:15px;height:15px;color:var(--vinho);}
.beats-block{background:var(--papel);border:1px solid var(--linha);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:9px;}
.beat-row{display:grid;grid-template-columns:44px 24px 1fr;gap:6px;align-items:baseline;}
.beat-tc{font-family:var(--dado);font-size:.72rem;color:var(--tinta-2);background:var(--papel-3);border-radius:4px;padding:1px 5px;text-align:center;}
.beat-num{font-weight:700;color:var(--vinho);}
.beat-txt{font-size:.96rem;color:var(--tinta);line-height:1.5;}
.shots-list{padding:0;list-style:none;display:flex;flex-direction:column;gap:7px;}
.shots-list li{font-size:.95rem;color:var(--tinta-2);display:flex;gap:9px;line-height:1.5;}
.shots-list li::before{content:"—";color:var(--vinho);flex-shrink:0;}
.text-chips{display:flex;flex-wrap:wrap;gap:7px;}
.text-chip{background:var(--papel-3);border:1px solid var(--linha);border-radius:6px;padding:4px 10px;font-family:var(--dado);font-size:.8rem;color:var(--petroleo);}
.reel-cta{background:rgba(142,31,31,.06);border:1px solid rgba(142,31,31,.2);border-radius:10px;padding:13px 16px;font-size:1rem;font-weight:600;color:var(--vinho);line-height:1.5;}

/* ─── TOGGLE (legenda) ─── */
.toggle-btn{width:100%;text-align:left;background:var(--papel);border:1px solid var(--linha-2);border-radius:10px;padding:11px 14px;
  font-size:.95rem;color:var(--tinta);cursor:pointer;display:flex;align-items:center;gap:8px;margin-top:12px;font-family:var(--leitura);font-weight:500;}
.toggle-btn:hover{border-color:var(--vinho);}
.toggle-btn .ic{transition:transform .15s;color:var(--vinho);}
.toggle-btn.open{border-radius:10px 10px 0 0;}
.toggle-btn.open .ic{transform:rotate(180deg);}
.toggle-body{display:none;font-size:.96rem;color:var(--tinta);line-height:1.7;background:var(--papel);
  border-radius:0 0 10px 10px;padding:14px 16px;border:1px solid var(--linha-2);border-top:none;word-break:break-word;}
.toggle-body.open{display:block;}

/* ─── CAROUSELS ─── */
.carousel-block{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--radius);padding:24px;margin-bottom:18px;}
.carousel-hdr{margin-bottom:18px;display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;}
.carousel-badges{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;}
.carousel-count{font-family:var(--dado);font-size:.76rem;color:var(--tinta-2);}
.carousel-title{font-family:var(--titulo);font-size:1.35rem;font-weight:800;color:var(--tinta);line-height:1.25;margin-bottom:6px;}
.carousel-criteria{font-size:.92rem;color:var(--tinta-2);font-style:italic;}
.slide-viewer{display:flex;align-items:center;gap:14px;justify-content:center;padding:20px;background:var(--papel);border:1px solid var(--linha);border-radius:12px;margin-bottom:14px;}
.slide-nav{width:38px;height:38px;background:var(--papel-2);border:1px solid var(--linha-2);border-radius:50%;cursor:pointer;color:var(--tinta);font-size:22px;display:flex;align-items:center;justify-content:center;flex-shrink:0;line-height:1;}
.slide-center{display:flex;flex-direction:column;align-items:center;gap:11px;}
.slides-container{position:relative;width:270px;height:338px;border-radius:10px;overflow:hidden;border:1px solid var(--linha);flex-shrink:0;}
.slide-item{position:absolute;inset:0;display:none;}
.slide-item.active{display:block;}
.slide-counter{font-family:var(--dado);font-size:.8rem;color:var(--tinta-2);}
.slide-dots{display:flex;gap:5px;justify-content:center;flex-wrap:wrap;max-width:220px;}
.slide-dot{width:7px;height:7px;border-radius:50%;background:var(--papel-3);border:1px solid var(--linha-2);cursor:pointer;}
.slide-dot.active{background:var(--vinho);}

/* ─── SLIDES PRONTOS (carousel-dra v2) ─── */
.png-strip{display:flex;gap:10px;overflow-x:auto;padding:4px 2px 12px;scroll-snap-type:x proximity;}
.png-slide{flex:0 0 auto;width:200px;padding:0;border:1px solid var(--linha);border-radius:8px;overflow:hidden;background:var(--papel);cursor:zoom-in;scroll-snap-align:start;}
.png-slide img{display:block;width:100%;height:auto;aspect-ratio:4/5;object-fit:cover;}
.png-slide:focus-visible{outline:3px solid var(--vinho);outline-offset:2px;}
.png-nota{font-size:.86rem;color:var(--tinta-2);margin:0 0 12px;}
#slide-zoom{border:none;padding:0;margin:auto;background:transparent;width:min(92vw,560px,calc((100vh - 90px)*.8));max-width:none;}
#slide-zoom::backdrop{background:rgba(20,14,10,.82);}
#slide-zoom img{display:block;width:100%;height:auto;border-radius:10px;}
#slide-zoom .zoom-bar{display:flex;justify-content:space-between;gap:8px;margin-top:10px;}
#slide-zoom button{font:inherit;font-size:.95rem;padding:9px 16px;border-radius:999px;border:1px solid var(--linha-2);background:var(--papel-2);color:var(--tinta);cursor:pointer;}
@media (max-width:640px){.png-slide{width:150px;}}

/* ─── SLIDE TEXT LIST (carousel) ─── */
.slide-text-list{display:flex;flex-direction:column;gap:8px;margin:0 0 14px;}
.slt-item{display:flex;gap:14px;align-items:flex-start;background:var(--papel);border:1px solid var(--linha);border-radius:10px;padding:12px 14px;}
.slt-left{display:flex;flex-direction:column;align-items:center;gap:4px;min-width:42px;}
.slt-num{font-family:var(--titulo);font-size:1.05rem;font-weight:900;color:var(--vinho);line-height:1;}
.slt-type{font-family:var(--dado);font-size:.62rem;font-weight:700;letter-spacing:.1em;color:var(--tinta-3);text-transform:uppercase;white-space:nowrap;}
.slt-content{flex:1;min-width:0;}
.slt-headline{font-family:var(--titulo);font-size:1rem;font-weight:600;color:var(--tinta);line-height:1.35;margin-bottom:4px;}
.slt-body{font-size:.94rem;color:var(--tinta-2);line-height:1.55;}

/* ─── VIDEO GRANDE ─── */
.vg-card{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--radius);padding:26px;}
.vg-hdr{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;margin-bottom:20px;flex-wrap:wrap;}
.vg-badges{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px;}
.vg-top{display:flex;gap:16px;align-items:flex-start;margin-bottom:20px;}
.vg-icon{width:52px;height:52px;background:rgba(46,107,122,.12);border-radius:12px;display:flex;align-items:center;justify-content:center;flex-shrink:0;color:var(--petroleo);}
.vg-icon .ic{width:26px;height:26px;}
.vg-topinfo{flex:1;}
.vg-title{font-family:var(--titulo);font-size:1.5rem;font-weight:800;color:var(--tinta);line-height:1.25;}
.vg-hook{font-family:var(--titulo);font-size:1.15rem;font-style:italic;font-weight:600;color:var(--vinho);line-height:1.45;border-left:4px solid var(--ouro);padding-left:16px;margin-bottom:24px;max-width:720px;}
.subsection-label{font-family:var(--dado);font-size:.74rem;font-weight:700;letter-spacing:.16em;text-transform:uppercase;color:var(--tinta-2);margin-bottom:12px;}
.chapters-list{display:flex;flex-direction:column;gap:8px;}
.chapter{background:var(--papel);border:1px solid var(--linha);border-radius:12px;overflow:hidden;}
.chapter-btn{width:100%;background:none;border:none;cursor:pointer;padding:14px 18px;display:flex;align-items:center;gap:12px;text-align:left;color:inherit;font-family:var(--leitura);}
.chapter-btn:hover{background:var(--papel-2);}
.timecode{font-family:var(--dado);font-size:.74rem;background:var(--papel-3);border-radius:4px;padding:2px 7px;color:var(--tinta);white-space:nowrap;flex-shrink:0;}
.chapter-name{font-family:var(--titulo);font-size:1.02rem;font-weight:600;color:var(--vinho);flex:1;}
.chap-arr{color:var(--tinta-2);display:inline-flex;transition:transform .15s;flex-shrink:0;}
.chapter.open .chap-arr{transform:rotate(180deg);}
.chapter-body{display:none;padding:0 18px 16px;}
.chapter.open .chapter-body{display:block;}
.chapter-locucao{font-size:.96rem;color:var(--tinta);line-height:1.65;margin-bottom:10px;}
.beats-chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;}
.beat-chip{background:var(--papel-3);border-radius:6px;padding:3px 9px;font-size:.84rem;color:var(--tinta);}
.audio-note{font-size:.9rem;color:var(--petroleo);font-style:italic;display:flex;gap:6px;align-items:flex-start;}
.broll-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:8px;margin-bottom:20px;}
.broll-item{background:var(--papel);border:1px solid var(--linha);border-radius:10px;padding:10px 13px;font-size:.9rem;color:var(--tinta-2);display:flex;align-items:flex-start;gap:8px;}
.broll-item .ic{color:var(--petroleo);margin-top:2px;}
.thumb-card{background:rgba(224,160,23,.08);border:1px solid rgba(224,160,23,.4);border-radius:12px;padding:15px 18px;margin-bottom:16px;}
.thumb-desc{font-size:.95rem;color:var(--tinta);margin-bottom:5px;}
.thumb-text{font-family:var(--dado);font-size:.86rem;color:var(--ouro-escuro);font-weight:700;}

/* ─── ARQUIVOS / BOTÕES ─── */
.table-wrap{overflow-x:auto;}
.files-table{width:100%;border-collapse:collapse;}
.files-table th{font-family:var(--dado);font-size:.72rem;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--tinta-2);padding:10px 14px;text-align:left;border-bottom:1px solid var(--linha-2);}
.files-table td{padding:12px 14px;font-size:.95rem;border-bottom:1px solid var(--linha);color:var(--tinta);vertical-align:middle;}
.files-table tr:last-child td{border-bottom:none;}
.drive-btn,.file-open-btn{display:inline-flex;align-items:center;gap:7px;border-radius:10px;padding:8px 14px;font-family:var(--leitura);font-size:.95rem;font-weight:600;text-decoration:none;white-space:nowrap;}
.file-open-btn{background:var(--vinho);border:1px solid var(--vinho);color:#fff;}
.file-open-btn:hover{background:var(--vinho-escuro);}
.drive-btn{background:transparent;border:1px solid var(--linha-2);color:var(--tinta);}
.drive-btn:hover{border-color:var(--vinho);}

/* ─── MARKDOWN SCRIPT (.md content) ─── */
.script-md{background:var(--papel);border:1px solid var(--linha);border-radius:12px;padding:22px 24px;line-height:1.7;font-size:1rem;}
.md-h1{font-family:var(--titulo);font-size:1.25rem;font-weight:800;color:var(--tinta);margin:18px 0 8px;border-bottom:1px solid var(--linha-2);padding-bottom:6px;}
.md-h2{font-family:var(--titulo);font-size:1.1rem;font-weight:700;color:var(--vinho);margin:18px 0 6px;}
.md-h4{font-family:var(--dado);font-size:.78rem;font-weight:700;color:var(--tinta-2);margin:14px 0 4px;text-transform:uppercase;letter-spacing:.12em;}
.md-section-hdr{font-family:var(--titulo);font-size:1.02rem;font-weight:700;color:var(--petroleo);margin:16px 0 6px;}
.md-timecode{background:rgba(46,107,122,.08);border-left:4px solid var(--petroleo);border-radius:0 8px 8px 0;padding:7px 12px;margin:14px 0 6px;font-weight:600;color:var(--petroleo);}
.md-p{color:var(--tinta);margin:3px 0;}
.md-li{padding-left:20px;color:var(--tinta);margin:3px 0;position:relative;}
.md-li::before{content:"•";position:absolute;left:5px;color:var(--vinho);}
.md-li-num{display:flex;gap:8px;color:var(--tinta);margin:3px 0;}
.md-num{color:var(--vinho);font-weight:700;min-width:20px;flex-shrink:0;}
.md-quote{background:rgba(224,160,23,.1);border-left:4px solid var(--ouro);border-radius:0 8px 8px 0;padding:7px 12px;margin:6px 0;color:var(--tinta);font-style:italic;}
.md-hr{border:none;border-top:1px solid var(--linha-2);margin:16px 0;}
.md-gap{height:8px;}
.script-md strong{color:var(--tinta);}
.script-md em{color:var(--tinta-2);font-style:italic;}
.script-md code{background:var(--papel-3);border-radius:4px;padding:1px 5px;font-family:var(--dado);font-size:.88em;color:var(--ouro-escuro);}

/* ─── FOOTER ─── */
.footer{position:relative;background:var(--tinta);color:#EFE6CC;padding:30px 0;text-align:center;}
.footer::before{content:"";position:absolute;left:0;right:0;top:0;height:5px;background:var(--arco);}
.footer-txt{font-size:.95rem;color:rgba(239,230,204,.8);margin-bottom:8px;}
.footer-txt strong{color:#EFE6CC;}
.footer-drive a{display:inline-flex;align-items:center;gap:7px;font-size:.9rem;color:var(--ouro-claro);text-decoration:none;}
.footer-drive a:hover{text-decoration:underline;}

@media (max-width:640px){
  .wrap{padding:0 16px;}
  .sec-note{margin-left:0;width:100%;}
  .reel-summary{padding:14px 16px;}
  .reel-body{padding:0 16px 18px;}
  .carousel-block,.vg-card{padding:18px;}
}
@media (prefers-reduced-motion:reduce){
  *{transition:none!important;animation:none!important;scroll-behavior:auto!important;}
}
"""


# ---------------------------------------------------------------------------
# JavaScript
# ---------------------------------------------------------------------------

def _get_js() -> str:
    return r"""
/* ─── SLIDE NAVIGATION ─── */
const _ss = {};
let _hov = null;
function setHovered(v){_hov=v;}
function gotoSlide(cid,idx){
  const wrap=document.getElementById('slides-'+cid);
  if(!wrap)return;
  const items=wrap.querySelectorAll('.slide-item');
  if(!items.length)return;
  const tot=items.length;
  idx=((idx%tot)+tot)%tot;
  items.forEach((el,i)=>el.classList.toggle('active',i===idx));
  const dots=document.getElementById('dots-'+cid);
  if(dots)dots.querySelectorAll('.slide-dot').forEach((d,i)=>d.classList.toggle('active',i===idx));
  const ctr=document.getElementById('counter-'+cid);
  if(ctr)ctr.textContent=(idx+1)+' / '+tot;
  _ss[cid]=idx;
}
function prevSlide(cid){gotoSlide(cid,(_ss[cid]||0)-1);}
function nextSlide(cid){gotoSlide(cid,(_ss[cid]||0)+1);}
document.addEventListener('keydown',function(e){
  if(_hov===null)return;
  if(e.key==='ArrowLeft'){e.preventDefault();prevSlide(_hov);}
  if(e.key==='ArrowRight'){e.preventDefault();nextSlide(_hov);}
});

/* ─── TOGGLE (caption / legenda) ─── */
function toggleEl(id,btn){
  const el=document.getElementById(id);
  if(!el)return;
  const open=el.classList.toggle('open');
  btn.classList.toggle('open',open);
  if(btn.querySelector('span')){
    const sp=btn.querySelector('span');
    const lbl=sp.getAttribute('data-open')||sp.textContent;
    if(!sp.getAttribute('data-closed'))sp.setAttribute('data-closed',sp.textContent);
    sp.textContent=open?(sp.getAttribute('data-open')||sp.getAttribute('data-closed')):sp.getAttribute('data-closed');
  }
}

/* ─── AMPLIAR SLIDE PRONTO ─── */
var _zoomLista=[],_zoomI=0;
function _zoomMostra(){
  var d=document.getElementById('slide-zoom');
  d.querySelector('img').src=_zoomLista[_zoomI].querySelector('img').src;
  d.querySelector('.zoom-pos').textContent=(_zoomI+1)+' de '+_zoomLista.length;
}
function abrirSlide(btn){
  var d=document.getElementById('slide-zoom');
  if(!d){
    d=document.createElement('dialog');d.id='slide-zoom';
    d.innerHTML='<img alt="Slide ampliado"><div class="zoom-bar"><button type="button" onclick="zoomPasso(-1)">Anterior</button>'+
      '<span class="zoom-pos" style="align-self:center;color:#fff"></span><button type="button" onclick="zoomPasso(1)">Próximo</button>'+
      '<button type="button" onclick="this.closest(\'dialog\').close()">Fechar</button></div>';
    d.addEventListener('click',function(e){if(e.target===d)d.close();});
    d.addEventListener('keydown',function(e){if(e.key==='ArrowLeft')zoomPasso(-1);if(e.key==='ArrowRight')zoomPasso(1);});
    document.body.appendChild(d);
  }
  _zoomLista=Array.prototype.slice.call(btn.parentNode.querySelectorAll('.png-slide'));
  _zoomI=_zoomLista.indexOf(btn);_zoomMostra();d.showModal();
}
function zoomPasso(k){_zoomI=(_zoomI+k+_zoomLista.length)%_zoomLista.length;_zoomMostra();}

/* ─── CHAPTER ACCORDION ─── */
function toggleChap(id){
  const el=document.getElementById(id);
  if(!el)return;
  el.classList.toggle('open');
}

/* ─── SMOOTH NAV ─── */
function navTo(id){
  const el=document.getElementById(id);
  if(el){const calm=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;el.scrollIntoView({behavior:calm?'auto':'smooth',block:'start'});}
}

/* ─── ACTIVE NAV ON SCROLL ─── */
document.addEventListener('DOMContentLoaded',function(){
  const tabs=document.querySelectorAll('.nav-tab[data-target]');
  const secs=document.querySelectorAll('.scroll-sec[id]');
  if('IntersectionObserver' in window){
    const obs=new IntersectionObserver(function(entries){
      entries.forEach(function(entry){
        if(entry.isIntersecting){
          const id=entry.target.id;
          tabs.forEach(function(t){t.classList.toggle('active',t.dataset.target===id);});
        }
      });
    },{threshold:0.12,rootMargin:'-56px 0px 0px 0px'});
    secs.forEach(function(s){obs.observe(s);});
  }
  /* open first chapter by default */
  const firstChap=document.querySelector('.chapter');
  if(firstChap)firstChap.classList.add('open');
});
"""


# ---------------------------------------------------------------------------
# __main__ CLI block
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import argparse
    import json as _json

    _parser = argparse.ArgumentParser(description="Generate client report HTML")
    _parser.add_argument("--strategy", help="Path to strategy JSON file")
    _parser.add_argument("--carousels", help='JSON string: {"jobs": [...]}')
    _parser.add_argument("--output", help="Output HTML path")
    _parser.add_argument("--week-start", help="Week start YYYY-MM-DD")
    _parser.add_argument("--drive-url", default=None, help="Drive folder URL (padrão: dono/textos/CLIENTE_DRIVE_URL.txt)")
    _parser.add_argument("--scripts-dir", help="Path to scripts/ folder with reel_NN_slug.md files")
    _parser.add_argument("--embed", action="store_true", help="Embed PPTXs and .md files as base64 — fully self-contained HTML")
    _args, _unknown = _parser.parse_known_args()

    if _args.strategy:
        # CLI mode — called from pipeline
        with open(_args.strategy, "r", encoding="utf-8") as _f:
            _strategy = _json.load(_f)
        _carousels = []
        if _args.carousels:
            _payload = _json.loads(_args.carousels)
            _carousels = _payload.get("jobs", _payload) if isinstance(_payload, dict) else _payload
        _output = _args.output or "pacote_cliente.html"
        _result = generate_client_report(
            strategy=_strategy,
            carousel_results=_carousels,
            output_path=_output,
            week_start=_args.week_start,
            drive_folder_url=_args.drive_url,
            scripts_dir=getattr(_args, "scripts_dir", None),
            embed=getattr(_args, "embed", False),
        )
        print(f"OK:{_result}")
        print(f"SIZE:{os.path.getsize(_result)}")
        sys.exit(0)

    # ── DEMO: run with built-in sample data (neutra: o repositório é público) ──
    _demo_strategy = {
        "meta": {"cliente": dono.get("nome", "Exemplo"), "semana": "2026-04-14"},
        "ideas": [
            {
                "title": "Rotina da Manhã: 3 Ajustes Que Mudam o Dia",
                "angle": "Guia prático para quem começa o dia já cansado, com mudanças pequenas e realistas.",
                "hook": "Se você acorda e já sente que o dia começou atrasado, este vídeo é para você.",
                "target": "Adultos com rotina corrida que querem começar o dia com mais calma.",
                "reel": {
                    "duration_sec": 90,
                    "duration_label": "longo (90-180s)",
                    "script_beats": [
                        "Abertura com a pergunta 'Você acorda já correndo?'",
                        "A manhã define o ritmo do resto do dia.",
                        "Ajuste 1: preparar na noite anterior.",
                        "Ajuste 2: dez minutos sem tela.",
                        "Ajuste 3: um café da manhã simples.",
                        "O que muda depois de uma semana.",
                        "CTA: Compartilhe este vídeo.",
                    ],
                    "shots": [
                        "Close do rosto olhando diretamente para câmera.",
                        "Imagens de uma mesa arrumada pela manhã.",
                        "Animação simples com os três ajustes.",
                        "Cena de cozinha com luz natural.",
                        "Tela final com CTA.",
                    ],
                    "on_screen_text": ["'Acorda correndo?'", "'3 ajustes'", "'Teste por 7 dias'", "'Compartilhe!'"],
                    "cta": "Compartilhe este vídeo com alguém que precisa ouvir isso.",
                },
                "carousel": {
                    "slides": [
                        {"slide": 1, "headline": "Sua Manhã Te Cansa?", "body": "Pequenos ajustes deixam o começo do dia mais leve."},
                        {"slide": 2, "headline": "Prepare na Véspera", "body": "Roupa separada e mochila pronta tiram decisões da manhã."},
                        {"slide": 3, "headline": "Dez Minutos Sem Tela", "body": "Comece o dia antes de abrir as notificações."},
                        {"slide": 4, "headline": "Café Simples", "body": "Uma opção fácil que você repete sem pensar."},
                        {"slide": 5, "headline": "Uma Semana Depois", "body": "Menos pressa, mais clareza para o resto do dia."},
                        {"slide": 6, "headline": "Comece Pequeno", "body": "Escolha um ajuste só e teste por sete dias."},
                        {"slide": 7, "headline": "CTA", "body": "Compartilhe este carrossel com quem precisa!"},
                    ],
                    "caption": "Qual desses você vai testar primeiro? Me conta nos comentários!",
                    "carousel_style_hint": "A",
                },
            },
        ],
        "video_grande": {
            "titulo": "Rotina Que Funciona: Guia Completo 2026",
            "duracao": "25 min",
            "hook": "Se a sua rotina nunca dura mais de uma semana, este é o vídeo mais importante do ano.",
            "capitulos": [
                {"timecode": "00:00", "nome": "Introdução", "locucao": "O que você vai aprender e por que importa.", "beats": ["abertura impactante", "preview"]},
                {"timecode": "03:00", "nome": "Por Que Rotinas Falham", "locucao": "Os motivos mais comuns de desistência.", "beats": ["metas grandes", "falta de plano"]},
                {"timecode": "08:00", "nome": "O Básico Que Sustenta", "locucao": "Sono, comida e horários fixos.", "beats": ["sono", "horários"]},
                {"timecode": "14:00", "nome": "Montando a Sua", "locucao": "Um passo a passo para montar a rotina.", "beats": ["lista", "teste"]},
                {"timecode": "20:00", "nome": "Quando Dá Errado", "locucao": "Como voltar sem culpa.", "beats": ["recomeço", "ajuste"]},
                {"timecode": "24:00", "nome": "Mensagem Final + CTA", "locucao": "Encorajamento e próximos passos.", "beats": ["esperança", "link bio"]},
            ],
            "broll": [
                "Mesa de trabalho organizada",
                "Despertador tocando",
                "Cozinha pela manhã",
                "Agenda aberta com anotações",
            ],
            "thumbnail": {
                "descricao": "Rosto confiante, fundo claro.",
                "texto": "ROTINA QUE FUNCIONA",
            },
            "legenda": "Neste vídeo eu mostro como montar uma rotina que dura.\n\n#rotina #produtividade #habitos",
        },
    }

    _demo_carousels = [
        {"job_id": "d01", "style_used": "A", "slides": _demo_strategy["ideas"][0]["carousel"]["slides"], "title": "Rotina da Manhã"},
    ]

    from pathlib import Path as _P
    _out = str(_P(__file__).resolve().parent / "pacote_semanal_demo.html")
    _result = generate_client_report(
        strategy=_demo_strategy,
        carousel_results=_demo_carousels,
        output_path=_out,
        week_start="2026-04-14",
        drive_folder_url="",
    )
    print(f"HTML gerado: {_result}")
    print(f"Tamanho: {os.path.getsize(_result):,} bytes")
