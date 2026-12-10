"""
CarouselForge — Gerador de carrosséis visuais estilo Instagram
Replica estilos de referência (fontes, cores, layout, tamanhos)
Integrado ao Lumio (InstaOS) via FastAPI
"""

import os, re, json, textwrap, io, base64, zipfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

# ── Diretórios ──────────────────────────────────────────────────────
BASE = Path(__file__).parent
# Pasta de fontes premium (legado; o carrossel atual usa skills/carousel-dra/assets/fonts).
FONTS_DIR = Path(os.path.expanduser(os.getenv("LUMIO_FONTES_PREMIUM", "~/Downloads/FONTES_PREMIUM/FONTES PREMIUM")))
OUTPUT_DIR = BASE / "carousel_output"
OUTPUT_DIR.mkdir(exist_ok=True)

# ── Cache de fontes ─────────────────────────────────────────────────
_font_cache = {}

def _fonte_reserva(size: int):
    """Arial do sistema (Windows ou Mac); sem ela, a fonte embutida do Pillow."""
    for arq in ("C:/Windows/Fonts/arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
                "/Library/Fonts/Arial.ttf"):
        if os.path.exists(arq):
            return ImageFont.truetype(arq, size)
    return ImageFont.load_default()


def get_font(font_path: str, size: int) -> ImageFont.FreeTypeFont:
    key = (font_path, size)
    if key not in _font_cache:
        try:
            _font_cache[key] = ImageFont.truetype(font_path, size)
        except Exception:
            _font_cache[key] = _fonte_reserva(size)
    return _font_cache[key]


# ══════════════════════════════════════════════════════════════════════
#  ESTILOS / TEMPLATES
# ══════════════════════════════════════════════════════════════════════

STYLES = {
    "clean_serif": {
        "name": "Clean Serif (Canva Style)",
        "description": "Fundo creme, serif bold, destaque dourado, linha vertical",
        "width": 1080,
        "height": 1350,
        "bg_color": "#F5E0B8",
        "text_color": "#2C1810",
        "highlight_color": "#D4881A",
        "handle_color": "#4A4A4A",
        "line_color": "#2C1810",
        "line_width": 4,
        "font_main": str(FONTS_DIR / "Playfair Display" / "playfair-display.bold.ttf"),
        "font_main_italic": str(FONTS_DIR / "Playfair Display" / "playfair-display.bold-italic.ttf"),
        "font_handle": str(FONTS_DIR / "Libre Baskerville" / "LibreBaskerville-Regular.ttf"),
        "font_size_title": 72,
        "font_size_quote": 62,
        "font_size_body": 58,
        "font_size_handle": 28,
        "padding_x": 140,
        "padding_y": 120,
        "line_x_offset": 100,
        "swipe_icon": True,
    },
    "dark_modern": {
        "name": "Dark Modern",
        "description": "Fundo escuro, sans-serif, destaque cyan, minimalista",
        "width": 1080,
        "height": 1350,
        "bg_color": "#0B0F1A",
        "text_color": "#EAEAEA",
        "highlight_color": "#00D4AA",
        "handle_color": "#888888",
        "line_color": "#00D4AA",
        "line_width": 4,
        "font_main": str(FONTS_DIR / "Merriweather Regular" / "Merriweather-Bold.ttf"),
        "font_main_italic": str(FONTS_DIR / "Merriweather Regular" / "Merriweather-BoldIt.ttf"),
        "font_handle": str(FONTS_DIR / "Merriweather Regular" / "Merriweather-Regular.ttf"),
        "font_size_title": 68,
        "font_size_quote": 58,
        "font_size_body": 54,
        "font_size_handle": 26,
        "padding_x": 140,
        "padding_y": 120,
        "line_x_offset": 100,
        "swipe_icon": True,
    },
    "warm_elegant": {
        "name": "Warm Elegant",
        "description": "Fundo terracota suave, serif clássico, destaque branco",
        "width": 1080,
        "height": 1350,
        "bg_color": "#C4856A",
        "text_color": "#FFFFFF",
        "highlight_color": "#FFF3E0",
        "handle_color": "#FFE0CC",
        "line_color": "#FFFFFF",
        "line_width": 3,
        "font_main": str(FONTS_DIR / "Libre Baskerville" / "LibreBaskerville-Bold.ttf"),
        "font_main_italic": str(FONTS_DIR / "Libre Baskerville" / "LibreBaskerville-Italic.ttf"),
        "font_handle": str(FONTS_DIR / "Libre Baskerville" / "LibreBaskerville-Regular.ttf"),
        "font_size_title": 68,
        "font_size_quote": 58,
        "font_size_body": 54,
        "font_size_handle": 26,
        "padding_x": 140,
        "padding_y": 120,
        "line_x_offset": 100,
        "swipe_icon": True,
    },
}


