# -*- coding: utf-8 -*-
"""
Coleta Insights privados de Reels via Selenium logado como dono.

Requisitos:
- Chrome profile logado como owner do reel (Creator ou Business account)
- Selenium (usa lumio.make_driver)
- BeautifulSoup4 pra parsing do DOM

Uso programático:
    from pipeline.insights_scraper import scrape_reel_insights, scrape_reels_batch
    result = scrape_reel_insights(driver, "https://www.instagram.com/user/reel/XYZ/")
    # result = {"reach": 218, "views": 478, "likes": 40, ...}
"""
import re
import time
from typing import Dict, List, Optional, Any
from bs4 import BeautifulSoup
from selenium.webdriver.common.by import By

# Métricas mapeadas: label_pt → key normalizada
LABEL_MAP = {
    # Seção "Visualizações"
    "Visualizações":            ("views", "views"),
    "Contas alcançadas":        ("reach", "views"),
    # Seção "Interações"
    "Interações":               ("total_interactions", "interactions"),
    "Interações com reels":     ("reel_interactions", "interactions"),
    "Curtidas":                 ("likes", "interactions"),
    "Comentários":              ("comments", "interactions"),
    "Salvamentos":              ("saves", "interactions"),
    "Compartilhamentos":        ("shares", "interactions"),
    "Contas com engajamento":   ("engaged_accounts", "interactions"),
    # Seção "Perfil"
    "Atividade do perfil":      ("profile_activity", "profile"),
    "Seguidores":               ("follows_from_post", "profile"),
    # Só pega em Perfil, não em Interações
}

SECTION_HEADERS = ("Visualizações", "Interações", "Perfil", "Facebook")


def _parse_number(txt: str) -> Optional[int]:
    """Converte '1.234', '5,6 mil', '2,1 M' → int."""
    if not txt:
        return None
    t = txt.strip().replace("\xa0", " ")
    # 'mil' = 1000
    if re.search(r"\b(mil)\b", t, re.I):
        num = re.sub(r"[^\d,]", "", t.split("mil")[0]).replace(",", ".")
        try: return int(float(num) * 1000)
        except: return None
    # 'M' ou 'mi' = 1000000
    if re.search(r"[Mm](i(l|lh(a|õ)es)?)?\b", t):
        num = re.sub(r"[^\d,]", "", t.split("M")[0].split("m")[0]).replace(",", ".")
        try: return int(float(num) * 1_000_000)
        except: return None
    # 'K' = 1000
    if re.search(r"\bK\b", t):
        num = re.sub(r"[^\d,]", "", t.split("K")[0]).replace(",", ".")
        try: return int(float(num) * 1000)
        except: return None
    # Numero puro com separadores
    clean = re.sub(r"[^\d]", "", t)
    if clean:
        try: return int(clean)
        except: return None
    return None


def _parse_pct(txt: str) -> Optional[float]:
    if not txt: return None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", txt)
    if not m: return None
    try: return float(m.group(1).replace(",", "."))
    except: return None


def _get_style_line_height(el) -> Optional[int]:
    """Retorna line-height em px do inline style, ou None."""
    style = (el.get("style") or "")
    m = re.search(r"line-height:\s*(\d+)px", style)
    return int(m.group(1)) if m else None


_NUM_RE = re.compile(r"^\d{1,3}(?:[.,]\d{1,3})*(?:\s*(?:mil|K|M|k|m|mi))?$")


def _collect_ordered_items(soup) -> List[str]:
    """
    Coleta em ordem TODOS os textos curtos (< 50 chars) de spans/divs com line-height,
    formando uma sequência tipo ['Visualizações', '478', 'Seguidores', 'Não seguidores',
    'Contas alcançadas', '218', ...].
    """
    items: List[str] = []
    for el in soup.find_all(lambda tag: tag.name in ("span", "div") and tag.get("style")):
        style = el.get("style") or ""
        if "line-height" not in style:
            continue
        # Só pega folhas (sem sub-elementos com line-height, evita duplicar)
        text = el.get_text(strip=True)
        if not text or len(text) > 50:
            continue
        # Evita duplicar quando parent+child têm mesmo texto
        if items and items[-1] == text:
            continue
        items.append(text)
    return items


