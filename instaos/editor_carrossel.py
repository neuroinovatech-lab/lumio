# -*- coding: utf-8 -*-
"""Editor de carrossel do Lumio.

A Dra abre um carrossel já gerado (da semana ou avulso), muda texto, slides, estilo
e foto, e salva: os PNGs são refeitos com o mesmo motor da skill carousel-dra
(scripts/carrossel.py), e o pacote da semana é refeito com os slides novos.

A prévia usa o MESMO HTML do motor (pagina() + ajuste automático de texto), então o
que aparece no editor é o que sai no PNG. Só troca de onde vêm fontes e fotos:
no PNG são file:// e base64; na prévia vêm do servidor (/api/editor/fonte|foto).

Cada carrossel é identificado pela PASTA dele (relativa a exports/), que tem o
roteiro.json. O primeiro salvamento guarda o roteiro gerado pela IA em
_historico/roteiro_original.json, e cada salvamento guarda o anterior ali.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import sys
import threading
from pathlib import Path
from urllib.parse import quote, unquote

BASE = Path(__file__).resolve().parent
EXPORTS = BASE / "ig_scrape_out" / "exports"
sys.path.insert(0, str(BASE))
import maquina  # noqa: E402  (acha a skill no zero-one ou no repositório lumio)
SKILL_SCRIPTS = maquina.pasta_skill_carrossel() / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))
import carrossel as C  # noqa: E402

_LOCK = threading.Lock()  # o motor usa globais (foto_uri) e um Chrome por vez
_SEMANA = re.compile(r"^\d{4}-\d{2}-\d{2}$")

ESTILOS = {
    "manifesto": "Manifesto", "perguntas": "Perguntas", "ilustrado": "Ilustrado",
    "editorial": "Editorial", "condensado": "Condensado", "respostas": "Respondendo vocês",
    "noite": "Noite (serviço)",
}


class ErroEditor(ValueError):
    pass


def pasta_de(rel: str) -> Path:
    """Valida o caminho vindo da tela: tem que ficar dentro de exports/ e ter roteiro.json."""
    p = (EXPORTS / (rel or "")).resolve()
    if EXPORTS.resolve() not in p.parents or not (p / "roteiro.json").is_file():
        raise ErroEditor("Carrossel não encontrado.")
    return p


def _semana_de(pasta: Path):
    rel = pasta.relative_to(EXPORTS.resolve()).parts
    return EXPORTS / rel[0] if rel and _SEMANA.match(rel[0]) else None


def _job(semana: Path, pasta: Path):
    cj = semana / "carousels.json"
    if not cj.exists():
        return None, None
    dados = json.loads(cj.read_text(encoding="utf-8"))
    jobs = dados.get("jobs", []) if isinstance(dados, dict) else dados
    alvo = pasta.relative_to(semana.resolve()).as_posix()
    for j in jobs:
        if isinstance(j, dict) and j.get("dir") == alvo:
            return dados, j
    return dados, None


def fotos() -> list:
    if not C.FOTOS.is_dir():  # dono sem fotos: os estilos com foto ficam sem
        return []
    return sorted(p.name for p in C.FOTOS.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))


def abrir(rel: str) -> dict:
    pasta = pasta_de(rel)
    roteiro = json.loads((pasta / "roteiro.json").read_text(encoding="utf-8"))
    titulo = ""
    semana = _semana_de(pasta)
    if semana:
        _, j = _job(semana, pasta)
        titulo = (j or {}).get("title", "")
    elif (pasta / "_meta.json").exists():
        try:
            titulo = json.loads((pasta / "_meta.json").read_text(encoding="utf-8")).get("tema", "")
        except Exception:
            pass
    return {"pasta": rel, "titulo": titulo or pasta.name, "roteiro": roteiro,
            "tem_original": (pasta / "_historico" / "roteiro_original.json").exists(),
            "livre": tem_livre(pasta), "familias": FAMILIAS,
            "estilos": ESTILOS, "fotos": fotos(), "icones": sorted(C.ICONES),
            "semana": semana.name if semana else None}


def previa(roteiro: dict, i: int) -> str:
    """HTML de UM slide (1-based), igual ao do PNG, com fontes e fotos servidas pelo Lumio."""
    estilo = roteiro.get("estilo")
    if estilo not in C.CSS:
        raise ErroEditor(f"Estilo desconhecido: {estilo}")
    slides = roteiro.get("slides") or []
    if not 1 <= i <= len(slides):
        raise ErroEditor("Slide fora da lista.")
    with _LOCK:
        real = C.foto_uri
        C.foto_uri = lambda nome: (f"/api/editor/foto/{quote(Path(nome).name)}" if nome else "")
        try:
            h = C.pagina(estilo, slides[i - 1], i, len(slides), roteiro)
        finally:
            C.foto_uri = real
    return h.replace(C.FONTES.as_uri() + "/", "/api/editor/fonte/")


def arquivo_fonte(nome: str) -> Path:
    p = (C.FONTES / Path(nome).name)
    if not p.is_file():
        raise ErroEditor("Fonte não encontrada.")
    return p


def arquivo_foto(nome: str) -> Path:
    p = (C.FOTOS / Path(nome).name)
    if not p.is_file():
        raise ErroEditor("Foto não encontrada.")
    return p


def _validar(roteiro: dict):
    if roteiro.get("estilo") not in C.CSS:
        raise ErroEditor("Escolha um dos estilos da Dra.")
    slides = roteiro.get("slides")
    if not isinstance(slides, list) or not slides:
        raise ErroEditor("O carrossel precisa de pelo menos um slide.")
    if len(slides) > 20:
        raise ErroEditor("O Instagram aceita até 20 slides.")
    for s in slides:
        if s.get("foto") and not (C.FOTOS / Path(s["foto"]).name).is_file():
            raise ErroEditor(f"Foto não encontrada: {s['foto']}")


def salvar(rel: str, roteiro: dict, titulo: str = "", refazer_pacote=None) -> dict:
    """Guarda o roteiro, refaz os PNGs e (se for de uma semana) o carousels.json e o pacote."""
    pasta = pasta_de(rel)
    _validar(roteiro)
    if tem_livre(pasta):
        raise ErroEditor("Este carrossel está na edição livre. Para editar pelo formulário, use 'Voltar ao modelo'.")
    hist = pasta / "_historico"
    hist.mkdir(exist_ok=True)
    atual = pasta / "roteiro.json"
    if not (hist / "roteiro_original.json").exists():
        shutil.copy2(atual, hist / "roteiro_original.json")
    shutil.copy2(atual, hist / f"roteiro_{dt.datetime.now():%Y-%m-%d_%H-%M-%S}.json")

    with _LOCK:
        pngs = C.render(roteiro, pasta, verbose=False)
        ajustes = list(getattr(C.render, "ajustes", []))

    meta = pasta / "_meta.json"  # carrossel avulso (página Carrossel Visual)
    if meta.exists():
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
            m["estilo"] = roteiro["estilo"]
            if titulo.strip():
                m["tema"] = titulo.strip()
            meta.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass

    aviso, pacote = "", False
    semana = _semana_de(pasta)
    if semana:
        dados, j = _job(semana, pasta)
        if j is not None:
            j["style_used"] = roteiro["estilo"]
            j["slides"] = len(pngs)
            if titulo.strip():
                j["title"] = titulo.strip()
            j["editado_em"] = dt.datetime.now().isoformat(timespec="seconds")
            (semana / "carousels.json").write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
        if refazer_pacote:
            try:
                pacote = bool(refazer_pacote(semana))
            except Exception as e:  # o carrossel já está salvo; o pacote é refeito no próximo salvar
                aviso = f"Os slides foram salvos, mas o pacote não foi refeito: {e}"
    apertados = [i for i, k in enumerate(ajustes, 1) if k is not None and k < 0.75]
    return {"ok": True, "slides": len(pngs), "apertados": apertados, "pacote": pacote, "aviso": aviso,
            "tem_original": True}


def restaurar_original(rel: str, refazer_pacote=None) -> dict:
    pasta = pasta_de(rel)
    orig = pasta / "_historico" / "roteiro_original.json"
    if not orig.exists():
        raise ErroEditor("Este carrossel ainda não foi editado.")
    _guardar_livre(pasta)
    return salvar(rel, json.loads(orig.read_text(encoding="utf-8")), refazer_pacote=refazer_pacote)


# ═════════════════════════════ EDIÇÃO LIVRE ═════════════════════════════
# Na edição livre o slide deixa de ser roteiro (modelo) e vira HTML que a Dra mexe
# à vontade no GrapesJS: fonte, cor, tamanho, posição, imagens. Cada slide guarda
#   base_css  = o CSS do estilo (fontes + BASE + estilo), congelado ao entrar
#   html      = o corpo do slide, como o GrapesJS devolve
#   css       = as mudanças que ela fez (regras por elemento)
# em <pasta>/livre/slides.json. O PNG sai do mesmo Chrome do motor.

LIVRE_MAX_SLIDES = 20
_IMG_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def _livre_dir(pasta: Path) -> Path:
    return pasta / "livre"


def tem_livre(pasta: Path) -> bool:
    return (_livre_dir(pasta) / "slides.json").is_file()


def _guardar_livre(pasta: Path):
    """Tira a edição livre do caminho (vai para o histórico, não é apagada)."""
    lv = _livre_dir(pasta)
    if lv.exists():
        hist = pasta / "_historico"
        hist.mkdir(exist_ok=True)
        shutil.move(str(lv), str(hist / f"livre_{dt.datetime.now():%Y-%m-%d_%H-%M-%S}"))


def livre_abrir(rel: str) -> dict:
    pasta = pasta_de(rel)
    if not tem_livre(pasta):
        return {"slides": None}
    d = json.loads((_livre_dir(pasta) / "slides.json").read_text(encoding="utf-8"))
    return {"slides": d.get("slides") or []}


_ORIGEM = re.compile(r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?(?=/api/)")
_SCRIPT = re.compile(r"<script\b.*?</script\s*>", re.I | re.S)


def _doc_livre(sl: dict, pasta: Path) -> str:
    """Documento completo de UM slide livre, com fontes e fotos em arquivo (para o Chrome)."""
    def troca(s: str) -> str:
        s = _ORIGEM.sub("", s or "")
        s = s.replace("/api/editor/fonte/", C.FONTES.as_uri() + "/")
        s = re.sub(r"/api/editor/foto/([^\"')\s&]+)",
                   lambda m: C.foto_uri(Path(unquote(m.group(1))).name), s)
        s = re.sub(r"/api/editor/livre/img\?pasta=[^\"')\s]*?(?:&amp;|&)nome=([\w.-]+)",
                   lambda m: (_livre_dir(pasta) / "img" / Path(m.group(1)).name).as_uri(), s)
        return _SCRIPT.sub("", s)
    css = troca(sl.get("base_css", "")) + "\n" + troca(sl.get("css", ""))
    return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">{C.GOOGLE}'
            f'<style>{css}</style></head><body>{troca(sl.get("html", ""))}</body></html>')


def _validar_livre(slides):
    if not isinstance(slides, list) or not slides:
        raise ErroEditor("O carrossel precisa de pelo menos um slide.")
    if len(slides) > LIVRE_MAX_SLIDES:
        raise ErroEditor("O Instagram aceita até 20 slides.")
    for s in slides:
        if not isinstance(s, dict) or not isinstance(s.get("html"), str):
            raise ErroEditor("Slide inválido.")
        if sum(len(s.get(k) or "") for k in ("html", "css", "base_css")) > 4_000_000:
            raise ErroEditor("Um dos slides ficou grande demais. Use imagens menores.")


def _render_livre(pasta: Path, slides: list) -> list:
    import base64, tempfile, time
    tmp = Path(tempfile.mkdtemp(prefix="carrossel_livre_"))
    d = C._driver()
    pngs = []
    try:
        for i, sl in enumerate(slides, 1):
            h = tmp / f"{i:02d}.html"
            h.write_text(_doc_livre(sl, pasta), encoding="utf-8")
            d.get(h.as_uri())
            d.set_script_timeout(20)
            d.execute_async_script(
                "const cb=arguments[arguments.length-1];"
                "const imgs=[...document.images].map(i=>i.complete?0:new Promise(r=>{i.onload=i.onerror=r;}));"
                "Promise.all([document.fonts.ready,...imgs]).then(()=>setTimeout(cb,250));")
            shot = d.execute_cdp_cmd("Page.captureScreenshot", {"format": "png", "clip": {
                "x": 0, "y": 0, "width": C.W, "height": C.H, "scale": 1}})
            p = pasta / f"{i:02d}.png"
            p.write_bytes(base64.b64decode(shot["data"]))
            pngs.append(p)
    finally:
        d.quit()
        shutil.rmtree(tmp, ignore_errors=True)
    for velho in pasta.glob("[0-9][0-9].png"):
        if velho not in pngs:
            velho.unlink()
    C._previa(pngs, pasta / "_previa.jpg")
    return pngs


def _depois_de_render(pasta: Path, n: int, titulo: str, estilo, refazer_pacote) -> dict:
    """Atualiza o carousels.json (ou _meta.json) e refaz o pacote da semana."""
    meta = pasta / "_meta.json"
    if meta.exists():
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
            if estilo:
                m["estilo"] = estilo
            if titulo.strip():
                m["tema"] = titulo.strip()
            meta.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
    aviso, pacote = "", False
    semana = _semana_de(pasta)
    if semana:
        dados, j = _job(semana, pasta)
        if j is not None:
            if estilo:
                j["style_used"] = estilo
            j["slides"] = n
            if titulo.strip():
                j["title"] = titulo.strip()
            j["editado_em"] = dt.datetime.now().isoformat(timespec="seconds")
            (semana / "carousels.json").write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
        if refazer_pacote:
            try:
                pacote = bool(refazer_pacote(semana))
            except Exception as e:
                aviso = f"Os slides foram salvos, mas o pacote não foi refeito: {e}"
    return {"pacote": pacote, "aviso": aviso}


def livre_salvar(rel: str, slides: list, titulo: str = "", refazer_pacote=None) -> dict:
    pasta = pasta_de(rel)
    _validar_livre(slides)
    hist = pasta / "_historico"
    hist.mkdir(exist_ok=True)
    if not (hist / "roteiro_original.json").exists():
        shutil.copy2(pasta / "roteiro.json", hist / "roteiro_original.json")
    lv = _livre_dir(pasta)
    lv.mkdir(exist_ok=True)
    atual = lv / "slides.json"
    if atual.exists():
        shutil.copy2(atual, hist / f"livre_slides_{dt.datetime.now():%Y-%m-%d_%H-%M-%S}.json")
    limpos = [{"base_css": s.get("base_css") or "", "html": s.get("html") or "", "css": s.get("css") or ""}
              for s in slides]
    atual.write_text(json.dumps({"slides": limpos, "salvo_em": dt.datetime.now().isoformat(timespec="seconds")},
                                ensure_ascii=False), encoding="utf-8")
    with _LOCK:
        pngs = _render_livre(pasta, limpos)
    extra = _depois_de_render(pasta, len(pngs), titulo, None, refazer_pacote)
    return {"ok": True, "slides": len(pngs), "tem_original": True, **extra}


def livre_descartar(rel: str, refazer_pacote=None) -> dict:
    """Volta ao modelo: a edição livre vai para o histórico e os PNGs saem do roteiro."""
    pasta = pasta_de(rel)
    _guardar_livre(pasta)
    roteiro = json.loads((pasta / "roteiro.json").read_text(encoding="utf-8"))
    return salvar(rel, roteiro, refazer_pacote=refazer_pacote)


def livre_imagem(rel: str, nome: str, dados_b64: str) -> dict:
    """Guarda uma imagem que a Dra subiu do computador, dentro da pasta do carrossel."""
    import base64, hashlib
    pasta = pasta_de(rel)
    ext = Path(nome or "").suffix.lower()
    if ext not in _IMG_EXT:
        raise ErroEditor("Use uma imagem JPG, PNG ou WEBP.")
    if "," in (dados_b64 or "")[:100]:
        dados_b64 = dados_b64.split(",", 1)[1]
    try:
        bruto = base64.b64decode(dados_b64, validate=True)
    except Exception:
        raise ErroEditor("Não consegui ler a imagem.")
    if len(bruto) > 15 * 1024 * 1024:
        raise ErroEditor("Imagem grande demais (máximo 15 MB).")
    pasta_img = _livre_dir(pasta) / "img"
    pasta_img.mkdir(parents=True, exist_ok=True)
    arq = pasta_img / (hashlib.sha1(bruto).hexdigest()[:16] + (".jpg" if ext == ".jpeg" else ext))
    if not arq.exists():
        arq.write_bytes(bruto)
    return {"nome": arq.name, "url": f"/api/editor/livre/img?pasta={quote(rel)}&nome={arq.name}"}


def livre_imagens(rel: str) -> list:
    pasta = pasta_de(rel)
    pasta_img = _livre_dir(pasta) / "img"
    if not pasta_img.is_dir():
        return []
    return [f"/api/editor/livre/img?pasta={quote(rel)}&nome={p.name}"
            for p in sorted(pasta_img.iterdir()) if p.suffix.lower() in _IMG_EXT]


def arquivo_img_livre(rel: str, nome: str) -> Path:
    p = _livre_dir(pasta_de(rel)) / "img" / Path(nome).name
    if not p.is_file() or p.suffix.lower() not in _IMG_EXT:
        raise ErroEditor("Imagem não encontrada.")
    return p


FAMILIAS = sorted({f for f, *_ in C._FACES}) + ["Fraunces"]


# ═════════════════════════════ EDITOR DENTRO DO PACOTE ═════════════════════════════
# O Pacote_Cliente (HTML que vai para a Dra) leva o editor junto: cada carrossel ganha
# "Editar" e "Baixar PNGs (1080×1350)". Dentro do bloco: os carrosséis congelados como na
# edição livre, as fontes em base64, as fotos da Dra, GrapesJS, html-to-image e JSZip.
# "Salvar cópia" baixa o próprio pacote com as mudanças. Abre sem o Lumio (file://).

VENDOR = BASE / "vendor"
MODELO_BLOCO = BASE / "editor_pacote.html"
_FONT_FACE = re.compile(r"@font-face\s*\{[^}]*\}", re.I)
_GOOGLE_URL = re.search(r'href="([^"]+)"', C.GOOGLE).group(1)


def _data_uri(p: Path, mime: str = "") -> str:
    import base64
    mime = mime or _IMG_EXT.get(p.suffix.lower(), "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def _fontes_embutidas() -> str:
    out = []
    for fam, arq, peso, estilo in C._FACES:
        p = C.FONTES / arq
        if p.exists():
            out.append(f"@font-face{{font-family:'{fam}';src:url({_data_uri(p, 'font/ttf')}) format('truetype');"
                       f"font-weight:{peso};font-style:{estilo};font-display:block}}")
    return "\n".join(out)


def _livre_embutido(sl: dict, pasta: Path) -> dict:
    """Slide salvo na edição livre, com fotos e imagens dentro do próprio HTML."""
    def img_livre(m):
        p = _livre_dir(pasta) / "img" / Path(m.group(1)).name
        return _data_uri(p) if p.is_file() else ""

    def foto(m):
        p = C.FOTOS / Path(unquote(m.group(1))).name
        return _data_uri(p, "image/png" if p.suffix.lower() == ".png" else "image/jpeg") if p.is_file() else ""

    def troca(s: str) -> str:
        s = _ORIGEM.sub("", s or "")
        s = re.sub(r"/api/editor/foto/([^\"')\s&]+)", foto, s)
        s = re.sub(r"/api/editor/livre/img\?pasta=[^\"')\s]*?(?:&amp;|&)nome=([\w.-]+)", img_livre, s)
        return _SCRIPT.sub("", s)
    return {"base_css": _FONT_FACE.sub("", troca(sl.get("base_css"))), "html": troca(sl.get("html")),
            "css": troca(sl.get("css"))}


def _congelar_modelo(d, roteiro: dict, tmp: Path, prefixo: str) -> list:
    """Monta cada slide pelo motor (o mesmo HTML do PNG), deixa o ajuste de texto rodar e congela."""
    import time
    estilo, slides = roteiro["estilo"], roteiro["slides"]
    out = []
    for i, s in enumerate(slides, 1):
        h = tmp / f"{prefixo}_{i:02d}.html"
        h.write_text(C.pagina(estilo, s, i, len(slides), roteiro), encoding="utf-8")
        d.get(h.as_uri())
        for _ in range(100):
            if d.execute_script("return document.body.getAttribute('data-pronto')") == "1":
                break
            time.sleep(0.1)
        css, corpo = d.execute_script(
            "const css=[...document.querySelectorAll('style')].map(s=>s.textContent).join('\\n');"
            "document.querySelectorAll('script').forEach(s=>s.remove());"
            "return [css, document.body.innerHTML.trim()];")
        out.append({"base_css": _FONT_FACE.sub("", css), "html": corpo, "css": ""})
    return out


def _itens_da_semana(semana: Path) -> list:
    """(pasta, título, ci) de cada carrossel; ci = posição no carousels.json (= carousel-{ci} no pacote)."""
    cj = semana / "carousels.json"
    if not cj.exists():
        return []
    dados = json.loads(cj.read_text(encoding="utf-8"))
    jobs = [j for j in (dados.get("jobs", []) if isinstance(dados, dict) else dados) if isinstance(j, dict)]
    itens = []
    for ci, j in enumerate(jobs):
        if j.get("formato") == "png" and j.get("dir"):
            p = (semana / j["dir"]).resolve()
            if semana.resolve() in p.parents and (p / "roteiro.json").is_file():
                itens.append((p, j.get("title") or p.name, ci))
    return itens


def bloco_editor(semana: Path) -> str:
    """HTML (estilo + editor + dados + bibliotecas) para colar antes do </body> do pacote.
    Devolve "" se a semana não tem carrossel em PNG."""
    import tempfile
    semana = Path(semana)
    itens = _itens_da_semana(semana)
    if not itens:
        return ""
    carrosseis = []
    with _LOCK:
        d, tmp = None, Path(tempfile.mkdtemp(prefix="carrossel_pacote_"))
        try:
            for pasta, tit, ci in itens:
                roteiro = json.loads((pasta / "roteiro.json").read_text(encoding="utf-8"))
                if tem_livre(pasta):
                    salvos = json.loads((_livre_dir(pasta) / "slides.json").read_text(encoding="utf-8"))
                    slides = [_livre_embutido(s, pasta) for s in salvos.get("slides") or []]
                else:
                    if roteiro.get("estilo") not in C.CSS:
                        continue
                    d = d or C._driver()
                    slides = _congelar_modelo(d, roteiro, tmp, f"c{ci:02d}")
                carrosseis.append({"ci": ci, "titulo": tit, "estilo": ESTILOS.get(roteiro.get("estilo"), ""),
                                   "arquivo": re.sub(r"[^\w-]+", "_", pasta.name)[:60], "slides": slides})
        finally:
            if d:
                d.quit()
            shutil.rmtree(tmp, ignore_errors=True)
    if not carrosseis:
        return ""

    fotos_uri = []
    for n in fotos():
        p = C.FOTOS / n
        fotos_uri.append({"nome": n, "src": _data_uri(p, "image/png" if p.suffix.lower() == ".png" else "image/jpeg")})
    dados = {"familias": FAMILIAS, "google": _GOOGLE_URL, "fotos": fotos_uri, "carrosseis": carrosseis,
             "gerado_em": dt.datetime.now().isoformat(timespec="minutes")}

    def js(p: Path) -> str:   # biblioteca dentro de <script>: não pode fechar a tag
        return p.read_text(encoding="utf-8").replace("</script", "<\\/script")
    partes = {
        "/*__GJS_CSS__*/": (VENDOR / "grapesjs" / "grapes.min.css").read_text(encoding="utf-8"),
        "/*__GJS_JS__*/": js(VENDOR / "grapesjs" / "grapes.min.js"),
        "/*__JSZIP__*/": js(VENDOR / "jszip" / "jszip.min.js"),
        "/*__H2I__*/": js(VENDOR / "html-to-image" / "html-to-image.js"),
        "/*__FONTES__*/": _fontes_embutidas(),
        "/*__DADOS__*/": json.dumps(dados, ensure_ascii=False).replace("<", "\\u003c"),
    }
    # troca numa passada só (o conteúdo trocado nunca é procurado de novo)
    padrao = re.compile("|".join(re.escape(k) for k in partes))
    return padrao.sub(lambda m: partes[m.group(0)], MODELO_BLOCO.read_text(encoding="utf-8"))


def embutir_no_pacote(html: str, semana: Path) -> str:
    """Cola o editor no fim do pacote. Se falhar, o pacote sai como antes (sem o editor)."""
    try:
        bloco = bloco_editor(semana)
    except Exception as e:
        print(f"[pacote] editor de carrossel não entrou: {e}")
        return html
    if not bloco:
        return html
    i = html.lower().rfind("</body>")
    return html[:i] + bloco + html[i:] if i >= 0 else html + bloco
