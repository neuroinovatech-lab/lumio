# instaos.py
# Requer:
#   pip install selenium requests google-genai yt-dlp pandas openpyxl
#
# Faz:
# - Aceita 1 usuário (--user) ou vários (--users)
# - Selenium abre perfil /reels/ e coleta cards
# - Detalha métricas (views/likes/comments/caption/date) para TODOS os cards
# - Seleciona TOP N dentro de X dias (se 0 dentro, usa todos)
# - Baixa vídeo + roda Gemini SOMENTE no TOP (opcional)
# - Mantém no SQLite APENAS o TOP (remove os demais do usuário)
# - Exporta APENAS o TOP para Excel (.xlsx) e JSON por user + agregado
# - (Opcional) Gera/atualiza strategy_report.json (se não existir, cria)
#
# Novo:
# - --login_only: só faz login manual e salva cookies em ig_cookies.json, depois sai

import os
import re
import json
import time
import argparse
import datetime as dt
import sqlite3
import random
from dataclasses import dataclass, asdict
from typing import List, Optional, Dict, Any

import requests
import pandas as pd

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

try:
    from google import genai
except Exception:
    genai = None


# =========================
# Base dirs
# =========================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULT_PROFILE_DIR = os.path.join(BASE_DIR, "chrome_profile_instagram")
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, "ig_scrape_out")
DEFAULT_VIDEOS_DIR = os.path.join(DEFAULT_OUT_DIR, "videos")
DEFAULT_LOGS_DIR = os.path.join(BASE_DIR, "logs")

DEFAULT_DB_PATH = os.path.join(DEFAULT_OUT_DIR, "instaos.sqlite3")
DEFAULT_EXCEL_PATH = os.path.join(DEFAULT_OUT_DIR, "instaos_top.xlsx")
DEFAULT_STRATEGY_JSON = os.path.join(DEFAULT_OUT_DIR, "strategy_report.json")


# =========================
# Data model
# =========================
@dataclass
class IGItem:
    user: str
    url: str
    thumb: Optional[str] = None
    caption: Optional[str] = None
    views: Optional[int] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    post_date_iso: Optional[str] = None
    card_views: Optional[int] = None
    video_path: Optional[str] = None
    transcript: Optional[str] = None
    hook_analysis: Optional[str] = None
    scraped_at: Optional[str] = None


# =========================
# Util
# =========================
def ensure_dirs(profile_dir: str, out_dir: str, logs_dir: str):
    os.makedirs(profile_dir, exist_ok=True)
    os.makedirs(os.path.join(profile_dir, "Default"), exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.join(out_dir, "videos"), exist_ok=True)
    os.makedirs(logs_dir, exist_ok=True)


def log_line(log_path: str, msg: str):
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    if log_path:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def normalize_spaces(s: str) -> str:
    return (s or "").replace("\u00a0", " ").replace("\xa0", " ").strip()
import re

_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")

def sanitize_str(s: str) -> str:
    """
    Remove surrogates inválidos que quebram sqlite/json (emoji mal-decodificado do Selenium).
    Mantém o resto do texto intacto.
    """
    if not isinstance(s, str) or not s:
        return s
    # remove pares/lone surrogates
    s = _SURROGATE_RE.sub("", s)
    # garantia extra: elimina qualquer coisa que ainda não seja encodável em utf-8
    try:
        s.encode("utf-8")
        return s
    except UnicodeEncodeError:
        return s.encode("utf-8", errors="ignore").decode("utf-8", errors="ignore")

def sanitize_obj(obj):
    """
    Sanitiza recursivamente dict/list/str para evitar surrogates em qualquer campo.
    """
    if obj is None:
        return None
    if isinstance(obj, str):
        return sanitize_str(obj)
    if isinstance(obj, dict):
        return {sanitize_str(k) if isinstance(k, str) else k: sanitize_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_obj(x) for x in obj]
    if isinstance(obj, tuple):
        return tuple(sanitize_obj(x) for x in obj)
    return obj


def parse_count(text: str) -> Optional[int]:
    if not text:
        return None

    # normaliza
    t = str(text).lower().strip().replace("\u00a0", "").replace("\xa0", "").replace(" ", "")

    # define multiplicador por sufixo
    multiplier = 1
    has_k = ("k" in t) or ("mil" in t)
    has_m = ("m" in t) or ("mi" in t)
    if has_k:
        multiplier = 1000
    elif has_m:
        multiplier = 1000000

    # extrai a parte numérica (mantém ponto/vírgula)
    m = re.search(r"([0-9][0-9\.,]*)", t)
    if not m:
        return None

    num_str = m.group(1)

    # CASO 1: BR com milhar por ponto, sem sufixo (ex: 5.979 / 12.345 / 1.234.567)
    # Se NÃO tem sufixo (k/m/mil/mi) e bate padrão de milhar, remove os pontos.
    if multiplier == 1 and "." in num_str and "," not in num_str:
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", num_str):
            num_str = num_str.replace(".", "")
            try:
                return int(num_str)
            except Exception:
                return None

    # CASO 2: formato 1.234,56 (remove ponto e troca vírgula por ponto)
    if "," in num_str and "." in num_str:
        num_str = num_str.replace(".", "").replace(",", ".")
    # CASO 3: formato 6,5 (troca vírgula por ponto)
    elif "," in num_str:
        num_str = num_str.replace(",", ".")

    try:
        return int(float(num_str) * multiplier)
    except Exception:
        return None

def iso_from_datetime_attr(attr: str) -> Optional[str]:
    if not attr:
        return None
    try:
        return dt.datetime.fromisoformat(attr.replace("Z", "+00:00")).astimezone(dt.timezone.utc).isoformat()
    except Exception:
        return None


def within_days(iso: Optional[str], days: int) -> bool:
    if not iso:
        return False
    try:
        d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        return d >= cutoff
    except Exception:
        return False


def safe_find(driver, by, sel):
    try:
        return driver.find_element(by, sel)
    except Exception:
        return None


def safe_find_all(driver, by, sel):
    try:
        return driver.find_elements(by, sel)
    except Exception:
        return []


def get_meta_content(driver, prop: str) -> Optional[str]:
    try:
        el = driver.find_element(By.CSS_SELECTOR, f'meta[property="{prop}"]')
        return el.get_attribute("content")
    except Exception:
        return None


def get_dom_inner_text(driver) -> str:
    try:
        return driver.execute_script("return document.body ? document.body.innerText : '';") or ""
    except Exception:
        return ""


def sanitize_filename(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_\-]+", "_", (s or "").strip())
    return s[:180] if len(s) > 180 else s


def url_to_shortcode(url: str) -> str:
    m = re.search(r"/reel/([^/]+)/", url)
    if m:
        return m.group(1)
    m = re.search(r"/p/([^/]+)/", url)
    if m:
        return m.group(1)
    return sanitize_filename(url)


def score_item(x: IGItem) -> float:
    views = x.views or 0
    likes = x.likes or 0
    
    # Se o vídeo tiver menos de 100 views, ignore no ranking de engajamento
    # Isso protege seu TOP de erros de leitura de 1 dígito
    if views < 100:
        return 0.0
        
    return float((likes + (x.comments or 0)) / views)

def calc_eng_rate(x: IGItem) -> Optional[float]:
    if x.views and x.views > 0:
        l = x.likes or 0
        c = x.comments or 0
        return (l + c) / x.views
    return None


def _iso_from_unix_seconds(sec: int) -> str:
    return dt.datetime.fromtimestamp(int(sec), tz=dt.timezone.utc).isoformat()


def extract_post_date_iso_fallback(driver) -> Optional[str]:
    html = driver.page_source or ""
    patterns = [
        r'"taken_at_timestamp"\s*:\s*([0-9]{9,12})',
        r'"created_time"\s*:\s*"([0-9]{9,12})"',
        r'"creation_time"\s*:\s*([0-9]{9,12})',
        r'"timestamp"\s*:\s*([0-9]{9,12})',
    ]
    for p in patterns:
        m = re.search(p, html)
        if m:
            try:
                return _iso_from_unix_seconds(int(m.group(1)))
            except Exception:
                pass
    return None


def _ratio(a: int, b: int) -> float:
    if not a or not b:
        return 0.0
    big = max(a, b)
    small = min(a, b)
    return big / max(1, small)


def fmt_date_display(iso: Optional[str]) -> str:
    if not iso:
        return ""
    try:
        d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        d = d.astimezone()
        return d.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return (iso or "")[:19].replace("T", " ")