def parse_insights_html(html: str) -> Dict[str, Any]:
    """
    Parse do HTML da página do reel (dono logado) e retorna dict de métricas.

    Estratégia: percorre lista ordenada de textos, quando encontra um label conhecido
    procura próximo texto numérico (pula "Seguidores/Não seguidores" que são breakdown).

    Chaves: reach, views, total_interactions, reel_interactions, likes, comments,
            saves, shares, engaged_accounts, profile_activity, follows_from_post
    """
    soup = BeautifulSoup(html, "html.parser")
    items = _collect_ordered_items(soup)

    result: Dict[str, Any] = {}
    parsed_labels: List[str] = []

    # Track seção atual (identificada pelo primeiro label que vem)
    current_section = None
    section_first_labels = {
        "Visualizações":       "Visualizações",
        "Interações":          "Interações",
        "Atividade do perfil": "Perfil",
        "Facebook":            "Facebook",
    }

    def _next_numeric(start: int) -> Optional[str]:
        """Procura próximo texto que é número puro, pulando 'Seguidores/Não seguidores' e outros labels."""
        for j in range(start, min(len(items), start + 6)):
            t = items[j]
            if t in ("Seguidores", "Não seguidores"):  # breakdown pct que vem antes do número
                continue
            if _NUM_RE.match(t):
                return t
        return None

    i = 0
    while i < len(items):
        text = items[i]

        # Detecta transições de seção
        if text in section_first_labels:
            if current_section is None or section_first_labels[text] != current_section:
                current_section = section_first_labels[text]

        if text in LABEL_MAP:
            key, expected_section = LABEL_MAP[text]

            # Skip Facebook — não usamos
            if current_section == "Facebook":
                i += 1
                continue

            # Desambiguação por seção pra labels duplicados
            expected_section_map = {
                "views": "Visualizações",
                "interactions": "Interações",
                "profile": "Perfil",
            }
            if expected_section_map.get(expected_section) != current_section:
                i += 1
                continue

            if key in result:
                i += 1
                continue

            val_txt = _next_numeric(i + 1)
            if val_txt:
                val = _parse_number(val_txt)
                if val is not None:
                    result[key] = val
                    parsed_labels.append(f"{text}={val}")

        i += 1

    result["_parsed_labels"] = parsed_labels
    result["_html_len"] = len(html)
    return result


def scrape_reel_insights(driver, reel_url: str,
                         wait_s: float = 5.0,
                         log=None) -> Dict[str, Any]:
    """Abre 1 reel no Chrome logado e extrai métricas privadas."""
    def _log(msg):
        if log: log(msg)
        else: print(msg)

    _log(f"[SCRAPE] {reel_url}")
    driver.get(reel_url)
    time.sleep(wait_s)

    # Detecta se o painel de Insights está visível
    html = driver.page_source or ""
    if "Contas alcançadas" not in html and "Interações com reels" not in html:
        # Talvez precise clicar em "Ver insights" (posts antigos ou modal)
        _log("   ⚠ Painel não visível — tentando clicar em 'Ver insights'")
        try:
            for xp in [
                "//div[normalize-space(text())='Ver insights']",
                "//span[normalize-space(text())='Ver insights']",
                "//div[contains(text(), 'Ver insights')]",
            ]:
                candidates = driver.find_elements(By.XPATH, xp)
                for c in candidates:
                    if c.is_displayed():
                        driver.execute_script("arguments[0].click();", c)
                        time.sleep(3)
                        html = driver.page_source or ""
                        break
                if "Contas alcançadas" in html:
                    break
        except Exception as e:
            _log(f"   ⚠ falha ao clicar Ver insights: {e}")

    metrics = parse_insights_html(html)
    if metrics.get("_parsed_labels"):
        _log(f"   ✓ {len(metrics['_parsed_labels'])} métricas: " + ", ".join(metrics["_parsed_labels"][:6]))
    else:
        _log(f"   ✗ Nenhuma métrica extraída (html_len={metrics['_html_len']})")

    metrics["url"] = reel_url
    return metrics


def scrape_reels_batch(driver, reel_urls: List[str],
                       delay_between: float = 3.0,
                       log=None) -> List[Dict[str, Any]]:
    """Roda scrape em N reels com delay entre eles."""
    results = []
    for i, url in enumerate(reel_urls, 1):
        if log: log(f"[{i}/{len(reel_urls)}] {url}")
        try:
            m = scrape_reel_insights(driver, url, log=log)
            results.append(m)
        except Exception as e:
            if log: log(f"   ✗ ERRO: {e}")
            results.append({"url": url, "_error": str(e)})
        if i < len(reel_urls):
            time.sleep(delay_between)
    return results


if __name__ == "__main__":
    # Teste manual
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent))
    import lumio as ig_mod
    BASE_DIR = Path(__file__).parent.parent
    driver = ig_mod.make_driver(str(BASE_DIR / "chrome_profile_instagram"), None, headless=False)
    if len(sys.argv) < 2:
        sys.exit("uso: python insights_scraper.py <url do reel> [mais urls]")
    urls = sys.argv[1:]
    out = scrape_reels_batch(driver, urls, delay_between=2.0)
    import json
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    time.sleep(5)
    driver.quit()