# ══════════════════════════════════════════════════════════════════════
#  RENDERING ENGINE
# ══════════════════════════════════════════════════════════════════════

def hex_to_rgb(h: str) -> tuple:
    h = h.lstrip("#")
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """Quebra texto em linhas que cabem na largura máxima."""
    words = text.split()
    lines = []
    current = ""
    for w in words:
        test = f"{current} {w}".strip()
        bbox = font.getbbox(test)
        if bbox[2] - bbox[0] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = w
    if current:
        lines.append(current)
    return lines or [""]


def parse_highlight(text: str) -> list[tuple[str, bool]]:
    """Parse texto com **destaque** em segmentos [(texto, is_highlight), ...]"""
    parts = []
    pattern = re.compile(r'\*\*(.*?)\*\*')
    last = 0
    for m in pattern.finditer(text):
        if m.start() > last:
            parts.append((text[last:m.start()], False))
        parts.append((m.group(1), True))
        last = m.end()
    if last < len(text):
        parts.append((text[last:], False))
    return parts if parts else [(text, False)]


def draw_text_with_highlights(draw: ImageDraw.ImageDraw, text: str,
                               font: ImageFont.FreeTypeFont, x: int, y: int,
                               max_width: int, style: dict,
                               line_height_mult: float = 1.35) -> int:
    """Desenha texto com palavras **destacadas** em cor diferente. Retorna y final."""
    text_color = hex_to_rgb(style["text_color"])
    hl_color = hex_to_rgb(style["highlight_color"])

    # Primeiro, quebrar em linhas respeitando max_width
    # Precisamos processar palavra por palavra considerando highlights
    segments = parse_highlight(text)

    # Achatar em lista de (palavra, is_highlight)
    word_list = []
    for seg_text, is_hl in segments:
        for w in seg_text.split():
            word_list.append((w, is_hl))

    # Quebrar em linhas
    lines_data = []  # cada linha = [(word, is_hl), ...]
    current_line = []
    current_width = 0
    space_w = font.getbbox(" ")[2] - font.getbbox(" ")[0]

    for word, is_hl in word_list:
        w_bbox = font.getbbox(word)
        w_width = w_bbox[2] - w_bbox[0]
        test_width = current_width + (space_w if current_line else 0) + w_width

        if test_width <= max_width or not current_line:
            current_line.append((word, is_hl))
            current_width = test_width
        else:
            lines_data.append(current_line)
            current_line = [(word, is_hl)]
            current_width = w_width

    if current_line:
        lines_data.append(current_line)

    # Calcular line height
    sample_bbox = font.getbbox("Ag")
    line_h = int((sample_bbox[3] - sample_bbox[1]) * line_height_mult)

    # Desenhar cada linha
    cy = y
    for line_words in lines_data:
        cx = x
        for i, (word, is_hl) in enumerate(line_words):
            color = hl_color if is_hl else text_color
            draw.text((cx, cy), word, font=font, fill=color)
            w_bbox = font.getbbox(word)
            cx += (w_bbox[2] - w_bbox[0]) + space_w
        cy += line_h

    return cy