# =========================
# Login + Cookies
# =========================
def is_login_wall(driver) -> bool:
    cur = (driver.current_url or "").lower()
    return "instagram.com/accounts/login" in cur or "/accounts/login" in cur


def looks_logged_in(driver) -> bool:
    if is_login_wall(driver):
        return False
    try:
        if driver.find_elements(By.NAME, "username") or driver.find_elements(By.NAME, "password"):
            return False
    except Exception:
        pass
    return True


def save_cookies_json(driver, cookie_file: str):
    os.makedirs(os.path.dirname(cookie_file) or ".", exist_ok=True)
    cookies = driver.get_cookies()
    with open(cookie_file, "w", encoding="utf-8") as f:
        json.dump(cookies, f, ensure_ascii=False, indent=2)


def load_cookies_json(driver, cookie_file: str, domain_hint: str = "https://www.instagram.com/") -> bool:
    if not os.path.exists(cookie_file):
        return False

    driver.get(domain_hint)
    time.sleep(2)

    try:
        with open(cookie_file, "r", encoding="utf-8") as f:
            cookies = json.load(f)

        loaded_any = False
        for c in cookies:
            c2 = dict(c)

            if "expiry" in c2:
                try:
                    c2["expiry"] = int(c2["expiry"])
                except Exception:
                    c2.pop("expiry", None)

            if "sameSite" in c2 and c2["sameSite"] not in ["Strict", "Lax", "None"]:
                c2.pop("sameSite", None)

            try:
                driver.add_cookie(c2)
                loaded_any = True
            except Exception:
                pass

        if loaded_any:
            driver.refresh()
            time.sleep(3)
        driver.get("https://www.instagram.com/")
        time.sleep(2)


        return loaded_any
    except Exception:
        return False


def wait_for_manual_login(driver, log_path: str = "", timeout_sec: int = 600) -> bool:
    start = time.time()
    log_line(log_path, "Aguardando login manual no Instagram. Faça login no Chrome aberto.")

    while time.time() - start < timeout_sec:
        time.sleep(1.0)
        try:
            if looks_logged_in(driver):
                log_line(log_path, "Login manual detectado. Sessão ativa.")
                return True
        except Exception:
            pass

    log_line(log_path, f"Timeout esperando login manual ({timeout_sec}s).")
    return False


def ensure_logged_in_with_cookies(driver, cookie_file: str, log_path: str = "", manual_timeout_sec: int = 600) -> bool:
    driver.get("https://www.instagram.com/")
    time.sleep(3)

    if looks_logged_in(driver):
        log_line(log_path, "Sessão já está logada (profile_dir OK).")
        return True

    loaded = load_cookies_json(driver, cookie_file)
    if loaded and looks_logged_in(driver):
        log_line(log_path, f"Sessão restaurada via cookies: {cookie_file}")
        return True

    driver.get("https://www.instagram.com/accounts/login/")
    time.sleep(2)
    log_line(log_path, "Login necessário. Você vai logar manualmente agora.")

    ok = wait_for_manual_login(driver, log_path=log_path, timeout_sec=manual_timeout_sec)
    if not ok:
        return False

    try:
        save_cookies_json(driver, cookie_file)
        log_line(log_path, f"Cookies salvos em: {cookie_file}")
    except Exception as e:
        log_line(log_path, f"Falha ao salvar cookies: {e}")

    return True


# =========================
# Driver
# =========================
def make_driver(profile_dir: str, chromedriver_path: Optional[str], headless: bool) -> webdriver.Chrome:
    # Resolve caminho absoluto (importante quando chamado de outro diretório)
    profile_dir = os.path.abspath(profile_dir)
    print(f"[make_driver] profile_dir={profile_dir}, headless={headless}, chromedriver={chromedriver_path}")
    print(f"[make_driver] profile exists: {os.path.isdir(profile_dir)}")

    # Remove lock files de sessões anteriores que podem ter crashado
    for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        lock_path = os.path.join(profile_dir, lock_name)
        try:
            os.remove(lock_path)
            print(f"[make_driver] Removed lock: {lock_name}")
        except OSError:
            pass
    default_lock = os.path.join(profile_dir, "Default", "Lock")
    try:
        os.remove(default_lock)
        print(f"[make_driver] Removed Default/Lock")
    except OSError:
        pass

    chrome_options = Options()
    chrome_options.add_argument(f"--user-data-dir={profile_dir}")
     # O '=new' é essencial para versões recentes
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument("--start-maximized")
    chrome_options.add_argument("--lang=pt-BR")
    chrome_options.add_argument("--disable-notifications")
    chrome_options.add_argument("--remote-debugging-port=0")
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_argument("--silent")
    chrome_options.add_experimental_option('excludeSwitches', ['enable-logging'])
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--disable-software-rasterizer")
    chrome_options.add_argument("--disable-component-update")
    chrome_options.add_argument("--no-first-run")
    chrome_options.add_argument("--no-default-browser-check")
    chrome_options.add_argument("--disable-background-networking")
    chrome_options.add_argument(f"--crash-dumps-dir={os.path.join(profile_dir, 'crash_dumps')}")
    chrome_options.add_argument("--disable-features=OptimizationGuideModelDownloading,OptimizationHintsFetching")

    if headless:
        chrome_options.add_argument("--headless=new")
        chrome_options.add_argument("--window-size=1440,900")

    if chromedriver_path:
        service = Service(chromedriver_path)
        return webdriver.Chrome(service=service, options=chrome_options)

    return webdriver.Chrome(options=chrome_options)


def open_profile_reels(driver, user: str, log_path: str = "") -> bool:
    user = user.strip().lstrip("@")
    driver.get(f"https://www.instagram.com/{user}/")
    time.sleep(3)

    if is_login_wall(driver):
        log_line(log_path, f"Login wall ao abrir perfil {user}: {driver.current_url}")
        return False

    try:
        for txt in [
            "Permitir", "Not Now", "Agora não", "Aceitar", "Accept all",
            "Allow all cookies", "Permitir todos os cookies"
        ]:
            btns = driver.find_elements(By.XPATH, f"//button[contains(., '{txt}')]")
            if btns:
                try:
                    btns[0].click()
                    time.sleep(1)
                except Exception:
                    pass
    except Exception:
        pass

    try:
        wait = WebDriverWait(driver, 12)
        reels_link = None

        candidates = driver.find_elements(By.CSS_SELECTOR, "a[href*='/reels/']")
        for a in candidates:
            href = (a.get_attribute("href") or "")
            if f"/{user}/reels/" in href:
                reels_link = a
                break

        if reels_link is None:
            reels_link = wait.until(
                EC.element_to_be_clickable((
                    By.XPATH,
                    "//a[contains(., 'Reels') or contains(., 'Rolos') or contains(., 'Vídeos') or contains(., 'Videos')]"
                ))
            )

        if reels_link:
            try:
                driver.execute_script("arguments[0].scrollIntoView({block:'center'});", reels_link)
            except Exception:
                pass

            reels_link.click()
            time.sleep(4)

            if is_login_wall(driver):
                log_line(log_path, f"Login wall após clicar Reels: {driver.current_url}")
                return False

            cur = (driver.current_url or "").lower()
            if f"/{user}/reels" not in cur:
                driver.get(f"https://www.instagram.com/{user}/reels/")
                time.sleep(5)

            if is_login_wall(driver):
                log_line(log_path, f"Login wall após forçar /reels/: {driver.current_url}")
                return False

            return True

    except Exception:
        pass

    driver.get(f"https://www.instagram.com/{user}/reels/")
    time.sleep(5)

    if is_login_wall(driver):
        log_line(log_path, f"Login wall no fallback /reels/: {driver.current_url}")
        return False

    return True


def open_in_new_tab(driver, url: str):
    driver.execute_script("window.open(arguments[0], '_blank');", url)
    driver.switch_to.window(driver.window_handles[-1])


def close_tab_go_back(driver):
    if len(driver.window_handles) <= 1:
        return
    driver.close()
    driver.switch_to.window(driver.window_handles[0])


# =========================
# Extractors
# =========================
def extract_counts_from_page_source(driver) -> Dict[str, Optional[int]]:
    html = driver.page_source or ""

    def pick_int(patterns: List[str]) -> Optional[int]:
        for p in patterns:
            m = re.search(p, html, flags=re.I)
            if not m:
                continue
            raw = m.group(1)
            if raw is None:
                continue
            # aceita número como string, e remove separadores
            raw = str(raw).strip().replace('"', "").replace("'", "")
            raw = raw.replace(".", "").replace(",", "")
            if raw.isdigit():
                try:
                    return int(raw)
                except Exception:
                    pass
        return None

    likes = pick_int([
        r'"like_count"\s*:\s*([0-9]+)',
        r'"like_count"\s*:\s*"([0-9]+)"',
        r'"likes"\s*:\s*\{\s*"count"\s*:\s*([0-9]+)\s*\}',
        r'"likes"\s*:\s*\{\s*"count"\s*:\s*"([0-9]+)"\s*\}',
        r'"edge_media_preview_like"\s*:\s*\{\s*"count"\s*:\s*([0-9]+)\s*\}',
        r'"edge_media_preview_like"\s*:\s*\{\s*"count"\s*:\s*"([0-9]+)"\s*\}',
    ])

    comments = pick_int([
        r'"comment_count"\s*:\s*([0-9]+)',
        r'"comment_count"\s*:\s*"([0-9]+)"',
        r'"edge_media_to_comment"\s*:\s*\{\s*"count"\s*:\s*([0-9]+)\s*\}',
        r'"edge_media_to_comment"\s*:\s*\{\s*"count"\s*:\s*"([0-9]+)"\s*\}',
        r'"edge_media_to_parent_comment"\s*:\s*\{\s*"count"\s*:\s*([0-9]+)\s*\}',
        r'"edge_media_to_parent_comment"\s*:\s*\{\s*"count"\s*:\s*"([0-9]+)"\s*\}',
    ])

    views = pick_int([
        r'"play_count"\s*:\s*([0-9]+)',
        r'"play_count"\s*:\s*"([0-9]+)"',

        r'"view_count"\s*:\s*([0-9]+)',
        r'"view_count"\s*:\s*"([0-9]+)"',

        r'"video_view_count"\s*:\s*([0-9]+)',
        r'"video_view_count"\s*:\s*"([0-9]+)"',

        # variações comuns em reels
        r'"video_play_count"\s*:\s*([0-9]+)',
        r'"video_play_count"\s*:\s*"([0-9]+)"',

        r'"ig_play_count"\s*:\s*([0-9]+)',
        r'"ig_play_count"\s*:\s*"([0-9]+)"',

        r'"playcount"\s*:\s*([0-9]+)',
        r'"playcount"\s*:\s*"([0-9]+)"',
    ])

    return {"likes": likes, "comments": comments, "views": views}

def extract_from_og_description(driver) -> Dict[str, Any]:
    ogd = get_meta_content(driver, "og:description")
    if not ogd:
        return {"likes": None, "comments": None, "caption": None, "raw": None}

    raw = normalize_spaces(ogd)
    likes = None
    comments = None
    low = raw.lower()

    m = re.search(r"([\d\.,]+)\s+likes", low)
    if m:
        n = m.group(1).replace(".", "").replace(",", "")
        if n.isdigit():
            likes = int(n)

    m = re.search(r"([\d\.,]+)\s+comments", low)
    if m:
        n = m.group(1).replace(".", "").replace(",", "")
        if n.isdigit():
            comments = int(n)

    caption = None
    # Formato: '96K likes, 2,114 comments - user on April 13, 2026: "legenda"'.
    # A legenda pode ter aspas dentro, então pega tudo entre a 1ª aspa depois de ': ' e a última.
    m = re.search(r'(?:on|em)\s[^:"]{3,40}:\s*"(.*)"\s*\.?\s*$', raw, re.S)
    if m and len(m.group(1).strip()) >= 2:
        caption = m.group(1).strip()
    else:
        qm = re.findall(r'"([^"]{10,8000})"', raw)
        if qm:
            caption = qm[-1].strip()

    return {"likes": likes, "comments": comments, "caption": caption, "raw": raw}

def _unescape_ig_text(s: str) -> str:
    if not s:
        return ""
    s = s.replace("\\u0026", "&").replace("\\/", "/")
    # decodifica escapes comuns
    try:
        s = bytes(s, "utf-8").decode("unicode_escape")
    except Exception:
        pass
    return s

def extract_caption_from_page_source_regex(driver) -> Optional[str]:
    html = driver.page_source or ""
    if not html:
        return None

    patterns = [
        # formato antigo/graphql
        r'"edge_media_to_caption"\s*:\s*\{\s*"edges"\s*:\s*\[\s*\{\s*"node"\s*:\s*\{\s*"text"\s*:\s*"([^"]{1,8000})"',
        # variações reels
        r'"caption"\s*:\s*\{\s*"text"\s*:\s*"([^"]{1,8000})"',
        r'"captionText"\s*:\s*"([^"]{1,8000})"',
        r'"accessibility_caption"\s*:\s*"([^"]{1,8000})"',
    ]

    for p in patterns:
        m = re.search(p, html, flags=re.I)
        if m:
            cap = _unescape_ig_text(m.group(1))
            cap = normalize_spaces(cap)
            if cap:
                return cap

    return None

def extract_caption_from_page(driver) -> Optional[str]:
    # 1) tenta h1 (quando existe)
    h1 = safe_find(driver, By.CSS_SELECTOR, "h1")
    if h1:
        tx = normalize_spaces(h1.text or "")
        if len(tx) >= 2:
            return tx

    # 2) varre spans do article e escolhe o melhor candidato
    bad_words = [
        "curtida", "curtidas", "like", "likes",
        "coment", "comments", "responder",
        "ver tradução", "see translation",
        "seguir", "follow",
        "compartilhar", "share",
        "salvar", "save",
        "visualiza", "views", "reprodu", "plays",
        "marcar", "tag", "áudio", "audio",
    ]

    best = ""
    spans = safe_find_all(driver, By.CSS_SELECTOR, "article span")
    for s in spans:
        try:
            tx = normalize_spaces(s.text or "")
            if len(tx) < 2 or len(tx) > 8000:
                continue
            low = tx.lower()
            # elimina ruído clássico
            if any(w in low for w in bad_words):
                continue
            # muita coisa de UI é 1-2 palavras, mas caption curta é válida
            # então a regra vira: pega o MAIOR texto "limpo"
            if len(tx) > len(best):
                best = tx
        except Exception:
            pass

    return best.strip() if best else None

def extract_likes_from_text(driver) -> Optional[int]:
    inner = normalize_spaces(get_dom_inner_text(driver)).lower()
    m = re.search(r"([0-9\.\,]+)\s*(mil|mi|m|k)?\s*curtidas", inner)
    if m:
        return parse_count(m.group(1) + (m.group(2) or ""))
    m = re.search(r"([0-9\.\,]+)\s*likes", inner)
    if m:
        raw = m.group(1).replace(".", "").replace(",", "")
        if raw.isdigit():
            return int(raw)
    return None


def extract_comments_from_text(driver) -> Optional[int]:
    inner = normalize_spaces(get_dom_inner_text(driver)).lower()
    m = re.search(r"([0-9\.\,]+)\s*(mil|mi|m|k)?\s*(coment|comments)", inner)
    if m:
        return parse_count(m.group(1) + (m.group(2) or ""))
    return None


def extract_views_from_text(driver) -> Optional[int]:
    inner = normalize_spaces(get_dom_inner_text(driver)).lower()
    for pat in [
        r"([0-9\.\,]+)\s*(mil|mi|m|k)?\s*visualiza",
        r"([0-9\.\,]+)\s*(mil|mi|m|k)?\s*reprodu",
        r"([0-9\.\,]+)\s*(mil|mi|m|k)?\s*views",
        r"([0-9\.\,]+)\s*(mil|mi|m|k)?\s*plays",
    ]:
        m = re.search(pat, inner)
        if m:
            return parse_count(m.group(1) + (m.group(2) or ""))
    return None
def extract_views_from_visible_element(driver) -> Optional[int]:
    # Tenta encontrar o elemento que geralmente contém "visualizações" ou "views"
    selectors = [
        "span[class*='html-span']", 
        "div[class*='_aacl']",
        "span[class*='x1lliihq']"
    ]
    for sel in selectors:
        elements = driver.find_elements(By.CSS_SELECTOR, sel)
        for el in elements:
            text = el.text.lower()
            if "visualizações" in text or "reproduções" in text or "views" in text:
                # Extrai apenas os números do texto
                return parse_count(text)
    return None