def draw_swipe_icon(draw: ImageDraw.ImageDraw, x: int, y: int, color: tuple, size: int = 40):
    """Desenha ícone de swipe simplificado."""
    # Seta para direita
    arrow_color = (*color, 180)
    # Círculo
    draw.ellipse([x-size, y-size, x+size, y+size], outline=color, width=3)
    # Seta →
    ax = x - size//3
    ay = y
    draw.line([(ax, ay), (ax + size//1.5, ay)], fill=color, width=3)
    draw.line([(ax + size//3, ay - size//4), (ax + size//1.5, ay)], fill=color, width=3)
    draw.line([(ax + size//3, ay + size//4), (ax + size//1.5, ay)], fill=color, width=3)


def render_slide(slide_data: dict, style_id: str, slide_num: int, total: int,
                 handle: str = "") -> Image.Image:
    """
    Renderiza um slide do carrossel.

    slide_data pode ter:
      - type: "cover" | "content" | "cta"
      - title: texto principal (cover)
      - quote: texto entre aspas (content)
      - body: explicação em parênteses (content)
      - text: texto livre (cta)

    Use **palavra** para destacar em cor diferente.
    """
    s = STYLES.get(style_id, STYLES["clean_serif"])
    W, H = s["width"], s["height"]

    img = Image.new("RGB", (W, H), hex_to_rgb(s["bg_color"]))
    draw = ImageDraw.Draw(img)

    font_main = get_font(s["font_main"], s["font_size_title"])
    font_quote = get_font(s["font_main_italic"], s["font_size_quote"])
    font_body = get_font(s["font_main"], s["font_size_body"])
    font_handle = get_font(s["font_handle"], s["font_size_handle"])

    px = s["padding_x"]
    py = s["padding_y"]
    line_x = s["line_x_offset"]
    max_text_w = W - px - line_x - 40

    text_color = hex_to_rgb(s["text_color"])
    hl_color = hex_to_rgb(s["highlight_color"])
    line_color = hex_to_rgb(s["line_color"])
    handle_color = hex_to_rgb(s["handle_color"])

    slide_type = slide_data.get("type", "content")

    # ── Linha vertical ──
    line_top = py + 60
    line_bottom = H - py - 80
    draw.line([(line_x, line_top), (line_x, line_bottom)],
              fill=line_color, width=s["line_width"])

    text_x = px

    if slide_type == "cover":
        # Slide de capa — título grande centralizado verticalmente
        title = slide_data.get("title", "")
        font_cover = get_font(s["font_main"], s["font_size_title"])

        # Calcular altura total do texto para centralizar
        lines = wrap_text(title.replace("**", ""), font_cover, max_text_w)
        sample_h = font_cover.getbbox("Ag")[3] - font_cover.getbbox("Ag")[1]
        total_h = int(len(lines) * sample_h * 1.35)

        start_y = (H - total_h) // 2 - 40

        end_y = draw_text_with_highlights(draw, title, font_cover, text_x, start_y,
                                           max_text_w, s, line_height_mult=1.35)

    elif slide_type == "content":
        quote = slide_data.get("quote", "")
        body = slide_data.get("body", "")

        # Posicionar no centro vertical
        font_q = get_font(s["font_main_italic"], s["font_size_quote"])
        font_b = get_font(s["font_main"], s["font_size_body"])

        # Estimar altura total
        q_lines = wrap_text(quote.replace("**", ""), font_q, max_text_w)
        b_lines = wrap_text(body.replace("**", ""), font_b, max_text_w)
        q_sample = font_q.getbbox("Ag")[3] - font_q.getbbox("Ag")[1]
        b_sample = font_b.getbbox("Ag")[3] - font_b.getbbox("Ag")[1]
        total_h = int(len(q_lines) * q_sample * 1.35 + 40 + len(b_lines) * b_sample * 1.35)

        start_y = (H - total_h) // 2 - 20

        # Quote com aspas
        if quote:
            q_text = f"\u201C{quote}\u201D" if not quote.startswith("\u201C") else quote
            end_y = draw_text_with_highlights(draw, q_text, font_q, text_x, start_y,
                                               max_text_w, s)
        else:
            end_y = start_y

        # Body entre parênteses
        if body:
            b_text = f"({body})" if not body.startswith("(") else body
            draw_text_with_highlights(draw, b_text, font_b, text_x, end_y + 30,
                                       max_text_w, s)

    elif slide_type == "cta":
        # Slide de CTA — texto centralizado
        text = slide_data.get("text", "")
        font_cta = get_font(s["font_main"], s["font_size_body"])

        lines = wrap_text(text.replace("**", ""), font_cta, max_text_w)
        sample_h = font_cta.getbbox("Ag")[3] - font_cta.getbbox("Ag")[1]
        total_h = int(len(lines) * sample_h * 1.35)
        start_y = (H - total_h) // 2 - 20

        draw_text_with_highlights(draw, text, font_cta, text_x, start_y,
                                   max_text_w, s)

    # ── Handle ──
    if handle:
        handle_text = handle if handle.startswith("@") else f"@{handle}"
        draw.text((text_x, H - py - 20), handle_text,
                  font=font_handle, fill=handle_color)

    # ── Swipe icon (não no último slide) ──
    if s.get("swipe_icon") and slide_num < total:
        draw_swipe_icon(draw, W - 80, H - 100, hex_to_rgb(s["text_color"]), 30)

    return img


def generate_carousel(slides: list[dict], style_id: str = "clean_serif",
                       handle: str = "", save: bool = True) -> list[dict]:
    """
    Gera um carrossel completo.

    slides: lista de dicts com os dados de cada slide
    Retorna lista de {index, base64, path}
    """
    results = []
    total = len(slides)

    for i, slide in enumerate(slides):
        img = render_slide(slide, style_id, i + 1, total, handle)

        # Base64 para preview
        buf = io.BytesIO()
        img.save(buf, format="PNG", quality=95)
        b64 = base64.b64encode(buf.getvalue()).decode()

        result = {"index": i + 1, "base64": b64, "path": ""}

        if save:
            fname = f"slide_{i+1:02d}.png"
            fpath = OUTPUT_DIR / fname
            img.save(str(fpath), "PNG", quality=95)
            result["path"] = str(fpath)

        results.append(result)

    return results


def generate_zip(slides_data: list[dict]) -> bytes:
    """Gera ZIP com todos os slides PNG."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for s in slides_data:
            if s.get("base64"):
                img_bytes = base64.b64decode(s["base64"])
                zf.writestr(f"slide_{s['index']:02d}.png", img_bytes)
    return buf.getvalue()


def get_styles() -> list[dict]:
    """Retorna lista de estilos disponíveis."""
    return [
        {"id": k, "name": v["name"], "description": v["description"]}
        for k, v in STYLES.items()
    ]


# ══════════════════════════════════════════════════════════════════════
#  TEMPLATES DE CONTEÚDO (para geração rápida)
# ══════════════════════════════════════════════════════════════════════

def text_to_slides(raw_text: str, slide_separator: str = "---") -> list[dict]:
    """
    Converte texto bruto em slides estruturados.

    Formato esperado:
      COVER: Texto da capa com **destaque**
      ---
      "Frase entre aspas com **destaque**"
      (Explicação do significado)
      ---
      "Outra frase com **destaque**"
      (Outra explicação)
      ---
      CTA: Texto final com **call to action**

    Ou formato simples (cada bloco separado por ---):
      Texto do slide 1
      ---
      Texto do slide 2
    """
    blocks = [b.strip() for b in raw_text.split(slide_separator) if b.strip()]
    slides = []

    for i, block in enumerate(blocks):
        lines = [l.strip() for l in block.split("\n") if l.strip()]

        if not lines:
            continue

        first = lines[0]

        # Detectar tipo
        if first.upper().startswith("COVER:") or first.upper().startswith("CAPA:"):
            slides.append({
                "type": "cover",
                "title": first.split(":", 1)[1].strip()
            })
        elif first.upper().startswith("CTA:") or first.upper().startswith("FINAL:"):
            slides.append({
                "type": "cta",
                "text": first.split(":", 1)[1].strip() +
                       (" " + " ".join(lines[1:]) if len(lines) > 1 else "")
            })
        elif first.startswith('"') or first.startswith('\u201C'):
            # Formato quote + body
            quote = first.strip('""\u201C\u201D')
            body = ""
            if len(lines) > 1:
                body = " ".join(lines[1:]).strip("()")
            slides.append({
                "type": "content",
                "quote": quote,
                "body": body
            })
        else:
            # Auto-detect: primeiro bloco = cover, último = cta, meio = content
            if i == 0:
                slides.append({"type": "cover", "title": " ".join(lines)})
            elif i == len(blocks) - 1 and len(blocks) > 2:
                slides.append({"type": "cta", "text": " ".join(lines)})
            else:
                # Tentar separar quote/body
                if len(lines) >= 2:
                    slides.append({
                        "type": "content",
                        "quote": lines[0],
                        "body": " ".join(lines[1:])
                    })
                else:
                    slides.append({
                        "type": "content",
                        "quote": lines[0],
                        "body": ""
                    })

    return slides