def extract_bundle_best_effort(driver) -> Dict[str, Optional[Any]]:
    out: Dict[str, Optional[Any]] = {"likes": None, "comments": None, "views": None, "caption": None}

    og = extract_from_og_description(driver)
    if og.get("likes") is not None:
        out["likes"] = og["likes"]
    if og.get("comments") is not None:
        out["comments"] = og["comments"]
    if og.get("caption"):
        out["caption"] = og["caption"]

    counts = extract_counts_from_page_source(driver)
    if out["likes"] is None and counts.get("likes") is not None:
        out["likes"] = counts["likes"]
    if out["comments"] is None and counts.get("comments") is not None:
        out["comments"] = counts["comments"]
    if out["views"] is None and counts.get("views") is not None:
        out["views"] = counts["views"]

    if out["likes"] is None:
        out["likes"] = extract_likes_from_text(driver)
    if out["comments"] is None:
        out["comments"] = extract_comments_from_text(driver)
    if out["views"] is None:
        out["views"] = extract_views_from_text(driver)

    if not out["caption"]:
        out["caption"] = extract_caption_from_page(driver)
    if not out["caption"]:
        out["caption"] = extract_caption_from_page_source_regex(driver)

# Adicione uma tentativa extra via texto visível se o bundle falhar
    if out["views"] is None:
        out["views"] = extract_views_from_visible_element(driver)

    return out


def scrape_reel_detail(driver, item: IGItem, log_path: str) -> IGItem:
    try:
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "article"))
        )
    except Exception:
        time.sleep(2)

    t = safe_find(driver, By.CSS_SELECTOR, "time[datetime]")
    if t:
        item.post_date_iso = iso_from_datetime_attr(t.get_attribute("datetime"))

    if not item.post_date_iso:
        item.post_date_iso = extract_post_date_iso_fallback(driver)

    ogimg = get_meta_content(driver, "og:image")
    if ogimg:
        item.thumb = ogimg

    bundle = extract_bundle_best_effort(driver)

    if bundle.get("caption"):
        item.caption = bundle["caption"]
    if bundle.get("likes") is not None:
        item.likes = bundle["likes"]
    if bundle.get("comments") is not None:
        item.comments = bundle["comments"]

    new_views = bundle.get("views")
    if new_views is not None:
        if item.views is None:
            item.views = new_views
        else:
            r = _ratio(item.views, new_views)
            if r <= 1.6:
                item.views = new_views

    log_line(
        log_path,
        f"Detalhe ok | views={item.views} likes={item.likes} com={item.comments} "
        f"date={item.post_date_iso} cap={'ok' if item.caption else 'null'} card_views={item.card_views}"
    )
    return item


def scrape_reel_date_quick(driver, item: IGItem, log_path: str) -> IGItem:
    """Abre reel só pra pegar data, views e likes — sem download/transcrição."""
    try:
        WebDriverWait(driver, 6).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "article, time[datetime]"))
        )
    except Exception:
        time.sleep(1.5)

    t = safe_find(driver, By.CSS_SELECTOR, "time[datetime]")
    if t:
        item.post_date_iso = iso_from_datetime_attr(t.get_attribute("datetime"))
    if not item.post_date_iso:
        item.post_date_iso = extract_post_date_iso_fallback(driver)

    bundle = extract_bundle_best_effort(driver)
    if bundle.get("views") is not None:
        item.views = bundle["views"]
    if bundle.get("likes") is not None:
        item.likes = bundle["likes"]
    if bundle.get("comments") is not None:
        item.comments = bundle["comments"]
    if bundle.get("caption"):
        item.caption = bundle["caption"]

    ogimg = get_meta_content(driver, "og:image")
    if ogimg:
        item.thumb = ogimg

    return item


# =========================
# Cards collectors
# =========================
def collect_reel_cards(driver, limit_cards: int, scroll_rounds: int, log_path: str, days: int = 0, min_views: int = 0) -> List[IGItem]:
    """Coleta cards de reels do grid. min_views=0 pega TODOS, min_views=10000 pega so top."""
    items: List[IGItem] = []
    seen = set()

    for r in range(scroll_rounds):
        time.sleep(2)
        # Pega todos os links de reels
        anchors = safe_find_all(driver, By.CSS_SELECTOR, "a[href*='/reel/'], a[href*='/p/']")

        for a in anchors:
            href = a.get_attribute("href").split('?')[0]
            if href in seen: continue
            seen.add(href)

            # --- Captura views do card na grade ---
            card_views = None
            try:
                raw_text = normalize_spaces(a.text)
                if raw_text:
                    mm = re.search(r"([0-9][0-9\.,]*\s*(?:mil|mi|k|m)?)", raw_text.lower())
                    token = mm.group(1).strip() if mm else raw_text
                    card_views = parse_count(token)
            except:
                pass

            if min_views > 0 and card_views is not None and card_views < min_views:
                continue

            items.append(IGItem(user="", url=href, views=card_views, card_views=card_views))

            if len(items) >= limit_cards:
                log_line(log_path, f"Limite de {limit_cards} cards atingido.")
                return items

        # Scroll
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        log_line(log_path, f"Scroll {r+1} | Cards: {len(items)}")

    return items

def collect_reel_cards_requests(user: str, limit_cards: int, log_path: str, cookies: Optional[dict] = None) -> List[IGItem]:
    user = user.strip().lstrip("@")
    url = f"https://www.instagram.com/{user}/reels/"

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        "Referer": "https://www.instagram.com/",
    }

    sess = requests.Session()
    sess.headers.update(headers)

    if cookies:
        try:
            for k, v in cookies.items():
                sess.cookies.set(k, v, domain=".instagram.com")
        except Exception:
            pass

    try:
        r = sess.get(url, timeout=25)
        html = r.text or ""
    except Exception as e:
        log_line(log_path, f"Fallback requests falhou: {e}")
        return []

    shortcodes = []
    for m in re.finditer(r'href="(/reel/[^"/]+/)"', html):
        sc = m.group(1)
        if sc not in shortcodes:
            shortcodes.append(sc)
        if len(shortcodes) >= limit_cards:
            break

    if not shortcodes:
        for m in re.finditer(r'href="(/p/[^"/]+/)"', html):
            sc = m.group(1)
            if sc not in shortcodes:
                shortcodes.append(sc)
            if len(shortcodes) >= limit_cards:
                break

    items = [IGItem(user=user, url="https://www.instagram.com" + sc) for sc in shortcodes]
    log_line(log_path, f"Fallback requests (com cookies) coletou {len(items)} cards")
    return items


# =========================
# Download mp4
# =========================
def _extract_mp4_from_html(html: str) -> Optional[str]:
    if not html:
        return None

    patterns = [
        r'"video_url"\s*:\s*"([^"]+)"',
        r'"playback_url"\s*:\s*"([^"]+)"',
        r'"contentUrl"\s*:\s*"([^"]+\.mp4[^"]*)"',
        r'(https:[^"\s]+\.mp4[^"\s]*)',
    ]

    def unescape(u: str) -> str:
        return u.replace("\\u0026", "&").replace("\\/", "/").replace("&amp;", "&")

    candidates = []
    for p in patterns:
        for m in re.finditer(p, html, flags=re.I):
            try:
                u = m.group(1) if m.groups() else m.group(0)
                u = unescape(u)
                if "http" in u and ".mp4" in u:
                    candidates.append(u)
            except Exception:
                pass

    uniq = []
    seen = set()
    for u in candidates:
        if u not in seen:
            uniq.append(u)
            seen.add(u)

    if uniq:
        uniq.sort(key=len, reverse=True)
        return uniq[0]
    return None


def download_reel_mp4_ytdlp(item: IGItem, out_dir: str, log_path: str, cookiefile: Optional[str] = None) -> Optional[str]:
    try:
        import yt_dlp
    except Exception as e:
        log_line(log_path, f"yt-dlp não está instalado: {e}")
        return None

    os.makedirs(out_dir, exist_ok=True)
    shortcode = url_to_shortcode(item.url)
    fpath = os.path.join(out_dir, f"{item.user}_{shortcode}.mp4")

    if os.path.exists(fpath) and os.path.getsize(fpath) > 200_000:
        return fpath

    ydl_opts = {
        "outtmpl": fpath,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4",
        "format": "bestvideo+bestaudio/best",
        "http_headers": {
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
            "Referer": "https://www.instagram.com/",
        },
    }

    if cookiefile and os.path.exists(cookiefile):
        ydl_opts["cookiefile"] = cookiefile
        log_line(log_path, f"yt-dlp usando cookies: {cookiefile}")

    try:
        log_line(log_path, "yt-dlp: baixando mp4")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([item.url])
        return fpath if os.path.exists(fpath) and os.path.getsize(fpath) > 200_000 else None
    except Exception as e:
        log_line(log_path, f"Falha yt-dlp: {e}")
        return None


def download_reel_mp4(driver, item: IGItem, out_dir: str, log_path: str) -> Optional[str]:
    os.makedirs(out_dir, exist_ok=True)

    og_video = get_meta_content(driver, "og:video") or get_meta_content(driver, "og:video:secure_url")
    mp4_url = og_video if (og_video and "http" in og_video) else None

    if not mp4_url:
        mp4_url = _extract_mp4_from_html(driver.page_source or "")

    if mp4_url:
        shortcode = url_to_shortcode(item.url)
        fpath = os.path.join(out_dir, f"{item.user}_{shortcode}.mp4")
        if os.path.exists(fpath) and os.path.getsize(fpath) > 200_000:
            return fpath
        try:
            r = requests.get(mp4_url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=90)
            r.raise_for_status()
            with open(fpath, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        f.write(chunk)
            if os.path.exists(fpath) and os.path.getsize(fpath) > 200_000:
                return fpath
        except Exception as e:
            log_line(log_path, f"Falha download direto mp4: {e}")

    cookiefile_txt = os.path.join(BASE_DIR, "cookie.txt")
    return download_reel_mp4_ytdlp(item, out_dir, log_path, cookiefile=cookiefile_txt)

def is_older_than_days(driver, url: str, days: int, log_path: str = "") -> Optional[bool]:
    """
    Abre o reel (em nova aba), tenta extrair post_date_iso e compara com cutoff.
    Retorna:
      True  -> é mais velho que cutoff
      False -> está dentro do intervalo
      None  -> não conseguiu determinar data (não trava a varredura)
    """
    if days <= 0:
        return False

    try:
        open_in_new_tab(driver, url)
        if is_login_wall(driver):
            close_tab_go_back(driver)
            return None

        tmp = IGItem(user="", url=url)
        tmp = scrape_reel_detail(driver, tmp, log_path)
        close_tab_go_back(driver)

        if not tmp.post_date_iso:
            return None

        try:
            d = dt.datetime.fromisoformat(tmp.post_date_iso.replace("Z", "+00:00"))
        except Exception:
            return None

        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=int(days))
        return d < cutoff

    except Exception:
        try:
            close_tab_go_back(driver)
        except Exception:
            pass
        return None

# =========================
# Gemini helpers
# =========================
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from google.genai import Client as GeminiClient
else:
    GeminiClient = Any

def gemini_client_from_env() -> "GeminiClient":
    if genai is None:
        raise RuntimeError("Biblioteca google-genai não instalada. Rode: pip install google-genai")
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Defina a variável de ambiente GEMINI_API_KEY")
    return genai.Client(api_key=api_key)


def _strip_code_fences(t: str) -> str:
    if not t:
        return ""
    s = t.strip()
    s = re.sub(r"^\s*```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```\s*$", "", s, flags=re.I)
    s = s.replace("```json", "").replace("```JSON", "").replace("```", "")
    return s.strip()


def _to_text(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "\n".join(_to_text(x) for x in v)
    if isinstance(v, dict):
        if "text" in v:
            return _to_text(v["text"])
        return json.dumps(v, ensure_ascii=False, indent=2)
    return str(v)


def _extract_first_json(text: str) -> Optional[dict]:
    if not text: return None
    
    # 1. Remove Markdown (crases ```json)
    t = re.sub(r"```(?:json)?", "", text, flags=re.I).strip()
    t = t.strip("`").strip()

    # 2. Tenta localizar o primeiro '{' e o último '}'
    start = t.find("{")
    end = t.rfind("}")
    if start == -1 or end == -1: return None
    t = t[start:end+1]

    try:
        # Tenta carregar normalmente
        return json.loads(t)
    except Exception:
        # 3. Se falhar, tenta limpar quebras de linha físicas dentro das strings
        # que é o que está quebrando o seu exemplo
        try:
            # Substitui quebras de linha reais por \n literal
            t_fixed = re.sub(r'\n(?=[^"]*"(?:[^"]*"[^"]*")*[^"]*$)', " ", t)
            return json.loads(t_fixed)
        except:
            return None

def gemini_analyze_video(client: "GeminiClient", video_path: str) -> dict:
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()

    uploaded = client.files.upload(file=video_path)
    while getattr(uploaded, "state", None) and getattr(uploaded.state, "name", "") == "PROCESSING":
        time.sleep(3)
        uploaded = client.files.get(name=uploaded.name)

    if getattr(uploaded, "state", None) and getattr(uploaded.state, "name", "") == "FAILED":
        return {"transcript": "", "hook_analysis": "Falha no processamento do vídeo pelo Gemini."}




    prompt = (
         "AJA COMO UM ANALISTA DE DADOS. RESPONDA APENAS JSON PURO.\n"
        "PROIBIDO: Não use blocos de código markdown (```json).\n"
        "PROIBIDO: Não quebre linhas fisicamente dentro das aspas do JSON.\n"
        "INSTRUÇÃO DE FORMATO: Para quebras de linha no texto, escreva o caractere literal '\\n'.\n\n"

        "TAREFA A) TRANSCRIÇÃO (ROTEIRO DIVIDIDO)\n"
        "- No campo 'transcript', forneça os blocos formatados exatamente assim:\n"
        "  VISUAL: <descrição curta da cena>\n"
        "  AUDIO: <fala literal>\n\n" # Note o \n\n aqui
        "- IMPORTANTE: Use DUAS QUEBRAS DE LINHA (\\n\\n) entre cada par de VISUAL/AUDIO.\n"
        "- O objetivo é que cada mudança de cena seja um parágrafo distinto.\n"
        "- Mantenha o áudio literal no idioma original.\n\n"

        "TAREFA B) ANÁLISE DO GANCHO\n"
        "- Identifique o gancho, palavras de impacto e dê uma nota de 0 a 10.\n\n"

        "TAREFA C) RESUMO \n"
        "- Gere um resumo objetivo do vídeo.\n"
        "- Estilo editorial.\n"
        "- Sem emojis.\n\n"

        "FORMATO DE SAÍDA OBRIGATÓRIO (RESPEITE AS QUEBRAS DE LINHA INTERNAS):\n"
        "{\n"
        '  "transcript": "...",\n'
        '  "summary": "2 a 4 frases objetivas.",\n'
        '  "hook": "...",\n'
        '  "power_words": ["..."],\n'
        '  "nota": 0,\n'
        '  "porque": "...",\n'
        '  "melhorias": ["..."]\n'
        "}\n"

    )

    max_tries = 4
    last_err = None

    for attempt in range(1, max_tries + 1):
        try:
            resp = client.models.generate_content(model=model, contents=[uploaded, prompt])
            raw = _to_text(getattr(resp, "text", "") or "")
            data = _extract_first_json(raw)

            if not isinstance(data, dict):
                return {"transcript": "", "hook_analysis": raw.strip()}

            transcript = _strip_code_fences(_to_text(data.get("transcript")).strip())
            summary = _strip_code_fences(_to_text(data.get("summary")).strip())
            hook = _to_text(data.get("hook")).strip()
            power_words = data.get("power_words") or []
            # Garante int (Gemini às vezes retorna float ex: 8.0)
            nota_raw = data.get("nota")
            try:
                nota = int(float(nota_raw)) if nota_raw is not None else None
            except (ValueError, TypeError):
                nota = None
            porque = _to_text(data.get("porque")).strip()
            melhorias = data.get("melhorias") or []

            parts = []

            if summary:
                parts.append("RESUMO DO VÍDEO:\n" + summary)

            if hook:
                parts.append("ANÁLISE DO GANCHO:\nGancho: " + hook)

            if power_words:
                parts.append("Palavras-chave: " + ", ".join([_to_text(p) for p in power_words]))

            if nota is not None:
                parts.append(f"Nota do gancho: {nota}/10")

            if porque:
                parts.append("Por que funciona: " + porque)

            if melhorias:
                parts.append("Possíveis melhorias:\n" + "\n".join(f"- {_to_text(m)}" for m in melhorias))

            # Fallback: se nada foi montado, usa o texto bruto do Gemini
            if not parts and raw.strip():
                parts.append(raw.strip())

            hook_analysis = _strip_code_fences("\n\n".join(parts).strip())

            return {
                "transcript": transcript or None,
                "hook_analysis": hook_analysis or None,
            }


        except Exception as e:
            last_err = str(e)
            if "429" in last_err or "RESOURCE_EXHAUSTED" in last_err:
                sleep_s = (6 * attempt) + random.uniform(0.5, 2.0)
                time.sleep(sleep_s)
                continue
            break

    return {"transcript": "", "hook_analysis": f"Erro Gemini: {last_err or 'desconhecido'}"}


# =========================
# SQLite
# =========================
def db_connect(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA synchronous=NORMAL;")
    return con
def db_columns(con: sqlite3.Connection, table: str) -> set:
    cur = con.execute(f"PRAGMA table_info({table})")
    cols = set()
    for row in cur.fetchall():
        # row: (cid, name, type, notnull, dflt_value, pk)
        cols.add(row[1])
    return cols


def db_ensure_schema(db_path: str):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    con = db_connect(db_path)
    try:
        # cria tabela base se não existir
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS ig_items (
              url TEXT PRIMARY KEY,
              user TEXT,
              thumb TEXT,
              caption TEXT,
              views INTEGER,
              likes INTEGER,
              comments INTEGER,
              post_date_iso TEXT,
              eng_rate REAL,
              card_views INTEGER,
              video_path TEXT,
              transcript TEXT,
              hook_analysis TEXT,
              scraped_at TEXT
            )
            """
        )
        con.commit()

        # migração para DBs antigos
        cols = db_columns(con, "ig_items")

        if "card_views" not in cols:
            con.execute("ALTER TABLE ig_items ADD COLUMN card_views INTEGER;")
        if "eng_rate" not in cols:
            con.execute("ALTER TABLE ig_items ADD COLUMN eng_rate REAL;")
        if "video_path" not in cols:
            con.execute("ALTER TABLE ig_items ADD COLUMN video_path TEXT;")
        if "transcript" not in cols:
            con.execute("ALTER TABLE ig_items ADD COLUMN transcript TEXT;")
        if "hook_analysis" not in cols:
            con.execute("ALTER TABLE ig_items ADD COLUMN hook_analysis TEXT;")
        if "scraped_at" not in cols:
            con.execute("ALTER TABLE ig_items ADD COLUMN scraped_at TEXT;")

        con.commit()
    finally:
        con.close()


def db_init(db_path: str):
    con = db_connect(db_path)
    try:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS ig_items (
              url TEXT PRIMARY KEY,
              user TEXT,
              thumb TEXT,
              caption TEXT,
              views INTEGER,
              likes INTEGER,
              comments INTEGER,
              post_date_iso TEXT,
              eng_rate REAL,
              card_views INTEGER, -- Certifique-se que esta linha existe
              video_path TEXT,
              transcript TEXT,
              hook_analysis TEXT,
              scraped_at TEXT
            )
            """
        )
        con.commit()
    finally:
        con.close()
def db_upsert_many(db_path: str, items: List[IGItem]):
    db_init(db_path)
    con = db_connect(db_path)
    try:
        cur = con.cursor()
        rows = []
        for x in items:
            # Garante que temos um valor de views para o cálculo
            # Se a extração detalhada falhou, usamos o valor do card visível
            final_views = x.views if x.views is not None else x.card_views
            x.views = final_views # Atualiza o objeto para o calc_eng_rate funcionar
            
            rate = calc_eng_rate(x)
            # saneia textos antes de ir pro sqlite
            x.user = sanitize_str(x.user)
            x.url = sanitize_str(x.url)
            x.thumb = sanitize_str(x.thumb)
            x.caption = sanitize_str(x.caption)
            x.video_path = sanitize_str(x.video_path)
            x.transcript = sanitize_str(x.transcript)
            x.hook_analysis = sanitize_str(x.hook_analysis)
            x.post_date_iso = sanitize_str(x.post_date_iso)
            x.scraped_at = sanitize_str(x.scraped_at)

            rows.append(
                (
                    x.url, x.user, x.thumb, x.caption, final_views, x.likes, x.comments,
                    x.post_date_iso, rate, x.card_views, x.video_path,
                    x.transcript, x.hook_analysis, x.scraped_at
                )
            )
        
        cur.executemany(
            """
            INSERT INTO ig_items (
              url, user, thumb, caption, views, likes, comments,
              post_date_iso, eng_rate, card_views, video_path,
              transcript, hook_analysis, scraped_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
              user=excluded.user,
              thumb=excluded.thumb,
              caption=COALESCE(NULLIF(excluded.caption, ''), ig_items.caption),
              views=excluded.views,
              likes=excluded.likes,
              comments=excluded.comments,
              post_date_iso=excluded.post_date_iso,
              eng_rate=excluded.eng_rate,
              card_views=excluded.card_views,
              video_path=excluded.video_path,
              transcript=excluded.transcript,
              hook_analysis=excluded.hook_analysis,
              scraped_at=excluded.scraped_at
            """,
            rows,
        )
        con.commit()
    finally:
        con.close()

def db_delete_user_except_urls(db_path: str, user: str, keep_urls: List[str]):
    db_init(db_path)
    con = db_connect(db_path)
    try:
        cur = con.cursor()
        if not keep_urls:
            cur.execute("DELETE FROM ig_items WHERE user = ?", (user,))
            con.commit()
            return

        placeholders = ",".join(["?"] * len(keep_urls))
        params = [user] + keep_urls
        cur.execute(f"DELETE FROM ig_items WHERE user = ? AND url NOT IN ({placeholders})", params)
        con.commit()
    finally:
        con.close()


def db_upsert_all_stats(db_path: str, items: List['IGItem']):
    """Salva estatísticas de TODOS os reels coletados (sem vídeo/transcrição).
    Tabela separada ig_items_all — não é afetada pelo delete dos top."""
    db_init(db_path)
    con = db_connect(db_path)
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS ig_items_all (
              url TEXT PRIMARY KEY,
              user TEXT,
              thumb TEXT,
              caption TEXT,
              views INTEGER,
              likes INTEGER,
              comments INTEGER,
              post_date_iso TEXT,
              eng_rate REAL,
              card_views INTEGER,
              scraped_at TEXT
            )
        """)
        con.commit()

        rows = []
        for x in items:
            final_views = x.views if x.views is not None else x.card_views
            rate = calc_eng_rate(x) if final_views else 0
            rows.append((
                sanitize_str(x.url), sanitize_str(x.user), sanitize_str(x.thumb),
                sanitize_str(x.caption), final_views, x.likes, x.comments,
                sanitize_str(x.post_date_iso), rate, x.card_views,
                sanitize_str(x.scraped_at) or dt.datetime.now(dt.timezone.utc).isoformat()
            ))

        con.executemany("""
            INSERT INTO ig_items_all (
              url, user, thumb, caption, views, likes, comments,
              post_date_iso, eng_rate, card_views, scraped_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
              views=COALESCE(excluded.views, views),
              likes=COALESCE(excluded.likes, likes),
              comments=COALESCE(excluded.comments, comments),
              post_date_iso=COALESCE(excluded.post_date_iso, post_date_iso),
              eng_rate=COALESCE(excluded.eng_rate, eng_rate),
              card_views=COALESCE(excluded.card_views, card_views),
              caption=COALESCE(NULLIF(excluded.caption, ''), caption),
              scraped_at=excluded.scraped_at
        """, rows)
        con.commit()
        log_line(None, f"[DB] ig_items_all: {len(rows)} stats salvos para @{items[0].user if items else '?'}")
    finally:
        con.close()


# =========================
# Excel Export
# =========================

def export_top_to_excel(excel_path: str, items: List[IGItem], log_path: Optional[str] = None):
    rows = []
    for x in items:
        d = asdict(x)
        d["eng_rate"] = calc_eng_rate(x)
        rows.append(d)

    df = pd.DataFrame(rows)
    os.makedirs(os.path.dirname(excel_path), exist_ok=True)
    df.to_excel(excel_path, index=False)

    if log_path:
        log_line(log_path, f"Excel salvo: {excel_path} | linhas={len(df)}")

# =========================
# Strategy report JSON
# =========================
def ensure_strategy_json(strategy_path: str, my_username: str = "", ideas_n: int = 0) -> dict:
    os.makedirs(os.path.dirname(strategy_path), exist_ok=True)

    base = {
        "meta": {
            "my_username": (("@" + my_username.lstrip("@")) if my_username else ""),
            "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "ideas_n": int(ideas_n) if ideas_n else 0,
        },
        "by_user": {}
    }

    if not os.path.exists(strategy_path):
        with open(strategy_path, "w", encoding="utf-8") as f:
            json.dump(base, f, ensure_ascii=False, indent=2)
        return base

    try:
        with open(strategy_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}

    data.setdefault("meta", base["meta"])
    data.setdefault("by_user", {})
    if not isinstance(data["by_user"], dict):
        data["by_user"] = {}

    return data


def update_strategy_report(strategy_path: str, user: str, top_items: List[IGItem], log_path: str, my_username: str = "", ideas_n: int = 0):
    data = ensure_strategy_json(strategy_path, my_username=my_username, ideas_n=ideas_n)

    u = user.strip().lstrip("@")
    rows = []
    for it in top_items:
        rows.append({
            "url": it.url,
            "creator": ("@" + it.user) if it.user and not it.user.startswith("@") else (it.user or ""),
            "views": it.views,
            "likes": it.likes,
            "comments": it.comments,
            "eng_rate": calc_eng_rate(it),
            "post_date_iso": it.post_date_iso,
            "hook_analysis": it.hook_analysis or "",
            "transcript": it.transcript or "",
        })

    data["by_user"][u] = {
        "updated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "top_count": len(rows),
        "items": rows
    }

    data["meta"]["generated_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    if my_username:
        data["meta"]["my_username"] = ("@" + my_username.lstrip("@"))

    with open(strategy_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    log_line(log_path, f"strategy_report.json atualizado: {strategy_path} | user={u} itens={len(rows)}")


def save_strategy_versioned(base_dir: str, strategy: dict) -> str:
    os.makedirs(base_dir, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = os.path.join(base_dir, f"strategy_{ts}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(strategy, f, ensure_ascii=False, indent=2)
    return path


# =========================
# Runner por usuário
# =========================
def run_for_user(args, driver, log_path: str) -> List[IGItem]:
    cookie_json = os.path.join(args.out, "ig_cookies.json")
    os.makedirs(args.out, exist_ok=True)

    ok = ensure_logged_in_with_cookies(
        driver,
        cookie_file=cookie_json,
        log_path=log_path,
        manual_timeout_sec=600
    )
    if not ok:
        log_line(log_path, "Sessão não autenticada. Parei para evitar coletar 0 cards.")
        return []

    user_clean = args.user.strip().lstrip("@")

    gem_client = None
    if args.with_gemini:
        try:
            gem_client = gemini_client_from_env()
        except Exception as e:
            log_line(log_path, f"Gemini desligado: {e}")
            args.with_gemini = False


    detailed_all: List[IGItem] = []
    detailed_top: List[IGItem] = []

    ok = open_profile_reels(driver, user_clean, log_path=log_path)
    if not ok:
        log_line(log_path, "Não consegui abrir /reels/ (login wall). Abortando usuário.")
        return []

    # Coleta TODOS os cards (sem filtro de views) para ig_items_all
    all_cards = collect_reel_cards(driver, args.limit_cards * 3, args.scroll_rounds, log_path, days=args.days, min_views=0)
    # Filtra os top (threshold de views configuravel) para detalhar com transcrição/hook
    _min_views_threshold = int(getattr(args, "min_card_views", 0) or os.environ.get("LUMIO_MIN_CARD_VIEWS", "1000") or 1000)
    cards = [c for c in all_cards if c.card_views is None or c.card_views >= _min_views_threshold]
    if len(cards) > args.limit_cards:
        cards = cards[:args.limit_cards]

    log_line(log_path, f"[{user_clean}] Grid: {len(all_cards)} reels total, {len(cards)} top (>= {_min_views_threshold:,} views)")

    if not all_cards:
        log_line(log_path, "0 cards via Selenium. Tentando fallback requests (com cookies do profile).")
        try:
            ck = {c.get("name"): c.get("value") for c in (driver.get_cookies() or []) if c.get("name") and c.get("value")}
        except Exception:
            ck = None
        all_cards = collect_reel_cards_requests(user_clean, args.limit_cards, log_path, cookies=ck)
        cards = list(all_cards)

    for c in all_cards:
        c.user = user_clean
    for c in cards:
        c.user = user_clean

    if not all_cards:
        log_line(log_path, "Nenhum card encontrado. Encerrando usuário.")
        return []

    # Salva TODOS os cards do grid no ig_items_all (sem precisar abrir cada reel)
    grid_items_for_all = []
    for c in all_cards:
        c.user = user_clean
        if not c.scraped_at:
            c.scraped_at = dt.datetime.now(dt.timezone.utc).isoformat()
        grid_items_for_all.append(c)
    log_line(log_path, f"[{user_clean}] {len(grid_items_for_all)} grid items prontos para ig_items_all")

    for i, it in enumerate(cards, 1):
        err = None
        try:
            log_line(log_path, f"[{user_clean}] Detalhando ALL {i}/{len(cards)}")
            open_in_new_tab(driver, it.url)

            if is_login_wall(driver):
                raise RuntimeError("Login wall ao abrir reel (ALL)")

            it = scrape_reel_detail(driver, it, log_path)

        except Exception as e:
            err = str(e)
            log_line(log_path, f"[{user_clean}] Erro no ALL reel {it.url} | {err}")

        finally:
            it.user = user_clean
            if not it.scraped_at:
                it.scraped_at = dt.datetime.now(dt.timezone.utc).isoformat()

            try:
                close_tab_go_back(driver)
            except Exception:
                pass

            detailed_all.append(it)

    if not detailed_all:
        log_line(log_path, f"[{user_clean}] Nenhum detalhe coletado. Encerrando usuário.")
        return []

    recent = [x for x in detailed_all if within_days(x.post_date_iso, args.days)] if args.days > 0 else list(detailed_all)

    if not recent:
        # fallback prometido no cabeçalho: usa todos
        log_line(log_path, f"[{user_clean}] 0 itens dentro de {args.days} dias. Fallback: usando TODOS os itens coletados.")
        recent = list(detailed_all)

  

    recent.sort(key=score_item, reverse=True)
    top_n = max(0, int(args.top))
    top_items = recent[:top_n]
    log_line(log_path, f"[{user_clean}] TOP selecionado: {len(top_items)} itens")

    videos_dir = os.path.join(args.out, "videos")
    os.makedirs(videos_dir, exist_ok=True)

    gemini_disabled = False

    for i, it in enumerate(top_items, 1):
        gemini_error = None
        try:
            log_line(log_path, f"[{user_clean}] Processando TOP {i}/{len(top_items)}")
            open_in_new_tab(driver, it.url)

            if is_login_wall(driver):
                log_line(log_path, f"[{user_clean}] Login wall detectado no TOP: {it.url} (pulando item)")
                try:
                    close_tab_go_back(driver)
                except Exception:
                    pass
                continue



            # Download: obrigatório se download_videos=True OU se with_gemini=True
            _need_video = args.download_videos or (args.with_gemini and not gemini_disabled)
            if _need_video:
                vp = download_reel_mp4(driver, it, videos_dir, log_path)
                it.video_path = vp

            if args.with_gemini and (not gemini_disabled):
                if it.video_path and os.path.exists(it.video_path):
                    log_line(log_path, f"[{user_clean}] Gemini: transcrição + hook analysis (TOP)")
                    try:
                        out = gemini_analyze_video(gem_client, it.video_path)
                        it.transcript = (out.get("transcript") or "").strip() or None
                        it.hook_analysis = (out.get("hook_analysis") or "").strip() or None
                    except Exception as e:
                        gemini_error = str(e)
                        if "RESOURCE_EXHAUSTED" in gemini_error or "429" in gemini_error:
                            gemini_disabled = True
                            log_line(log_path, f"[{user_clean}] Gemini desativado para os próximos (429/RESOURCE_EXHAUSTED).")
                        raise
                    finally:
                        # Se o usuário não pediu para manter os vídeos, apaga após análise
                        if not args.download_videos and it.video_path and os.path.exists(it.video_path):
                            try:
                                os.remove(it.video_path)
                                it.video_path = None
                                log_line(log_path, f"[{user_clean}] Vídeo temporário removido após análise Gemini.")
                            except Exception:
                                pass
                else:
                    log_line(log_path, f"[{user_clean}] Gemini pulado: download do vídeo falhou para {it.url}")

            it.user = user_clean
            it.scraped_at = dt.datetime.now(dt.timezone.utc).isoformat()

        except Exception as e:
            if not gemini_error:
                gemini_error = str(e)
            log_line(log_path, f"[{user_clean}] Erro no TOP reel {it.url} | {gemini_error}")
            it.user = user_clean
            if not it.scraped_at:
                it.scraped_at = dt.datetime.now(dt.timezone.utc).isoformat()

        finally:
            try:
                close_tab_go_back(driver)
            except Exception:
                pass
            detailed_top.append(it)

    # Salva stats de TODOS os reels na tabela separada (para analytics reais)
    # Combina: detailed_all (reels com detalhe) + grid_items_for_all (reels do grid sem detalhe)
    try:
        # Merge: detailed_all tem mais dados (likes, comments, date), grid tem só views
        all_for_db = list(detailed_all)
        detailed_urls = {x.url for x in detailed_all}
        # Adiciona cards do grid que NÃO foram detalhados
        grid_only = [c for c in grid_items_for_all if c.url not in detailed_urls]
        all_for_db.extend(grid_only)
        if all_for_db:
            db_upsert_all_stats(args.db, all_for_db)
            log_line(log_path, f"[{user_clean}] ig_items_all: {len(all_for_db)} stats salvos ({len(detailed_all)} detalhados + {len(grid_only)} grid)")
    except Exception as e:
        log_line(log_path, f"[{user_clean}] Erro ig_items_all: {e}")

    # Salva TOP reels no ig_items (com transcrição, hook, etc)
    try:
        keep_urls = [x.url for x in detailed_top]
        db_delete_user_except_urls(args.db, user_clean, keep_urls)
        db_upsert_many(args.db, detailed_top)
        log_line(log_path, f"[{user_clean}] DB atualizado (somente TOP): {args.db} | itens={len(detailed_top)}")
    except Exception as e:
        log_line(log_path, f"[{user_clean}] Erro DB: {e}")

    try:
        export_top_to_excel(args.excel, detailed_top, log_path)
    except Exception as e:
        log_line(log_path, f"[{user_clean}] Erro Excel: {e}")

    out_dir = args.out
    os.makedirs(out_dir, exist_ok=True)
    out_json = os.path.join(out_dir, f"top_items_{user_clean}.json")

    payload = []
    for x in detailed_top:
        d = asdict(x)
        d["eng_rate"] = calc_eng_rate(x)
        payload.append(d)

    payload = sanitize_obj(payload)

    with open(out_json, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)



    log_line(log_path, f"[{user_clean}] Top {len(payload)} salvo em: {out_json}")

    if args.strategy_json:
        try:
            update_strategy_report(
                args.strategy_json,
                user_clean,
                detailed_top,
                log_path,
                my_username=args.my_username or "",
                ideas_n=args.ideas_n or 0
            )

            strategy_dir = os.path.join(args.out, "strategies")
            strategy_data = ensure_strategy_json(args.strategy_json, my_username=args.my_username or "", ideas_n=args.ideas_n or 0)
            path = save_strategy_versioned(strategy_dir, strategy_data)
            log_line(log_path, f"[{user_clean}] Strategy versionada salva: {path}")

        except Exception as e:
            log_line(log_path, f"[{user_clean}] Erro strategy_report.json: {e}")

    return detailed_top


# =========================
# Login only mode
# =========================


import os
import time
from selenium.common.exceptions import WebDriverException

def has_session_cookie(driver) -> bool:
    try:
        for c in driver.get_cookies():
            if c.get("name") == "sessionid" and c.get("value"):
                return True
    except Exception:
        return False
    return False

def run_login_only(args, log_path: str) -> int:
    """
    Abre Chrome com profile_dir.
    Você faz login manual.
    Quando detectar que está logado, salva cookies automaticamente.
    Depois disso, você pode fechar a janela quando quiser.
    """
    os.makedirs(args.out, exist_ok=True)
    cookie_json = os.path.join(args.out, "ig_cookies.json")

    driver = make_driver(args.profile_dir, args.chromedriver, headless=False)

    saved = False
    start = time.time()

    try:
        # abre instagram direto para facilitar
        try:
            driver.get("https://www.instagram.com/")
        except Exception:
            pass

        log_line(log_path, "Chrome aberto. Faça login manual no Instagram.")
        log_line(log_path, "Assim que o login for detectado, vou salvar os cookies automaticamente.")
        log_line(log_path, "Depois que aparecer 'Cookies salvos', você pode fechar a janela.")

        while True:
            # timeout opcional
            if args.manual_timeout_sec and (time.time() - start) > args.manual_timeout_sec:
                log_line(log_path, "Timeout. Encerrando login_only.")
                return 2

            try:
                # se já salvou, só espera você fechar
                if saved:
                    _ = driver.title
                    time.sleep(1)
                    continue

                # tenta detectar login
                if looks_logged_in(driver) or has_session_cookie(driver):
                    save_cookies_json(driver, cookie_json)
                    log_line(log_path, f"Cookies salvos em: {cookie_json}")
                    saved = True

                time.sleep(1)

            except WebDriverException:
                # você fechou o chrome
                if not saved:
                    log_line(log_path, "Chrome foi fechado antes de eu conseguir salvar os cookies.")
                    return 3
                return 0

    finally:
        try:
            driver.quit()
        except Exception:
            pass


# =========================
# Main
# =========================
def main():
    ap = argparse.ArgumentParser()

    ap.add_argument("--user", default=None, help="Usuário do Instagram (sem @)")
    ap.add_argument("--users", default=None, help="Vários usuários separados por vírgula, ex: user1,user2")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--profile_dir", default=DEFAULT_PROFILE_DIR)
    ap.add_argument("--out", default=DEFAULT_OUT_DIR)
    ap.add_argument("--limit_cards", type=int, default=80)
    ap.add_argument("--scroll_rounds", type=int, default=12)
    ap.add_argument("--chromedriver", default=None)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--gemini_api_key", default="", help="API key do Gemini")

    ap.add_argument("--db", default=DEFAULT_DB_PATH, help="Caminho do sqlite")
    ap.add_argument("--excel", default=DEFAULT_EXCEL_PATH, help="Caminho do Excel .xlsx para salvar TOP")

    ap.add_argument("--with_gemini", action="store_true")
    ap.add_argument("--download_videos", action="store_true")

    ap.add_argument("--strategy_json", default=None, help="Se setado, cria/atualiza strategy_report.json (caminho)")
    ap.add_argument("--make_report", action="store_true", help="Atalho: cria/atualiza strategy_report.json no out_dir")
    ap.add_argument("--my_username", default="", help="Seu @ para meta do report/strategy")
    ap.add_argument("--ideas_n", type=int, default=0, help="Apenas meta (não gera ideias aqui)")

    # novo
    ap.add_argument("--login_only", action="store_true", help="Só faz login e salva cookies, depois sai")
    ap.add_argument("--manual_timeout_sec", type=int, default=900, help="Tempo máximo para login manual (segundos)")

    args = ap.parse_args()
    if args.gemini_api_key:
        os.environ["GEMINI_API_KEY"] = args.gemini_api_key


    ensure_dirs(args.profile_dir, args.out, DEFAULT_LOGS_DIR)
    log_path = os.path.join(DEFAULT_LOGS_DIR, f"run_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.log")

    log_line(log_path, "Iniciando instaos.py")

    if args.login_only:
        code = run_login_only(args, log_path=log_path)
        raise SystemExit(code)

    users: List[str] = []
    if args.users:
        users = [u.strip().lstrip("@") for u in re.split(r"[,\s]+", args.users.strip()) if u.strip()]
    elif args.user:
        users = [args.user.strip().lstrip("@")]

    if not users:
        raise SystemExit("Você precisa passar --user ou --users (vírgula)")

    if args.make_report and not args.strategy_json:
        args.strategy_json = os.path.join(args.out, "strategy_report.json")

    if isinstance(args.strategy_json, str) and args.strategy_json.strip().lower() == "default":
        args.strategy_json = DEFAULT_STRATEGY_JSON

    log_line(log_path, f"OUT_DIR: {args.out}")
    log_line(log_path, f"EXCEL:   {args.excel}")
    log_line(log_path, f"DB:      {args.db}")
    if args.strategy_json:
        log_line(log_path, f"STRAT:   {args.strategy_json}")
    log_line(log_path, f"USERS:   {users} | top={args.top} | days={args.days}")

    driver = make_driver(args.profile_dir, args.chromedriver, args.headless)

    all_top_items: List[IGItem] = []
    try:
        for u in users:
            args.user = u
            top_items = run_for_user(args, driver, log_path)
            all_top_items.extend(top_items)

        agg_json = os.path.join(args.out, "top_items_all.json")
        payload = []
        for x in all_top_items:
            d = asdict(x)
            d["eng_rate"] = calc_eng_rate(x)
            payload.append(d)

        with open(agg_json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        log_line(log_path, f"Agregado salvo em: {agg_json} | itens={len(payload)}")

    finally:
        try:
            driver.quit()
        except Exception:
            pass
        log_line(log_path, "Finalizado instaos.py")


if __name__ == "__main__":
    main()
