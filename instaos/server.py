#!/usr/bin/env python3
"""
Lumio — servidor FastAPI
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Instalar dependências:
  pip install fastapi "uvicorn[standard]" python-multipart
       selenium requests google-genai yt-dlp pandas openpyxl

Coloque server.py, lumio.py e index.html na mesma pasta.

Iniciar:
  python server.py

Acessar:
  http://localhost:8100
  http://<IP_LOCAL>:8100  (rede local)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""
import os, sys, json, uuid, asyncio, threading, traceback, datetime as dt, sqlite3, re, time
import queue as Q
from pathlib import Path
from typing import Dict, List, Optional, Any
from concurrent.futures import ThreadPoolExecutor

import ia as _ia  # texto -> Claude pela assinatura (CLIProxyAPI); vídeo -> Gemini
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, Form
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

# ── Importa funções do lumio.py ───────────────────────────────────────────
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

try:
    import lumio as ig
    import importlib
    importlib.reload(ig)  # Garante versão mais recente do lumio.py
    INSTAOS_OK = True
except Exception as _e:
    INSTAOS_OK = False
    print(f"[WARN] lumio.py não encontrado ou erro: {_e}")

try:
    import carousel_forge as cforge
    CAROUSEL_OK = True
except Exception as _e2:
    cforge = None
    CAROUSEL_OK = False
    print(f"[WARN] carousel_forge.py não encontrado: {_e2}")

# ── Config ───────────────────────────────────────────────────────────────────
import maquina  # host/porta e caminhos por máquina (Windows dele, Mac da Dra)
import dono as _dono  # quem é o dono deste Lumio (dono/dono.json, fora do git)
HOST         = maquina.HOST   # LUMIO_HOST; padrão 0.0.0.0
PORT         = maquina.PORTA  # LUMIO_PORT; padrão 8100
MAX_JOBS     = 30

DEFAULT_OUT_DIR   = str(BASE_DIR / "ig_scrape_out")
DEFAULT_DB_PATH   = str(BASE_DIR / "ig_scrape_out" / "lumio.sqlite3")
DEFAULT_PROF_DIR  = str(BASE_DIR / "chrome_profile_instagram")
SAVED_USERS_PATH  = str(BASE_DIR / "saved_users.json")
SETTINGS_PATH     = str(BASE_DIR / "lumio_settings.json")
STRATEGIES_DIR    = str(BASE_DIR / "ig_scrape_out" / "strategies")
IDEAS_DB_PATH     = str(BASE_DIR / "ig_scrape_out" / "used_ideas.sqlite3")
MAX_USED_IDEAS    = 50  # FIFO: apaga a mais antiga ao exceder

os.makedirs(DEFAULT_OUT_DIR, exist_ok=True)
os.makedirs(STRATEGIES_DIR, exist_ok=True)

# ── Carrega settings persistidas no boot ─────────────────────────────────────
try:
    with open(SETTINGS_PATH, "r", encoding="utf-8") as _sf:
        _boot_settings = json.load(_sf)
    if _boot_settings.get("geminiKey"):
        os.environ["GEMINI_API_KEY"] = _boot_settings["geminiKey"]
        print(f"  [BOOT] Gemini API Key carregada de {os.path.basename(SETTINGS_PATH)}")
except Exception:
    pass

# ── Estado global ────────────────────────────────────────────────────────────
_jobs: Dict[str, dict] = {}
_jobs_lock = threading.Lock()
# Um scraping por vez: dois Chromes no mesmo profile se derrubam (07/12/2026: diário e semanal
# começaram juntos às 7h15, o diário caiu em 32s e o semanal "terminou" em 62s sem ler nada).
_chrome_lock = threading.Lock()

def _esperar_chrome(jid: str, prof_dir: str = ""):
    if not _chrome_lock.acquire(blocking=False):
        _send(jid, type="log", msg="[FILA] Outro scraping está usando o Chrome — aguardando ele terminar…")
        _chrome_lock.acquire()
        _send(jid, type="log", msg="[FILA] Chrome liberado, começando.")
    if prof_dir:
        _matar_chrome_orfao(jid, prof_dir)

def _matar_chrome_orfao(jid: str, prof_dir: str):
    """Com a vez garantida, nenhum Chrome legítimo do Lumio usa este perfil. Se sobrou algum
    (scraping que caiu no meio), ele segura o perfil e todo Chrome novo morre em ~30s com
    'DevToolsActivePort file doesn't exist' — foi o que travou o diário de 07/12/2026."""
    try:
        import psutil
    except Exception:
        return
    alvo = os.path.normcase(os.path.abspath(prof_dir))
    mortos = 0
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            nome = (p.info["name"] or "").lower()  # chrome.exe (Windows), "Google Chrome" (Mac)
            if "chrome" not in nome and "chromium" not in nome:
                continue
            cmd = os.path.normcase(" ".join(p.info["cmdline"] or []))
            if alvo in cmd:
                p.kill(); mortos += 1
        except Exception:
            pass
    if mortos:
        _send(jid, type="log", msg=f"[LIMPEZA] Fechei {mortos} processo(s) de Chrome que tinham ficado presos no perfil do Instagram.")
        time.sleep(2)
_pool = ThreadPoolExecutor(max_workers=2)  # Selenium é pesado; limite de 2

try:
    from google import genai as _genai
except Exception:
    _genai = None


SEM_IA_TEXTO = ("Sem a chave do Gemini, o texto precisa do Claude: em Configurações > Inteligência, "
                "conecte a conta Claude e deixe o motor no Claude (ou cole a chave do Gemini).")


def _ia_texto_ok(gemini_key: str) -> bool:
    """Texto vai pelo Claude da assinatura (ia.py). A chave do Gemini só é obrigatória quando o
    motor escolhido é o Gemini ou quando o Claude não está conectado (decisão dele, 07/12/2026).
    Faz uma chamada mínima ao Claude (cache de 5 min): em endpoint async, chamar em executor."""
    if gemini_key:
        return True
    return _ia.config().get("motor") == "claude" and bool(_ia.testar().get("ok"))


async def _exigir_ia_texto(gemini_key: str):
    if not await asyncio.get_event_loop().run_in_executor(None, _ia_texto_ok, gemini_key):
        raise HTTPException(400, SEM_IA_TEXTO)

# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS DE JOB
# ══════════════════════════════════════════════════════════════════════════════
def _new_job(kind: str = "scrape") -> str:
    jid = str(uuid.uuid4())
    with _jobs_lock:
        if len(_jobs) >= MAX_JOBS:
            oldest = list(_jobs.keys())[0]
            _jobs.pop(oldest, None)
        _jobs[jid] = {"id": jid, "kind": kind, "status": "idle", "queue": Q.Queue()}
    return jid

def _job(jid: str) -> dict:
    with _jobs_lock:
        j = _jobs.get(jid)
    if not j:
        raise HTTPException(404, f"Job {jid} não encontrado.")
    return j

def _send(jid: str, **kwargs):
    j = _jobs.get(jid)
    if j:
        j["queue"].put(kwargs)

# ══════════════════════════════════════════════════════════════════════════════
#  SAVED USERS
# ══════════════════════════════════════════════════════════════════════════════
def load_saved_users() -> List[str]:
    try:
        if os.path.exists(SAVED_USERS_PATH):
            with open(SAVED_USERS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [u.lstrip("@") for u in data if u]
            if isinstance(data, dict):
                users = []
                for v in data.values():
                    if isinstance(v, list):
                        users.extend(v)
                return [u.lstrip("@") for u in users if u]
    except Exception:
        pass
    return []

def save_saved_users(users: List[str]):
    with open(SAVED_USERS_PATH, "w", encoding="utf-8") as f:
        json.dump(sorted(set(u.lstrip("@") for u in users if u)), f, ensure_ascii=False, indent=2)

# ══════════════════════════════════════════════════════════════════════════════
#  DB HELPERS  (lê direto do SQLite)
# ══════════════════════════════════════════════════════════════════════════════
def db_get_items(db_path: str, user: str = "", limit: int = 500) -> List[dict]:
    if not os.path.exists(db_path):
        return []
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        q = "SELECT * FROM ig_items"
        params: list = []
        if user:
            q += " WHERE user = ?"
            params.append(user.lstrip("@"))
        q += " ORDER BY views DESC LIMIT ?"
        params.append(limit)
        rows = con.execute(q, params).fetchall()
        con.close()
        return [dict(r) for r in rows]
    except Exception as e:
        print(f"db_get_items error: {e}")
        return []

def db_get_items_all(db_path: str, user: str = "", limit: int = 2000) -> List[dict]:
    """Lê da tabela ig_items_all (todos os reels coletados, só stats)."""
    if not os.path.exists(db_path):
        return []
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        # Verifica se tabela existe
        tbl = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ig_items_all'").fetchone()
        if not tbl:
            con.close()
            return []
        q = "SELECT * FROM ig_items_all"
        params: list = []
        if user:
            q += " WHERE user = ?"
            params.append(user.lstrip("@"))
        q += " ORDER BY views DESC LIMIT ?"
        params.append(limit)
        rows = con.execute(q, params).fetchall()
        con.close()
        return [dict(r) for r in rows]
    except Exception as e:
        print(f"db_get_items_all error: {e}")
        return []


# ── Reels que alimentam o plano da semana ──
# Pedido dele (07/12/2026): escolher por QUALIDADE, com cota fixa de reels da própria Dra,
# e as referências junto. Antes era "os 30 mais vistos da tabela detalhada" (27 reels,
# 8 deles do @drarturpsiquiatria de agosto).
PLANO_REELS_DRA = 8        # reels da própria Dra em todo plano
PLANO_REELS_REF = 12       # reels das referências (os outros perfis do banco)
PLANO_JANELA_DIAS = 120    # só o que foi postado nos últimos N dias
PLANO_IDADE_MIN_DIAS = 3   # reel mais novo que isso ainda não juntou visualização


def reels_do_plano(db_path: str, my_username: str = "", n_dra: int = PLANO_REELS_DRA,
                   n_ref: int = PLANO_REELS_REF, dias: int = PLANO_JANELA_DIAS) -> List[dict]:
    """Os melhores reels da Dra (cota fixa) + os melhores das referências (no máximo 2/3 de um perfil só).

    Qualidade = metade visualizações + metade engajamento, cada um medido em percentil DENTRO
    do próprio perfil (o melhor reel da Dra compete com os dela, não com os 185 mil do Thiago).
    Fora: dado quebrado (engajamento > 25% ou curtidas > visualizações), reel sem legenda e sem
    transcrição, reel de menos de 3 dias. Perfil sem nada na janela fica de fora (dado velho).
    Transcrição e análise do gancho entram quando o reel tem (tabela detalhada)."""
    my_username = (my_username or _dono.arroba()).lstrip("@")
    agora = dt.datetime.now(dt.timezone.utc)
    detalhe = {x["url"]: x for x in db_get_items(db_path, limit=5000)}
    todos = {x["url"]: dict(x) for x in db_get_items_all(db_path, limit=20000)}
    for u, x in detalhe.items():                     # junta transcrição/gancho
        todos.setdefault(u, dict(x)).update({k: x.get(k) for k in ("transcript", "hook_analysis", "video_path") if x.get(k)})

    def idade(x):
        try:
            return (agora - dt.datetime.fromisoformat(str(x.get("post_date_iso")).replace("Z", "+00:00"))).days
        except Exception:
            return None

    def ok(x):
        v, eng = x.get("views") or 0, x.get("eng_rate") or 0
        if v <= 0 or eng > 0.25 or (x.get("likes") or 0) > v:
            return False
        return bool((x.get("caption") or "").strip() or (x.get("transcript") or "").strip())

    por_perfil: Dict[str, list] = {}
    for x in todos.values():
        if ok(x):
            por_perfil.setdefault((x.get("user") or "").lstrip("@"), []).append(x)

    def melhores(lista, n, janela):
        d = [x for x in lista if (idade(x) is not None and PLANO_IDADE_MIN_DIAS <= idade(x) <= janela)]
        if len(d) < 2:
            return []
        for campo in ("views", "eng_rate"):
            ordem = sorted(d, key=lambda x: x.get(campo) or 0)
            for i, x in enumerate(ordem):
                x[f"_p_{campo}"] = i / (len(ordem) - 1)
        for x in d:
            x["qualidade"] = round(50 * x["_p_views"] + 50 * x["_p_eng_rate"], 1)
        return sorted(d, key=lambda x: x["qualidade"], reverse=True)[:n]

    eu = my_username.lstrip("@")
    da_dra = melhores(por_perfil.get(eu, []), n_dra, dias)
    if len(da_dra) < n_dra:                          # pouca coisa na janela: amplia só para ela
        da_dra = melhores(por_perfil.get(eu, []), n_dra, 3650)
    for x in da_dra:
        x["origem"] = "da_dra"

    # referências: as de maior qualidade, com teto por perfil (nenhum perfil toma o plano)
    teto = max(1, -(-n_ref * 2 // 3))
    cand = sorted((x for u, lst in por_perfil.items() if u != eu for x in melhores(lst, teto, dias)),
                  key=lambda x: x["qualidade"], reverse=True)
    refs = cand[:n_ref]
    for x in refs:
        x["origem"] = "referencia"
    return da_dra + refs


def db_delete_urls(db_path: str, urls: List[str]):
    if not urls or not os.path.exists(db_path):
        return
    con = sqlite3.connect(db_path)
    con.executemany("DELETE FROM ig_items WHERE url = ?", [(u,) for u in urls])
    con.commit()
    con.close()

def db_get_users(db_path: str) -> List[str]:
    if not os.path.exists(db_path):
        return []
    try:
        con = sqlite3.connect(db_path)
        rows = con.execute("SELECT DISTINCT user FROM ig_items ORDER BY user").fetchall()
        con.close()
        return [r[0] for r in rows if r[0]]
    except Exception:
        return []

def db_stats(db_path: str) -> dict:
    if not os.path.exists(db_path):
        return {"total": 0, "users": 0, "avg_views": 0, "avg_eng": 0}
    try:
        con = sqlite3.connect(db_path)
        row = con.execute("""
            SELECT COUNT(*) as total,
                   COUNT(DISTINCT user) as users,
                   COALESCE(AVG(views),0) as avg_views,
                   COALESCE(AVG(eng_rate),0) as avg_eng
            FROM ig_items
        """).fetchone()
        con.close()
        return {"total": row[0], "users": row[1],
                "avg_views": round(row[2] or 0), "avg_eng": round((row[3] or 0)*100, 2)}
    except Exception:
        return {"total": 0, "users": 0, "avg_views": 0, "avg_eng": 0}

# ══════════════════════════════════════════════════════════════════════════════
#  USED IDEAS DB  (evita repetição entre gerações — FIFO, máx 50 ideias)
# ══════════════════════════════════════════════════════════════════════════════
def ideas_db_init():
    """Cria a tabela se não existir."""
    con = sqlite3.connect(IDEAS_DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS used_ideas (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            title   TEXT NOT NULL DEFAULT '',
            hook    TEXT NOT NULL DEFAULT '',
            angle   TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    con.commit()
    con.close()

def ideas_db_load() -> List[dict]:
    """Retorna as ideias salvas (mais recentes primeiro)."""
    ideas_db_init()
    con = sqlite3.connect(IDEAS_DB_PATH)
    rows = con.execute(
        "SELECT title, hook, angle FROM used_ideas ORDER BY id DESC"
    ).fetchall()
    con.close()
    return [{"title": r[0], "hook": r[1], "angle": r[2]} for r in rows]

def ideas_db_save(new_ideas: List[dict]):
    """Insere novas ideias e mantém o limite FIFO de MAX_USED_IDEAS."""
    if not new_ideas:
        return
    ideas_db_init()
    con = sqlite3.connect(IDEAS_DB_PATH)
    for idea in new_ideas:
        con.execute(
            "INSERT INTO used_ideas (title, hook, angle) VALUES (?, ?, ?)",
            (
                (idea.get("title") or "")[:200],
                (idea.get("hook")  or "")[:300],
                (idea.get("angle") or "")[:200],
            )
        )
    # FIFO: apaga as mais antigas se ultrapassar o limite
    con.execute("""
        DELETE FROM used_ideas WHERE id IN (
            SELECT id FROM used_ideas
            ORDER BY id ASC
            LIMIT MAX(0, (SELECT COUNT(*) FROM used_ideas) - ?)
        )
    """, (MAX_USED_IDEAS,))
    con.commit()
    con.close()

def ideas_db_clear():
    """Limpa todas as ideias salvas."""
    ideas_db_init()
    con = sqlite3.connect(IDEAS_DB_PATH)
    con.execute("DELETE FROM used_ideas")
    con.commit()
    con.close()

def ideas_db_stats() -> dict:
    """Retorna contagem atual de ideias salvas."""
    try:
        ideas_db_init()
        con = sqlite3.connect(IDEAS_DB_PATH)
        count = con.execute("SELECT COUNT(*) FROM used_ideas").fetchone()[0]
        con.close()
        return {"count": count, "max": MAX_USED_IDEAS}
    except Exception:
        return {"count": 0, "max": MAX_USED_IDEAS}


# ══════════════════════════════════════════════════════════════════════════════
def extract_hashtags(caption: str) -> List[str]:
    return re.findall(r"#(\w+)", caption or "")

def hook_score_from_analysis(analysis: str) -> Optional[int]:
    if not analysis:
        return None
    m = re.search(r"[Nn]ota.*?(\d+)\s*/\s*10", analysis)
    if m:
        return int(m.group(1))
    return None

# ── Analytics cache (evita recalcular a cada request) ────────────────────────
_analytics_cache: Dict[str, dict] = {}
_analytics_cache_ts: Dict[str, float] = {}
ANALYTICS_CACHE_TTL = 60  # segundos

def calc_analytics_cached(items: List[dict], cache_key: str = "default", items_all: List[dict] = None) -> dict:
    now = time.time()
    if cache_key in _analytics_cache and (now - _analytics_cache_ts.get(cache_key, 0)) < ANALYTICS_CACHE_TTL:
        return _analytics_cache[cache_key]
    result = calc_analytics(items, items_all=items_all)
    _analytics_cache[cache_key] = result
    _analytics_cache_ts[cache_key] = now
    return result

def calc_analytics(items: List[dict], items_all: List[dict] = None) -> dict:
    """Calcula analytics. Se items_all disponível, usa pra timeline e métricas gerais (mais preciso).
    items = top reels (com hook/transcrição). items_all = todos os reels coletados (só stats)."""
    if not items:
        return {}

    # Fonte de dados pra métricas gerais: items_all se disponível, senão items
    stats_src = items_all if items_all else items
    has_all = bool(items_all)

    views_list    = [x["views"]    for x in stats_src if x.get("views")]
    likes_list    = [x["likes"]    for x in stats_src if x.get("likes")]
    comments_list = [x["comments"] for x in stats_src if x.get("comments")]
    eng_list      = [x["eng_rate"] for x in stats_src if x.get("eng_rate")]

    # Hashtags (usa items_all se disponível — mais representativo)
    all_tags: List[str] = []
    for x in stats_src:
        all_tags.extend(extract_hashtags(x.get("caption") or ""))
    tag_counts: Dict[str, int] = {}
    for t in all_tags:
        tag_counts[t.lower()] = tag_counts.get(t.lower(), 0) + 1
    top_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)[:10]

    # Hook scores (sempre de items — só top tem hook_analysis)
    hook_scores = []
    for x in items:
        s = hook_score_from_analysis(x.get("hook_analysis") or "")
        if s is not None:
            hook_scores.append(s)

    # Timeline — views por data + contagem de reels por data (usa stats_src)
    # USA SOMENTE post_date_iso (data real de publicação).
    # Nunca usa scraped_at como fallback — isso agruparia todos os reels sem data na data de hoje.
    timeline = {}
    timeline_count = {}
    for x in stats_src:
        iso = x.get("post_date_iso")  # só data real de publicação
        if iso:
            try:
                d = dt.datetime.fromisoformat(iso.replace("Z","+00:00")).strftime("%Y-%m-%d")
                timeline[d] = timeline.get(d, 0) + (x.get("views") or 0)
                timeline_count[d] = timeline_count.get(d, 0) + 1
            except Exception:
                pass

    # Engajamento por dia da semana (usa stats_src)
    weekday_eng: Dict[int, list] = {i: [] for i in range(7)}
    for x in stats_src:
        iso = x.get("post_date_iso")
        if iso and x.get("eng_rate"):
            try:
                wd = dt.datetime.fromisoformat(iso.replace("Z","+00:00")).weekday()
                weekday_eng[wd].append(x["eng_rate"])
            except Exception:
                pass
    weekday_avg = {k: round(sum(v)/len(v)*100, 2) if v else 0 for k, v in weekday_eng.items()}

    # Views distribution (usa stats_src)
    buckets = {"<10k": 0, "10k-50k": 0, "50k-200k": 0, "200k-1M": 0, ">1M": 0}
    for v in views_list:
        if v < 10000:    buckets["<10k"] += 1
        elif v < 50000:  buckets["10k-50k"] += 1
        elif v < 200000: buckets["50k-200k"] += 1
        elif v < 1000000:buckets["200k-1M"] += 1
        else:            buckets[">1M"] += 1

    # Creators ranking (usa stats_src)
    creator_stats: Dict[str, dict] = {}
    for x in stats_src:
        u = x.get("user") or "?"
        if u not in creator_stats:
            creator_stats[u] = {"views": 0, "items": 0, "eng_sum": 0, "likes": 0, "comments": 0}
        creator_stats[u]["views"]    += x.get("views") or 0
        creator_stats[u]["items"]    += 1
        creator_stats[u]["eng_sum"]  += x.get("eng_rate") or 0
        creator_stats[u]["likes"]    += x.get("likes") or 0
        creator_stats[u]["comments"] += x.get("comments") or 0
    creator_rank = sorted(
        [{"user": k,
          "views":    v["views"],
          "items":    v["items"],
          "likes":    v["likes"],
          "comments": v["comments"],
          "avg_eng":  round(v["eng_sum"]/v["items"]*100, 2) if v["items"] else 0,
          "avg_views": round(v["views"]/v["items"]) if v["items"] else 0,
         }
         for k, v in creator_stats.items()],
        key=lambda x: x["views"], reverse=True
    )

    return {
        "total_items":    len(stats_src),
        "total_top":      len(items),
        "has_all_stats":  has_all,
        "avg_views":      round(sum(views_list)/len(views_list)) if views_list else 0,
        "max_views":      max(views_list) if views_list else 0,
        "avg_likes":      round(sum(likes_list)/len(likes_list)) if likes_list else 0,
        "avg_comments":   round(sum(comments_list)/len(comments_list)) if comments_list else 0,
        "avg_eng":        round(sum(eng_list)/len(eng_list)*100, 2) if eng_list else 0,
        "max_eng":        round(max(eng_list)*100, 2) if eng_list else 0,
        "avg_hook_score": round(sum(hook_scores)/len(hook_scores), 1) if hook_scores else None,
        "top_hashtags":   top_tags,
        "views_buckets":  buckets,
        "timeline":       dict(sorted(timeline.items())),
        "timeline_count": dict(sorted(timeline_count.items())),
        "weekday_avg_eng": weekday_avg,
        "creator_ranking": creator_rank[:10],
    }

PROFILE_DB_PATH = str(BASE_DIR / "ig_scrape_out" / "profiles.sqlite3")

# ══════════════════════════════════════════════════════════════════════════════
#  PROFILE SNAPSHOTS DB  (followers, following, media_count por @)
# ══════════════════════════════════════════════════════════════════════════════
def profile_db_init():
    con = sqlite3.connect(PROFILE_DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS profile_snapshots (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user        TEXT NOT NULL,
            day         TEXT,
            followers   INTEGER,
            following   INTEGER,
            media_count INTEGER,
            gained_followers INTEGER,
            source      TEXT DEFAULT 'scrape',
            scraped_at  TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    # Migrar tabelas antigas que não têm as colunas novas
    try:
        con.execute("SELECT day FROM profile_snapshots LIMIT 1")
    except sqlite3.OperationalError:
        try: con.execute("ALTER TABLE profile_snapshots ADD COLUMN day TEXT")
        except: pass
        try: con.execute("ALTER TABLE profile_snapshots ADD COLUMN gained_followers INTEGER")
        except: pass
        try: con.execute("ALTER TABLE profile_snapshots ADD COLUMN source TEXT DEFAULT 'scrape'")
        except: pass
    con.execute("CREATE INDEX IF NOT EXISTS idx_ps_user ON profile_snapshots(user)")
    con.commit()
    con.close()

def profile_db_save(user: str, followers: int, following: int, media_count: int):
    profile_db_init()
    today = dt.date.today().isoformat()
    con = sqlite3.connect(PROFILE_DB_PATH)
    # Verifica se já existe entrada para hoje
    existing = con.execute(
        "SELECT id, followers FROM profile_snapshots WHERE user=? AND day=?",
        (user.lstrip("@"), today)
    ).fetchone()

    if existing:
        # Atualiza o registro de hoje em vez de duplicar
        prev = con.execute(
            "SELECT followers FROM profile_snapshots WHERE user=? AND day<? ORDER BY day DESC LIMIT 1",
            (user.lstrip("@"), today)
        ).fetchone()
        gained = (followers - prev[0]) if prev and prev[0] else None
        con.execute(
            """UPDATE profile_snapshots
               SET followers=?, following=?, media_count=?,
                   gained_followers=?, scraped_at=datetime('now'), source='scrape'
               WHERE user=? AND day=?""",
            (followers, following, media_count, gained, user.lstrip("@"), today)
        )
    else:
        # Calcula ganho em relação ao dia anterior
        prev = con.execute(
            "SELECT followers FROM profile_snapshots WHERE user=? ORDER BY COALESCE(day, date(scraped_at)) DESC LIMIT 1",
            (user.lstrip("@"),)
        ).fetchone()
        gained = (followers - prev[0]) if prev and prev[0] else None
        con.execute(
            """INSERT INTO profile_snapshots
               (user, day, followers, following, media_count, gained_followers, source)
               VALUES (?,?,?,?,?,?,'scrape')""",
            (user.lstrip("@"), today, followers, following, media_count, gained)
        )
    con.commit()
    con.close()

def profile_db_users() -> List[str]:
    """Retorna todos os @ que têm snapshots de perfil."""
    profile_db_init()
    try:
        con = sqlite3.connect(PROFILE_DB_PATH)
        rows = con.execute(
            "SELECT DISTINCT user FROM profile_snapshots ORDER BY user"
        ).fetchall()
        con.close()
        return [r[0] for r in rows if r[0]]
    except Exception:
        return []

def profile_db_get(user: str = "", days: int = 90) -> List[dict]:
    profile_db_init()
    try:
        con = sqlite3.connect(PROFILE_DB_PATH)
        con.row_factory = sqlite3.Row
        since = (dt.datetime.utcnow() - dt.timedelta(days=days)).strftime("%Y-%m-%d")
        if user:
            rows = con.execute(
                "SELECT * FROM profile_snapshots WHERE user=? AND scraped_at>=? ORDER BY scraped_at ASC",
                (user.lstrip("@"), since)
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM profile_snapshots WHERE scraped_at>=? ORDER BY user, scraped_at ASC",
                (since,)
            ).fetchall()
        con.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

def profile_db_latest(users: List[str]) -> Dict[str, dict]:
    """Retorna o snapshot mais recente de cada @ da lista."""
    profile_db_init()
    result = {}
    try:
        con = sqlite3.connect(PROFILE_DB_PATH)
        con.row_factory = sqlite3.Row
        for u in users:
            u = u.lstrip("@")
            row = con.execute(
                "SELECT * FROM profile_snapshots WHERE user=? ORDER BY scraped_at DESC LIMIT 1", (u,)
            ).fetchone()
            if row:
                result[u] = dict(row)
        con.close()
    except Exception:
        pass
    return result

def profile_db_growth(user: str) -> List[dict]:
    """Retorna um snapshot por dia com ganho — usa valores salvos ou calcula do anterior."""
    profile_db_init()
    try:
        con = sqlite3.connect(PROFILE_DB_PATH)
        con.row_factory = sqlite3.Row
        rows = con.execute("""
            SELECT COALESCE(day, date(scraped_at))  as day,
                   MAX(followers)                   as followers,
                   MAX(media_count)                 as media_count,
                   MAX(following)                   as following,
                   MAX(gained_followers)             as gained_followers,
                   MAX(gained_media)                as gained_media
            FROM profile_snapshots
            WHERE user = ?
            GROUP BY COALESCE(day, date(scraped_at))
            ORDER BY day ASC
        """, (user.lstrip("@"),)).fetchall()
        con.close()
        result = [dict(r) for r in rows if r["day"] and r["followers"]]
        # SÓ dado medido, nada inventado. Ganho diário só existe entre dois dias seguidos.
        # Depois de um buraco sem coleta (ex.: 02/09 → 06/12/2026), o ganho do dia fica None e o
        # ganho REAL do intervalo inteiro vai em ganho_intervalo / sem_coleta_dias.
        for i, row in enumerate(result):
            prev = result[i - 1] if i else None
            row["sem_coleta_dias"] = 0
            row["ganho_intervalo"] = None
            row["gained_followers"] = row["gained_media"] = None
            if not prev:
                continue
            n = (dt.date.fromisoformat(row["day"]) - dt.date.fromisoformat(prev["day"])).days
            gf = row["followers"] - prev["followers"]
            gm = (row["media_count"] - prev["media_count"]
                  if prev.get("media_count") is not None and row.get("media_count") is not None else None)
            if n == 1:
                row["gained_followers"], row["gained_media"] = gf, gm
            else:
                row["sem_coleta_dias"] = n - 1
                row["ganho_intervalo"] = gf
                row["desde"] = prev["day"]
        return result
    except Exception:
        return []

def _num_ig(s):
    """Número como o IG escreve. Com multiplicador (mil/K/M) o separador é decimal
    ("1,2 mil", "1.2K"); sem multiplicador é milhar ("2,335 posts", "3.670")."""
    s = (s or "").strip().lower()
    mult = 1
    if re.search(r"milh|mi\b|\bm$|\dm$", s): mult = 1_000_000
    elif re.search(r"mil|k", s): mult = 1000
    s = re.sub(r"[^\d.,]", "", s)
    if not s: return None
    if mult > 1:
        s = s.replace(",", ".")
        if s.count(".") > 1: s = s.replace(".", "", s.count(".") - 1)
    else:
        s = s.replace(",", "").replace(".", "")
    try: return int(round(float(s) * mult))
    except Exception: return None

def _do_profile_scrape(jid: str, params: dict):
    """Abre cada @ no browser e coleta followers/following/media_count."""
    j = _jobs[jid]
    j["status"] = "running"
    tem_chrome = False
    driver = None
    orig_log = None
    try:
        orig_log = _patch_log(jid)
        import lumio as ig_mod
        import requests as req

        users    = [u.strip().lstrip("@") for u in params.get("users", []) if u.strip()]
        prof_dir = params.get("profile_dir", "").strip() or DEFAULT_PROF_DIR
        # Resolve caminhos relativos a BASE_DIR
        if not os.path.isabs(prof_dir):
            prof_dir = str(BASE_DIR / prof_dir)
        out_dir  = params.get("out_dir", "").strip() or DEFAULT_OUT_DIR
        if not os.path.isabs(out_dir):
            out_dir = str(BASE_DIR / out_dir)
        logs_dir = str(BASE_DIR / "logs")
        ig_mod.ensure_dirs(prof_dir, out_dir, logs_dir)
        log_path = os.path.join(logs_dir, f"profile_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.log")

        _esperar_chrome(jid, prof_dir); tem_chrome = True
        driver = ig_mod.make_driver(prof_dir, params.get("chromedriver") or None, headless=params.get("headless", False))

        total = len(users)
        for idx, user in enumerate(users):
            pct = 5 + int((idx / total) * 90)
            _send(jid, type="progress", pct=pct, msg=f"[{idx+1}/{total}] Lendo perfil @{user}…")

            try:
                url = f"https://www.instagram.com/{user}/"
                driver.get(url)
                import time; time.sleep(3)

                # Tenta via JSON interno do IG
                followers = following = media_count = None

                # Método 1: meta tags / page source
                src = driver.page_source or ""

                def extract_int(pattern, text):
                    m = re.search(pattern, text)
                    if m:
                        try: return int(m.group(1).replace(",","").replace(".",""))
                        except: pass
                    return None

                followers = following = media_count = None

                # Método 1: padrões JSON no page source
                for pat in [
                    r'"edge_followed_by":\{"count":(\d+)\}',
                    r'"follower_count":(\d+)',
                    r'"followers":(\d+)',
                ]:
                    if followers is None:
                        followers = extract_int(pat, src)

                for pat in [
                    r'"edge_follow":\{"count":(\d+)\}',
                    r'"following_count":(\d+)',
                ]:
                    if following is None:
                        following = extract_int(pat, src)

                for pat in [
                    r'"edge_owner_to_timeline_media":\{"count":(\d+)\}',
                    r'"media_count":(\d+)',
                ]:
                    if media_count is None:
                        media_count = extract_int(pat, src)

                # Método 2: API interna com cookies (fallback)
                if followers is None:
                    try:
                        cookies = {c["name"]: c["value"] for c in driver.get_cookies()}
                        headers = {
                            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                            "X-IG-App-ID": "936619743392459",
                            "X-ASBD-ID": "198387",
                            "X-IG-WWW-Claim": "0",
                            "X-Requested-With": "XMLHttpRequest",
                            "Accept": "*/*",
                            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
                            "Referer": f"https://www.instagram.com/{user}/",
                        }
                        r = req.get(
                            f"https://www.instagram.com/api/v1/users/web_profile_info/?username={user}",
                            cookies=cookies, headers=headers, timeout=15
                        )
                        if r.ok:
                            ud = r.json().get("data", {}).get("user", {})
                            followers   = ud.get("edge_followed_by", {}).get("count") or ud.get("follower_count")
                            following   = ud.get("edge_follow", {}).get("count") or ud.get("following_count")
                            media_count = ud.get("edge_owner_to_timeline_media", {}).get("count") or ud.get("media_count")
                    except Exception as e2:
                        _send(jid, type="log", msg=f"[WARN] API web_profile_info @{user}: {e2}")

                # Método 3: meta og:description ("X Followers, Y Following, Z Posts")
                # Roda também quando só "seguindo"/posts faltam (antes gravava seguindo=0).
                if followers is None or following is None or media_count is None:
                    try:
                        m_meta = re.search(r'<meta[^>]*property="og:description"[^>]*content="([^"]+)"', src)
                        if not m_meta:
                            m_meta = re.search(r'<meta[^>]*name="description"[^>]*content="([^"]+)"', src)
                        if m_meta:
                            desc = m_meta.group(1)
                            # formato pt: "169 mil seguidores, 1,2 mil seguindo, 500 publicações"
                            # formato en: "169K Followers, 1,200 Following, 500 Posts"
                            _parse_br_num = _num_ig
                            m_f = re.search(r"([\d.,]+\s*(?:mil|k|milh\w*)?)\s*(?:followers|seguidores)", desc, re.I)
                            m_fw = re.search(r"(\d[\d.,]*\s*(?:mil|k|milh\w*)?)\s*(?:following|seguindo)", desc, re.I)
                            m_p = re.search(r"([\d.,]+\s*(?:mil|k|milh\w*)?)\s*(?:posts|public\w*)", desc, re.I)
                            ja_tinha = followers is not None
                            if m_f and followers is None: followers = _parse_br_num(m_f.group(1))
                            if not m_fw:  # pt atual: "seguindo 566"
                                m_fw = re.search(r"(?:following|seguindo)\s*([\d.,]+\s*(?:mil|k|milh\w*)?)", desc, re.I)
                            if m_fw and following is None: following = _parse_br_num(m_fw.group(1))
                            if m_p and media_count is None: media_count = _parse_br_num(m_p.group(1))
                            if followers and not ja_tinha:
                                _send(jid, type="log", msg=f"[INFO] @{user}: via og:description → {followers:,}")
                    except Exception as e3:
                        _send(jid, type="log", msg=f"[WARN] og:description @{user}: {e3}")

                # Método 4: Selenium ler texto renderizado ("169 mil seguidores")
                if followers is None:
                    try:
                        from selenium.webdriver.common.by import By
                        for sel in ["header section ul li", "main header section ul li"]:
                            try:
                                lis = driver.find_elements(By.CSS_SELECTOR, sel)
                                for li in lis[:5]:
                                    txt = li.text.lower()
                                    m = re.search(r"([\d.,]+\s*(?:mil|k|milh\w*)?)\s*(?:seguidores|followers)", txt)
                                    if m:
                                        s = m.group(1).replace(".", "").replace(",", ".").lower().strip()
                                        mult = 1000 if ("mil" in s or "k" in s) else (1_000_000 if "milh" in s else 1)
                                        s2 = re.sub(r"mil|k|milh\w*", "", s).strip()
                                        try: followers = int(float(s2) * mult); break
                                        except: pass
                                if followers: break
                            except: pass
                        if followers:
                            _send(jid, type="log", msg=f"[INFO] @{user}: via Selenium DOM → {followers:,}")
                    except Exception as e4:
                        _send(jid, type="log", msg=f"[WARN] Selenium DOM @{user}: {e4}")

                # Número exato de seguidores: o IG põe no title do contador ("239.839"),
                # enquanto a descrição só traz "240K". Sempre preferir o exato.
                try:
                    from selenium.webdriver.common.by import By
                    for el in driver.find_elements(By.CSS_SELECTOR, "header span[title]")[:6]:
                        t = (el.get_attribute("title") or "").strip()
                        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+|\d+", t):
                            exato = int(re.sub(r"[.,]", "", t))
                            if followers is None or abs(exato - followers) <= max(0.05 * followers, 1000):
                                followers = exato
                            break
                except Exception as e5:
                    _send(jid, type="log", msg=f"[WARN] seguidores exatos @{user}: {e5}")

                if followers is not None:
                    profile_db_save(user, followers or 0, following, media_count)  # None = não lido (não é 0)
                    _send(jid, type="log", msg=f"[OK] @{user}: {followers:,} followers · {media_count or '?'} posts")
                    _send(jid, type="profile_done", user=user, followers=followers, following=following, media_count=media_count)
                else:
                    _send(jid, type="log", msg=f"[FAIL] @{user}: TODOS 4 métodos falharam (page_source regex, API v1, og:description, Selenium DOM). Instagram pode ter mudado o HTML. src_len={len(src)}")

                # ── Stats scan: coleta views/likes/comments/data de TODOS os reels (30 dias) ──
                # Mesmo que o scraping, mas sem transcrição/download e sem filtro de 10k
                try:
                    _send(jid, type="log", msg=f"[STATS] @{user}: Coletando stats de TODOS os reels (30 dias)…")
                    reels_ok = ig_mod.open_profile_reels(driver, user, log_path=log_path)
                    if reels_ok:
                        import time as _time; _time.sleep(2)
                        grid_cards = ig_mod.collect_reel_cards(driver, limit_cards=300, scroll_rounds=8, log_path=log_path, days=30, min_views=0)
                        _send(jid, type="log", msg=f"[STATS] @{user}: {len(grid_cards)} reels no grid. Abrindo cada um para stats…")

                        detailed_cards = []
                        for i, c in enumerate(grid_cards):
                            c.user = user
                            try:
                                _send(jid, type="log", msg=f"[STATS] @{user}: {i+1}/{len(grid_cards)} — coletando stats…")
                                ig_mod.open_in_new_tab(driver, c.url)
                                if ig_mod.is_login_wall(driver):
                                    _send(jid, type="log", msg=f"[STATS] @{user}: login wall detectado, parando stats scan")
                                    try: ig_mod.close_tab_go_back(driver)
                                    except: pass
                                    break
                                c = ig_mod.scrape_reel_date_quick(driver, c, log_path)
                                ig_mod.close_tab_go_back(driver)
                            except Exception as ed:
                                _send(jid, type="log", msg=f"[STATS] Erro {c.url}: {ed}")
                                try: ig_mod.close_tab_go_back(driver)
                                except: pass
                            if not c.scraped_at:
                                c.scraped_at = dt.datetime.now(dt.timezone.utc).isoformat()
                            detailed_cards.append(c)

                        if detailed_cards:
                            ig_mod.db_upsert_all_stats(DEFAULT_DB_PATH, detailed_cards)
                            _send(jid, type="log", msg=f"[STATS] @{user}: {len(detailed_cards)} reels salvos com stats completos")
                            _analytics_cache.clear()
                        else:
                            _send(jid, type="log", msg=f"[STATS] @{user}: 0 reels detalhados")
                    else:
                        _send(jid, type="log", msg=f"[STATS] @{user}: não conseguiu abrir /reels/")
                except Exception as eg:
                    _send(jid, type="log", msg=f"[GRID] @{user}: erro no grid scan: {eg}")

            except Exception as e:
                _send(jid, type="log", msg=f"[ERRO] @{user}: {e}")

        _send(jid, type="progress", pct=100, msg="Scraping de perfis concluído!")
        _send(jid, type="done", total=total)
        j["status"] = "done"

    except Exception as e:
        _send(jid, type="log", msg=f"[ERRO FATAL] {e}")
        _send(jid, type="error", msg=str(e))
        j["status"] = "error"
    finally:
        if driver:
            try: driver.quit()
            except: pass
        if tem_chrome:
            _chrome_lock.release()
        if orig_log and INSTAOS_OK:
            import lumio as ig_mod
            ig_mod.log_line = orig_log


def _patch_log(jid: str):
    """Monkey-patch log_line do lumio para também enviar ao WS."""
    import lumio as ig_mod
    original = ig_mod.log_line

    def patched(log_path, msg):
        original(log_path, msg)
        _send(jid, type="log", msg=msg)

    ig_mod.log_line = patched
    return original

def _auto_generate_strategy(jid: str, params: dict, all_items: list):
    """Gera strategy automaticamente após scraping concluído. Roda no mesmo thread."""
    gemini_key = params.get("gemini_api_key", "").strip() or os.environ.get("GEMINI_API_KEY", "")
    if not _ia_texto_ok(gemini_key):
        _send(jid, type="log", msg=f"[AUTO-STRATEGY] {SEM_IA_TEXTO} Gere a strategy manualmente.")
        return
    try:
        my_username    = params.get("my_username", "")
        ideas_n        = max(7, int(params.get("ideas_n", 7)))
        prompt_context = params.get("prompt_context", "").strip()
        _send(jid, type="log", msg=f"[AUTO-STRATEGY] Gerando {ideas_n} ideias + roteiro de video grande com Gemini (2 etapas)...")
        items = reels_do_plano(DEFAULT_DB_PATH, params.get("my_username") or _dono.arroba()) or (all_items or db_get_items(DEFAULT_DB_PATH, limit=30))[:30]
        if not items:
            _send(jid, type="log", msg="[AUTO-STRATEGY] Sem itens para gerar strategy.")
            return
        used_ideas = ideas_db_load()
        client = _ia.cliente(gemini_key, "estrategia-auto")

        def _gemini_call_auto(prompt, label):
            try:
                from google.genai import types as _gtypes
                gen_cfg = _gtypes.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.9,
                    max_output_tokens=65536,
                )
                resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt, config=gen_cfg)
            except Exception as cfg_err:
                _send(jid, type="log", msg=f"[AUTO-STRATEGY/{label}] JSON mode falhou ({cfg_err}), fallback")
                resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            return getattr(resp, "text", "") or ""

        # Etapa 1: apenas as ideias
        _send(jid, type="log", msg=f"[AUTO-STRATEGY] Etapa 1/2 — {ideas_n} ideias…")
        text_ideas = _gemini_call_auto(build_strategy_prompt(my_username, ideas_n, items, prompt_context, used_ideas, include_video_grande=False), "IDEAS")
        obj = _parse_gemini_json(text_ideas)
        if not obj:
            _send(jid, type="log", msg=f"[AUTO-STRATEGY] Gemini nao retornou JSON valido. Gere manualmente.")
            return
        ideas_count = len(obj.get("ideas", []))
        _send(jid, type="log", msg=f"[AUTO-STRATEGY] Etapa 1/2 ok: {ideas_count} ideias.")

        # Etapa 2: apenas o video_grande
        _send(jid, type="log", msg=f"[AUTO-STRATEGY] Etapa 2/2 — vídeo grande…")
        ideas_titles = [idea.get("title","") for idea in obj.get("ideas",[])]
        text_vg = _gemini_call_auto(build_video_grande_prompt(my_username, ideas_titles, prompt_context), "VIDEO_GRANDE")
        vg_obj = _parse_gemini_json(text_vg)
        if vg_obj:
            if "video_grande" in vg_obj:
                vg_obj = vg_obj["video_grande"]
            obj["video_grande"] = vg_obj
            _send(jid, type="log", msg=f"[AUTO-STRATEGY] Etapa 2/2 ok: vídeo grande '{vg_obj.get('title','')}' gerado.")
        else:
            _send(jid, type="log", msg=f"[AUTO-STRATEGY] Etapa 2/2: vídeo grande não gerado (JSON inválido).")

        obj["based_on"] = [
            {"url": x.get("url",""), "creator": x.get("user",""),
             "views": x.get("views",0), "eng_rate": x.get("eng_rate",0)}
            for x in items
        ]
        meta = obj.setdefault("meta", {})
        meta["generated_at_utc"] = dt.datetime.utcnow().isoformat()
        meta["my_username"]      = ("@" + my_username.lstrip("@")) if my_username else ""
        meta["ideas_n"]          = ideas_n
        ts   = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        path = os.path.join(STRATEGIES_DIR, f"strategy_{ts}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        new_ideas = [
            {"title": idea.get("title",""), "hook": idea.get("hook",""), "angle": idea.get("angle","")}
            for idea in obj.get("ideas", [])
        ]
        ideas_db_save(new_ideas)
        stats = ideas_db_stats()
        _send(jid, type="log", msg=f"[AUTO-STRATEGY] Concluido: {os.path.basename(path)} | {ideas_count} ideias | banco: {stats['count']}/{stats['max']}")
        _send(jid, type="strategy_done", data=obj, path=path)
    except Exception as e:
        _send(jid, type="log", msg=f"[AUTO-STRATEGY ERRO] {e}")


def _do_scrape(jid: str, params: dict):
    j = _jobs[jid]
    j["status"] = "running"
    tem_chrome = False

    orig_log = None
    driver = None
    try:
        orig_log = _patch_log(jid)

        _send(jid, type="log", msg="[SCRAPE] Preparando ambiente…")
        _send(jid, type="progress", pct=2, msg="Iniciando Chrome…")

        import lumio as ig_mod

        # Garante dirs
        out_dir   = params.get("out_dir", "").strip() or DEFAULT_OUT_DIR
        prof_dir  = params.get("profile_dir", "").strip() or DEFAULT_PROF_DIR
        if not os.path.isabs(prof_dir):
            prof_dir = str(BASE_DIR / prof_dir)
        if not os.path.isabs(out_dir):
            out_dir = str(BASE_DIR / out_dir)
        logs_dir  = str(BASE_DIR / "logs")
        ig_mod.ensure_dirs(prof_dir, out_dir, logs_dir)

        log_path = os.path.join(logs_dir, f"run_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.log")

        _esperar_chrome(jid, prof_dir); tem_chrome = True
        driver = ig_mod.make_driver(
            prof_dir,
            params.get("chromedriver") or None,
            headless=params.get("headless", False)
        )

        users  = [u.strip().lstrip("@") for u in params["users"] if u.strip()]
        top    = int(params.get("top", 5))
        days   = int(params.get("days", 14))
        limit  = int(params.get("limit_cards", 80))
        scroll = int(params.get("scroll_rounds", 12))

        _send(jid, type="progress", pct=5, msg=f"Chrome pronto. Processando {len(users)} usuário(s)…")

        # Monta args fake compatível com run_for_user
        class FakeArgs:
            pass

        fa = FakeArgs()
        fa.out            = out_dir
        fa.profile_dir    = prof_dir
        fa.chromedriver   = params.get("chromedriver") or None
        fa.headless       = params.get("headless", False)
        fa.top            = top
        fa.days           = days
        fa.limit_cards    = limit
        fa.scroll_rounds  = scroll
        fa.download_videos= params.get("download_videos", False)
        fa.with_gemini    = params.get("with_gemini", False)
        fa.gemini_api_key = params.get("gemini_api_key", "")
        fa.db             = params.get("db_path", DEFAULT_DB_PATH)
        fa.excel          = str(Path(out_dir) / "lumio_top.xlsx")
        fa.strategy_json  = str(Path(out_dir) / "strategy_report.json") if params.get("make_report") else None
        fa.my_username    = params.get("my_username", "")
        fa.ideas_n        = 0
        fa.manual_timeout_sec = 600

        if fa.gemini_api_key:
            os.environ["GEMINI_API_KEY"] = fa.gemini_api_key

        all_items = []
        total = len(users)
        for idx, user in enumerate(users):
            pct = 5 + int((idx / total) * 85)
            _send(jid, type="progress", pct=pct, msg=f"[{idx+1}/{total}] Scraping @{user}…")
            fa.user = user

            try:
                items = ig_mod.run_for_user(fa, driver, log_path)
                all_items.extend(items)
                _send(jid, type="user_done", user=user, count=len(items))

                # ── Auto-snapshot: coleta followers do perfil após scraping ──
                try:
                    import time as _time, json as _json
                    driver.get(f"https://www.instagram.com/{user}/")
                    _time.sleep(3)
                    src = driver.page_source or ""

                    followers = following = media_count = None

                    def _xint(pat, text):
                        m2 = re.search(pat, text)
                        if m2:
                            try: return int(m2.group(1).replace(",","").replace(".",""))
                            except: return None
                        return None

                    # Método 1: padrões JSON no page source (vários formatos do IG)
                    for pat in [
                        r'"edge_followed_by":\{"count":(\d+)\}',
                        r'"follower_count":(\d+)',
                        r'"followers":(\d+)',
                        r'followers_count.*?(\d+)',
                    ]:
                        if followers is None:
                            followers = _xint(pat, src)

                    for pat in [
                        r'"edge_follow":\{"count":(\d+)\}',
                        r'"following_count":(\d+)',
                        r'"following":(\d+)',
                    ]:
                        if following is None:
                            following = _xint(pat, src)

                    for pat in [
                        r'"edge_owner_to_timeline_media":\{"count":(\d+)\}',
                        r'"media_count":(\d+)',
                        r'"posts":(\d+)',
                    ]:
                        if media_count is None:
                            media_count = _xint(pat, src)

                    # Método 2: API interna com cookies do driver
                    if followers is None:
                        try:
                            import requests as _req
                            cookies = {c["name"]: c["value"] for c in driver.get_cookies()}
                            headers = {
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                                "X-IG-App-ID": "936619743392459",
                                "Accept": "application/json",
                            }
                            r2 = _req.get(
                                f"https://www.instagram.com/api/v1/users/web_profile_info/?username={user}",
                                cookies=cookies, headers=headers, timeout=10
                            )
                            if r2.ok:
                                ud = r2.json().get("data", {}).get("user", {})
                                followers   = ud.get("edge_followed_by", {}).get("count") or ud.get("follower_count")
                                following   = ud.get("edge_follow", {}).get("count") or ud.get("following_count")
                                media_count = ud.get("edge_owner_to_timeline_media", {}).get("count") or ud.get("media_count")
                        except Exception as _e2:
                            _send(jid, type="log", msg=f"[WARN] API v1 @{user}: {_e2}")

                    if followers is not None:
                        profile_db_save(user, followers, following or 0, media_count or 0)
                        _send(jid, type="log", msg=f"[SNAPSHOT] @{user}: {followers:,} seguidores · {media_count} posts — salvo no banco ✓")
                        _send(jid, type="profile_done", user=user, followers=followers, following=following, media_count=media_count)
                    else:
                        _send(jid, type="log", msg=f"[WARN] @{user}: não conseguiu extrair seguidores do perfil (Instagram pode estar bloqueando)")
                except Exception as _e:
                    _send(jid, type="log", msg=f"[WARN] Snapshot @{user}: {_e}")

            except Exception as e:
                _send(jid, type="log", msg=f"[ERRO] @{user}: {e}")

        _send(jid, type="progress", pct=95, msg="Finalizando…")

        # Agrega JSON
        payload = []
        from dataclasses import asdict
        for x in all_items:
            d = asdict(x)
            d["eng_rate"] = ig_mod.calc_eng_rate(x)
            payload.append(d)
        payload = ig_mod.sanitize_obj(payload)

        agg_path = str(Path(out_dir) / "top_items_all.json")
        with open(agg_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

        _send(jid, type="progress", pct=100, msg=f"Concluido! {len(all_items)} itens salvos.")
        _send(jid, type="done", total=len(all_items))
        j["status"] = "done"

        # ── Auto-strategy: gera ideias + video grande logo após scraping ──
        if params.get("auto_strategy", True):
            _auto_generate_strategy(jid, params, all_items)

    except Exception as e:
        tb = traceback.format_exc()
        _send(jid, type="log", msg=f"[ERRO FATAL] {e}\n{tb}")
        _send(jid, type="error", msg=str(e))
        j["status"] = "error"
    finally:
        if driver:
            try: driver.quit()
            except: pass
        if tem_chrome:
            _chrome_lock.release()
        if orig_log and INSTAOS_OK:
            import lumio as ig_mod
            ig_mod.log_line = orig_log

def _do_login(jid: str, params: dict):
    j = _jobs[jid]
    j["status"] = "running"
    orig_log = None
    try:
        orig_log = _patch_log(jid)
        import lumio as ig_mod

        class FA:
            pass
        fa = FA()
        fa.out = params.get("out_dir", DEFAULT_OUT_DIR)
        fa.profile_dir = params.get("profile_dir", DEFAULT_PROF_DIR)
        fa.chromedriver = params.get("chromedriver") or None
        fa.headless = False
        fa.manual_timeout_sec = 900

        logs_dir = str(BASE_DIR / "logs")
        os.makedirs(logs_dir, exist_ok=True)
        log_path = os.path.join(logs_dir, f"login_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.log")

        _send(jid, type="log", msg="[LOGIN] Abrindo Chrome para login manual…")
        _send(jid, type="progress", pct=10, msg="Chrome abrindo…")

        code = ig_mod.run_login_only(fa, log_path=log_path)
        if code == 0:
            _send(jid, type="done", msg="Login realizado e cookies salvos.")
        else:
            _send(jid, type="error", msg=f"Login encerrado (code={code}).")
        j["status"] = "done"

    except Exception as e:
        _send(jid, type="error", msg=str(e))
        j["status"] = "error"
    finally:
        if orig_log and INSTAOS_OK:
            import lumio as ig_mod
            ig_mod.log_line = orig_log

# ══════════════════════════════════════════════════════════════════════════════
#  JSON REPAIR (aspas não-escapadas + truncamento)
# ══════════════════════════════════════════════════════════════════════════════
def _fix_unescaped_quotes(text: str) -> str:
    """Escapa aspas duplas dentro de valores string JSON.

    Gemini às vezes gera: "notes":"termo ("obsessão") e ..."
    Que deveria ser:      "notes":"termo (\\\"obsessão\\\") e ..."
    """
    result = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        # Fora de string — procura início de string
        if ch == '"':
            result.append(ch)
            i += 1
            # Agora estamos dentro da string — procura o fim correto
            while i < n:
                c = text[i]
                if c == '\\':
                    # Char escapado — mantém como está
                    result.append(c)
                    i += 1
                    if i < n:
                        result.append(text[i])
                        i += 1
                    continue
                if c == '"':
                    # É o fim da string ou uma aspas interna?
                    # Olha o que vem depois (ignorando whitespace)
                    rest = text[i+1:].lstrip()
                    if not rest or rest[0] in (',', '}', ']', ':'):
                        # Fim legítimo da string
                        result.append(c)
                        i += 1
                        break
                    else:
                        # Aspas interna — escapa
                        result.append('\\"')
                        i += 1
                        continue
                result.append(c)
                i += 1
        else:
            result.append(ch)
            i += 1
    return ''.join(result)


def _repair_truncated_json(text: str) -> str:
    """Tenta fechar brackets/braces faltantes em JSON truncado."""
    raw = re.sub(r"```(?:json)?", "", text, flags=re.I).strip().strip("`")
    raw = re.sub(r',\s*"[^"]*$', '', raw)
    raw = re.sub(r',\s*$', '', raw)
    raw = re.sub(r':\s*"[^"]*$', ': ""', raw)

    open_braces = 0
    open_brackets = 0
    in_string = False
    escape = False
    for ch in raw:
        if escape:
            escape = False
            continue
        if ch == '\\' and in_string:
            escape = True
            continue
        if ch == '"' and not escape:
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == '{': open_braces += 1
        elif ch == '}': open_braces -= 1
        elif ch == '[': open_brackets += 1
        elif ch == ']': open_brackets -= 1

    raw += ']' * max(0, open_brackets)
    raw += '}' * max(0, open_braces)
    return raw

def _parse_gemini_json(text: str) -> dict:
    """Pipeline robusto para parsear JSON do Gemini, com múltiplos fallbacks."""
    obj = {}
    # 1) Direto
    try:
        obj = json.loads(text)
    except Exception:
        pass
    # 2) Strip markdown fences
    if not obj:
        raw = re.sub(r"```(?:json)?", "", text, flags=re.I).strip().strip("`")
        try:
            obj = json.loads(raw)
        except Exception:
            pass
    # 3) Extrai {...} mais externo
    if not obj:
        start = raw.find("{"); end = raw.rfind("}")
        if start >= 0 and end > start:
            try:
                obj = json.loads(raw[start:end+1])
            except Exception:
                pass
    # 4) Corrige aspas não-escapadas dentro de strings (erro mais comum do Gemini)
    if not obj:
        try:
            fixed = _fix_unescaped_quotes(raw if 'raw' in dir() else text)
            obj = json.loads(fixed)
        except Exception:
            pass
    # 5) Repara JSON truncado — fecha brackets faltantes
    if not obj:
        try:
            repaired = _repair_truncated_json(text)
            obj = json.loads(repaired)
        except Exception:
            pass
    # 6) Combo: fix aspas + repair truncamento
    if not obj:
        try:
            fixed = _fix_unescaped_quotes(text)
            repaired = _repair_truncated_json(fixed)
            obj = json.loads(repaired)
        except Exception:
            pass
    return obj

# ══════════════════════════════════════════════════════════════════════════════
#  STRATEGY HELPERS
# ══════════════════════════════════════════════════════════════════════════════
def list_strategy_files() -> List[str]:
    if not os.path.exists(STRATEGIES_DIR):
        return []
    files = sorted(
        [str(f) for f in Path(STRATEGIES_DIR).glob("strategy_*.json")],
        reverse=True
    )
    return files[:20]

VOZ_E_FATOS_NEUTRO = (
    "=============================\n"
    "VOZ E FATOS — REGRA DURA\n"
    "=============================\n"
    "- Títulos, hooks, textos de tela e slides falam COM o público: use VOCÊ ou A GENTE inclusivo.\n"
    "  Certo: 'Você já passou por isso?', 'A gente aprende isso cedo'.\n"
    "  Errado: 'Ninguém me avisou', '5 coisas que eu só entendi depois de anos'.\n"
    "- NUNCA escreva em EU autobiográfico, como se a pessoa criadora contasse a própria vida.\n"
    "- NUNCA invente fatos pessoais da pessoa criadora: idade, diagnósticos, história de família,\n"
    "  clientes ou pacientes específicos, casos, números ou estudos. Use só o que estiver no CONTEXTO ESPECÍFICO.\n"
    "- Na dúvida, fale do público ('muita gente...', 'você pode sentir...'), não da pessoa criadora.\n\n"
)


def _voz_e_fatos() -> str:
    return _dono.texto("PLANO_VOZ_E_FATOS", VOZ_E_FATOS_NEUTRO)


def build_strategy_prompt(my_username: str, ideas_n: int, items: List[dict], prompt_context: str = "", used_ideas: List[dict] = [], include_video_grande: bool = True) -> str:
    # Monta resumo enxuto — só campos relevantes para estratégia
    reels_summary = []
    for x in items[:24]:
        entry = {
            "creator":       x.get("user", ""),
            "origem":        x.get("origem") or "",
            "views":         x.get("views", 0),
            "eng_rate_pct":  round((x.get("eng_rate") or 0) * 100, 2),
            "caption":       (x.get("caption") or "")[:300],
            "hook_analysis": x.get("hook_analysis") or "",
            "transcript":    (x.get("transcript") or "")[:800],
        }
        reels_summary.append(entry)

    data_json = json.dumps(reels_summary, ensure_ascii=False, indent=2)

    # Bloco de contexto personalizado — inserido logo no início, antes das etapas
    context_block = ""
    if prompt_context and prompt_context.strip():
        context_block = (
            "=============================\n"
            "CONTEXTO ESPECÍFICO DO CRIADOR\n"
            "=============================\n"
            + prompt_context.strip() + "\n"
            "- Todas as ideias devem respeitar RIGOROSAMENTE esse contexto.\n"
            "- Qualquer ideia fora desse escopo deve ser descartada e reescrita.\n\n"
        )

    # Bloco de ideias já usadas — evita repetição entre gerações
    used_block = ""
    if used_ideas:
        used_lines = "\n".join(
            f"  - \"{u['title']}\" | Hook: \"{u['hook']}\""
            for u in used_ideas if u.get("title") or u.get("hook")
        )
        used_block = (
            "=============================\n"
            "IDEIAS JÁ GERADAS — NÃO REPITA\n"
            "=============================\n"
            "As ideias abaixo já foram criadas em gerações anteriores.\n"
            "NÃO repita os mesmos títulos, hooks, ângulos ou abordagens.\n"
            "Se a ideia for muito similar a uma da lista, descarte e crie algo completamente diferente.\n"
            f"{used_lines}\n\n"
        )

    prompt = (
        "IDIOMA: PT-BR.\n"
        "Responda APENAS JSON PURO.\n"
        "Não use quebras de linha dentro de strings. Se precisar, use arrays.\n\n"

        "Você é estrategista sênior de Instagram e roteirista profissional.\n"
        f"Seu objetivo é gerar ideias novas baseadas nos reels selecionados para @{my_username}.\n\n"

        + context_block
        + _voz_e_fatos()
        + used_block +

        "=============================\n"
        "ETAPA 1 – EXTRAÇÃO DO NICHO\n"
        "=============================\n"
        "- Analise profundamente os reels enviados em DADOS.\n"
        + (_dono.texto("PLANO_ORIGEM_DADOS",
                       "- Em DADOS, origem 'da_dra' = os reels de MELHOR qualidade do próprio perfil (o que já funciona "
                       "com o público: mantenha esse DNA e esse nicho). Origem 'referencia' = os melhores reels de outros "
                       "perfis do nicho: use para ângulos, ganchos e formatos, NUNCA copie tema ou frase.\n")
           if any(x.get("origem") for x in items[:24]) else "") +
        "- Identifique automaticamente o NICHO PRINCIPAL do perfil com base em:\n"
        "  • Temas recorrentes\n"
        "  • Problemas mencionados\n"
        "  • Público implícito\n"
        "  • Linguagem usada\n"
        "  • Tipo de dor abordada\n"
        "- Defina internamente qual é o universo central desse perfil.\n"
        "- NÃO mencione essa análise no JSON final.\n\n"

        "=============================\n"
        "ETAPA 2 – EXTRAÇÃO DO DNA DE PERFORMANCE\n"
        "=============================\n"
        "- Analise os campos hook_analysis (summary, hook, score, why, improvements).\n"
        "- Extraia padrões como:\n"
        "  • Tipo de abertura\n"
        "  • Tom emocional\n"
        "  • Ritmo narrativo\n"
        "  • Estrutura de progressão\n"
        "  • Tipo de payoff\n"
        "  • Tipo de CTA\n"
        "- As novas ideias devem manter o DNA do que funcionou.\n\n"

        "=============================\n"
        "ETAPA 3 – RESTRIÇÃO TEMÁTICA\n"
        "=============================\n"
        "- Todas as ideias devem permanecer 100% dentro do nicho identificado.\n"
        "- NÃO gere ideias genéricas.\n"
        "- NÃO mude de nicho.\n"
        "- Se uma ideia servir para qualquer perfil genérico, descarte.\n"
        "- Cada ideia deve parecer natural dentro do feed atual.\n\n"

        "=============================\n"
        "REGRAS OBRIGATÓRIAS\n"
        "=============================\n"
        f"- Gere exatamente {ideas_n} ideias.\n"
        "- Para CADA ideia, gere DOIS formatos: (1) REEL e (2) CARROSSEL.\n"
        "- Para o CARROSSEL de cada ideia, adicione uma dica de estilo no campo 'carousel_style_hint': 'A' para reflexão/frases curtas, 'B' para listas/passos/sinais/mitos (com numeração), 'C' para narrativa educativa longa (texto denso, falando com VOCÊ). Escolha baseado no conteúdo.\n"
        "- O REEL precisa ter retenção forte: gancho de 1 frase, progressão clara e payoff.\n"
        "- A duração dos REELs deve variar entre 30s e 180s (3 minutos).\n"
        "- REGRA OBRIGATÓRIA: metade das ideias deve ter conteúdo CURTO (30-60s) e a outra metade LONGO (90-180s).\n"
        "- Se o número de ideias for ímpar, arredonde para mais ideias longas.\n"
        "- Exemplo com 7 ideias: 3 curtas (30-60s) + 4 longas (90-180s).\n"
        "- Exemplo com 10 ideias: 5 curtas + 5 longas.\n"
        "- NÃO decida a duração pelo tipo — distribua obrigatoriamente metade/metade.\n"
        "- O CARROSSEL precisa ter slides estruturados com headline forte, texto curto e visual sugerido.\n"
        "- Linguagem objetiva, natural e direta.\n"
        "- Não copie os reels base, crie variações.\n"
        "- Cada nova ideia deve manter o DNA do que funcionou, mas com abordagem diferente.\n"
        "- Em notes, explique qual padrão você está replicando.\n"
        + _dono.texto("PLANO_TITULOS_VARIACAO",
            "- PROIBIDO repetir estrutura de título: se uma ideia começa com '<Tema> e...', as demais NÃO podem começar com '<Tema> e...'.\n"
            "- PROIBIDO usar o mesmo padrão de título em mais de 1 ideia. Varie: use perguntas, afirmações, dados, provocações, revelações, comandos.\n"
            "- Exemplos de variação: 'Por que você trava?', '5 coisas que ninguém te contou', 'Isso não é preguiça', 'O segredo que mudou tudo', 'Pare de se culpar por isso'.\n\n") +

        "=============================\n"
        "VERIFICAÇÃO FINAL OBRIGATÓRIA\n"
        "=============================\n"
        "- Pergunte internamente antes de responder:\n"
        "  • Isso combina com o feed atual do perfil?\n"
        "  • Isso está dentro do nicho dominante?\n"
        "  • Isso mantém o posicionamento de autoridade do criador?\n"
        "  • Isso respeita o contexto específico informado?\n"
        "- Se a resposta for não, reescreva.\n\n"

        "=============================\n"
        "FORMATO JSON FIXO\n"
        "=============================\n"
        '{\n'
        '  "meta": {"my_username":"...","generated_at_utc":"...","ideas_n":0},\n'
        '  "based_on": [{"url":"...","creator":"...","views":0,"eng_rate":0.0}],\n'
        '  "ideas": [\n'
        '    {\n'
        '      "title":"...",\n'
        '      "angle":"...",\n'
        '      "hook":"...",\n'
        '      "target":"...",\n'
        '      "reel": {\n'
        '        "duration_sec": 60,\n'
        '        "duration_label": "curto (30-60s) ou longo (90-180s) — alternando obrigatoriamente",\n'
        '        "script_beats": ["beat 1 (0-3s)", "beat 2", "beat 3", "beat 4", "beat 5"],\n'
        '        "shots": ["cena 1", "cena 2", "cena 3"],\n'
        '        "on_screen_text": ["texto 1", "texto 2", "texto 3"],\n'
        '        "cta":"..."\n'
        '      },\n'
        '      "carousel": {\n'
        '        "slides": [\n'
        '          {"slide":1,"headline":"título do slide","body":"frase curta. segunda frase.","visual":"descrição do visual"},\n'
        '          {"slide":2,"headline":"...","body":"...","visual":"..."},\n'
        '          {"slide":9,"headline":"CTA","body":"chamada para ação","visual":"ícone de compartilhamento"}\n'
        '        ],\n'
        '        "caption":"legenda do post",\n'
        '        "carousel_style_hint":"A",\n'
        '        "cta":"..."\n'
        '      },\n'
        '      "notes":"..."\n'
        '    }\n'
        '  ]\n'
        '}\n\n'

        "=============================\n"
        "RESTRIÇÕES DE QUALIDADE\n"
        "=============================\n"
        "- script_beats do REEL: 7 a 11 beats.\n"
        "- shots do REEL: 5 a 9 cenas.\n"
        "- on_screen_text do REEL: 4 a 8 linhas curtas.\n"
        "- slides do CARROSSEL: 7 a 10 slides, com 1 slide final de CTA.\n"
        "- body por slide: no máximo 2 frases curtas.\n\n"
    )

    if include_video_grande:
        prompt += (
            "=============================\n"
            "VIDEO GRANDE — 1 POR ESTRATÉGIA\n"
            "=============================\n"
            "- Além das ideas, gere UM campo 'video_grande' no JSON raiz.\n"
            "- O video_grande é um roteiro completo de 10-15 minutos para o feed do Instagram.\n"
            "- Deve ser o tema mais forte da geração: aquele com maior profundidade e autoridade.\n"
            "- NÃO copie diretamente nenhuma ideia do array ideas. Use um ângulo mais aprofundado.\n"
            "- O video_grande é o 'aprofundamento' da semana — os reels e carrosséis são os teasers.\n"
            "- ESTRUTURA OBRIGATÓRIA dos capitulos:\n"
            "  • cap 1: hook/abertura (0:00–0:30) — provoca, não apresenta\n"
            "  • cap 2: setup/por que isso importa (0:30–2:00)\n"
            "  • cap 3: primeiro conceito / primeira virada (2:00–5:00)\n"
            "  • cap 4: aprofundamento com exemplos reais (5:00–8:00)\n"
            "  • cap 5: a parte que ninguém fala (8:00–11:00)\n"
            "  • cap 6: virada / momento espelho (11:00–13:00)\n"
            "  • cap 7: CTA concreto, não genérico (13:00–15:00)\n"
            "- Cada capítulo tem: titulo, timecode, locucao (o que diz exatamente), beats (3-5 pontos), audio_note (opcional).\n"
            "- broll_list: 15 a 20 sugestões de b-roll específicos.\n"
            "- thumbnail_brief: descreva a thumbnail ideal (elemento visual, texto principal, cor, emoção).\n\n"

            "FORMATO DO video_grande NO JSON:\n"
            '"video_grande": {\n'
            '  "title": "Título do vídeo grande",\n'
            '  "tema_central": "O que une todo o vídeo em 1 frase",\n'
            '  "duracao_alvo": "12 minutos",\n'
            '  "hook": "Frase de abertura — a primeira coisa que diz antes de qualquer outra",\n'
            '  "capitulos": [\n'
            '    {"num":1,"titulo":"Nome do capítulo","timecode":"0:00-0:30","locucao":"exatamente o que a criadora fala","beats":["beat 1","beat 2","beat 3"],"audio_note":"opcional"},\n'
            '    {"num":2,...},\n'
            '    ... (7 capitulos no total)\n'
            '  ],\n'
            '  "broll_list": ["b-roll 1","b-roll 2",...],\n'
            '  "thumbnail_brief": "Descrição da thumbnail ideal",\n'
            '  "legenda": "Legenda completa para o feed (3-5 parágrafos + hashtags)",\n'
            '  "cta": "CTA final do vídeo"\n'
            '}\n\n'
        )

    prompt += (
        "DADOS:\n"
        f"{data_json}"
    )

    return prompt


def build_video_grande_prompt(my_username: str, ideas_titles: List[str], prompt_context: str = "") -> str:
    """Gera um prompt SOMENTE para o video_grande, dado que as ideias já foram geradas.
    Isso evita o MAX_TOKENS ao dividir a geração em dois calls separados."""

    context_block = ""
    if prompt_context and prompt_context.strip():
        context_block = (
            "=============================\n"
            "CONTEXTO ESPECÍFICO DO CRIADOR\n"
            "=============================\n"
            + prompt_context.strip() + "\n"
            "- O vídeo grande deve respeitar RIGOROSAMENTE esse contexto.\n\n"
        )

    ideas_list = "\n".join(f"  - {t}" for t in ideas_titles)

    prompt = (
        "IDIOMA: PT-BR.\n"
        "Responda APENAS JSON PURO — somente o objeto video_grande, sem chaves extras.\n"
        "Não use quebras de linha dentro de strings. Se precisar, use arrays.\n\n"

        f"Você é roteirista sênior de vídeos longos para Instagram para @{my_username}.\n\n"

        + context_block
        + _voz_e_fatos()
        + "- No vídeo grande, a locução pode usar EU só para opinião profissional ('o que eu observo no consultório'),\n"
        "  NUNCA para história pessoal inventada.\n\n" +

        "=============================\n"
        "CONTEXTO — IDEIAS DA SEMANA\n"
        "=============================\n"
        "As seguintes ideias de reels/carrosséis já foram geradas para esta semana:\n"
        f"{ideas_list}\n\n"
        "O video_grande NÃO deve repetir nenhuma dessas ideias.\n"
        "Deve ser o APROFUNDAMENTO da semana — os reels são os teasers, o vídeo é o conteúdo completo.\n"
        "Escolha o tema com maior potencial de profundidade e autoridade dentro do nicho.\n\n"

        "=============================\n"
        "ESTRUTURA OBRIGATÓRIA\n"
        "=============================\n"
        "- Roteiro completo de 10-15 minutos para o feed do Instagram.\n"
        "- ESTRUTURA OBRIGATÓRIA dos capitulos:\n"
        "  • cap 1: hook/abertura (0:00–0:30) — provoca, não apresenta\n"
        "  • cap 2: setup/por que isso importa (0:30–2:00)\n"
        "  • cap 3: primeiro conceito / primeira virada (2:00–5:00)\n"
        "  • cap 4: aprofundamento com exemplos reais (5:00–8:00)\n"
        "  • cap 5: a parte que ninguém fala (8:00–11:00)\n"
        "  • cap 6: virada / momento espelho (11:00–13:00)\n"
        "  • cap 7: CTA concreto, não genérico (13:00–15:00)\n"
        "- Cada capítulo tem: titulo, timecode, locucao (o que diz exatamente), beats (3-5 pontos), audio_note (opcional).\n"
        "- broll_list: 15 a 20 sugestões de b-roll específicos.\n"
        "- thumbnail_brief: descreva a thumbnail ideal (elemento visual, texto principal, cor, emoção).\n\n"

        "=============================\n"
        "FORMATO JSON — responda SOMENTE este objeto\n"
        "=============================\n"
        '{\n'
        '  "title": "Título do vídeo grande",\n'
        '  "tema_central": "O que une todo o vídeo em 1 frase",\n'
        '  "duracao_alvo": "12 minutos",\n'
        '  "hook": "Frase de abertura — a primeira coisa que diz antes de qualquer outra",\n'
        '  "capitulos": [\n'
        '    {"num":1,"titulo":"Nome do capítulo","timecode":"0:00-0:30","locucao":"exatamente o que a criadora fala","beats":["beat 1","beat 2","beat 3"],"audio_note":"opcional"},\n'
        '    {"num":2,"titulo":"...","timecode":"0:30-2:00","locucao":"...","beats":["..."]},\n'
        '    {"num":3,"titulo":"...","timecode":"2:00-5:00","locucao":"...","beats":["..."]},\n'
        '    {"num":4,"titulo":"...","timecode":"5:00-8:00","locucao":"...","beats":["..."]},\n'
        '    {"num":5,"titulo":"...","timecode":"8:00-11:00","locucao":"...","beats":["..."]},\n'
        '    {"num":6,"titulo":"...","timecode":"11:00-13:00","locucao":"...","beats":["..."]},\n'
        '    {"num":7,"titulo":"...","timecode":"13:00-15:00","locucao":"...","beats":["..."]}\n'
        '  ],\n'
        '  "broll_list": ["b-roll 1","b-roll 2","b-roll 3","b-roll 4","b-roll 5","b-roll 6","b-roll 7","b-roll 8","b-roll 9","b-roll 10","b-roll 11","b-roll 12","b-roll 13","b-roll 14","b-roll 15"],\n'
        '  "thumbnail_brief": "Descrição da thumbnail ideal",\n'
        '  "legenda": "Legenda completa para o feed (3-5 parágrafos + hashtags)",\n'
        '  "cta": "CTA final do vídeo"\n'
        '}\n'
    )
    return prompt


# ══════════════════════════════════════════════════════════════════════════════
#  FASTAPI APP
# ══════════════════════════════════════════════════════════════════════════════
app = FastAPI(title="Lumio", version="2.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"], allow_credentials=True)

# ══════════════════════════════════════════════════════════════════════════════
#  AUTH — users table + bcrypt + session cookies + middleware
# ══════════════════════════════════════════════════════════════════════════════
import bcrypt
import secrets as _secrets

AUTH_DB_PATH = str(BASE_DIR / "ig_scrape_out" / "lumio.sqlite3")
SESSION_COOKIE = "lumio_session"
SESSION_TTL_DAYS = 30

def _auth_db():
    con = sqlite3.connect(AUTH_DB_PATH)
    # Tabela: agora usamos USERNAME como identidade primaria. email vira
    # legacy nullable pra nao quebrar migracao de bases existentes.
    con.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE,
        email TEXT UNIQUE,
        password_hash TEXT NOT NULL,
        name TEXT,
        role TEXT DEFAULT 'admin',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        last_login TEXT
    )""")
    # Migration idempotente pra bases antigas que so tinham email:
    for col_sql in ("ALTER TABLE users ADD COLUMN username TEXT",):
        try:
            con.execute(col_sql)
        except sqlite3.OperationalError:
            pass  # coluna ja existe
    con.execute("""CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        expires_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    con.commit()
    return con

def _senha_admin() -> str:
    """Senha do admin: variável LUMIO_ADMIN_SENHA ou o arquivo .admin_senha (fora do git).
    Sem nenhum dos dois (instalação nova), sorteia uma e grava em .admin_senha."""
    s = os.environ.get("LUMIO_ADMIN_SENHA", "").strip()
    if s:
        return s
    arq = BASE_DIR / ".admin_senha"
    if arq.exists() and arq.read_text(encoding="utf-8").strip():
        return arq.read_text(encoding="utf-8").strip()
    s = _secrets.token_urlsafe(12)
    arq.write_text(s, encoding="utf-8")
    try:
        os.chmod(arq, 0o600)
    except Exception:
        pass
    return s


def _bootstrap_admin():
    """Cria o admin padrao (LUMIO_ADMIN_USER, padrao "admin") se nao houver nenhum user com role=admin.
    Se existir admin legacy 'admin@lumio.local' sem username, atualiza pra esse nome
    e reseta a senha pra padrao (usuario definiu credencial padrao unificada).
    A senha NAO fica no codigo: ver _senha_admin()."""
    con = _auth_db()
    default_username = os.getenv("LUMIO_ADMIN_USER", "admin")
    default_pw = _senha_admin()
    h = bcrypt.hashpw(default_pw.encode(), bcrypt.gensalt()).decode()
    # 1) Ja tem o admin padrao? Se sim, so garante senha certa.
    row = con.execute("SELECT id FROM users WHERE username = ?", (default_username,)).fetchone()
    if row:
        con.execute("UPDATE users SET password_hash = ?, role = 'admin' WHERE id = ?", (h, row[0]))
        con.commit()
        con.close()
        print(f"[AUTH] admin '{default_username}' ja existia — senha reforcada pra padrao unificado")
        return
    # 2) Existe admin legacy sem username? Renomeia pro admin padrao.
    row = con.execute("SELECT id, email FROM users WHERE (username IS NULL OR username = '') AND role = 'admin' ORDER BY id LIMIT 1").fetchone()
    if row:
        uid, email = row
        con.execute("UPDATE users SET username = ?, password_hash = ? WHERE id = ?", (default_username, h, uid))
        con.commit()
        con.close()
        print(f"[AUTH] admin legacy ({email}) renomeado pra '{default_username}' com senha padrao")
        return
    # 3) Base vazia: cria o admin padrao do zero.
    n = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if n == 0:
        con.execute(
            "INSERT INTO users(username, email, password_hash, name, role) VALUES (?,?,?,?,?)",
            (default_username, None, h, "Admin", "admin"),
        )
        con.commit()
        print(f"[AUTH] admin default criado: {default_username} (senha em .admin_senha)")
    con.close()

_bootstrap_admin()

def _issue_session(user_id: int) -> str:
    token = _secrets.token_urlsafe(48)
    exp = (dt.datetime.utcnow() + dt.timedelta(days=SESSION_TTL_DAYS)).isoformat()
    con = _auth_db()
    con.execute("INSERT INTO sessions(token, user_id, expires_at) VALUES (?,?,?)",
                (token, user_id, exp))
    con.commit()
    con.close()
    return token

def _revoke_session(token: str):
    con = _auth_db()
    con.execute("DELETE FROM sessions WHERE token = ?", (token,))
    con.commit()
    con.close()

def _user_from_token(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    con = _auth_db()
    row = con.execute(
        "SELECT u.id, u.username, u.email, u.name, u.role, s.expires_at "
        "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
        (token,)
    ).fetchone()
    con.close()
    if not row:
        return None
    try:
        exp = dt.datetime.fromisoformat(row[5])
        if exp < dt.datetime.utcnow():
            _revoke_session(token)
            return None
    except Exception:
        return None
    return {"id": row[0], "username": row[1], "email": row[2], "name": row[3], "role": row[4]}

def current_user(request: Request) -> Optional[dict]:
    return _user_from_token(request.cookies.get(SESSION_COOKIE))

# Rotas publicas (nao exigem login)
PUBLIC_PATHS = {"/login", "/api/auth/login", "/api/auth/me"}
PUBLIC_PREFIXES = ("/static/", "/favicon", "/assets/")

# Service token pra tarefas agendadas (weekly scraping, daily updates)
# Setar via env SERVICE_TOKEN; fallback pra token derivado do bcrypt salt do primeiro user
def _load_service_token() -> str:
    tok = os.environ.get("LUMIO_SERVICE_TOKEN", "").strip()
    if tok:
        return tok
    # Fallback: gera token estavel salvo em disco (nao commit)
    tok_path = BASE_DIR / ".service_token"
    if tok_path.exists():
        return tok_path.read_text(encoding="utf-8").strip()
    tok = _secrets.token_urlsafe(48)
    tok_path.write_text(tok, encoding="utf-8")
    try: os.chmod(str(tok_path), 0o600)
    except Exception: pass
    return tok

SERVICE_TOKEN = _load_service_token()
print(f"[AUTH] service token carregado (len={len(SERVICE_TOKEN)}). "
      f"Fica em {BASE_DIR / '.service_token'} — use header 'X-Service-Token'")

# Login desligado por padrão (decisão 07/12/2026: o sistema abre direto). LUMIO_AUTH=1 religa.
AUTH_ENABLED = os.environ.get("LUMIO_AUTH", "0").strip() == "1"

@app.middleware("http")
async def auth_gate(request: Request, call_next):
    p = request.url.path
    if not AUTH_ENABLED:
        return await call_next(request)
    if p in PUBLIC_PATHS or any(p.startswith(px) for px in PUBLIC_PREFIXES):
        return await call_next(request)
    # Service token bypass — só pra chamadas de servico (weekly scraping etc)
    svc_tok = request.headers.get("x-service-token") or request.headers.get("X-Service-Token")
    if svc_tok and svc_tok == SERVICE_TOKEN:
        return await call_next(request)
    user = current_user(request)
    if user is None:
        if p.startswith("/api/") or p.startswith("/ws"):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        # navegacao HTML: redireciona pro login
        return HTMLResponse(
            '<html><head><meta http-equiv="refresh" content="0;url=/login"></head></html>',
            status_code=200,
        )
    return await call_next(request)

# ── Auth endpoints ────────────────────────────────────────────────────────────
@app.get("/login", response_class=HTMLResponse)
async def login_page():
    if not AUTH_ENABLED:
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/", status_code=302)
    p = BASE_DIR / "login.html"
    if not p.exists():
        raise HTTPException(404, "login.html não encontrado.")
    return HTMLResponse(p.read_text(encoding="utf-8"))

@app.post("/api/auth/login")
async def api_auth_login(request: Request):
    body = await request.json()
    # Aceita `username` (padrao novo) ou `email` (fallback pra clientes antigos)
    ident = (body.get("username") or body.get("email") or "").strip().lower()
    pw = body.get("password") or ""
    if not ident or not pw:
        raise HTTPException(400, "usuario e senha obrigatorios")
    con = _auth_db()
    # Tenta match por username primeiro, depois por email pra bases legacy
    row = con.execute(
        "SELECT id, username, email, password_hash, name, role "
        "FROM users WHERE username = ? OR email = ? LIMIT 1",
        (ident, ident),
    ).fetchone()
    if not row:
        con.close()
        raise HTTPException(401, "credenciais invalidas")
    uid, username, email, phash, name, role = row
    if not bcrypt.checkpw(pw.encode(), phash.encode()):
        con.close()
        raise HTTPException(401, "credenciais invalidas")
    con.execute("UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE id = ?", (uid,))
    con.commit()
    con.close()
    token = _issue_session(uid)
    resp = JSONResponse({"ok": True, "user": {"id": uid, "username": username, "email": email, "name": name, "role": role}})
    resp.set_cookie(
        key=SESSION_COOKIE, value=token,
        max_age=SESSION_TTL_DAYS * 86400,
        httponly=True, samesite="lax", path="/",
    )
    return resp

@app.post("/api/auth/logout")
async def api_auth_logout(request: Request):
    tok = request.cookies.get(SESSION_COOKIE)
    if tok:
        _revoke_session(tok)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp

@app.get("/api/auth/me")
async def api_auth_me(request: Request):
    u = current_user(request)
    if not u:
        return JSONResponse({"authenticated": False}, status_code=200)
    return {"authenticated": True, "user": u}

@app.post("/api/auth/register")
async def api_auth_register(request: Request):
    """Cria novo user. Precisa estar logado como admin."""
    me = current_user(request)
    if not me or me.get("role") != "admin":
        raise HTTPException(403, "somente admin pode registrar usuarios")
    body = await request.json()
    username = (body.get("username") or "").strip().lower()
    email = (body.get("email") or "").strip().lower()
    pw = body.get("password") or ""
    name = (body.get("name") or "").strip()
    role = (body.get("role") or "viewer").strip()
    if not username or not username.replace("_", "").replace(".", "").replace("-", "").isalnum():
        raise HTTPException(400, "username invalido (use letras, numeros, . _ -)")
    if len(pw) < 6:
        raise HTTPException(400, "senha muito curta (min 6)")
    # Schema legacy tem `email NOT NULL UNIQUE`. Se o admin nao passar email,
    # sinto um placeholder unico baseado no username pra nao violar constraint.
    if not email:
        email = f"{username}@lumio.local"
    h = bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()
    try:
        con = _auth_db()
        con.execute("INSERT INTO users(username, email, password_hash, name, role) VALUES (?,?,?,?,?)",
                    (username, email, h, name, role))
        con.commit()
        uid = con.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()[0]
        con.close()
    except sqlite3.IntegrityError as e:
        detail = "username ja cadastrado" if "username" in str(e).lower() else \
                 "email ja cadastrado" if "email" in str(e).lower() else \
                 f"conflito de dado: {e}"
        raise HTTPException(409, detail)
    return {"ok": True, "user": {"id": uid, "username": username, "email": email, "name": name, "role": role}}

@app.post("/api/auth/change-password")
async def api_auth_change_password(request: Request):
    me = current_user(request)
    if not me:
        raise HTTPException(401, "nao autenticado")
    body = await request.json()
    old = body.get("old_password") or ""
    new = body.get("new_password") or ""
    if len(new) < 6:
        raise HTTPException(400, "nova senha muito curta (min 6)")
    con = _auth_db()
    row = con.execute("SELECT password_hash FROM users WHERE id = ?", (me["id"],)).fetchone()
    if not row or not bcrypt.checkpw(old.encode(), row[0].encode()):
        con.close()
        raise HTTPException(401, "senha atual incorreta")
    nh = bcrypt.hashpw(new.encode(), bcrypt.gensalt()).decode()
    con.execute("UPDATE users SET password_hash = ? WHERE id = ?", (nh, me["id"]))
    con.commit()
    con.close()
    return {"ok": True}

@app.get("/api/auth/users")
async def api_auth_users_list(request: Request):
    me = current_user(request)
    if not me or me.get("role") != "admin":
        raise HTTPException(403, "somente admin")
    con = _auth_db()
    rows = con.execute("SELECT id, username, email, name, role, created_at, last_login FROM users ORDER BY id").fetchall()
    con.close()
    return {"users": [
        {"id": r[0], "username": r[1], "email": r[2], "name": r[3], "role": r[4], "created_at": r[5], "last_login": r[6]}
        for r in rows
    ]}

@app.delete("/api/auth/users/{uid}")
async def api_auth_users_delete(uid: int, request: Request):
    me = current_user(request)
    if not me or me.get("role") != "admin":
        raise HTTPException(403, "somente admin")
    if me["id"] == uid:
        raise HTTPException(400, "nao pode deletar a si mesmo")
    con = _auth_db()
    # Nao deixa deletar ultimo admin ativo
    admin_count = con.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
    target = con.execute("SELECT role FROM users WHERE id = ?", (uid,)).fetchone()
    if target and target[0] == "admin" and admin_count <= 1:
        con.close()
        raise HTTPException(400, "nao pode deletar ultimo admin")
    con.execute("DELETE FROM users WHERE id = ?", (uid,))
    con.commit()
    con.close()
    return {"ok": True}

@app.get("/admin/users", response_class=HTMLResponse)
async def admin_users_page(request: Request):
    me = current_user(request)
    if not me or me.get("role") != "admin":
        raise HTTPException(403, "somente admins")
    p = BASE_DIR / "admin-users.html"
    if not p.exists():
        raise HTTPException(404, "admin-users.html nao encontrado")
    return HTMLResponse(p.read_text(encoding="utf-8"))

@app.get("/", response_class=HTMLResponse)
async def root():
    p = BASE_DIR / "index.html"
    if not p.exists():
        raise HTTPException(404, "index.html não encontrado.")
    return HTMLResponse(p.read_text(encoding="utf-8"))

# ── Settings (persistidos em arquivo) ─────────────────────────────────────────
@app.get("/api/settings")
async def get_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

@app.post("/api/settings")
async def save_settings(request: Request):
    body = await request.json()
    # Merge com existente
    existing = {}
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            existing = json.load(f)
    except Exception:
        pass
    existing.update(body)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2)
    # Se tem gemini key, seta no env pra todos os endpoints usarem
    if existing.get("geminiKey"):
        os.environ["GEMINI_API_KEY"] = existing["geminiKey"]
    return {"ok": True}

# ── Diagnóstico Chrome ────────────────────────────────────────────────────────
@app.get("/api/diag/chrome")
async def api_diag_chrome():
    """Testa se o Chrome abre corretamente no contexto do server."""
    import traceback
    try:
        import lumio as ig_mod
        driver = ig_mod.make_driver(DEFAULT_PROF_DIR, None, headless=True)
        title = driver.title
        driver.get("https://www.google.com")
        import time; time.sleep(2)
        gtitle = driver.title
        driver.quit()
        return {"ok": True, "title": title, "google_title": gtitle}
    except Exception as e:
        return {"ok": False, "error": str(e), "traceback": traceback.format_exc()}

# ── Info ──────────────────────────────────────────────────────────────────────
@app.get("/api/info")
async def api_info():
    stats = db_stats(DEFAULT_DB_PATH)
    return {
        "lumio_ok":    INSTAOS_OK,
        "genai_ok":      _genai is not None,
        "db_stats":      stats,
        "db_users":      db_get_users(DEFAULT_DB_PATH),
        "profile_users": profile_db_users(),
    }

# ── Saved users ────────────────────────────────────────────────────────────────
@app.get("/api/users")
async def api_get_users():
    return {"users": load_saved_users()}

@app.post("/api/users")
async def api_save_users(request: Request):
    body = await request.json()
    users = body.get("users", [])
    save_saved_users(users)
    return {"ok": True, "count": len(users)}

# ── Items ─────────────────────────────────────────────────────────────────────
@app.get("/api/items")
async def api_items(user: str = "", limit: int = 500):
    items = db_get_items(DEFAULT_DB_PATH, user=user, limit=limit)
    return {"items": items, "count": len(items)}

@app.delete("/api/items")
async def api_delete_items(request: Request):
    body = await request.json()
    urls = body.get("urls", [])
    if not urls:
        raise HTTPException(400, "Nenhuma URL informada.")
    db_delete_urls(DEFAULT_DB_PATH, urls)
    return {"ok": True, "deleted": len(urls)}

@app.delete("/api/items/user/{username}")
async def api_delete_user_items(username: str):
    """Remove todos os dados de um usuário: lumio.sqlite3 + profiles.sqlite3 + saved_users.json."""
    username = username.lstrip("@").strip()
    deleted = 0

    # 1) lumio.sqlite3 — itens de scraping
    try:
        con = sqlite3.connect(DEFAULT_DB_PATH)
        cur = con.cursor()
        for table in ["ig_items", "ig_items_all", "profile_snapshots"]:
            try:
                cur.execute(f"DELETE FROM {table} WHERE user = ?", (username,))
                deleted += cur.rowcount
            except Exception:
                pass
        con.commit()
        con.close()
    except Exception as e:
        raise HTTPException(500, f"Erro ao deletar de lumio.sqlite3: {e}")

    # 2) profiles.sqlite3 — histórico de seguidores (aparece no dropdown analytics)
    try:
        con2 = sqlite3.connect(PROFILE_DB_PATH)
        cur2 = con2.cursor()
        cur2.execute("DELETE FROM profile_snapshots WHERE user = ?", (username,))
        deleted += cur2.rowcount
        con2.commit()
        con2.close()
    except Exception as e:
        pass  # profiles.sqlite3 pode não existir

    # 3) saved_users.json
    users = load_saved_users()
    was_saved = username in users
    if was_saved:
        save_saved_users([u for u in users if u != username])

    return {"ok": True, "username": username, "deleted_rows": deleted,
            "removed_from_saved": was_saved,
            "removed_from_profiles": deleted > 0}

    return {"ok": True, "username": username, "deleted_rows": deleted,
            "removed_from_saved": username not in load_saved_users()}

# ── Analytics ──────────────────────────────────────────────────────────────────
@app.get("/api/analytics")
async def api_analytics(user: str = "", users: str = ""):
    user_list = []
    if users:
        user_list = [u.strip().lstrip("@") for u in users.split(",") if u.strip()]
    elif user:
        user_list = [user.strip().lstrip("@")]

    all_items = db_get_items(DEFAULT_DB_PATH, limit=5000)
    # Carregar items_all (todos os reels, só stats) se disponível
    all_items_full = db_get_items_all(DEFAULT_DB_PATH, limit=5000)

    if user_list:
        items = [x for x in all_items if x.get("user") in user_list]
        items_all = [x for x in all_items_full if x.get("user") in user_list] if all_items_full else None
    else:
        items = all_items
        items_all = all_items_full if all_items_full else None

    cache_key = ",".join(sorted(user_list)) if user_list else "all"
    # Invalida cache se agora temos items_all (dados mais completos)
    if items_all and cache_key in _analytics_cache:
        old = _analytics_cache.get(cache_key, {})
        if not old.get("has_all_stats"):
            del _analytics_cache[cache_key]
            _analytics_cache_ts.pop(cache_key, None)
    analytics = calc_analytics_cached(items, cache_key, items_all=items_all)

    # Breakdown individual por @ (para modo comparação)
    if len(user_list) > 1:
        per_user = {}
        for u in user_list:
            u_items = [x for x in all_items if x.get("user") == u]
            u_items_all = [x for x in all_items_full if x.get("user") == u] if all_items_full else None
            if u_items:
                ua = calc_analytics_cached(u_items, f"user_{u}", items_all=u_items_all)
                # Melhor dia da semana (maior eng)
                wd = ua.get("weekday_avg_eng", {})
                best_day = max(wd, key=lambda k: wd[k]) if wd else None
                ua["best_day"] = best_day
                # Top reel (maior views — sempre do items/top)
                top = max(u_items, key=lambda x: x.get("views") or 0)
                ua["top_reel"] = {
                    "url":     top.get("url",""),
                    "views":   top.get("views",0),
                    "likes":   top.get("likes",0),
                    "comments":top.get("comments",0),
                    "caption": (top.get("caption") or "")[:120],
                    "eng_rate":round((top.get("eng_rate") or 0)*100,2),
                }
                per_user[u] = ua
        analytics["per_user"] = per_user
    else:
        analytics["per_user"] = {}

    # Snapshots de perfil mais recentes
    target_users = user_list or list({x.get("user") for x in items if x.get("user")})
    analytics["profile_snapshots"] = profile_db_latest(target_users)

    return analytics

# ── Profile scraping ───────────────────────────────────────────────────────────
@app.post("/api/profile/scrape/{job_id}")
async def api_profile_scrape(job_id: str, request: Request):
    _job(job_id)
    params = await request.json()
    if not params.get("users"):
        raise HTTPException(400, "Informe pelo menos um usuário.")
    asyncio.get_event_loop().run_in_executor(_pool, _do_profile_scrape, job_id, params)
    return {"ok": True}

@app.get("/api/profile/history")
async def api_profile_history(user: str = "", days: int = 90):
    rows = profile_db_get(user=user, days=days)
    return {"rows": rows}

@app.get("/api/profile/growth")
async def api_profile_growth(user: str):
    data = profile_db_growth(user)
    return {"user": user, "data": data}



# ── Jobs (WebSocket) ───────────────────────────────────────────────────────────
@app.post("/api/job")
async def api_new_job():
    jid = _new_job()
    return {"job_id": jid}

@app.get("/api/job/{job_id}")
async def api_job_status(job_id: str):
    """Retorna status simples de um job: running | done | error."""
    j = _jobs.get(job_id)
    if not j:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    return {"job_id": job_id, "status": j.get("status", "running")}

@app.websocket("/ws/{job_id}")
async def ws_endpoint(ws: WebSocket, job_id: str):
    await ws.accept()
    if job_id not in _jobs:
        await ws.close(1008, "job não encontrado")
        return
    j = _jobs[job_id]
    q: Q.Queue = j["queue"]
    try:
        while True:
            try:
                msg = q.get_nowait()
                await ws.send_json(msg)
            except Q.Empty:
                await asyncio.sleep(0.05)
    except WebSocketDisconnect:
        pass

# ── Scraping ───────────────────────────────────────────────────────────────────
@app.post("/api/scrape/{job_id}")
async def api_scrape(job_id: str, request: Request):
    j = _job(job_id)
    params = await request.json()
    if not params.get("users"):
        raise HTTPException(400, "Informe pelo menos um usuário.")
    asyncio.get_event_loop().run_in_executor(_pool, _do_scrape, job_id, params)
    return {"ok": True}

# ── Login ──────────────────────────────────────────────────────────────────────
@app.post("/api/login/{job_id}")
async def api_login(job_id: str, request: Request):
    _job(job_id)
    params = await request.json()
    asyncio.get_event_loop().run_in_executor(_pool, _do_login, job_id, params)
    return {"ok": True}

# ── Strategy ───────────────────────────────────────────────────────────────────
@app.get("/api/strategy/used-ideas")
async def api_used_ideas():
    ideas = ideas_db_load()
    stats = ideas_db_stats()
    return {"ideas": ideas, "count": stats["count"], "max": stats["max"]}

@app.delete("/api/strategy/used-ideas")
async def api_clear_used_ideas():
    ideas_db_clear()
    return {"ok": True, "msg": "Banco de ideias usadas limpo."}

@app.get("/api/strategy/list")
async def api_strategy_list():
    files = list_strategy_files()
    result = []
    for f in files:
        name = os.path.basename(f)
        try:
            mtime = os.path.getmtime(f)
            ts = dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
        except Exception:
            ts = ""
        result.append({"path": f, "name": name, "ts": ts})
    return {"files": result}

@app.get("/api/strategy/latest-ideas")
async def api_strategy_latest_ideas():
    """Retorna a estratégia de conteúdo mais recente (formato com 'ideas' array).
    Diferente do endpoint /list que inclui arquivos de analytics (formato by_user).
    """
    files = list_strategy_files()  # já ordenado por mtime desc
    for f in files:
        try:
            with open(f, "r", encoding="utf-8") as fh:
                obj = json.load(fh)
            if "ideas" in obj and isinstance(obj["ideas"], list) and len(obj["ideas"]) > 0:
                return {
                    "found": True,
                    "path": f,
                    "name": os.path.basename(f),
                    "ts": dt.datetime.fromtimestamp(os.path.getmtime(f)).strftime("%Y-%m-%d %H:%M"),
                    "ideas_count": len(obj["ideas"]),
                    "has_video_grande": "video_grande" in obj,
                    "my_username": obj.get("meta", {}).get("my_username", ""),
                    "strategy": obj
                }
        except Exception:
            continue
    return {"found": False, "path": None, "strategy": None}

@app.get("/api/strategy/file")
async def api_strategy_file(path: str):
    # Segurança: só arquivos da pasta de estratégias. Usa só o nome: a lista manda o caminho
    # relativo à pasta do Lumio ("ig_scrape_out\strategies\x.json"), e juntar isso com
    # STRATEGIES_DIR duplicava a pasta e dava "Arquivo não encontrado".
    nome = os.path.basename(path.replace("\\", "/"))
    if not re.match(r"^[\w.-]+\.json$", nome):
        raise HTTPException(403, "Acesso negado: caminho fora do diretório de estratégias.")
    safe_path = os.path.join(os.path.abspath(STRATEGIES_DIR), nome)
    if not os.path.exists(safe_path):
        raise HTTPException(404, "Arquivo não encontrado.")
    with open(safe_path, "r", encoding="utf-8") as f:
        return json.load(f)

@app.post("/api/strategy/generate/{job_id}")
async def api_generate_strategy(job_id: str, request: Request):
    _job(job_id)
    params = await request.json()

    gemini_key = params.get("gemini_api_key", "").strip() or os.environ.get("GEMINI_API_KEY", "")
    await _exigir_ia_texto(gemini_key)  # texto vai pelo Claude; a chave só é exigida sem ele

    selected_urls  = params.get("selected_urls", [])
    my_username    = params.get("my_username", "")
    ideas_n        = max(7, int(params.get("ideas_n", 7)))
    prompt_context = params.get("prompt_context", "").strip()

    # Carrega os itens selecionados do DB
    all_items = db_get_items(DEFAULT_DB_PATH, limit=2000)
    if selected_urls:
        items = [x for x in all_items if x.get("url") in selected_urls]
    else:
        items = reels_do_plano(DEFAULT_DB_PATH, my_username or _dono.arroba()) or all_items[:30]

    if not items:
        raise HTTPException(400, "Nenhum item encontrado para gerar strategy.")

    # Carrega ideias já usadas do banco (máx 50, FIFO)
    used_ideas = ideas_db_load()

    def _gemini_call(client, prompt, label):
        """Faz uma chamada ao Gemini com JSON mode, com fallback. Retorna (text, truncated)."""
        try:
            from google.genai import types as _gtypes
            gen_cfg = _gtypes.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.9,
                max_output_tokens=65536,
            )
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=gen_cfg,
            )
        except Exception as cfg_err:
            _send(job_id, type="log", msg=f"[{label}] JSON mode falhou ({cfg_err}), usando fallback")
            resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
        text = getattr(resp, "text", "") or ""
        truncated = False
        finish = getattr(resp, "candidates", [{}])
        if finish and hasattr(finish[0], "finish_reason"):
            fr = str(finish[0].finish_reason)
            if "MAX_TOKENS" in fr.upper() or "LENGTH" in fr.upper():
                truncated = True
                _send(job_id, type="log", msg=f"[{label}] WARN: Resposta truncada (finish_reason={fr})")
        return text, truncated

    def _gen():
        try:
            ctx_log = f" | Contexto: {prompt_context[:60]}…" if prompt_context else ""
            used_log = f" | {len(used_ideas)} ideias anteriores no banco anti-repetição" if used_ideas else ""
            _send(job_id, type="log", msg=f"[STRATEGY] Iniciando geração em 2 etapas: {ideas_n} ideias + vídeo grande…{ctx_log}{used_log}")
            client = _ia.cliente(gemini_key, "estrategia")

            # ── ETAPA 1: gerar apenas as ideias (sem video_grande) ──
            _send(job_id, type="log", msg=f"[STRATEGY] Etapa 1/2 — Gerando {ideas_n} ideias de reels+carrosséis…")
            prompt_ideas = build_strategy_prompt(my_username, ideas_n, items, prompt_context, used_ideas, include_video_grande=False)
            text_ideas, truncated_ideas = _gemini_call(client, prompt_ideas, "IDEAS")

            obj = _parse_gemini_json(text_ideas)
            if not obj:
                _send(job_id, type="log", msg=f"[WARN] Etapa 1 — Gemini não retornou JSON parseável.")
                _send(job_id, type="log", msg=f"[DEBUG] Início: {text_ideas[:300]}")
                _send(job_id, type="log", msg=f"[DEBUG] Final: ...{text_ideas[-300:]}")
                _send(job_id, type="log", msg=f"[DEBUG] Tamanho total: {len(text_ideas)} chars")
                _send(job_id, type="strategy_raw", text=text_ideas)
                return

            ideas_count = len(obj.get("ideas", []))
            _send(job_id, type="log", msg=f"[STRATEGY] Etapa 1/2 concluída: {ideas_count} ideias geradas. ✓")

            # ── ETAPA 2: gerar apenas o video_grande ──
            _send(job_id, type="log", msg=f"[STRATEGY] Etapa 2/2 — Gerando roteiro do vídeo grande…")
            ideas_titles = [idea.get("title", "") for idea in obj.get("ideas", [])]
            prompt_vg = build_video_grande_prompt(my_username, ideas_titles, prompt_context)
            text_vg, truncated_vg = _gemini_call(client, prompt_vg, "VIDEO_GRANDE")

            vg_obj = _parse_gemini_json(text_vg)
            if vg_obj:
                # Se o Gemini retornou o objeto inteiro embutido em {"video_grande": {...}},
                # extrai o valor; senão usa direto
                if "video_grande" in vg_obj:
                    vg_obj = vg_obj["video_grande"]
                obj["video_grande"] = vg_obj
                _send(job_id, type="log", msg=f"[STRATEGY] Etapa 2/2 concluída: vídeo grande '{vg_obj.get('title','')}' gerado. ✓")
            else:
                _send(job_id, type="log", msg=f"[WARN] Etapa 2 — Gemini não retornou vídeo grande válido. Estratégia salva sem video_grande.")
                _send(job_id, type="log", msg=f"[DEBUG] Tamanho resposta vg: {len(text_vg)} chars")

            # ── Enriquece metadata ──
            obj["based_on"] = [
                {"url": x.get("url",""), "creator": x.get("user",""),
                 "views": x.get("views",0), "eng_rate": x.get("eng_rate",0)}
                for x in items
            ]
            meta = obj.setdefault("meta", {})
            meta["generated_at_utc"] = dt.datetime.utcnow().isoformat()
            meta["my_username"] = ("@" + my_username.lstrip("@")) if my_username else ""
            meta["ideas_n"] = ideas_n

            # Salva versionado
            ts = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            path = os.path.join(STRATEGIES_DIR, f"strategy_{ts}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=2)

            # Registra ideias no banco anti-repetição (FIFO, máx 50)
            new_ideas = [
                {"title": idea.get("title",""), "hook": idea.get("hook",""), "angle": idea.get("angle","")}
                for idea in obj.get("ideas", [])
            ]
            ideas_db_save(new_ideas)
            stats = ideas_db_stats()
            has_vg = "video_grande" in obj
            _send(job_id, type="log", msg=f"[OK] Strategy salva: {os.path.basename(path)} | {ideas_count} ideias | vídeo grande: {'sim' if has_vg else 'não'} | Banco: {stats['count']}/{stats['max']}")
            _send(job_id, type="strategy_done", data=obj, path=path)

        except Exception as e:
            _send(job_id, type="log", msg=f"[ERRO] Gemini: {e}")
            _send(job_id, type="error", msg=str(e))

    asyncio.get_event_loop().run_in_executor(_pool, _gen)
    return {"ok": True}

# ── Ideia a partir de referência ──────────────────────────────────────────────

# ── Buscar conteúdo de URL (página web ou vídeo) ──────────────────────────────
def _is_url(text: str) -> bool:
    return bool(re.match(r"https?://", text.strip()))

def _fetch_webpage(url: str) -> str:
    """Busca texto de uma página web."""
    import requests
    from html.parser import HTMLParser

    class _TextExtractor(HTMLParser):
        def __init__(self):
            super().__init__()
            self.text_parts = []
            self._skip = False
        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style", "nav", "footer", "header"):
                self._skip = True
        def handle_endtag(self, tag):
            if tag in ("script", "style", "nav", "footer", "header"):
                self._skip = False
        def handle_data(self, data):
            if not self._skip:
                stripped = data.strip()
                if stripped:
                    self.text_parts.append(stripped)

    headers = {"User-Agent": "Mozilla/5.0 (compatible; Lumio/1.0)"}
    resp = requests.get(url, headers=headers, timeout=15)
    resp.raise_for_status()
    parser = _TextExtractor()
    parser.feed(resp.text)
    text = "\n".join(parser.text_parts)
    # Limita para não estourar tokens
    return text[:6000]

def _fetch_video_transcript(url: str, gemini_key: str) -> dict:
    """
    Para YouTube: passa a URL diretamente ao Gemini 2.0 (ele lê nativamente).
    Para outros vídeos (Instagram, TikTok): baixa com yt-dlp e envia via Files API.
    """
    import time

    result = {"title": "", "transcript": "", "hook_analysis": "", "has_transcript": False}

    YOUTUBE_DOMAINS = ("youtube.com/watch", "youtu.be/", "youtube.com/shorts")
    is_youtube = any(d in url.lower() for d in YOUTUBE_DOMAINS)

    prompt = (
        "Você é um analista de conteúdo para Instagram. Assista este vídeo e responda em JSON puro (sem markdown).\n"
        "{\n"
        '  "title": "título do vídeo",\n'
        '  "transcript": "transcrição completa do que é falado",\n'
        '  "hook": "os primeiros 3 segundos — o que prende a atenção",\n'
        '  "estrutura": ["passo 1", "passo 2", "..."],\n'
        '  "angulo": "qual é o ângulo/abordagem única do vídeo",\n'
        '  "cta": "call to action usado no final"\n'
        "}"
    )

    client = _genai.Client(api_key=gemini_key)

    if is_youtube:
        # ── YouTube: URL direta (Gemini 2.0 aceita nativamente) ──────────
        from google.genai import types as _gtypes
        try:
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=[
                    _gtypes.Content(parts=[
                        _gtypes.Part(file_data=_gtypes.FileData(
                            file_uri=url,
                            mime_type="video/mp4"
                        )),
                        _gtypes.Part(text=prompt),
                    ])
                ]
            )
            text = getattr(resp, "text", "") or ""
        except Exception:
            # Fallback: tenta baixar com yt-dlp se URL direta falhar
            return _fetch_video_via_download(url, gemini_key, client, prompt, result)
    else:
        # ── Outros vídeos: baixa com yt-dlp ──────────────────────────────
        return _fetch_video_via_download(url, gemini_key, client, prompt, result)

    # Parse JSON do Gemini
    import json as _json
    raw = re.sub(r"```(?:json)?", "", text, flags=re.I).strip().strip("`")
    s = raw.find("{"); e = raw.rfind("}")
    obj = {}
    if s >= 0 and e >= 0:
        try: obj = _json.loads(raw[s:e+1])
        except: pass

    result["title"]          = obj.get("title", "")
    result["transcript"]     = obj.get("transcript", "")
    result["hook_analysis"]  = (
        f"Hook: {obj.get('hook','')}\n"
        f"Ângulo: {obj.get('angulo','')}\n"
        f"Estrutura: {', '.join(obj.get('estrutura',[]))}\n"
        f"CTA: {obj.get('cta','')}"
    )
    result["has_transcript"] = bool(result["transcript"])
    return result


def _fetch_video_via_download(url: str, gemini_key: str, client, prompt: str, result: dict) -> dict:
    """Baixa o vídeo com yt-dlp e envia para Gemini via Files API."""
    import tempfile, time, yt_dlp

    with tempfile.TemporaryDirectory() as tmpdir:
        fpath = os.path.join(tmpdir, "ref_video.mp4")
        ydl_opts = {
            "outtmpl":             fpath,
            "noplaylist":          True,
            "quiet":               True,
            "no_warnings":         True,
            "merge_output_format": "mp4",
            "format":              "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
            "http_headers":        {"User-Agent": "Mozilla/5.0", "Accept-Language": "pt-BR,pt;q=0.9"},
        }
        cookiefile = str(BASE_DIR / "cookie.txt")
        if os.path.exists(cookiefile):
            ydl_opts["cookiefile"] = cookiefile

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            result["title"] = info.get("title", "")

        mp4 = fpath if (os.path.exists(fpath) and os.path.getsize(fpath) > 10_000) else None
        if not mp4:
            candidates = list(Path(tmpdir).glob("*.mp4"))
            mp4 = str(candidates[0]) if candidates else None
        if not mp4:
            raise RuntimeError("yt-dlp não conseguiu baixar o vídeo.")

        uploaded = client.files.upload(file=mp4)
        for _ in range(20):
            state_name = getattr(getattr(uploaded, "state", None), "name", "")
            if state_name == "PROCESSING":
                time.sleep(3)
                uploaded = client.files.get(name=uploaded.name)
            else:
                break
        if getattr(getattr(uploaded, "state", None), "name", "") == "FAILED":
            raise RuntimeError("Gemini falhou ao processar o vídeo.")

        model   = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
        resp    = client.models.generate_content(model=model, contents=[uploaded, prompt])
        text    = getattr(resp, "text", "") or ""

    import json as _json
    raw = re.sub(r"```(?:json)?", "", text, flags=re.I).strip().strip("`")
    s = raw.find("{"); e = raw.rfind("}")
    obj = {}
    if s >= 0 and e >= 0:
        try: obj = _json.loads(raw[s:e+1])
        except: pass

    result["transcript"]    = obj.get("transcript", text)
    result["hook_analysis"] = (
        f"Hook: {obj.get('hook','')}\nÂngulo: {obj.get('angulo','')}\n"
        f"Estrutura: {', '.join(obj.get('estrutura',[]))}\nCTA: {obj.get('cta','')}"
    )
    result["has_transcript"] = bool(result["transcript"])
    return result

@app.post("/api/strategy/fetch-ref")
async def api_fetch_ref(request: Request):
    """Recebe uma URL e retorna o conteúdo extraído (texto de página ou transcrição via Gemini)."""
    body = await request.json()
    url        = (body.get("url") or "").strip()
    gemini_key = (body.get("gemini_api_key") or "").strip() or os.environ.get("GEMINI_API_KEY", "")

    if not url:
        raise HTTPException(400, "Informe a URL.")
    if not _is_url(url):
        raise HTTPException(400, "Texto não parece uma URL válida.")

    VIDEO_DOMAINS = ("youtube.com", "youtu.be", "instagram.com", "tiktok.com",
                     "twitter.com", "x.com", "facebook.com", "fb.watch",
                     "reels", "/reel/", "shorts")
    is_video = any(d in url.lower() for d in VIDEO_DOMAINS)

    try:
        if is_video:
            if not gemini_key:
                raise HTTPException(400, "Transcrever vídeo de link usa o Gemini, e não há chave do Gemini. "
                                         "Cole a chave em Configurações, ou cole aqui o texto da referência.")
            if _genai is None:
                raise HTTPException(400, "google-genai não instalado. Rode: pip install google-genai")

            data = await asyncio.get_event_loop().run_in_executor(
                _pool, _fetch_video_transcript, url, gemini_key
            )

            # Monta texto para o campo de referência
            parts = []
            if data["title"]:
                parts.append(f"Título: {data['title']}")
            if data["transcript"]:
                parts.append(f"Transcrição:\n{data['transcript']}")
            if data["hook_analysis"]:
                parts.append(f"\n{data['hook_analysis']}")
            text = "\n\n".join(parts)

            return {
                "ok": True,
                "type": "video",
                "text": text,
                "title": data["title"],
                "has_transcript": data["has_transcript"],
            }
        else:
            text = await asyncio.get_event_loop().run_in_executor(
                _pool, _fetch_webpage, url
            )
            return {"ok": True, "type": "webpage", "text": text, "title": ""}

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"Erro ao buscar URL: {e}")

@app.post("/api/strategy/idea-from-ref/{job_id}")
async def api_idea_from_ref(job_id: str, request: Request):
    _job(job_id)
    params = await request.json()

    gemini_key = params.get("gemini_api_key", "").strip() or os.environ.get("GEMINI_API_KEY", "")
    await _exigir_ia_texto(gemini_key)  # texto vai pelo Claude; a chave só é exigida sem ele

    ref_text       = params.get("ref_text", "").strip()
    my_username    = params.get("my_username", "").strip()
    prompt_context = params.get("prompt_context", "").strip()
    ideas_n        = int(params.get("ideas_n", 3))

    if not ref_text:
        raise HTTPException(400, "Informe o texto de referência.")

    def _gen_ref():
        try:
            _send(job_id, type="log", msg=f"[REF] Analisando referência e gerando {ideas_n} adaptação(ões)…")

            context_block = ""
            if prompt_context:
                context_block = (
                    "=============================\n"
                    "CONTEXTO ESPECÍFICO DO CRIADOR\n"
                    "=============================\n"
                    + prompt_context + "\n"
                    "- As ideias devem respeitar RIGOROSAMENTE esse contexto.\n\n"
                )

            used_ideas = ideas_db_load()
            used_block = ""
            if used_ideas:
                used_lines = "\n".join(
                    f"  - \"{u['title']}\" | Hook: \"{u['hook']}\""
                    for u in used_ideas if u.get("title") or u.get("hook")
                )
                used_block = (
                    "=============================\n"
                    "IDEIAS JÁ GERADAS — NÃO REPITA\n"
                    "=============================\n"
                    + used_lines + "\n\n"
                )

            prompt = (
                "IDIOMA: PT-BR.\n"
                "Responda APENAS JSON PURO. Não use quebras de linha dentro de strings. Se precisar, use arrays.\n\n"

                "Você é estrategista sênior de Instagram e roteirista profissional.\n"
                f"Seu objetivo é analisar o conteúdo de referência abaixo e criar {ideas_n} ideia(s) ADAPTADA(S) para @{my_username}, "
                "mantendo a estrutura narrativa e o DNA de engajamento do original, "
                "mas transpondo o tema para o nicho e contexto do criador.\n\n"

                + context_block
                + used_block +

                "=============================\n"
                "CONTEÚDO DE REFERÊNCIA\n"
                "=============================\n"
                f"{ref_text}\n\n"

                "=============================\n"
                "INSTRUÇÕES DE ADAPTAÇÃO\n"
                "=============================\n"
                "- Analise: qual é o gancho? qual é a estrutura narrativa? qual é o payoff?\n"
                "- Identifique: tom, ritmo, tipo de revelação, uso de dados/números, CTA.\n"
                "- ADAPTE — não copie. Transponha o formato para o nicho do criador.\n"
                "- O tema DEVE ser 100% dentro do nicho/contexto do criador.\n"
                "- Mantenha o mesmo nível de impacto e curiosidade do original.\n"
                "- Se o original usa dados/estatísticas, use dados equivalentes do nicho.\n"
                "- Se o original usa revelação surpreendente, crie uma revelação equivalente no nicho.\n\n"

                "=============================\n"
                "REGRAS OBRIGATÓRIAS\n"
                "=============================\n"
                f"- Gere exatamente {ideas_n} ideia(s).\n"
                "- Para CADA ideia, gere DOIS formatos: (1) REEL e (2) CARROSSEL.\n"
                "- A duração do REEL deve ser entre 30s e 180s (3 minutos). Alterne entre curtos (30-60s) e longos (90-180s).\n"
                "- Em notes, explique qual elemento do original você replicou e como adaptou.\n\n"

                "FORMATO JSON FIXO:\n"
                '{\n'
                '  "ref_analysis": {\n'
                '    "original_hook": "gancho identificado no original",\n'
                '    "narrative_structure": "estrutura narrativa (ex: revelação + dados + impacto)",\n'
                '    "engagement_dna": "por que esse conteúdo engaja"\n'
                '  },\n'
                '  "ideas": [\n'
                '    {\n'
                '      "title":"...",\n'
                '      "angle":"...",\n'
                '      "hook":"...",\n'
                '      "target":"...",\n'
                '      "reel": {\n'
                '        "duration_sec": 30,\n'
                '        "duration_label": "escolha: 15s/30s/60s/90s conforme o conteúdo",\n'
                '        "script_beats": ["beat 1 (0-3s)", "beat 2", "beat 3", "beat 4", "beat 5"],\n'
                '        "shots": ["cena 1", "cena 2", "cena 3"],\n'
                '        "on_screen_text": ["texto 1", "texto 2", "texto 3"],\n'
                '        "cta":"..."\n'
                '      },\n'
                '      "carousel": {\n'
                '        "slides": [\n'
                '          {"slide":1,"headline":"...","body":"...","visual":"..."},\n'
                '          {"slide":9,"headline":"CTA","body":"...","visual":"..."}\n'
                '        ],\n'
                '        "caption":"...",\n'
                '        "cta":"..."\n'
                '      },\n'
                '      "notes":"qual elemento do original foi replicado e como foi adaptado"\n'
                '    }\n'
                '  ]\n'
                '}\n\n'
                "RESTRIÇÕES: script_beats 7-11, shots 5-9, on_screen_text 4-8, slides 7-10 com CTA final, body máx 2 frases."
            )

            client = _ia.cliente(gemini_key, "estrategia-replicar")
            try:
                from google.genai import types as _gtypes
                gen_cfg = _gtypes.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.9,
                    max_output_tokens=65536,
                )
                resp = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=prompt,
                    config=gen_cfg,
                )
            except Exception:
                resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            text = getattr(resp, "text", "") or ""

            obj = _parse_gemini_json(text)
            if not obj:
                _send(job_id, type="log", msg=f"[WARN] Gemini não retornou JSON parseável.")
                _send(job_id, type="log", msg=f"[DEBUG] Final: ...{text[-300:]}")
                _send(job_id, type="log", msg=f"[DEBUG] Tamanho: {len(text)} chars")
                _send(job_id, type="strategy_raw", text=text)
                return

            # Salva ideias no banco anti-repetição
            new_ideas = [
                {"title": i.get("title",""), "hook": i.get("hook",""), "angle": i.get("angle","")}
                for i in obj.get("ideas", [])
            ]
            ideas_db_save(new_ideas)
            stats = ideas_db_stats()
            _send(job_id, type="log", msg=f"[OK] {len(new_ideas)} ideia(s) gerada(s) da referência | Banco: {stats['count']}/{stats['max']}")
            _send(job_id, type="ref_idea_done", data=obj)

        except Exception as e:
            _send(job_id, type="log", msg=f"[ERRO] Gemini ref: {e}")
            _send(job_id, type="error", msg=str(e))

    asyncio.get_event_loop().run_in_executor(_pool, _gen_ref)
    return {"ok": True}


# ── Roteiro Completo (palavra por palavra, pronto para câmera) ────────────────
@app.post("/api/strategy/full-script/{job_id}")
async def api_full_script(job_id: str, request: Request):
    _job(job_id)
    params = await request.json()

    gemini_key = params.get("gemini_api_key", "").strip() or os.environ.get("GEMINI_API_KEY", "")
    await _exigir_ia_texto(gemini_key)  # texto vai pelo Claude; a chave só é exigida sem ele

    idea           = params.get("idea", {})
    prompt_context = params.get("prompt_context", "").strip()

    if not idea:
        raise HTTPException(400, "Informe os dados da ideia.")

    def _gen_script():
        try:
            title  = idea.get("title", "")
            hook   = idea.get("hook", "")
            angle  = idea.get("angle", "")
            target = idea.get("target", "")
            beats  = idea.get("reel", {}).get("script_beats", [])
            dur    = idea.get("reel", {}).get("duration_sec", 60)
            notes  = idea.get("notes", "")

            _send(job_id, type="log", msg=f"[ROTEIRO] Gerando roteiro completo: \"{title}\"…")

            context_block = ""
            if prompt_context:
                context_block = (
                    "=============================\n"
                    "SOBRE O CRIADOR\n"
                    "=============================\n"
                    f"{prompt_context.strip()}\n\n"
                )

            beats_txt = "\n".join(f"  - {b}" for b in beats) if beats else ""

            prompt = (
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

                "Cada bloco pode ter:\n"
                "- **Locução** (obrigatório): exatamente o que o criador fala. Tom entre parênteses quando importante.\n"
                "- **Visual** (opcional, só quando agrega): b-roll, texto na tela. NÃO em todos os blocos.\n"
                "- **Áudio** (opcional, só quando muda o clima): música, som ambiente, efeito sonoro.\n\n"

                "EXEMPLO DE BLOCO:\n"
                f"**(0-3s — Gancho)**\n"
                "- **Locução:** (direto, câmera) 'Você trava antes de começar qualquer coisa?'\n"
                "- **Visual:** Pessoa paralisada no computador, várias abas abertas.\n"
                "- **Áudio:** Trilha de tensão que para abruptamente.\n\n"
                f"**(3-8s — Problema)**\n"
                "- **Locução:** 'Isso tem nome. E provavelmente ninguém te contou.'\n\n"

                "=============================\n"
                "REGRAS DE OURO\n"
                "=============================\n"
                "- GANCHO: DOR, CONTRADIÇÃO ou REVELAÇÃO nos primeiros 3s. Nunca 'Olá' ou 'Hoje vou falar'.\n"
                "- Visual e Áudio: só quando MUDAM a experiência emocional da cena.\n"
                "- Locução: linguagem conversacional, como a pessoa fala na vida real.\n"
                "- Use parênteses para tom de voz, nunca colchetes.\n"
                "- Inclua: momento espelho, virada emocional, CTA natural.\n\n"

                "Retorne APENAS o roteiro formatado. Sem introdução, sem explicação depois.\n"
            )

            client = _ia.cliente(gemini_key, "roteiro")
            resp   = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            script = getattr(resp, "text", "") or ""

            if not script.strip():
                _send(job_id, type="log", msg="[WARN] Gemini não retornou roteiro.")
                _send(job_id, type="error", msg="Gemini não retornou roteiro.")
                return

            _send(job_id, type="log", msg=f"[OK] Roteiro gerado para: \"{title}\"")
            _send(job_id, type="full_script_done", script=script, title=title)

        except Exception as e:
            _send(job_id, type="log", msg=f"[ERRO] Roteiro: {e}")
            _send(job_id, type="error", msg=str(e))

    asyncio.get_event_loop().run_in_executor(_pool, _gen_script)
    return {"ok": True}


@app.get("/api/export/list")
async def api_export_list():
    """List all exported files in ig_scrape_out/exports/."""
    exports_dir = Path(DEFAULT_OUT_DIR) / "exports"
    files = []
    if exports_dir.exists():
        for folder in sorted(exports_dir.iterdir(), reverse=True):
            if folder.is_dir():
                for f in sorted(folder.iterdir(), reverse=True):
                    if f.is_file() and f.suffix in ('.html', '.json', '.xlsx', '.csv'):
                        stat = f.stat()
                        size_kb = stat.st_size / 1024
                        size_str = f"{size_kb:.0f} KB" if size_kb < 1024 else f"{size_kb/1024:.1f} MB"
                        files.append({
                            "name": f.name,
                            "date": folder.name,
                            "size": size_str,
                            "url": f"/api/export/file?path={folder.name}/{f.name}",
                        })
        # Also check root level
        for f in sorted(exports_dir.iterdir(), reverse=True):
            if f.is_file() and f.suffix in ('.html', '.json', '.xlsx', '.csv'):
                stat = f.stat()
                size_kb = stat.st_size / 1024
                size_str = f"{size_kb:.0f} KB" if size_kb < 1024 else f"{size_kb/1024:.1f} MB"
                files.append({
                    "name": f.name,
                    "date": "",
                    "size": size_str,
                    "url": f"/api/export/file?path={f.name}",
                })
    return {"files": files, "path": str(exports_dir), "count": len(files)}

@app.get("/api/export/file")
async def api_export_file(path: str):
    """Serve an exported file."""
    exports_dir = Path(DEFAULT_OUT_DIR) / "exports"
    safe = (exports_dir / path).resolve()
    if not str(safe).startswith(str(exports_dir.resolve())):
        raise HTTPException(403, "Access denied")
    if not safe.is_file():
        raise HTTPException(404, "File not found")
    mt = "text/html" if safe.suffix == ".html" else None
    return FileResponse(str(safe), filename=safe.name, media_type=mt)

@app.get("/api/export/excel")
async def api_export_excel(user: str = ""):
    try:
        import pandas as pd
    except ImportError:
        raise HTTPException(400, "pandas não instalado.")
    items = db_get_items(DEFAULT_DB_PATH, user=user, limit=5000)
    if not items:
        raise HTTPException(404, "Nenhum dado para exportar.")
    df = pd.DataFrame(items)
    if "eng_rate" in df.columns:
        df["eng_rate_pct"] = (df["eng_rate"] * 100).round(2)
    path = str(Path(DEFAULT_OUT_DIR) / f"lumio_export_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx")
    df.to_excel(path, index=False)
    return FileResponse(path, filename=os.path.basename(path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

@app.get("/api/export/json")
async def api_export_json(user: str = ""):
    items = db_get_items(DEFAULT_DB_PATH, user=user, limit=5000)
    if not items:
        raise HTTPException(404, "Nenhum dado para exportar.")
    analytics = calc_analytics(items)
    path = str(Path(DEFAULT_OUT_DIR) / f"lumio_export_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"items": items, "analytics": analytics}, f, ensure_ascii=False, indent=2)
    return FileResponse(path, filename=os.path.basename(path), media_type="application/json")

# ── Strategy HTML standalone ───────────────────────────────────────────────────
@app.get("/api/export/strategy")
async def api_export_strategy(path: str = ""):
    if not path:
        raise HTTPException(400, "Informe o path da strategy.")
    # Segurança: restringir acesso ao diretório de estratégias
    safe_base = os.path.normpath(STRATEGIES_DIR)
    full_path = path if os.path.isabs(path) else str(Path(DEFAULT_OUT_DIR) / path)
    full_path_norm = os.path.normpath(full_path)
    if not full_path_norm.startswith(os.path.normpath(DEFAULT_OUT_DIR)):
        raise HTTPException(403, "Acesso negado: caminho fora do diretório permitido.")
    if not os.path.exists(full_path):
        raise HTTPException(404, f"Strategy não encontrada: {path}")
    with open(full_path, encoding="utf-8") as f:
        data = json.load(f)
    # Gemini key gerenciada apenas server-side (nunca exposta no HTML)
    title   = os.path.basename(path).replace(".json","").replace("_"," ")
    now     = dt.datetime.now().strftime("%d/%m/%Y às %H:%M")
    data_js = json.dumps(data, ensure_ascii=False)
    my_user = data.get("meta", {}).get("my_username", "")
    context = data.get("meta", {}).get("prompt_context", "")
    html    = _build_strategy_html(title, now, data_js, my_user, context, "")
    fname   = f"strategy_{os.path.basename(path).replace('.json','')}_{dt.datetime.now().strftime('%Y%m%d_%H%M')}.html"
    fpath   = str(Path(DEFAULT_OUT_DIR) / fname)
    with open(fpath, "w", encoding="utf-8") as f:
        f.write(html)
    return FileResponse(fpath, filename=fname, media_type="text/html")


def _build_strategy_html(title, now, data_js, my_user, context, gemini_key):
    def safe_js(s):
        return (s.replace("&", "\\u0026")
                 .replace("<", "\\u003c")
                 .replace(">", "\\u003e")
                 .replace("\u2028", "\\u2028")
                 .replace("\u2029", "\\u2029"))

    data_safe = safe_js(data_js)
    ctx_js    = safe_js(json.dumps(context, ensure_ascii=False))
    gkey_js   = '""'  # a chave nunca vai dentro do HTML exportado

    return ("""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>""" + title + """</title>
<style>
:root{--bg:#05070E;--surface:#0B0F1A;--surface2:#111827;--surface3:#182035;--border:#1E2D45;
--green:#00D97E;--amber:#F5A623;--red:#E53E3E;--text:#E2EAF4;--med:#8A9BB5;--dim:#3D5168;
--grad:linear-gradient(135deg,#F58529,#DD2A7B,#8134AF);--r:10px;}
*{box-sizing:border-box;margin:0;padding:0;}
body{background:var(--bg);color:var(--text);font-family:'Segoe UI',system-ui,sans-serif;font-size:13px;}
.topbar{background:var(--surface);border-bottom:1px solid var(--border);padding:0 20px;height:52px;
  display:flex;align-items:center;gap:12px;position:sticky;top:0;z-index:100;}
.logo{font-size:1rem;font-weight:800;background:var(--grad);-webkit-background-clip:text;-webkit-text-fill-color:transparent;}
.api-bar{background:var(--surface);border-bottom:1px solid var(--border);padding:10px 20px;
  display:flex;align-items:center;gap:10px;flex-wrap:wrap;}
.api-bar label{font-size:.72rem;color:var(--dim);white-space:nowrap;}
.main{max-width:1000px;margin:0 auto;padding:20px 16px 48px;}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:16px;margin-bottom:14px;}
.ct-badge{font-size:.62rem;background:var(--surface2);border:1px solid var(--border);border-radius:20px;padding:2px 8px;color:var(--med);}
.grid-3{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;margin-bottom:8px;}
.kpi-card{background:var(--surface2);border:1px solid var(--border);border-radius:8px;padding:12px;}
.kpi-label{font-size:.6rem;text-transform:uppercase;letter-spacing:1.5px;color:var(--dim);margin-bottom:4px;}
.idea-card{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:16px;margin-bottom:12px;}
.idea-header{display:flex;align-items:flex-start;gap:10px;margin-bottom:8px;}
.idea-num{font-size:.62rem;background:var(--surface2);border:1px solid var(--border);border-radius:6px;padding:3px 8px;color:var(--dim);white-space:nowrap;}
.idea-title{font-size:.92rem;font-weight:700;flex:1;line-height:1.4;}
.idea-hook{font-size:.82rem;color:var(--med);margin-bottom:10px;font-style:italic;padding:8px;background:var(--surface2);border-radius:6px;border-left:3px solid var(--amber);}
.slides-wrap{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px;margin:10px 0;}
.slide-card{background:var(--surface2);border:1px solid var(--border);border-radius:8px;padding:10px;}
.slide-num{font-size:.58rem;text-transform:uppercase;letter-spacing:1px;color:var(--dim);margin-bottom:4px;}
.slide-hl{font-size:.8rem;font-weight:700;margin-bottom:4px;}
.slide-body{font-size:.72rem;color:var(--med);line-height:1.5;}
.tag-pill{display:inline-block;font-size:.65rem;background:var(--surface2);border:1px solid var(--border);
  border-radius:20px;padding:2px 8px;color:var(--med);margin:2px;}
.btn{background:var(--surface2);border:1px solid var(--border);border-radius:6px;color:var(--med);
  padding:6px 14px;cursor:pointer;font-size:.75rem;font-family:inherit;}
.btn:hover{background:var(--surface3);color:var(--text);}
.btn-gem{background:linear-gradient(135deg,#1e1b4b88,#2e106588);border-color:#6366f1;color:#a5b4fc;font-weight:600;}
.btn-sm{padding:4px 10px;font-size:.7rem;}
.btn:disabled{opacity:.4;cursor:not-allowed;}
input{background:var(--surface2);border:1px solid var(--border);border-radius:6px;color:var(--text);
  padding:8px 10px;font-size:.78rem;font-family:inherit;width:100%;}
.script-out{background:var(--surface2);border:1px solid var(--border);border-radius:8px;padding:14px;
  white-space:pre-wrap;font-size:.78rem;line-height:1.7;color:var(--med);margin-top:10px;display:none;}
.loading{color:var(--amber);font-size:.75rem;margin-left:8px;display:none;}
details>summary{list-style:none;cursor:pointer;font-size:.78rem;font-weight:600;color:var(--med);
  padding:8px 0;border-top:1px solid var(--border);margin-top:8px;display:flex;align-items:center;gap:6px;}
details>summary::-webkit-details-marker{display:none;}
details[open]>summary{color:var(--text);}
.section-lbl{font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:var(--dim);margin:8px 0 4px;}
.beats-list{list-style:none;padding:0;margin:0;}
.beats-list li{font-size:.78rem;color:var(--med);padding:3px 0 3px 10px;border-left:2px solid var(--border);margin-bottom:4px;line-height:1.5;}
.footer{text-align:center;font-size:.68rem;color:var(--dim);padding-top:20px;border-top:1px solid var(--border);margin-top:20px;}
@media(max-width:650px){.slides-wrap,.grid-3{grid-template-columns:1fr;}}
</style>
</head>
<body>
<div class="topbar">
  <span class="logo">Lumio</span>
  <span style="font-size:.85rem;font-weight:600;">""" + title + """</span>
  <span style="font-size:.7rem;color:var(--dim);margin-left:auto;">""" + now + """</span>
</div>
<div class="api-bar">
  <label>Gemini API Key (para gerar roteiros):</label>
  <input type="password" id="gkey" placeholder="AIza..." style="max-width:260px;">
  <button class="btn btn-sm" onclick="var i=document.getElementById('gkey');i.type=i.type==='password'?'text':'password'">Ver</button>
  <span id="gst" style="font-size:.7rem;color:var(--dim);">insira a chave</span>
  <button class="btn btn-sm btn-gem" onclick="var k=document.getElementById('gkey').value.trim();if(!k)return;localStorage.setItem('igk',k);var s=document.getElementById('gst');s.textContent='salva ✓';s.style.color='var(--green)'">Salvar</button>
</div>
<div class="main" id="root"></div>
<script>
var D=""" + data_safe + """;
var CTX=""" + ctx_js + """;
(function(){
  var k=""" + gkey_js + """;
  var saved=localStorage.getItem('igk');
  var val=saved||k;
  if(val){document.getElementById('gkey').value=val;var s=document.getElementById('gst');s.textContent='salva \u2713';s.style.color='var(--green)';}
  if(!saved&&k)localStorage.setItem('igk',k);
})();
function esc(s){var d=document.createElement('div');d.textContent=s||'';return d.innerHTML;}
function gkey(){return document.getElementById('gkey').value.trim()||localStorage.getItem('igk')||'';}
async function callGemini(p){
  var k=gkey();if(!k)throw new Error('Insira a Gemini API Key na barra acima e clique Salvar.');
  var r=await fetch('https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key='+k,
    {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({contents:[{parts:[{text:p}]}]})});
  if(!r.ok)throw new Error('Gemini '+r.status+': '+(await r.text()).slice(0,200));
  var d=await r.json();return d.candidates[0].content.parts[0].text||'';
}
async function rot(idx){
  var idea=D.ideas[idx];
  var btn=document.getElementById('br'+idx),out=document.getElementById('or'+idx),ld=document.getElementById('lr'+idx);
  btn.disabled=true;ld.style.display='inline';
  var beats=(idea.reel&&idea.reel.script_beats?idea.reel.script_beats:[]).join('\\n');
  var slides=(idea.carousel&&idea.carousel.slides?idea.carousel.slides:[]).map(function(s,i){return 'Slide '+(i+1)+': '+(s.headline||'')+': '+(s.body||'');}).join('\\n');
  var p='Voce e um roteirista profissional de videos curtos para Instagram.\\nEscreva um ROTEIRO DE PRODUCAO completo para o Reel abaixo.\\n\\nIDEIA: '+idea.title+'\\nGancho: '+idea.hook+'\\nAngulo: '+(idea.angle||'')+'\\nScript Beats:\\n'+beats+'\\nCONTEXTO DO CRIADOR:\\n'+(CTX||'Criador de conteudo')+'\\n\\nFORMATO DO ROTEIRO:\\nDivida em blocos com timecodes. Cada bloco tem:\\n- **Locucao** (obrigatorio): exatamente o que o criador fala. Tom de voz entre parenteses quando importante.\\n- **Visual** (opcional, so quando agrega): b-roll, texto na tela, imagem. Nao coloque em todos os blocos.\\n- **Audio** (opcional, so quando muda o clima): musica, som ambiente, efeito sonoro.\\n\\nEXEMPLO:\\n**(0-3s — Gancho)**\\n- **Locucao:** (direto, olhando para a camera) \\'Voce trava antes de comecar qualquer coisa?\\'\\n- **Visual:** Pessoa paralisada na frente do computador.\\n- **Audio:** Trilha de tensao que para abruptamente.\\n\\n**(3-10s — Problema)**\\n- **Locucao:** \\'Isso tem nome. E provavelmente ninguem te contou.\\'\\n\\nREGRAS:\\n- Comece com DOR, CONTRADICAO ou REVELACAO — nunca com apresentacao\\n- Proibido: Ola, Hoje vou falar, Voce sabia que\\n- Visual e Audio: so quando realmente mudam a experiencia da cena\\n- Locucao: linguagem conversacional, como a pessoa fala na vida real\\n- Use parenteses para instrucoes de tom, nunca colchetes\\n- Inclua momento espelho, virada emocional e CTA natural\\n\\nRetorne APENAS o roteiro formatado. Sem introducao, sem explicacao depois.';
  try{out.textContent=await callGemini(p);out.style.display='block';}
  catch(e){out.textContent='Erro: '+e.message;out.style.display='block';}
  btn.disabled=false;ld.style.display='none';
}
(function(){
  var root=document.getElementById('root');
  var meta=D.meta||{};
  var pI='';
  if(meta.patterns_found&&meta.patterns_found.length)pI+='<div class="kpi-card"><div class="kpi-label">Padroes de Hook</div>'+meta.patterns_found.map(function(p){return '<div style="font-size:.75rem;color:var(--med);margin-bottom:3px;">• '+esc(p)+'</div>';}).join('')+'</div>';
  if(meta.dominant_themes&&meta.dominant_themes.length)pI+='<div class="kpi-card"><div class="kpi-label">Temas Dominantes</div>'+meta.dominant_themes.map(function(t){return '<span class="tag-pill">'+esc(t)+'</span>';}).join(' ')+'</div>';
  if(meta.avg_hook_formula)pI+='<div class="kpi-card"><div class="kpi-label">Formula de Hook</div><div style="font-size:.78rem;color:var(--med);font-style:italic;">"'+esc(meta.avg_hook_formula)+'"</div></div>';
  if(pI)root.innerHTML+='<div class="card"><div style="font-size:.85rem;font-weight:700;margin-bottom:12px;">Padroes Identificados</div><div class="grid-3">'+pI+'</div></div>';

  D.ideas.forEach(function(idea,idx){
    var reel=idea.reel||{};
    var car=idea.carousel||{};
    var beats=(reel.script_beats||[]).map(function(b){return '<li>'+esc(b)+'</li>';}).join('');
    var shots=(reel.shots||[]).map(function(s){return '<li>'+esc(s)+'</li>';}).join('');
    var ost=(reel.on_screen_text||[]).map(function(t){return '<span class="tag-pill">'+esc(t)+'</span>';}).join(' ');
    var dur=reel.duration_sec?reel.duration_sec+'s':(reel.duration||'60s');
    var sl=[];
    if(Array.isArray(car.slides)&&car.slides.length){
      sl=typeof car.slides[0]==='object'
        ?car.slides.map(function(s){return '<div class="slide-card"><div class="slide-num">Slide '+s.slide+'</div><div class="slide-hl">'+esc(s.headline||'')+'</div><div class="slide-body">'+esc(s.body||'')+'</div>'+(s.visual?'<div style="font-size:.65rem;color:var(--dim);margin-top:4px;">📷 '+esc(s.visual)+'</div>':'')+'</div>';})
        :car.slides.map(function(s,i){return '<div class="slide-card"><div class="slide-num">Slide '+(i+1)+'</div><div class="slide-body">'+esc(s)+'</div></div>';});
    } else if(Array.isArray(car.slides_outline)){
      sl=car.slides_outline.map(function(s,i){return '<div class="slide-card"><div class="slide-num">Slide '+(i+1)+'</div><div class="slide-body">'+esc(s)+'</div></div>';});
    }
    var reelDetails='<details><summary>🎬 Reel ('+dur+')</summary>'+
      (beats?'<div class="section-lbl">Script Beats</div><ul class="beats-list">'+beats+'</ul>':'')+
      (shots?'<div class="section-lbl">Cenas / Direcao</div><ul class="beats-list">'+shots+'</ul>':'')+
      (ost?'<div class="section-lbl">Texto na Tela</div><div style="padding:4px 0;">'+ost+'</div>':'')+
      (reel.cta?'<div style="margin-top:8px;font-size:.78rem;"><b>CTA:</b> '+esc(reel.cta)+'</div>':'')+
      '</details>';
    var carDetails=sl.length?'<details><summary>🖼 Carrossel ('+sl.length+' slides)</summary>'+
      (car.cover_text?'<div style="font-size:.78rem;margin-bottom:6px;"><b>Capa:</b> "'+esc(car.cover_text)+'"</div>':'')+
      '<div class="slides-wrap">'+sl.join('')+'</div>'+
      (car.caption?'<div style="font-size:.78rem;margin-top:8px;"><b>Legenda:</b> '+esc(car.caption)+'</div>':'')+
      (car.cta?'<div style="font-size:.78rem;margin-top:4px;"><b>CTA:</b> '+esc(car.cta)+'</div>':'')+
      '</details>':'';
    root.innerHTML+=
      '<div class="idea-card">'+
      '<div class="idea-header"><span class="idea-num">Ideia '+(idx+1)+'</span><span class="idea-title">'+esc(idea.title)+'</span></div>'+
      '<div class="idea-hook">'+esc(idea.hook)+'</div>'+
      (idea.angle?'<div style="font-size:.75rem;color:var(--med);margin-bottom:8px;"><b>Angulo:</b> '+esc(idea.angle)+'</div>':'')+
      (idea.target?'<div style="font-size:.72rem;color:var(--dim);margin-bottom:8px;">🎯 '+esc(idea.target)+'</div>':'')+
      reelDetails+carDetails+
      '<div style="margin-top:12px;display:flex;align-items:center;border-top:1px solid var(--border);padding-top:10px;">'+
      '<button class="btn btn-sm btn-gem" id="br'+idx+'" onclick="rot('+idx+')">📝 Gerar Roteiro Completo</button>'+
      '<span class="loading" id="lr'+idx+'">Gerando...</span></div>'+
      '<pre class="script-out" id="or'+idx+'"></pre></div>';
  });
  root.innerHTML+='<div class="footer">Lumio \u00b7 """ + now + """</div>';
})();
</script>
</body>
</html>""")


# ── Relatório HTML de Reels (com detalhes + strategy) ─────────────────────────
@app.post("/api/export/reels")
async def api_export_reels(request: Request):
    try:
        body        = await request.json()
        items       = body.get("items", [])
        gemini_key  = body.get("gemini_key", "") or os.environ.get("GEMINI_API_KEY", "")
        my_username = body.get("my_username", "")
        ctx         = body.get("prompt_context", "")

        if not items:
            raise HTTPException(400, "Nenhum reel enviado.")

        # Limpa surrogates e blob URLs de todos os campos
        def clean_val(v):
            if isinstance(v, str):
                if v.startswith("blob:"): return ""
                return v.encode("utf-16", "surrogatepass").decode("utf-16")
            if isinstance(v, dict): return {k2: clean_val(v2) for k2, v2 in v.items()}
            if isinstance(v, list): return [clean_val(i) for i in v]
            return v

        clean_items = [clean_val(x) for x in items]

        def safe_js(s):
            return (s.replace("&", "\\u0026")
                      .replace("<", "\\u003c")
                      .replace(">", "\\u003e")
                      .replace("\u2028", "\\u2028")
                      .replace("\u2029", "\\u2029"))

        now      = dt.datetime.now().strftime("%d/%m/%Y às %H:%M")
        user_tag = clean_items[0].get("user", "") if clean_items else ""
        # A chave NUNCA vai dentro do HTML: o arquivo vai no zip da semana e pode ser
        # repassado. Quem quiser usar os botões de IA do painel cola a chave na barra.
        gkey_js  = '""'
        ctx_js   = safe_js(json.dumps(ctx,          ensure_ascii=False))
        user_js  = safe_js(json.dumps(my_username,  ensure_ascii=False))
        items_js = safe_js(json.dumps(clean_items,  ensure_ascii=False, default=str))

        html  = _build_reels_html(clean_items, now, items_js, gkey_js, ctx_js, user_js)
        fname = f"lumio_reels_{user_tag}_{dt.datetime.now().strftime('%Y%m%d_%H%M')}.html"
        fpath = str(Path(DEFAULT_OUT_DIR) / fname)
        with open(fpath, "w", encoding="utf-8", errors="replace") as f:
            f.write(html)

        return FileResponse(fpath, filename=fname, media_type="text/html")

    except HTTPException:
        raise
    except Exception as e:
        import traceback
        print(f"[ERROR] api_export_reels: {e}\n{traceback.format_exc()}")
        raise HTTPException(500, f"Erro ao gerar relatório: {e}")


def _safe_js_json(s: str) -> str:
    """Escapa string para embutir com segurança dentro de <script>."""
    return (json.dumps(s, ensure_ascii=False)
            .replace("&",  "\\u0026")
            .replace("<",  "\\u003c")
            .replace(">",  "\\u003e")
            .replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))


def _build_reels_html(items, now, items_js, gkey_js, ctx_js, user_js):
    users = list(dict.fromkeys(x.get("user","") for x in items if x.get("user")))
    title = "Lumio · Reels — " + ", ".join("@"+u for u in users[:3])

    return ("""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>""" + title + """</title>
<link href="https://fonts.googleapis.com/css2?family=Syne:wght@600;700;800&family=DM+Sans:ital,wght@0,300;0,400;0,500;0,600;1,400&display=swap" rel="stylesheet">
<style>
:root{
  --bg:#05070E;--surface:#0B0F1A;--surface2:#111827;--surface3:#182035;
  --border:#1E2D45;--border-hi:#2A4060;
  --ig1:#F58529;--ig2:#DD2A7B;--ig3:#8134AF;
  --grad:linear-gradient(135deg,#F58529,#DD2A7B,#8134AF);
  --green:#00D97E;--amber:#F5A623;--red:#E53E3E;
  --text:#E2EAF4;--med:#8A9BB5;--dim:#3D5168;--r:10px;
}
*{box-sizing:border-box;margin:0;padding:0;}
body{background:var(--bg);color:var(--text);font-family:'DM Sans',sans-serif;font-size:13px;}
::-webkit-scrollbar{width:5px;height:5px;}
::-webkit-scrollbar-track{background:var(--surface);}
::-webkit-scrollbar-thumb{background:var(--border-hi);border-radius:3px;}

/* topbar */
.topbar{background:var(--surface);border-bottom:1px solid var(--border);
  padding:0 24px;height:54px;display:flex;align-items:center;gap:12px;
  position:sticky;top:0;z-index:100;}
.logo{font-family:'Syne',sans-serif;font-size:1.1rem;font-weight:800;
  background:var(--grad);-webkit-background-clip:text;-webkit-text-fill-color:transparent;}
.topbar-title{font-family:'Syne',sans-serif;font-size:.95rem;font-weight:700;color:var(--text);}

/* api bar */
.api-bar{background:var(--surface2);border-bottom:1px solid var(--border);
  padding:8px 24px;display:flex;align-items:center;gap:10px;flex-wrap:wrap;}
.api-bar label{font-size:.68rem;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:var(--dim);}

/* main */
.main{max-width:1100px;margin:0 auto;padding:24px 20px 60px;}

/* kpi summary */
.kpi-row{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px;margin-bottom:24px;}
.kpi-card{background:var(--surface2);border:1px solid var(--border);border-radius:var(--r);padding:16px;
  position:relative;overflow:hidden;}
.kpi-card::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;background:var(--grad);}
.kpi-value{font-family:'Syne',sans-serif;font-size:1.5rem;font-weight:700;letter-spacing:-1px;}
.kpi-label{font-size:.6rem;font-weight:700;text-transform:uppercase;letter-spacing:1.5px;color:var(--dim);margin-top:4px;}

/* section header */
.section-header{font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:1.5px;
  color:var(--dim);padding-bottom:10px;border-bottom:1px solid var(--border);margin-bottom:16px;}

/* reel card — igual ao idea-card do sistema */
.reel-card{background:var(--surface2);border:1px solid var(--border);border-radius:var(--r);
  padding:16px;margin-bottom:12px;transition:border-color .2s;}
.reel-card:hover{border-color:var(--border-hi);}
.reel-title{font-family:'Syne',sans-serif;font-size:.92rem;font-weight:700;
  display:flex;align-items:center;gap:8px;margin-bottom:8px;}
.reel-tag{font-size:.62rem;font-weight:700;background:var(--surface3);border:1px solid var(--border-hi);
  color:var(--med);padding:2px 8px;border-radius:20px;}
.hook-score-badge{font-size:.62rem;font-weight:700;padding:2px 8px;border-radius:20px;
  background:var(--surface3);border:1px solid var(--amber);color:var(--amber);}
.hook-text{background:var(--surface3);border-left:3px solid var(--ig2);border-radius:0 8px 8px 0;
  padding:8px 12px;font-style:italic;font-size:.82rem;color:var(--text);margin:8px 0;}
.hook-text strong{font-size:.62rem;opacity:.6;font-weight:700;letter-spacing:.05em;display:block;margin-bottom:3px;}
.reel-meta{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0;}
.reel-tag-sm{font-size:.65rem;padding:3px 8px;border-radius:20px;font-weight:600;
  background:var(--surface3);color:var(--med);border:1px solid var(--border);}
.metrics-row{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;}
.metric{background:var(--surface3);border:1px solid var(--border);border-radius:8px;
  padding:8px 14px;text-align:center;min-width:70px;}
.metric-val{font-family:'Syne',sans-serif;font-size:1.05rem;font-weight:700;}
.metric-lbl{font-size:.55rem;text-transform:uppercase;letter-spacing:1px;color:var(--dim);margin-top:2px;}
.caption-text{font-size:.78rem;color:var(--med);font-style:italic;margin-bottom:8px;
  padding:8px 12px;background:var(--surface3);border-radius:6px;line-height:1.5;}

/* accordion igual ao sistema */
.idea-section{margin-top:10px;}
.idea-section-title{font-size:.65rem;font-weight:700;letter-spacing:1.5px;text-transform:uppercase;
  color:var(--dim);margin-bottom:6px;display:flex;align-items:center;cursor:pointer;user-select:none;padding:6px 0;}
.idea-section-title:hover{color:var(--med);}
.accordion-body{display:none;padding:6px 0;}
.accordion-body.open{display:block;}
.beats-list{padding-left:14px;}
.beats-list li{font-size:.8rem;color:var(--med);margin-bottom:4px;line-height:1.5;}
.tag-pill{display:inline-block;font-size:.65rem;background:var(--surface3);border:1px solid var(--border);
  border-radius:20px;padding:2px 8px;color:var(--med);margin:2px;}
.transcript-block{font-size:.75rem;color:var(--med);line-height:1.7;padding:10px;
  background:var(--surface3);border-radius:6px;white-space:pre-wrap;max-height:280px;overflow-y:auto;}

/* grid 2 col igual ao sistema */
.grid-2{display:grid;grid-template-columns:1fr 1fr;gap:12px;}

/* slides */
.slides-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(175px,1fr));gap:8px;margin-top:8px;}
.slide-card{background:var(--surface3);border:1px solid var(--border);border-radius:8px;padding:10px;}
.slide-num{font-size:.55rem;text-transform:uppercase;letter-spacing:1px;color:var(--dim);margin-bottom:3px;}
.slide-hl{font-size:.78rem;font-weight:700;margin-bottom:3px;}
.slide-body{font-size:.7rem;color:var(--med);line-height:1.4;}
.slide-visual{font-size:.65rem;color:var(--dim);margin-top:3px;}

/* buttons */
.btn{background:var(--surface3);border:1px solid var(--border);border-radius:6px;
  color:var(--med);padding:5px 12px;cursor:pointer;font-size:.75rem;font-family:inherit;transition:all .15s;}
.btn:hover{background:var(--border);color:var(--text);}
.btn-gem{background:linear-gradient(135deg,#1e1b4b88,#2e106588);border-color:#6366f1;
  color:#a5b4fc;font-weight:700;}
.btn-gem:hover{opacity:.85;}
.btn-sm{padding:3px 10px;font-size:.7rem;}
.btn:disabled{opacity:.35;cursor:not-allowed;}
input,textarea{background:var(--surface3);border:1px solid var(--border);border-radius:6px;
  color:var(--text);padding:8px 10px;font-size:.78rem;font-family:'DM Sans',sans-serif;width:100%;}
textarea{resize:vertical;}
.loading{color:var(--amber);font-size:.75rem;margin-left:8px;display:none;}
.script-out{background:var(--surface3);border:1px solid var(--border);border-radius:8px;padding:14px;
  white-space:pre-wrap;font-size:.78rem;line-height:1.8;color:var(--med);margin-top:10px;display:none;}

/* strategy section */
.strategy-wrap{background:var(--surface);border:1px solid var(--border);
  border-radius:var(--r);padding:20px;margin-top:24px;}
.strategy-wrap h2{font-family:'Syne',sans-serif;font-size:.95rem;font-weight:700;
  margin-bottom:14px;display:flex;align-items:center;gap:8px;}
.idea-card{background:var(--surface2);border:1px solid var(--border);border-radius:var(--r);
  padding:16px;margin-bottom:12px;transition:border-color .2s;}
.idea-card:hover{border-color:var(--border-hi);}
.idea-title{font-family:'Syne',sans-serif;font-size:.92rem;font-weight:700;
  display:flex;align-items:center;gap:8px;margin-bottom:8px;}
.idea-num{font-size:.62rem;font-weight:700;background:var(--surface3);border:1px solid var(--border-hi);
  color:var(--med);padding:2px 7px;border-radius:20px;}
.idea-meta{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0;}
.idea-tag{font-size:.65rem;padding:3px 8px;border-radius:20px;font-weight:600;
  background:var(--surface3);color:var(--med);border:1px solid var(--border);}

/* footer */
.footer{text-align:center;font-size:.65rem;color:var(--dim);
  padding-top:20px;border-top:1px solid var(--border);margin-top:24px;}

@media(max-width:700px){.grid-2,.slides-grid,.kpi-row{grid-template-columns:1fr;}.metrics-row{flex-direction:column;}}
</style>
</head>
<body>
<div class="topbar">
  <span class="logo">Lumio</span>
  <span class="topbar-title">""" + title.replace("Lumio · ","") + """</span>
  <span style="font-size:.7rem;color:var(--dim);margin-left:auto;">""" + now + """</span>
</div>
<div class="api-bar">
  <label>Gemini API Key:</label>
  <input type="password" id="gkey" placeholder="AIza..." style="max-width:260px;">
  <button class="btn btn-sm" onclick="var i=document.getElementById('gkey');i.type=i.type==='password'?'text':'password'">Ver</button>
  <span id="gst" style="font-size:.7rem;color:var(--dim);"></span>
  <button class="btn btn-sm btn-gem" onclick="var k=document.getElementById('gkey').value.trim();if(!k)return;localStorage.setItem('lgk',k);document.getElementById('gst').textContent='salva \u2713';document.getElementById('gst').style.color='var(--green)'">Salvar</button>
</div>
<div class="main" id="root"></div>

<script>
var ITEMS=""" + items_js + """;
var CTX=""" + ctx_js + """;
var USR=""" + user_js + """;

// Init key
(function(){
  var k=""" + gkey_js + """;
  var saved=localStorage.getItem('lgk');
  var val=k||saved;
  if(val){
    document.getElementById('gkey').value=val;
    document.getElementById('gst').textContent='salva \u2713';
    document.getElementById('gst').style.color='var(--green)';
    if(k&&!saved)localStorage.setItem('lgk',k);
  }
})();

function esc(s){var d=document.createElement('div');d.textContent=s||'';return d.innerHTML;}
function gkey(){return document.getElementById('gkey').value.trim()||localStorage.getItem('lgk')||'';}
function fmtN(n){if(!n)return'0';n=parseInt(n)||0;if(n>=1000000)return(n/1000000).toFixed(1)+'M';if(n>=1000)return(n/1000).toFixed(1)+'k';return n.toLocaleString('pt-BR');}

async function callGemini(p){
  var k=gkey();
  if(!k){alert('Insira a Gemini API Key na barra acima e clique Salvar.');throw new Error('Sem chave');}
  var r=await fetch('https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key='+k,
    {method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({contents:[{parts:[{text:p}]}]})});
  if(!r.ok){var t=await r.text();throw new Error('Gemini '+r.status+': '+t.slice(0,200));}
  var d=await r.json();
  return d.candidates[0].content.parts[0].text||'';
}

function acc(el){
  var sec=el.closest('.idea-section');
  var body=sec.querySelector('.accordion-body');
  body.classList.toggle('open');
  el.querySelector('.acc-arrow').textContent=body.classList.contains('open')?'\u25b4':'\u25be';
}

function renderAll(){
  var root=document.getElementById('root');
  root.innerHTML='';

  // KPIs
  var totalV=ITEMS.reduce(function(s,x){return s+(parseInt(x.views)||0);},0);
  var avgV=ITEMS.length?Math.round(totalV/ITEMS.length):0;
  var avgE=ITEMS.length?(ITEMS.reduce(function(s,x){return s+((parseFloat(x.eng_rate)||0)*100);},0)/ITEMS.length).toFixed(2):'0';
  var hs=ITEMS.filter(function(x){return x.hook_score!=null;});
  var avgH=hs.length?(hs.reduce(function(s,x){return s+(parseFloat(x.hook_score)||0);},0)/hs.length).toFixed(1):'—';

  root.innerHTML+='<div class="kpi-row">'+
    '<div class="kpi-card"><div class="kpi-value">'+ITEMS.length+'</div><div class="kpi-label">Reels</div></div>'+
    '<div class="kpi-card"><div class="kpi-value" style="color:var(--cyan)">'+fmtN(avgV)+'</div><div class="kpi-label">Avg Views</div></div>'+
    '<div class="kpi-card"><div class="kpi-value" style="color:var(--green)">'+avgE+'%</div><div class="kpi-label">Avg Eng Rate</div></div>'+
    '<div class="kpi-card"><div class="kpi-value" style="color:var(--amber)">'+avgH+'/10</div><div class="kpi-label">Hook Score Médio</div></div>'+
  '</div>';

  // Section label
  root.innerHTML+='<div class="section-header">'+ITEMS.length+' Reels Analisados</div>';

  // Reel cards
  ITEMS.forEach(function(x,idx){
    var eng=((parseFloat(x.eng_rate)||0)*100).toFixed(2);
    var score=x.hook_score!=null?parseFloat(x.hook_score):null;
    var scoreColor=score!=null?(score>=8?'var(--green)':score>=6?'var(--amber)':'var(--red)'):'var(--dim)';
    var ha=x.hook_analysis||'';
    var transcript=x.transcript||'';
    var caption=(x.caption||'').trim();

    var html='<div class="reel-card">'+
      // Header
      '<div class="reel-title">'+
      '<span class="reel-tag">@'+esc(x.user||'')+'</span>'+
      (score!=null?'<span class="hook-score-badge" style="border-color:'+scoreColor+';color:'+scoreColor+'">'+score+'/10 &#x1F525;</span>':'')+
      '<span style="font-size:.7rem;color:var(--dim);margin-left:auto;">'+esc((x.date||x.scraped_at||'').slice(0,10))+'</span>'+
      '</div>'+
      // Metrics
      '<div class="metrics-row">'+
      '<div class="metric"><div class="metric-val">'+fmtN(x.views)+'</div><div class="metric-lbl">Views</div></div>'+
      '<div class="metric"><div class="metric-val">'+fmtN(x.likes)+'</div><div class="metric-lbl">Likes</div></div>'+
      '<div class="metric"><div class="metric-val">'+fmtN(x.comments)+'</div><div class="metric-lbl">Coment.</div></div>'+
      '<div class="metric"><div class="metric-val" style="color:var(--green)">'+eng+'%</div><div class="metric-lbl">Eng Rate</div></div>'+
      '</div>'+
      // Caption
      (caption?'<div class="caption-text">"'+esc(caption.slice(0,150))+(caption.length>150?'...':'')+'"</div>':'')+
      (x.url?'<a href="'+esc(x.url)+'" target="_blank" style="font-size:.72rem;color:var(--ig3);text-decoration:none;display:block;margin-bottom:10px;">Ver reel no Instagram \u2197</a>':'')+
      // Hook Analysis accordion
      (ha?'<div class="idea-section"><div class="idea-section-title" onclick="acc(this)">&#x1F3AF; Hook Analysis<span class="acc-arrow" style="margin-left:auto;color:var(--dim)">\u25be</span></div><div class="accordion-body"><div class="transcript-block">'+esc(ha)+'</div></div></div>':'')+
      // Transcrição accordion
      (transcript?'<div class="idea-section"><div class="idea-section-title" onclick="acc(this)">&#x1F4DD; Transcrição<span class="acc-arrow" style="margin-left:auto;color:var(--dim)">\u25be</span></div><div class="accordion-body"><div class="transcript-block">'+esc(transcript)+'</div></div></div>':'')+
      // Action
      '<div style="margin-top:12px;padding-top:10px;border-top:1px solid var(--border);display:flex;gap:8px;align-items:center;">'+
      '<button class="btn btn-sm btn-gem" id="br'+idx+'" onclick="gerarIdeia('+idx+')">✨ Gerar Ideia a Partir Deste Reel</button>'+
      '<span class="loading" id="lr'+idx+'">Gerando...</span></div>'+
      '<div id="ir'+idx+'" style="margin-top:10px;"></div>'+
      '</div>';

    root.innerHTML+=html;
  });

  // Strategy section
  root.innerHTML+='<div class="strategy-wrap" id="sw">'+
    '<h2><span style="background:var(--grad);-webkit-background-clip:text;-webkit-text-fill-color:transparent;">✨</span> Gerar Strategy com base nestes Reels</h2>'+
    '<div class="grid-2" style="margin-bottom:12px;">'+
    '<div><label style="font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:var(--dim);display:block;margin-bottom:6px;">Meu @ (para quem gerar)</label>'+
    '<input id="s-user" placeholder="@seuusuario" value="'+esc(USR)+'"></div>'+
    '<div><label style="font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:var(--dim);display:block;margin-bottom:6px;">Nº de Ideias</label>'+
    '<input id="s-n" type="number" value="5" min="1" max="20"></div>'+
    '</div>'+
    '<div style="margin-bottom:14px;"><label style="font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:var(--dim);display:block;margin-bottom:6px;">Contexto / Especialidade</label>'+
    '<textarea id="s-ctx" rows="3" placeholder="Descreva o nicho, público e restrições...">'+esc(CTX)+'</textarea></div>'+
    '<div style="display:flex;gap:10px;align-items:center;">'+
    '<button class="btn btn-gem" onclick="gerarStrategy()">✨ Gerar Ideias de Conteúdo</button>'+
    '<span class="loading" id="s-load">Gerando com Gemini...</span></div>'+
    '<div id="s-ideas" style="margin-top:16px;"></div>'+
    '</div>';

  root.innerHTML+='<div class="footer">Lumio · """ + now + """</div>';
}

// Gera ideia a partir de 1 reel
async function gerarIdeia(idx){
  var x=ITEMS[idx];
  var btn=document.getElementById('br'+idx),ld=document.getElementById('lr'+idx),out=document.getElementById('ir'+idx);
  btn.disabled=true;ld.style.display='inline';
  var user=document.getElementById('s-user').value||USR;
  var ctx=document.getElementById('s-ctx').value||CTX;
  var p='Estrategista senior Instagram. Analise este reel e crie UMA ideia adaptada para @'+user+'.\\n'+
    'Views: '+x.views+' | Eng: '+((parseFloat(x.eng_rate)||0)*100).toFixed(2)+'%\\n'+
    'Caption: '+(x.caption||'').slice(0,200)+'\\n'+
    'Hook Analysis: '+(x.hook_analysis||'').slice(0,400)+'\\n'+
    'Contexto: '+(ctx||'Criador')+'\\n\\n'+
    'Retorne APENAS JSON sem markdown:\\n'+
    '{"title":"","hook":"","angle":"","target":"",'+
    '"reel":{"duration_sec":60,"script_beats":[],"shots":[],"on_screen_text":[],"cta":""},'+
    '"carousel":{"cover_text":"","slides":[{"slide":1,"headline":"","body":"","visual":""}],"caption":"","cta":""}}';
  try{
    var text=await callGemini(p);
    text=text.replace(/```json|\\n```|```/g,'').trim();
    var s=text.indexOf('{'),e=text.lastIndexOf('}');
    var idea=null;if(s>=0&&e>=0)try{idea=JSON.parse(text.slice(s,e+1));}catch(er){}
    out.innerHTML=idea?buildIdeaCard(idea,'i'+idx):'<pre style="color:var(--med);font-size:.75rem;white-space:pre-wrap;">'+esc(text)+'</pre>';
  }catch(er){out.innerHTML='<div style="color:var(--red);font-size:.75rem;padding:8px;">Erro: '+esc(er.message)+'</div>';}
  btn.disabled=false;ld.style.display='none';
}

// Gera strategy com todos os reels
async function gerarStrategy(){
  var btn=document.querySelector('#sw .btn-gem'),ld=document.getElementById('s-load'),out=document.getElementById('s-ideas');
  var user=document.getElementById('s-user').value.trim();
  var n=parseInt(document.getElementById('s-n').value)||5;
  var ctx=document.getElementById('s-ctx').value.trim();
  btn.disabled=true;ld.style.display='inline';out.innerHTML='';
  var shortN=Math.floor(n/2),longN=n-shortN;
  var summary=ITEMS.slice(0,20).map(function(x){
    return '@'+x.user+' | '+x.views+' views | '+(x.caption||'').slice(0,120)+'\\nHook: '+(x.hook_analysis||'').slice(0,200);
  }).join('\\n---\\n');
  var p='Estrategista senior Instagram. Gere '+n+' ideias para @'+user+'.\\n'+
    'CONTEXTO: '+(ctx||'Criador')+'\\n\\nREELS BASE:\\n'+summary+'\\n\\n'+
    'REGRAS:\\n- '+shortN+' ideias CURTAS (30-60s) + '+longN+' ideias LONGAS (90-180s)\\n'+
    '- Titulos variados: perguntas, revelacoes, dados, comandos. PROIBIDO mesmo padrao em todos.\\n'+
    '- Retorne APENAS JSON sem markdown:\\n'+
    '{"ideas":[{"title":"","hook":"","angle":"","target":"",'+
    '"reel":{"duration_sec":60,"script_beats":[],"shots":[],"on_screen_text":[],"cta":""},'+
    '"carousel":{"cover_text":"","slides":[{"slide":1,"headline":"","body":"","visual":""}],"caption":"","cta":""}}]}';
  try{
    var text=await callGemini(p);
    text=text.replace(/```json|\\n```|```/g,'').trim();
    var s=text.indexOf('{'),e=text.lastIndexOf('}');
    var d=null;if(s>=0&&e>=0)try{d=JSON.parse(text.slice(s,e+1));}catch(er){}
    if(d&&d.ideas){
      out.innerHTML='<div class="section-header" style="margin-top:8px;">'+d.ideas.length+' Ideias Geradas</div>';
      d.ideas.forEach(function(idea,i){out.innerHTML+=buildIdeaCard(idea,'s'+i);});
    } else {
      out.innerHTML='<pre style="color:var(--med);font-size:.75rem;white-space:pre-wrap;">'+esc(text)+'</pre>';
    }
  }catch(er){out.innerHTML='<div style="color:var(--red);font-size:.75rem;padding:8px;">Erro: '+esc(er.message)+'</div>';}
  btn.disabled=false;ld.style.display='none';
}

// Constrói card de ideia igual ao sistema
function buildIdeaCard(idea,sfx){
  var reel=idea.reel||{};var car=idea.carousel||{};
  var beats=(reel.script_beats||[]).map(function(b){return '<li>'+esc(b)+'</li>';}).join('');
  var shots=(reel.shots||[]).map(function(s){return '<li>'+esc(s)+'</li>';}).join('');
  var ost=(reel.on_screen_text||[]).map(function(t){return '<span class="tag-pill">'+esc(t)+'</span>';}).join(' ');
  var dur=(reel.duration_sec||60)+'s';
  var slides=(car.slides||[]);
  var slideCount=slides.length||'?';
  var slidesHtml=slides.map(function(s){
    return '<div class="slide-card">'+
      '<div class="slide-num">Slide '+s.slide+'</div>'+
      '<div class="slide-hl">'+esc(s.headline||'')+'</div>'+
      '<div class="slide-body">'+esc(s.body||'')+'</div>'+
      (s.visual?'<div class="slide-visual">&#x1F4F7; '+esc(s.visual)+'</div>':'')+
      '</div>';
  }).join('');

  return '<div class="idea-card">'+
    '<div class="idea-title"><span class="idea-num">'+dur+'</span>'+esc(idea.title||'')+'</div>'+
    '<div class="hook-text"><strong>GANCHO</strong>"'+esc(idea.hook||'')+'"</div>'+
    '<div class="idea-meta">'+
    (idea.angle?'<span class="idea-tag">&#x1F4D0; '+esc(idea.angle)+'</span>':'')+
    (idea.target?'<span class="idea-tag">&#x1F3AF; '+esc(idea.target)+'</span>':'')+
    '</div>'+
    '<div class="grid-2">'+
    // Reel
    '<div class="idea-section">'+
    '<div class="idea-section-title" onclick="acc(this)">&#x1F3AC; Reel ('+dur+')<span class="acc-arrow" style="margin-left:auto;color:var(--dim)">\u25be</span></div>'+
    '<div class="accordion-body">'+
    (beats?'<div class="idea-section-title" style="cursor:default;">Script Beats</div><ul class="beats-list">'+beats+'</ul>':'')+
    (shots?'<div class="idea-section-title" style="cursor:default;margin-top:8px;">Cenas / Direção</div><ul class="beats-list">'+shots+'</ul>':'')+
    (ost?'<div class="idea-section-title" style="cursor:default;margin-top:8px;">Texto na Tela</div><div style="margin-top:4px;">'+ost+'</div>':'')+
    (reel.cta?'<div style="font-size:.78rem;margin-top:8px;"><strong>CTA:</strong> '+esc(reel.cta)+'</div>':'')+
    '</div></div>'+
    // Carrossel
    '<div class="idea-section">'+
    '<div class="idea-section-title" onclick="acc(this)">&#x1F5BC; Carrossel ('+slideCount+' slides)<span class="acc-arrow" style="margin-left:auto;color:var(--dim)">\u25be</span></div>'+
    '<div class="accordion-body">'+
    (car.cover_text?'<div style="font-size:.78rem;margin-bottom:6px;"><strong>Capa:</strong> "'+esc(car.cover_text)+'"</div>':'')+
    (slidesHtml?'<div class="slides-grid">'+slidesHtml+'</div>':'')+
    (car.caption?'<div style="font-size:.75rem;margin-top:8px;color:var(--med);"><strong>Legenda:</strong> '+esc(car.caption)+'</div>':'')+
    (car.cta?'<div style="font-size:.75rem;margin-top:4px;color:var(--green);"><strong>CTA:</strong> '+esc(car.cta)+'</div>':'')+
    '</div></div>'+
    '</div>'+
    '<div style="margin-top:12px;padding-top:10px;border-top:1px solid var(--border);display:flex;gap:8px;align-items:center;">'+
    '<button class="btn btn-sm btn-gem" id="brot-'+sfx+'" onclick="gerarRoteiro(this,\\''+sfx+'\\')">&#128221; Gerar Roteiro Completo</button>'+
    '<span class="loading" id="lrot-'+sfx+'">Gerando...</span></div>'+
    '<pre class="script-out" id="orot-'+sfx+'"></pre>'+
    '</div>';
}

async function gerarRoteiro(btn,sfx){
  var card=btn.closest('.idea-card');
  var out=card.querySelector('.script-out');
  var ld=document.getElementById('lrot-'+sfx);
  var title=card.querySelector('.idea-title').textContent.trim();
  var hook=card.querySelector('.hook-text').textContent.replace('GANCHO','').trim();
  var beats=Array.from(card.querySelectorAll('.beats-list li')).map(function(l){return l.textContent;}).join('\\n');
  btn.disabled=true;ld.style.display='inline';
  var p='Roteirista profissional de reels Instagram.\\n'+
    'IDEIA: '+title+'\\nHook: '+hook+'\\nScript Beats:\\n'+beats+'\\n'+
    'CONTEXTO: '+(document.getElementById('s-ctx').value||CTX||'criador')+'\\n\\n'+
    'Escreva roteiro de PRODUCAO completo com timecodes. Cada bloco: '+
    'Locucao (obrigatorio), Visual e Audio (so quando mudam a experiencia da cena). '+
    'Linguagem conversacional. Sem colchetes.';
  try{out.textContent=await callGemini(p);out.style.display='block';}
  catch(er){out.textContent='Erro: '+er.message;out.style.display='block';}
  btn.disabled=false;ld.style.display='none';
}

try{ renderAll(); }
catch(e){ document.getElementById('root').innerHTML='<div style="color:#f87171;padding:20px;font-family:monospace;white-space:pre-wrap;">Erro: '+e.message+'\\n\\n'+e.stack+'</div>'; }
</script>
</body>
</html>""")


@app.get("/api/export/report")
async def api_export_report(users: str = "", title: str = "Relatório Lumio"):
    """Gera um HTML standalone com todos os dados embutidos — pode ser enviado offline."""

    user_list = [u.strip().lstrip("@") for u in users.split(",") if u.strip()] if users else []
    all_items = db_get_items(DEFAULT_DB_PATH, limit=5000)
    all_items_full = db_get_items_all(DEFAULT_DB_PATH, limit=5000)

    if user_list:
        items = [x for x in all_items if x.get("user") in user_list]
        items_all = [x for x in all_items_full if x.get("user") in user_list] if all_items_full else None
    else:
        items = all_items
        items_all = all_items_full if all_items_full else None

    if not items and not items_all and not user_list:
        raise HTTPException(404, "Nenhum dado disponível.")

    # Analytics global (usa items_all = TODOS os reels se disponível)
    analytics = calc_analytics(items, items_all=items_all)

    # Analytics por perfil
    target_users = user_list or list({x.get("user") for x in (items_all or items) if x.get("user")})
    per_user_analytics = {}
    per_user_growth    = {}
    for u in target_users:
        u_items = [x for x in all_items if x.get("user") == u]
        u_items_all = [x for x in all_items_full if x.get("user") == u] if all_items_full else None
        if u_items or u_items_all:
            ua = calc_analytics(u_items or u_items_all, items_all=u_items_all)
            per_user_analytics[u] = ua
        growth = profile_db_growth(u)
        if growth:
            per_user_growth[u] = growth

    snapshots = profile_db_latest(target_users)

    # Top reels por perfil (máx 3) — usa items_all pra pegar os maiores de TODOS
    top_reels = {}
    src = all_items_full if all_items_full else all_items
    for u in target_users:
        u_items = sorted([x for x in src if x.get("user") == u],
                         key=lambda x: x.get("views") or 0, reverse=True)[:3]
        top_reels[u] = u_items

    generated_at = dt.datetime.now().strftime("%d/%m/%Y às %H:%M")

    # Serializa tudo em JSON para embutir no HTML
    report_data = json.dumps({
        "title":            title,
        "generated_at":     generated_at,
        "users":            target_users,
        "analytics":        analytics,
        "per_user":         per_user_analytics,
        "per_user_growth":  per_user_growth,
        "snapshots":        snapshots,
        "top_reels":        top_reels,
    }, ensure_ascii=False, default=str)

    html = _build_report_html(title, generated_at, report_data)

    fname = f"relatorio_{'_'.join(target_users[:3])}_{dt.datetime.now().strftime('%Y%m%d_%H%M')}.html"
    path  = str(Path(DEFAULT_OUT_DIR) / fname)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)

    return FileResponse(path, filename=fname, media_type="text/html")



def _esc_dono(t) -> str:
    import html as _h
    return _h.escape(str(t or ""))


def _build_report_html(title: str, generated_at: str, report_data_json: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600;9..144,800;9..144,900&family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;0,6..72,600;1,6..72,400&family=Courier+Prime:wght@400;700&display=swap" rel="stylesheet">
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js"></script>
<style>
:root{{--papel:#EFE6CC;--papel-2:#F7F0DD;--papel-3:#E5D7B7;--tinta:#1B1B1B;--vinho:#8E1F1F;--ouro:#E0A017;--ouro-escuro:#7A5600;--tijolo:#C96024;--salvia:#6E8B6B;--petroleo:#2E6B7A;--erro:#B0442A;
--arco:linear-gradient(90deg,#E0A017,#F0BD47,#C96024,#B0442A,#6E8B6B,#2E6B7A);
--bg:#EFE6CC;--surface:#F7F0DD;--surface2:#EDE2C6;--surface3:#E5D7B7;--border:rgba(27,27,27,.14);--border-hi:rgba(27,27,27,.26);
--green:#4F6E4C;--amber:#7A5600;--red:#B0442A;--text:#1B1B1B;--med:rgba(27,27,27,.68);--dim:rgba(27,27,27,.5);
--grad:linear-gradient(135deg,#8E1F1F,#B0442A);--r:14px;
--f-titulo:'Fraunces',Georgia,serif;--f-leitura:'Newsreader',Georgia,serif;--f-dado:'Courier Prime','Courier New',monospace;}}
*{{box-sizing:border-box;margin:0;padding:0;}}
body{{background-color:var(--papel);color:var(--text);font-family:var(--f-leitura);font-size:15px;line-height:1.5;
background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3'/><feColorMatrix type='saturate' values='0'/></filter><rect width='160' height='160' filter='url(%23n)' opacity='.07'/></svg>");}}
.app{{display:flex;flex-direction:column;min-height:100vh;}}
.topbar{{background:var(--tinta);color:#EFE6CC;padding:0 28px;height:62px;display:flex;align-items:center;gap:14px;position:sticky;top:0;z-index:100;}}
.topbar::after{{content:"";position:absolute;left:0;right:0;bottom:0;height:4px;background:var(--arco);}}
.logo{{font-family:var(--f-titulo);font-size:1.4rem;font-weight:800;letter-spacing:-.5px;color:#EFE6CC;}}
.logo em{{font-style:normal;color:var(--ouro);}}
.tb-title{{font-family:var(--f-dado);font-size:.72rem;letter-spacing:.18em;text-transform:uppercase;color:rgba(239,230,204,.65);}}
.tb-date{{font-family:var(--f-dado);font-size:.74rem;color:rgba(239,230,204,.55);margin-left:auto;}}
.main{{flex:1;padding:24px 28px 48px;max-width:1400px;margin:0 auto;width:100%;}}
.card{{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:18px 20px;}}
.card-title{{font-family:var(--f-titulo);font-size:1.08rem;font-weight:800;letter-spacing:-.2px;color:var(--text);display:flex;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap;}}
.card-title svg,.kpi-icon svg{{width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0;}}
.card-title svg{{color:var(--vinho);}}
.ct-badge{{font-family:var(--f-dado);font-size:.62rem;letter-spacing:.12em;text-transform:uppercase;background:var(--surface2);border:1px solid var(--border);border-radius:6px;padding:2px 8px;color:var(--med);font-weight:400;}}
.kpi-grid{{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin-bottom:16px;}}
.kpi-card{{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:16px;position:relative;overflow:hidden;}}
.kpi-card::before{{content:'';position:absolute;top:0;left:0;right:0;height:3px;background:var(--arco);}}
.kpi-icon{{color:var(--vinho);margin-bottom:8px;}}
.kpi-label{{font-family:var(--f-dado);font-size:.64rem;text-transform:uppercase;letter-spacing:.14em;color:var(--dim);margin-bottom:4px;}}
.kpi-value{{font-family:var(--f-titulo);font-size:1.7rem;font-weight:900;letter-spacing:-.8px;line-height:1.1;}}
.kpi-sub{{font-size:.82rem;color:var(--med);margin-top:4px;}}
.grid-2{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px;}}
.chart-wrap{{position:relative;height:230px;}}
.chart-sm{{height:170px;}}
.chart-xs{{height:140px;}}
.filter-bar{{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:12px 16px;margin-bottom:16px;display:flex;align-items:center;gap:10px;flex-wrap:wrap;}}
.btn{{background:transparent;border:1px solid var(--border-hi);border-radius:8px;color:var(--text);padding:5px 12px;cursor:pointer;font-size:.85rem;font-family:var(--f-leitura);}}
.btn:hover{{background:var(--surface2);}}
.btn.active{{background:var(--vinho);color:#fff;border-color:var(--vinho);}}
select{{background:var(--papel-2);border:1px solid var(--border-hi);border-radius:8px;color:var(--text);padding:5px 8px;font-size:.85rem;font-family:var(--f-leitura);}}
.tag-pill{{font-family:var(--f-dado);font-size:.74rem;background:var(--surface2);border:1px solid var(--border);border-radius:14px;padding:3px 10px;color:var(--med);display:inline-flex;align-items:center;gap:4px;}}
.section-label{{font-family:var(--f-dado);font-size:.66rem;text-transform:uppercase;letter-spacing:.16em;color:var(--dim);margin-bottom:8px;}}
table{{width:100%;border-collapse:collapse;font-size:.88rem;}}
thead{{position:sticky;top:0;background:var(--surface2);}}
th{{padding:8px 10px;text-align:left;font-family:var(--f-dado);font-size:.64rem;text-transform:uppercase;letter-spacing:.12em;color:var(--dim);font-weight:400;border-bottom:1px solid var(--border);}}
th:not(:first-child){{text-align:right;}}
td{{padding:7px 10px;border-bottom:1px solid var(--border);}}
td:not(:first-child){{text-align:right;}}
tr.today{{background:rgba(142,31,31,.06);}}
tr:last-child td{{border-bottom:none;}}
.tbl-wrap{{overflow-x:auto;max-height:340px;overflow-y:auto;border:1px solid var(--border);border-radius:10px;background:var(--papel-2);}}
.profile-card{{border-top:4px solid;border-radius:var(--r);padding:16px;background:var(--surface);border:1px solid var(--border);}}
.summary-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:10px;}}
.summary-card{{background:var(--surface2);border:1px solid var(--border);border-radius:10px;padding:10px 12px;}}
.green{{color:var(--green);}} .red{{color:var(--red);}} .dim{{color:var(--dim);}} .amber{{color:var(--amber);}}
.today-pill{{font-family:var(--f-dado);font-size:.6rem;letter-spacing:.1em;background:rgba(142,31,31,.1);color:var(--vinho);border:1px solid rgba(142,31,31,.25);border-radius:6px;padding:1px 6px;margin-left:6px;}}
.rodape{{font-family:var(--f-dado);font-size:.72rem;color:var(--dim);text-align:center;padding:24px 0 8px;letter-spacing:.06em;}}
::-webkit-scrollbar{{width:6px;height:6px;}}
::-webkit-scrollbar-track{{background:var(--surface);}}
::-webkit-scrollbar-thumb{{background:var(--border-hi);border-radius:3px;}}
@media(max-width:900px){{.kpi-grid{{grid-template-columns:repeat(2,1fr);}}.grid-2{{grid-template-columns:1fr;}}.main{{padding:16px;}}}}
@media(prefers-reduced-motion:reduce){{*{{transition:none!important;animation:none!important;}}}}
</style>
</head>
<body>
<div class="app">
<div class="topbar">
  <span class="logo">Lumio<em>.</em></span>
  <span class="tb-title">Números dos reels · {_esc_dono(_dono.get("estudio"))}</span>
  <span class="tb-date" id="tb-date"></span>
</div>
<div class="main" id="root"></div>
<div class="rodape">Lumio · feito para @{_esc_dono(_dono.arroba())}</div>
</div>

<script>
const D = {report_data_json};
const COR_FIXA = {json.dumps(_dono.cores(), ensure_ascii=False)};
const COR_EXTRA = ["#64381F","#6E8B6B","#E0A017","#B0442A","#7A5600"];
function cor(u,i){{ return COR_FIXA[u] || COR_EXTRA[i % COR_EXTRA.length]; }}
const IC = {{
  reel:'<svg viewBox="0 0 24 24"><rect x="6" y="2" width="12" height="20" rx="2"/><path d="M10.5 9.5v5l4-2.5z"/></svg>',
  olho:'<svg viewBox="0 0 24 24"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
  coracao:'<svg viewBox="0 0 24 24"><path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8z"/></svg>',
  balao:'<svg viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
  pulso:'<svg viewBox="0 0 24 24"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>',
  alvo:'<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/></svg>',
  barras:'<svg viewBox="0 0 24 24"><path d="M12 20V10M18 20V4M6 20v-6"/></svg>',
  linha:'<svg viewBox="0 0 24 24"><path d="M3 3v18h18"/><path d="M7 15l4-4 3 3 5-6"/></svg>',
  calendario:'<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="17" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>',
  pessoas:'<svg viewBox="0 0 24 24"><circle cx="9" cy="8" r="3.5"/><circle cx="17" cy="9" r="2.5"/><path d="M2.5 20c.6-3.6 3.3-6 6.5-6s5.9 2.4 6.5 6M15.5 14.5c2.6.2 4.6 2.2 5 5"/></svg>',
  hash:'<svg viewBox="0 0 24 24"><path d="M4 9h16M4 15h16M10 3L8 21M16 3l-2 18"/></svg>',
  ranking:'<svg viewBox="0 0 24 24"><path d="M8 21V11M12 21V3M16 21v-6"/></svg>',
}};
const DAYS = ["Seg","Ter","Qua","Qui","Sex","Sáb","Dom"];
const DAYS_FULL = ["Segunda","Terça","Quarta","Quinta","Sexta","Sábado","Domingo"];
const chartInst = {{}};

// ── Globals de estado ──
let selUsers     = [...D.users];
let folPeriod    = 30;
let cmpPeriod    = 30;
let cmpMode      = 'pct';

document.getElementById('tb-date').textContent = 'Gerado em ' + D.generated_at;

function fmtN(n){{
  if(n==null)return"—";
  if(Math.abs(n)>=1000000)return(n/1000000).toFixed(1)+"M";
  if(Math.abs(n)>=1000)return(n/1000).toFixed(1)+"k";
  return n.toLocaleString('pt-BR');
}}
function fmt(n){{return n==null?"—":(n>=0?"+":"")+fmtN(n);}}
function colcss(n){{return n==null?"":n>=0?"color:var(--green)":"color:var(--red)";}}
function el(id){{return document.getElementById(id);}}

function mkChart(id,type,data,opts={{}}){{
  const c=el(id); if(!c)return;
  if(chartInst[id])chartInst[id].destroy();
  Chart.defaults.color="#7A7466";
  Chart.defaults.font.family="'Newsreader',Georgia,serif";
  Chart.defaults.font.size=12;
  Chart.defaults.animation=false;
  chartInst[id]=new Chart(c,{{
    type,data,
    options:{{
      responsive:true,maintainAspectRatio:false,animation:false,
      plugins:{{legend:{{display:data.datasets?.length>1,labels:{{color:"#5F5C54",font:{{size:12}},boxWidth:10,boxHeight:10}}}}}},
      scales:{{
        x:{{grid:{{color:"rgba(27,27,27,0.08)"}},ticks:{{color:"#7A7466",maxTicksLimit:14}}}},
        y:{{grid:{{color:"rgba(27,27,27,0.08)"}},ticks:{{color:"#7A7466"}}}},
        ...(opts.scales||{{}})
      }},
      ...opts
    }}
  }});
}}

// ── Render principal ──
function render(){{
  const root = el('root');
  root.innerHTML = '';

  const isMulti = selUsers.length > 1;
  const usersWithItems = selUsers.filter(u => D.per_user[u]);
  const usersWithGrowth = selUsers.filter(u => (D.per_user_growth[u]||[]).length>0);

  // Calcula analytics combinado para usuários selecionados
  // Usa per_user se multi, analytics global se todos
  const totalItems = selUsers.reduce((s,u)=>(D.per_user[u]?.total_items||0)+s,0);
  const avgViews   = selUsers.length
    ? Math.round(selUsers.reduce((s,u)=>(D.per_user[u]?.avg_views||0)+s,0)/usersWithItems.length||0) : 0;
  const avgEng     = selUsers.length
    ? (selUsers.reduce((s,u)=>(D.per_user[u]?.avg_eng||0)+s,0)/usersWithItems.length||0).toFixed(2) : 0;
  const avgHook    = (() => {{
    const vals = selUsers.map(u=>D.per_user[u]?.avg_hook_score).filter(v=>v!=null);
    return vals.length ? (vals.reduce((s,v)=>s+v,0)/vals.length).toFixed(1) : null;
  }})();

  // ── Filtro de @ ──
  let filterHtml = `<div class="filter-bar">
    <span class="section-label" style="margin:0">Perfis</span>
    <div style="display:flex;gap:6px;flex-wrap:wrap;">`;
  D.users.forEach((u,i) => {{
    const on = selUsers.includes(u);
    const col = cor(u,i);
    filterHtml += `<span class="tag-pill" onclick="toggleUser('${{u}}')" style="cursor:pointer;border-color:${{on?col+'66':'var(--border)'}};color:${{on?col:'var(--med)'}};background:${{on?col+'11':'var(--surface2)'}}">@${{u}}</span>`;
  }});
  filterHtml += `</div>
    <button class="btn" onclick="selUsers=[...D.users];render();" style="margin-left:auto;">Todos</button>
  </div>`;
  root.innerHTML += filterHtml;

  // ── KPIs ──
  let kpiHtml = `<div class="kpi-grid" style="margin-bottom:14px;">`;
  const kpis = [
    [IC.reel,'Reels analisados',fmtN(totalItems),''],
    [IC.olho,'Visualizações médias',fmtN(avgViews),'por reel'],
    [IC.coracao,'Curtidas médias',fmtN(selUsers.reduce((s,u)=>(D.per_user[u]?.avg_likes||0)+s,0)/Math.max(usersWithItems.length,1)|0),'por reel'],
    [IC.balao,'Comentários médios',fmtN(selUsers.reduce((s,u)=>(D.per_user[u]?.avg_comments||0)+s,0)/Math.max(usersWithItems.length,1)|0),'por reel'],
    [IC.pulso,'Interação média',avgEng+'%','curtidas + comentários ÷ visualizações'],
    [IC.alvo,'Nota do gancho',avgHook??'—','de 10'],
  ];
  kpis.forEach(([icon,label,val,sub])=>{{
    kpiHtml+=`<div class="kpi-card"><div class="kpi-icon">${{icon}}</div><div class="kpi-label">${{label}}</div><div class="kpi-value">${{val}}</div>${{sub?`<div class="kpi-sub">${{sub}}</div>`:''}}  </div>`;
  }});
  kpiHtml += `</div>`;
  root.innerHTML += kpiHtml;

  // ── Cards por perfil (modo comparação) ──
  if(isMulti && usersWithItems.length){{
    let cHtml=`<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px;margin-bottom:14px;">`;
    selUsers.forEach((u,i)=>{{
      const p=D.per_user[u]||{{}};
      const s=D.snapshots?.[u];
      const col=cor(u,i);
      const growthFull=D.per_user_growth?.[u];
      const growth=growthFull?.length>30 ? growthFull.slice(-30) : growthFull;
      const latestFol=growth?.length ? growth[growth.length-1].followers : s?.followers;
      const gainedFol=growth?.length>1 ? (growth[growth.length-1].followers-growth[0].followers) : null;
      cHtml+=`<div class="profile-card" style="border-top-color:${{col}}">
        <div style="font-family:var(--f-dado);font-weight:700;color:${{col}};margin-bottom:10px;font-size:0.92rem;">@${{u}}</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:0.82rem;">
          <div><div class="kpi-label">Reels</div><div style="font-weight:700;">${{fmtN(p.total_items)}}</div></div>
          <div><div class="kpi-label">Visualiz. médias</div><div style="font-weight:700;">${{fmtN(p.avg_views)}}</div></div>
          <div><div class="kpi-label">Interação</div><div style="font-weight:700;color:${{col}}">${{(p.avg_eng||0).toFixed(2)}}%</div></div>
          <div><div class="kpi-label">Nota do gancho</div><div style="font-weight:700;">${{p.avg_hook_score??'—'}}</div></div>
          ${{latestFol!=null?`<div><div class="kpi-label">Seguidores</div><div style="font-weight:700;">${{fmtN(latestFol)}}</div></div>`:''}}
          ${{gainedFol!=null?`<div><div class="kpi-label">Ganho em 30 dias</div><div style="font-weight:700;${{colcss(gainedFol)}}">${{fmt(gainedFol)}}</div></div>`:''}}
        </div>
      </div>`;
    }});
    cHtml+=`</div>`;
    root.innerHTML+=cHtml;
  }}

  // ── Gráficos de performance ──
  if(isMulti && selUsers.length>1){{
    root.innerHTML+=`
    <div class="grid-2" style="margin-bottom:14px;">
      <div class="card"><div class="card-title" id="lbl-buckets">${{IC.barras}}Visualizações médias por perfil</div><div class="chart-wrap chart-sm"><canvas id="c-buckets"></canvas></div></div>
      <div class="card"><div class="card-title" id="lbl-weekday">${{IC.pulso}}Interação média por perfil</div><div class="chart-wrap chart-sm"><canvas id="c-weekday"></canvas></div></div>
    </div>
    <div class="grid-2" style="margin-bottom:14px;">
      <div class="card"><div class="card-title">${{IC.coracao}}Curtidas médias por perfil</div><div class="chart-wrap chart-sm"><canvas id="c-likes"></canvas></div></div>
      <div class="card"><div class="card-title">${{IC.balao}}Comentários médios por perfil</div><div class="chart-wrap chart-sm"><canvas id="c-comments"></canvas></div></div>
    </div>
    <div class="grid-2" style="margin-bottom:14px;">
      <div class="card"><div class="card-title">${{IC.alvo}}Nota do gancho por perfil</div><div class="chart-wrap chart-sm"><canvas id="c-hook"></canvas></div></div>
      <div class="card"><div class="card-title">${{IC.calendario}}Dia com mais interação, por perfil</div><div id="c-bestday"></div></div>
    </div>
    <div class="card" style="margin-bottom:14px;"><div class="card-title">${{IC.linha}}Visualizações ao longo do tempo <span class="ct-badge">pela data de publicação</span></div><div class="chart-wrap"><canvas id="c-timeline"></canvas></div></div>`;
  }} else {{
    root.innerHTML+=`
    <div class="grid-2" style="margin-bottom:14px;">
      <div class="card"><div class="card-title" id="lbl-buckets">${{IC.barras}}Quantos reels em cada faixa de visualizações</div><div class="chart-wrap chart-sm"><canvas id="c-buckets"></canvas></div></div>
      <div class="card"><div class="card-title" id="lbl-weekday">${{IC.calendario}}Interação por dia da semana</div><div class="chart-wrap chart-sm"><canvas id="c-weekday"></canvas></div></div>
    </div>
    <div class="card" style="margin-bottom:14px;"><div class="card-title">${{IC.linha}}Visualizações ao longo do tempo <span class="ct-badge">pela data de publicação</span></div><div class="chart-wrap"><canvas id="c-timeline"></canvas></div></div>`;
  }}

  // Render charts de performance
  setTimeout(()=>renderPerfCharts(isMulti), 0);

  // ── Crescimento de Seguidores ──
  if(usersWithGrowth.length){{
    const firstGrowthUser = usersWithGrowth[0];
    const selGrowthUser = usersWithGrowth.includes(selUsers[0]) ? selUsers[0] : firstGrowthUser;

    let folHtml = `
    <div class="card" style="margin-bottom:14px;" id="fol-card">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;flex-wrap:wrap;gap:8px;">
        <div class="card-title" style="margin:0;">${{IC.linha}}Histórico de seguidores</div>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
          <select id="fol-sel" onchange="folSelChange(this.value)">
            ${{usersWithGrowth.map(u=>`<option value="${{u}}"${{u===selGrowthUser?' selected':''}}>@${{u}}</option>`).join('')}}
          </select>
          <div style="display:flex;gap:3px;">
            ${{[7,14,30,0].map(d=>`<button class="btn${{d===folPeriod?' active':''}}" onclick="setFolPeriod(${{d}},this)">${{d||'Tudo'}}</button>`).join('')}}
          </div>
          <span class="ct-badge" id="fol-period-lbl"></span>
        </div>
      </div>
      <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px;">
        <div class="summary-card"><div class="kpi-label">Seguidores hoje</div><div class="kpi-value" style="font-size:1.3rem;" id="fol-kpi-cur">—</div></div>
        <div class="summary-card"><div class="kpi-label">Ganho no período</div><div class="kpi-value" style="font-size:1.3rem;" id="fol-kpi-gain">—</div></div>
        <div class="summary-card"><div class="kpi-label">Média por dia</div><div class="kpi-value" style="font-size:1.3rem;" id="fol-kpi-avg">—</div></div>
        <div class="summary-card"><div class="kpi-label">Posts</div><div class="kpi-value" style="font-size:1.3rem;" id="fol-kpi-media">—</div></div>
      </div>
      <div class="section-label">Total de seguidores</div>
      <div class="chart-wrap chart-sm" style="margin-bottom:12px;"><canvas id="c-fol-total"></canvas></div>
      <div class="section-label">Ganho por dia</div>
      <div class="chart-wrap chart-xs" style="margin-bottom:14px;"><canvas id="c-fol-gained"></canvas></div>
      <div class="section-label">Dia a dia</div>
      <div class="tbl-wrap"><table>
        <thead><tr>
          <th>Data</th><th>Novos seguidores</th><th>Total</th><th>Novos posts</th><th>Total de posts</th>
        </tr></thead>
        <tbody id="fol-tbody"></tbody>
      </table></div>
      <div class="summary-grid" id="fol-summary"></div>
    </div>`;
    root.innerHTML += folHtml;
    setTimeout(()=>renderFolSection(selGrowthUser), 0);

    // ── Comparação de crescimento (se multi) ──
    if(isMulti && usersWithGrowth.length>1){{
      root.innerHTML += `
      <div class="card" style="margin-bottom:14px;">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;flex-wrap:wrap;gap:8px;">
          <div class="card-title" style="margin:0;">${{IC.pessoas}}Crescimento comparado</div>
          <div style="display:flex;gap:3px;">
            ${{[7,14,30,0].map(d=>`<button class="btn${{d===cmpPeriod?' active':''}}" onclick="setCmpPer(${{d}},this)">${{d||'Tudo'}}</button>`).join('')}}

          </div>
        </div>
        <div id="cmp-kpis" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;margin-bottom:14px;"></div>
        <div class="section-label">Crescimento em % (cada perfil começa em 0% no primeiro dia)</div>
        <div class="chart-wrap chart-sm" style="margin-bottom:12px;"><canvas id="c-cmp-total"></canvas></div>
        <div class="section-label">Ganho por dia, em %</div>
        <div class="chart-wrap chart-xs"><canvas id="c-cmp-gained"></canvas></div>
      </div>`;
      setTimeout(()=>renderCmpSection(), 0);
    }}
  }}

  // ── Top Hashtags + Ranking ──
  const a = D.analytics;
  let rankHtml = `<div class="grid-2" style="margin-bottom:14px;">
    <div class="card"><div class="card-title">${{IC.hash}}Hashtags mais usadas <span class="ct-badge">quantas vezes</span></div><div id="hashtag-list"></div></div>
    <div class="card"><div class="card-title">${{IC.ranking}}Ranking dos perfis</div><div id="creator-rank"></div></div>
  </div>`;
  root.innerHTML += rankHtml;

  setTimeout(()=>{{
    const hl=el('hashtag-list');
    if(hl)(a.top_hashtags||[]).forEach(([tag,cnt],i)=>{{
      const max=a.top_hashtags[0]?.[1]||1, w=Math.round(cnt/max*100);
      hl.innerHTML+=`<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;">
        <span style="width:16px;font-size:0.7rem;color:var(--dim);text-align:right;">${{i+1}}</span>
        <span class="tag-pill">#${{tag}}</span>
        <div style="flex:1;height:6px;background:var(--papel-3);border-radius:3px;overflow:hidden;">
          <div style="height:100%;background:var(--vinho);width:${{w}}%;border-radius:3px;"></div>
        </div>
        <span style="font-size:0.72rem;color:var(--med);min-width:24px;text-align:right">${{cnt}}</span>
      </div>`;
    }});
    const cr=el('creator-rank');
    if(cr)(a.creator_ranking||[]).slice(0,6).forEach((c,i)=>{{
      cr.innerHTML+=`<div style="display:flex;align-items:center;gap:10px;padding:7px 0;border-bottom:1px solid var(--border);">
        <span style="font-size:0.7rem;color:var(--dim);width:14px;text-align:right;">${{i+1}}</span>
        <span class="tag-pill">@${{c.user}}</span>
        <div style="flex:1;">
          <div style="font-family:var(--f-titulo);font-size:0.95rem;font-weight:800;">${{fmtN(c.views)}} visualizações</div>
          <div style="font-size:0.8rem;color:var(--med);">${{c.items}} reels · ${{fmtN(c.likes||0)}} curtidas · ${{fmtN(c.comments||0)}} comentários · interação ${{c.avg_eng}}%</div>
        </div>
      </div>`;
    }});
  }}, 0);
}}

function toggleUser(u){{
  if(selUsers.includes(u)) {{ if(selUsers.length>1) selUsers=selUsers.filter(x=>x!==u); }}
  else selUsers.push(u);
  render();
}}

function renderPerfCharts(isMulti){{
  const a=D.analytics;
  const bgColors = selUsers.map((u,i)=>cor(u,i)+"cc");
  const mkBar = (id,label,dataFn) => {{
    if(!el(id))return;
    mkChart(id,'bar',{{
      labels:selUsers.map(u=>"@"+u),
      datasets:[{{label,data:selUsers.map(dataFn),backgroundColor:bgColors,borderRadius:6}}]
    }});
  }};

  if(isMulti && selUsers.length>1){{
    mkBar('c-buckets','Visualizações médias', u=>(D.per_user[u]||{{}}).avg_views||0);
    mkBar('c-weekday','Interação %', u=>(D.per_user[u]||{{}}).avg_eng||0);
    mkBar('c-likes',  'Curtidas médias', u=>(D.per_user[u]||{{}}).avg_likes||0);
    mkBar('c-comments','Comentários médios', u=>(D.per_user[u]||{{}}).avg_comments||0);
    mkBar('c-hook',   'Nota do gancho', u=>(D.per_user[u]||{{}}).avg_hook_score||0);

    // Melhor Dia
    const bd=el('c-bestday');
    if(bd){{
      bd.innerHTML='';
      selUsers.forEach((u,i)=>{{
        const p=D.per_user[u]||{{}};
        const DAYS_FULL=["Segunda","Terça","Quarta","Quinta","Sexta","Sábado","Domingo"];
        const wd=p.weekday_avg_eng||{{}};
        const best=Object.entries(wd).sort((a,b)=>b[1]-a[1]);
        const bestDay=best[0]?DAYS_FULL[best[0][0]]:'—';
        const top3=best.slice(0,3).map(([d,v])=>`<span style="font-size:0.65rem;background:${{cor(u,i)}}22;border:1px solid ${{cor(u,i)}}44;border-radius:10px;padding:1px 7px;color:${{cor(u,i)}}">${{DAYS_FULL[d]}} (${{((v||0)).toFixed(1)}}%)</span>`).join(' ');
        bd.innerHTML+=`<div style="display:flex;align-items:flex-start;gap:10px;padding:8px 0;border-bottom:1px solid var(--border);">
          <span style="font-size:0.68rem;background:${{cor(u,i)}}22;color:${{cor(u,i)}};border-radius:10px;padding:2px 8px;white-space:nowrap;">@${{u}}</span>
          <div><div style="font-size:0.85rem;font-weight:700;margin-bottom:4px;">${{bestDay}}</div><div style="display:flex;gap:4px;flex-wrap:wrap;">${{top3}}</div></div>
        </div>`;
      }});
    }}

    // Timeline — uma linha por @
    const allDays=[...new Set(selUsers.flatMap(u=>Object.keys((D.per_user[u]||{{}}).timeline||{{}})))].sort().slice(-30);
    if(allDays.length && el('c-timeline')){{
      mkChart('c-timeline','line',{{
        labels:allDays,
        datasets:selUsers.map((u,i)=>{{
          const tl=(D.per_user[u]||{{}}).timeline||{{}};
          return{{label:"@"+u,data:allDays.map(d=>tl[d]??null),borderColor:cor(u,i),
            backgroundColor:"transparent",tension:0.4,pointRadius:2,borderWidth:2,spanGaps:true,fill:false}};
        }})
      }},{{plugins:{{legend:{{display:true,labels:{{color:"#5F5C54",font:{{size:11}},boxWidth:10,boxHeight:10}}}},
        tooltip:{{callbacks:{{afterLabel:function(ctx){{
          const u=selUsers[ctx.datasetIndex];
          const day=allDays[ctx.dataIndex];
          const tc=(D.per_user[u]||{{}}).timeline_count||{{}};
          const c=tc[day]||0;
          return c+' reel'+(c!==1?'s':'')+' nesse dia';
        }}}}}}}}}});
    }}
  }} else {{
    if(!el('c-buckets'))return;
    mkChart('c-buckets','bar',{{labels:Object.keys((D.per_user[selUsers[0]]||{{}}).views_buckets||a.views_buckets||{{}}),datasets:[{{label:"Reels",data:Object.values((D.per_user[selUsers[0]]||{{}}).views_buckets||a.views_buckets||{{}}),backgroundColor:["rgba(224,160,23,.75)","rgba(201,96,36,.75)","rgba(142,31,31,.75)","rgba(46,107,122,.75)","rgba(110,139,107,.75)"],borderRadius:6}}]}});
    const puWd=(D.per_user[selUsers[0]]||{{}}).weekday_avg_eng||a.weekday_avg_eng||{{}};
    const wdD=[0,1,2,3,4,5,6].map(i=>puWd[i]||0);
    mkChart('c-weekday','bar',{{labels:["Seg","Ter","Qua","Qui","Sex","Sáb","Dom"],datasets:[{{label:"Interação %",data:wdD,backgroundColor:wdD.map(v=>`rgba(142,31,31,${{0.3+v/Math.max(...wdD,1)*0.6}})`),borderRadius:6}}]}});
    const puTl=(D.per_user[selUsers[0]]||{{}}).timeline||{{}};
    const tlK=Object.keys(puTl).sort().slice(-30),tlV=tlK.map(k=>puTl[k]);
    if(tlK.length && el('c-timeline')){{
      const gc=el('c-timeline')?.getContext('2d');
      if(gc){{const g=gc.createLinearGradient(0,0,0,200);g.addColorStop(0,"rgba(142,31,31,.22)");g.addColorStop(1,"rgba(142,31,31,0)");
      mkChart('c-timeline','line',{{labels:tlK,datasets:[{{label:"Visualizações",data:tlV,borderColor:"#8E1F1F",backgroundColor:g,fill:true,tension:0.4,pointRadius:0,borderWidth:2}}]}});}}
    }}
  }}
}}

function setFolPeriod(d,btn){{
  folPeriod=d;
  document.querySelectorAll('#fol-card .btn').forEach(b=>b.classList.remove('active'));
  if(btn)btn.classList.add('active');
  const u=el('fol-sel')?.value;
  if(u)renderFolSection(u);
}}

function folSelChange(u){{ renderFolSection(u); }}

function renderFolSection(user){{
  const allData=D.per_user_growth[user]||[];
  const data=folPeriod>0?allData.slice(-folPeriod):allData;
  if(!data.length)return;
  const days=data.map(r=>r.day),totals=data.map(r=>r.followers||0),gained=data.map(r=>r.gained_followers??null);
  const latest=data[data.length-1],first=data[0];
  const gainedTotal=(latest.followers||0)-(first.followers||0);
  const gDays=data.filter(r=>r.gained_followers!=null);
  const avg=gDays.length?Math.round(gDays.reduce((s,r)=>s+(r.gained_followers||0),0)/gDays.length):null;
  const weekly=gDays.length>=7?Math.round(gDays.slice(-7).reduce((s,r)=>s+(r.gained_followers||0),0)/Math.min(7,gDays.length)):null;
  const pLabel=folPeriod>0?`Últimos ${{folPeriod}} dias`:'Todo período';
  const d0=days[0],dN=days[days.length-1];
  if(el('fol-period-lbl'))el('fol-period-lbl').textContent=d0===dN?d0:`${{d0}} → ${{dN}} · ${{days.length}} dias`;
  if(el('fol-kpi-cur'))el('fol-kpi-cur').textContent=fmtN(latest.followers||0);
  if(el('fol-kpi-gain'))el('fol-kpi-gain').innerHTML=`<span style="${{colcss(gainedTotal)}}">${{fmt(gainedTotal)}}</span>`;
  if(el('fol-kpi-avg'))el('fol-kpi-avg').innerHTML=avg!=null?`<span style="${{colcss(avg)}}">${{fmt(avg)}}/dia</span>`:"—";
  if(el('fol-kpi-media'))el('fol-kpi-media').textContent=fmtN(latest.media_count||0);

  // Gráfico total
  const gc=el('c-fol-total')?.getContext('2d');
  if(gc){{const g=gc.createLinearGradient(0,0,0,140);g.addColorStop(0,"rgba(142,31,31,.2)");g.addColorStop(1,"rgba(142,31,31,0)");
  mkChart('c-fol-total','line',{{labels:days.map(d=>d.slice(5)),datasets:[{{label:"Total",data:totals,borderColor:"#8E1F1F",backgroundColor:g,fill:true,tension:0.4,pointRadius:2,pointBackgroundColor:"#8E1F1F",borderWidth:2}}]}},{{plugins:{{legend:{{display:false}}}}}});}}

  // Gráfico ganho
  mkChart('c-fol-gained','bar',{{labels:days.map(d=>d.slice(5)),datasets:[{{label:"Ganho",data:gained,backgroundColor:gained.map(v=>v==null?"transparent":v>=0?"rgba(110,139,107,.75)":"rgba(176,68,42,.7)"),borderRadius:3}}]}},{{plugins:{{legend:{{display:false}}}}}});

  // Tabela
  const tb=el('fol-tbody');
  if(tb){{tb.innerHTML="";[...data].reverse().forEach((r,i)=>{{
    const gf=r.gained_followers,gm=r.gained_media,isF=i===0;
    const tr=document.createElement('tr');if(isF)tr.className='today';
    tr.innerHTML=`<td style="color:var(--med)">${{r.day}}${{isF?'<span class="today-pill">HOJE</span>':''}}</td>
      <td style="${{gf==null?'color:var(--dim)':gf>=0?'color:var(--green)':'color:var(--red)'}};font-weight:600;">${{fmt(gf)}}</td>
      <td>${{fmtN(r.followers||0)}}</td>
      <td style="${{gm==null?'color:var(--dim)':gm>=0?'color:var(--green)':'color:var(--red)'}}">${{fmt(gm)}}</td>
      <td>${{fmtN(r.media_count||0)}}</td>`;
    tb.appendChild(tr);
  }});}}

  // Resumo
  const sum=el('fol-summary');
  if(sum)sum.innerHTML=[['Média por dia',fmt(avg),colcss(avg)],['Média da última semana',fmt(weekly),colcss(weekly)],[pLabel,fmt(gainedTotal),colcss(gainedTotal)]].map(([l,v,c])=>`<div class="summary-card"><div class="kpi-label">${{l}}</div><div style="font-size:1rem;font-weight:700;${{c}}">${{v}}</div></div>`).join('');
}}

function setCmpPer(d,btn){{
  cmpPeriod=d;
  document.querySelectorAll('#root .btn').forEach(b=>{{if(b.textContent===(d||'Tudo'))b.classList.add('active');else if(['7','14','30','Tudo'].includes(b.textContent))b.classList.remove('active');}});
  renderCmpSection();
}}
function setCmpMd(m){{ cmpMode='pct'; renderCmpSection(); }}

function renderCmpSection(){{
  const usersWG=selUsers.filter(u=>(D.per_user_growth[u]||[]).length>0);
  if(!usersWG.length)return;
  const getSliced=u=>{{const all=D.per_user_growth[u]||[];return cmpPeriod>0?all.slice(-cmpPeriod):all;}};
  const isPct=cmpMode==='pct';

  // KPIs
  const kpiW=el('cmp-kpis');
  if(kpiW){{kpiW.innerHTML='';usersWG.forEach((u,i)=>{{
    const g=getSliced(u),col=cor(u,i);
    if(!g.length)return;
    const gained=(g[g.length-1].followers||0)-(g[0].followers||0);
    const gD=g.filter(r=>r.gained_followers!=null);
    const avg=gD.length?Math.round(gD.reduce((s,r)=>s+(r.gained_followers||0),0)/gD.length):null;
    const pct=g[0].followers?((gained/g[0].followers)*100).toFixed(2):null;
    kpiW.innerHTML+=`<div style="background:var(--surface2);border:1px solid ${{col}}33;border-radius:8px;padding:12px;border-top:3px solid ${{col}}">
      <div style="font-weight:700;color:${{col}};margin-bottom:8px;font-size:0.82rem;">@${{u}}</div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;font-size:0.82rem;">
        <div><div class="kpi-label">Atual</div><div style="font-weight:700;">${{fmtN(g[g.length-1].followers)}}</div></div>
        <div><div class="kpi-label">Ganho</div><div style="font-weight:700;${{colcss(gained)}}">${{fmt(gained)}} seguidores</div></div>
        <div><div class="kpi-label">Crescimento</div><div style="font-weight:700;${{pct&&+pct>=0?'color:var(--green)':'color:var(--red)'}}">${{pct!=null?(+pct>=0?'+':'')+pct+'%':'—'}}</div></div>
        <div><div class="kpi-label">Média por dia</div><div style="font-weight:700;${{colcss(avg)}}">${{fmt(avg)}} seguidores</div></div>
        <div><div class="kpi-label">Média por dia (%)</div><div style="font-weight:700;color:var(--med)">${{avg!=null&&g[0]?.followers?((avg/g[0].followers)*100).toFixed(3)+'%':'—'}}</div></div>
      </div>
    </div>`;
  }});}}

  const allDays=[...new Set(usersWG.flatMap(u=>getSliced(u).map(r=>r.day)))].sort();
  const getV1=(u,d)=>{{const g=getSliced(u),m=Object.fromEntries(g.map(r=>[r.day,r.followers])),v=m[d]??null;if(!isPct)return v;const b=g[0]?.followers;return(v!=null&&b)?+((v/b*100)-100).toFixed(2):null;}};
  const getV2=(u,d)=>{{const g=getSliced(u),m=Object.fromEntries(g.map(r=>[r.day,r.gained_followers])),v=m[d]??null;if(!isPct)return v;const b=g[0]?.followers;return(v!=null&&b)?+((v/b)*100).toFixed(3):null;}};

  mkChart('c-cmp-total','line',{{labels:allDays.map(d=>d.slice(5)),datasets:usersWG.map((u,i)=>{{
    const g=getSliced(u);
    const gained=Math.max(0,(g[g.length-1]?.followers||0)-(g[0]?.followers||0));
    const pct=g[0]?.followers?((gained/g[0].followers)*100).toFixed(2):"?";
    return{{label:"@"+u+" ("+pct+"% / +"+gained.toLocaleString('pt-BR')+" seguidores)",data:allDays.map(d=>getV1(u,d)),borderColor:cor(u,i),backgroundColor:"transparent",tension:0.4,pointRadius:2,borderWidth:2,spanGaps:true}};}})}},{{\n    scales:{{x:{{grid:{{color:"rgba(27,27,27,.08)"}},ticks:{{color:"#7A7466",font:{{size:10}},maxTicksLimit:16}}}},
      y:{{grid:{{color:"rgba(27,27,27,.08)"}},ticks:{{color:"#7A7466",font:{{size:10}},callback:isPct?v=>(v>=0?'+':'')+v+'%':v=>v>=1000?(v/1000).toFixed(0)+'k':v}}}}}}
  }});
  mkChart('c-cmp-gained','bar',{{labels:allDays.map(d=>d.slice(5)),datasets:usersWG.map((u,i)=>{{
    const g=getSliced(u);
    const gained=Math.max(0,(g[g.length-1]?.followers||0)-(g[0]?.followers||0));
    const pct=g[0]?.followers?((gained/g[0].followers)*100).toFixed(2):"?";
    return{{label:"@"+u+" ("+pct+"% / +"+gained.toLocaleString('pt-BR')+" seguidores)",data:allDays.map(d=>getV2(u,d)),backgroundColor:cor(u,i)+"99",borderRadius:3}};}})}},{{\n    scales:{{x:{{grid:{{color:"rgba(27,27,27,.08)"}},ticks:{{color:"#7A7466",font:{{size:10}},maxTicksLimit:16}}}},
      y:{{grid:{{color:"rgba(27,27,27,.08)"}},ticks:{{color:"#7A7466",font:{{size:10}},callback:isPct?v=>(v>=0?'+':'')+v+'%':v=>(v>=0?'+':'')+v}}}}}}
  }});
}}

render();
</script>
</body>
</html>"""
# ══════════════════════════════════════════════════════════════════════════════
#  CARROSSEL DA DRA — página "Carrossel Visual" (skill carousel-dra v2, estilos dela)
# ══════════════════════════════════════════════════════════════════════════════
ESTILOS_DRA = ["manifesto", "editorial", "ilustrado", "perguntas", "condensado", "respostas", "noite"]
_carrossel_lock = threading.Lock()   # 1 render por vez (Chrome headless + estado do motor)


def _avulsos_root() -> Path:
    p = EXPORTS_ROOT / "avulsos"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _avulso_info(pasta: Path) -> dict:
    pngs = sorted(pasta.glob("[0-9][0-9].png"))
    minis = [_miniatura(p) for p in pngs]
    meta = {}
    try:
        meta = json.loads((pasta / "_meta.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"nome": pasta.name, "titulo": meta.get("tema", pasta.name), "estilo": meta.get("estilo", "").capitalize(),
            "criado": meta.get("criado", ""), "slides": len(pngs),
            "imagens": [p.relative_to(EXPORTS_ROOT).as_posix() for p in pngs],
            "miniaturas": [m.relative_to(EXPORTS_ROOT).as_posix() for m in minis],
            "zip": f"/api/carrossel-dra/zip?nome={pasta.name}"}


@app.post("/api/carrossel-dra/gerar")
async def api_carrossel_dra_gerar(request: Request):
    body = await request.json()
    tema = (body.get("tema") or "").strip()
    texto = (body.get("texto") or "").strip()
    estilo = (body.get("estilo") or "").strip().lower()
    if not tema and not texto:
        raise HTTPException(400, "Escreva o tema do carrossel.")
    if estilo not in ESTILOS_DRA:
        raise HTTPException(400, "Escolha um dos estilos da Dra.")
    import importlib.util as _ilu
    spec = _ilu.spec_from_file_location("gen_carrosseis_dra", BASE_DIR / "pipeline" / "gen_carrosseis_dra.py")
    gen = _ilu.module_from_spec(spec)
    spec.loader.exec_module(gen)
    agora = dt.datetime.now()
    pasta = _avulsos_root() / f"{agora:%Y-%m-%d_%H%M%S}_{estilo}_{gen.slugify(tema or texto[:60], 36)}"

    def _rodar():
        with _carrossel_lock:
            return gen.gerar_avulso(tema or texto[:80], estilo, pasta, texto)
    try:
        from starlette.concurrency import run_in_threadpool
        await run_in_threadpool(_rodar)
    except Exception as e:
        raise HTTPException(500, f"Não consegui gerar: {e}")
    (pasta / "_meta.json").write_text(json.dumps({"tema": tema or texto[:80], "estilo": estilo,
                                                  "criado": agora.isoformat(timespec="minutes")},
                                                 ensure_ascii=False), encoding="utf-8")
    return _avulso_info(pasta)


# ── Claude pela assinatura (sem chave de API) ─────────────────────────────────
# def (não async): testar() faz chamada de rede e não pode travar o servidor.
@app.get("/api/ia/status")
def api_ia_status(forcar: int = 0):
    return _ia.status(forcar=bool(forcar))


@app.post("/api/ia/conectar")
def api_ia_conectar():
    return _ia.conectar()


@app.post("/api/ia/config")
def api_ia_config(body: dict):
    return _ia.salvar_config(motor=body.get("motor"), modelo=body.get("modelo"))


# ── Instagram oficial (API da Meta, só a conta da Dra) ────────────────────────
# O token fica em meta_config.json e nunca sai por estes endereços (status não devolve o token).
import meta_oficial as _oficial


@app.on_event("startup")
def _oficial_agendador():
    _oficial.iniciar_agendador()


@app.get("/api/oficial/status")
def api_oficial_status():
    return _oficial.status()


@app.post("/api/oficial/conectar")
def api_oficial_conectar(body: dict):
    r = _oficial.conectar(body.get("token") or "", body.get("conta_id") or "")
    if r.get("ok"):
        threading.Thread(target=_oficial.coletar, daemon=True).start()
    return r


# "Conectar com o Instagram", como o Windsor: o Lumio manda a pessoa para o Worker lumio-conectar
# (Cloudflare), que guarda a chave secreta do app da Meta. Depois do login, o Worker devolve o token
# para cá num formulário POST. O nonce garante que só volta para cá o login que ESTE Lumio pediu.
CONECTAR_URL = os.getenv("LUMIO_CONECTAR_URL", "https://lumio-conectar.neuroinova-tech.workers.dev").rstrip("/")
_oficial_nonces: dict = {}
_oficial_nonces_usados: dict = {}  # o navegador às vezes manda o retorno duas vezes


@app.get("/api/oficial/conectar-link")
def api_oficial_conectar_link():
    agora = time.time()
    for k in [k for k, t in _oficial_nonces.items() if agora - t > 1800]:
        _oficial_nonces.pop(k, None)
    n = _secrets.token_urlsafe(24)
    _oficial_nonces[n] = agora
    return {"url": f"{CONECTAR_URL}/conectar?porta={PORT}&n={n}"}


@app.post("/api/oficial/retorno")
async def api_oficial_retorno(request: Request):
    from urllib.parse import parse_qs, quote
    from fastapi.responses import RedirectResponse
    campos = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8", "replace")).items()}
    n = campos.get("n") or ""
    if n and time.time() - _oficial_nonces_usados.get(n, 0) < 300 and _oficial.status().get("conectado"):
        return RedirectResponse("/?oficial=ok", 303)  # repetição de um retorno que já ligou
    if not n or _oficial_nonces.pop(n, None) is None:
        print("[OFICIAL] retorno com nonce desconhecido", flush=True)
        return RedirectResponse("/?oficial=" + quote("Este retorno não foi pedido por este Lumio. Clique em Conectar de novo."), 303)
    if campos.get("erro") or not campos.get("token"):
        print(f"[OFICIAL] retorno sem acesso: {campos.get('erro') or 'sem token'}", flush=True)
        return RedirectResponse("/?oficial=" + quote(campos.get("erro") or "A Meta não devolveu o acesso."), 303)
    _oficial_nonces_usados[n] = time.time()
    r = _oficial.conectar(campos["token"], campos.get("conta_id") or "", api="facebook")
    if not r.get("ok"):
        print(f"[OFICIAL] conectar falhou: {r.get('erro')}", flush=True)
        return RedirectResponse("/?oficial=" + quote(r.get("erro") or "Não deu certo."), 303)
    threading.Thread(target=_oficial.coletar, daemon=True).start()
    return RedirectResponse("/?oficial=ok&conta=" + quote(r.get("username") or ""), 303)


@app.post("/api/oficial/coletar")
def api_oficial_coletar():
    st = _oficial.status()
    if not st["conectado"]:
        return {"ok": False, "erro": "A conta do Instagram não está ligada."}
    if st["rodando"]:
        return {"ok": True, "msg": "Já está lendo. Os números aparecem quando terminar."}
    threading.Thread(target=_oficial.coletar, daemon=True).start()
    return {"ok": True, "msg": "Leitura iniciada. A primeira leva alguns minutos."}


@app.post("/api/oficial/desconectar")
def api_oficial_desconectar():
    return _oficial.desconectar()


@app.get("/api/oficial/dados")
def api_oficial_dados(dias: int = 30):
    return _oficial.dados(max(7, min(dias, 365)))


@app.get("/api/oficial/perguntas")
def api_oficial_perguntas(dias: int = 30, forcar: int = 0):
    return _oficial.perguntas_frequentes(max(7, min(dias, 180)), bool(forcar))


# ── Modo teste (mede uma mudança contra a faixa normal da Dra) ────────────────
@app.get("/api/dono")
def api_dono():
    return _dono.publico_api()


@app.post("/api/dono")
def api_dono_salvar(body: dict):
    if not str(body.get("arroba") or "").strip().lstrip("@"):
        return {"ok": False, "erro": "Falta o @ do Instagram do dono."}
    return _dono.salvar(body)


import atualizacao as _atualiza


@app.get("/api/atualizacao/status")
def api_atualizacao_status(forcar: int = 0):
    return _atualiza.status(bool(forcar))


@app.post("/api/atualizacao/codigo")
def api_atualizacao_codigo(body: dict):
    return _atualiza.configurar(body.get("token") or "", body.get("repo"))


@app.post("/api/atualizacao/desligar")
def api_atualizacao_desligar():
    return _atualiza.desligar()


@app.post("/api/atualizacao/aplicar")
def api_atualizacao_aplicar():
    return _atualiza.aplicar()


import testes_lumio as _testes


@app.get("/api/testes")
def api_testes_listar():
    return {"testes": _testes.listar()}


@app.post("/api/testes")
def api_testes_criar(body: dict):
    return _testes.criar(body.get("nome"), body.get("mudanca"), body.get("inicio"), body.get("fim"))


@app.delete("/api/testes/{tid}")
def api_testes_apagar(tid: str):
    return _testes.apagar(tid)


@app.get("/api/testes/{tid}")
def api_testes_resultado(tid: str):
    r = _testes.resultado(tid)
    if not r.get("ok"):
        raise HTTPException(404, r.get("erro"))
    return r


# ── Saúde da coleta: avisa na tela quando alguma leitura para ─────────────────
# o dono e os perfis que ele acompanha (dono/dono.json)
COLETA_LIMITE_DIAS = 3   # a leitura é diária; 3 dias sem nada = parou


def _dias_desde(iso: Optional[str]) -> Optional[int]:
    if not iso:
        return None
    try:
        return (dt.date.today() - dt.date.fromisoformat(str(iso)[:10])).days
    except ValueError:
        return None


def _ddmm(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}"


@app.get("/api/coleta/saude")
def api_coleta_saude():
    itens = []

    def _agrupar(rotulo: str, ultimos: dict, explica: str):
        parados = {u: d for u, d in ultimos.items() if d is None or (_dias_desde(d) or 0) >= COLETA_LIMITE_DIAS}
        if not parados:
            return
        desde = min((d for d in parados.values() if d), default=None)
        dias = _dias_desde(desde)
        quem = ", ".join("@" + u for u in parados)
        txt = (f"{rotulo} sem leitura desde {_ddmm(desde)} ({dias} dias): {quem}. {explica}"
               if desde else f"{rotulo} nunca foi lido: {quem}.")
        itens.append({"tipo": "parado", "fonte": rotulo, "desde": desde, "dias": dias, "texto": txt})

    try:
        con = sqlite3.connect(PROFILE_DB_PATH)
        ult = {u: con.execute("SELECT MAX(COALESCE(day, date(scraped_at))) FROM profile_snapshots WHERE user=?",
                              (u,)).fetchone()[0] for u in _dono.monitorados()}
        con.close()
        _agrupar("Seguidores", ult, "O crescimento desse período fica em branco nos relatórios.")
    except Exception as e:
        itens.append({"tipo": "erro", "fonte": "Seguidores", "texto": f"Não consegui ler o banco de seguidores ({e})."})
    try:
        con = sqlite3.connect(DEFAULT_DB_PATH)
        ult = {u: con.execute("SELECT MAX(scraped_at) FROM ig_items_all WHERE user=?", (u,)).fetchone()[0]
               for u in _dono.monitorados()}
        con.close()
        _agrupar("Reels", ult, "Os números dos reels nos relatórios ficam parados nessa data.")
    except Exception as e:
        itens.append({"tipo": "erro", "fonte": "Reels", "texto": f"Não consegui ler o banco de reels ({e})."})

    of = _oficial.status()
    if of["conectado"]:
        err = of.get("ultimo_erro") or {}
        if err.get("token"):
            itens.append({"tipo": "parado", "fonte": "Instagram oficial",
                          "texto": "O código de acesso do Instagram oficial não vale mais. Gere um novo em Configurações."})
        elif of.get("ultima_coleta") and (_dias_desde(of["ultima_coleta"]) or 0) >= 2:
            itens.append({"tipo": "parado", "fonte": "Instagram oficial", "desde": of["ultima_coleta"][:10],
                          "texto": f"Números oficiais sem leitura desde {_ddmm(of['ultima_coleta'])}."
                                   + (f" Último erro: {err['msg']}" if err.get("msg") else "")})
        elif of.get("dias_para_expirar") is not None and of["dias_para_expirar"] < 10:
            itens.append({"tipo": "aviso", "fonte": "Instagram oficial",
                          "texto": f"O código de acesso do Instagram oficial vence em {of['dias_para_expirar']} dias "
                                   "e não conseguiu renovar sozinho. Gere um novo em Configurações."})
    return {"ok": not any(i["tipo"] != "aviso" for i in itens), "itens": itens,
            "verificado_em": dt.datetime.now().isoformat(timespec="seconds")}


@app.get("/api/carrossel-dra/recentes")
def api_carrossel_dra_recentes(n: int = 12):
    pastas = sorted([p for p in _avulsos_root().iterdir() if p.is_dir()], key=lambda p: p.name, reverse=True)
    return {"carrosseis": [_avulso_info(p) for p in pastas[:max(1, min(n, 50))]]}


@app.get("/api/carrossel-dra/zip")
def api_carrossel_dra_zip(nome: str):
    import zipfile, io
    if not re.match(r"^[\w-]+$", nome) or not (_avulsos_root() / nome).is_dir():
        raise HTTPException(404, "Carrossel não encontrado.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for p in sorted((_avulsos_root() / nome).glob("[0-9][0-9].png")):
            z.write(p, p.name)
    buf.seek(0)
    from fastapi.responses import StreamingResponse
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="carrossel_{nome}.zip"'})


# ══════════════════════════════════════════════════════════════════════════════
#  CAROUSEL FORGE — legado (estilos antigos; a página não usa mais)
# ══════════════════════════════════════════════════════════════════════════════

@app.get("/api/carousel/styles")
async def api_carousel_styles():
    if not CAROUSEL_OK:
        raise HTTPException(500, "carousel_forge.py não disponível")
    return cforge.get_styles()

@app.post("/api/carousel/parse")
async def api_carousel_parse(request: Request):
    """Parse texto bruto em slides estruturados (preview antes de gerar)."""
    if not CAROUSEL_OK:
        raise HTTPException(500, "carousel_forge.py não disponível")
    body = await request.json()
    raw = body.get("text", "")
    sep = body.get("separator", "---")
    slides = cforge.text_to_slides(raw, sep)
    return {"slides": slides}

@app.post("/api/carousel/generate")
async def api_carousel_generate(request: Request):
    """Gera imagens do carrossel a partir de slides estruturados."""
    if not CAROUSEL_OK:
        raise HTTPException(500, "carousel_forge.py não disponível")
    body = await request.json()
    slides = body.get("slides", [])
    style = body.get("style", "clean_serif")
    handle = body.get("handle", "")
    if not slides:
        raise HTTPException(400, "Nenhum slide fornecido")
    results = cforge.generate_carousel(slides, style, handle, save=True)
    # Retorna base64 para preview (sem o path completo por segurança)
    return {"slides": [{"index": r["index"], "base64": r["base64"]} for r in results]}

@app.post("/api/carousel/generate-from-text")
async def api_carousel_from_text(request: Request):
    """Parse + geração em um passo: recebe texto bruto, retorna imagens."""
    if not CAROUSEL_OK:
        raise HTTPException(500, "carousel_forge.py não disponível")
    body = await request.json()
    raw = body.get("text", "")
    style = body.get("style", "clean_serif")
    handle = body.get("handle", "")
    sep = body.get("separator", "---")
    if not raw.strip():
        raise HTTPException(400, "Texto vazio")
    slides = cforge.text_to_slides(raw, sep)
    results = cforge.generate_carousel(slides, style, handle, save=True)
    return {
        "slides_data": slides,
        "images": [{"index": r["index"], "base64": r["base64"]} for r in results]
    }

@app.post("/api/carousel/download-zip")
async def api_carousel_zip(request: Request):
    """Gera e retorna ZIP com todos os slides."""
    if not CAROUSEL_OK:
        raise HTTPException(500, "carousel_forge.py não disponível")
    body = await request.json()
    slides = body.get("slides", [])
    style = body.get("style", "clean_serif")
    handle = body.get("handle", "")
    if not slides:
        raise HTTPException(400, "Nenhum slide fornecido")
    results = cforge.generate_carousel(slides, style, handle, save=False)
    zip_bytes = cforge.generate_zip(results)
    from fastapi.responses import Response
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=carousel.zip"}
    )

@app.post("/api/export/client-package")
async def api_export_client_package(request: Request):
    """
    Generate a standalone HTML client deliverable (pacote semanal).

    Body:
      strategy_path    str   — path to strategy JSON (optional if strategy provided)
      strategy         dict  — strategy object (optional if strategy_path provided)
      carousel_results list  — [{job_id, style_used, slides, title, drive_link?}]
      output_path      str   — where to save HTML (optional)
      week_start       str   — 'YYYY-MM-DD' (optional, defaults to today)
      drive_folder_url str   — Drive backup URL (optional)
    """
    import importlib.util, sys as _sys

    body = await request.json()
    strategy = body.get("strategy")
    strategy_path = body.get("strategy_path")
    carousel_results = body.get("carousel_results", [])
    week_start = body.get("week_start")
    drive_folder_url = body.get("drive_folder_url") or _boot_settings.get("clientDriveFolder", "")

    if not strategy and strategy_path:
        try:
            with open(strategy_path, "r", encoding="utf-8") as fh:
                strategy = json.load(fh)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Cannot read strategy_path: {e}")

    if not strategy:
        raise HTTPException(status_code=400, detail="Provide 'strategy' or 'strategy_path'")

    # Determine output path
    if not body.get("output_path"):
        today = (dt.datetime.now() if week_start is None
                 else dt.datetime.strptime(week_start, "%Y-%m-%d")).strftime("%Y-%m-%d")
        ts_label = dt.datetime.now().strftime("%d%b%Y")
        export_dir = os.path.join(DEFAULT_OUT_DIR, "exports", today)
        os.makedirs(export_dir, exist_ok=True)
        output_path = os.path.join(export_dir, f"pacote_cliente_{_dono.get('prefixo_arquivos')}_{ts_label}.html")
    else:
        output_path = body["output_path"]
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

    # Import client_report module from same directory
    mod_path = os.path.join(os.path.dirname(__file__), "client_report.py")
    spec = importlib.util.spec_from_file_location("client_report", mod_path)
    cr_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr_mod)

    try:
        result_path = cr_mod.generate_client_report(
            strategy=strategy,
            carousel_results=carousel_results,
            output_path=output_path,
            week_start=week_start,
            drive_folder_url=drive_folder_url,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"client_report error: {e}")

    size = os.path.getsize(result_path)
    return {
        "success": True,
        "output_path": result_path,
        "size_bytes": size,
        "filename": os.path.basename(result_path),
        "download_url": f"/api/export/file?path={result_path}",
    }


# ══════════════════════════════════════════════════════════════════════════════
#  QUICK STATS UPDATE — grid scan only, sem transcrição nem download
#  Pega posts novos + atualiza views/likes de posts existentes (< 5 min)
# ══════════════════════════════════════════════════════════════════════════════

@app.post("/api/update-stats")
async def api_update_stats(request: Request):
    """
    Roda apenas o stats scan (grid + data de publicação) para todos os usuários
    configurados. Sem transcrição, sem download — muito mais rápido que /api/scrape.
    Ideal para pegar posts novos feitos desde o último "Analisar" completo.
    """
    body = {}
    try:
        body = await request.json()
    except Exception:
        pass

    users_param = body.get("users", [])

    # Usar usuários do parâmetro ou todos os configurados nas settings
    if users_param:
        users = [u.lstrip("@") for u in users_param]
    else:
        users = [u.lstrip("@") for u in (_boot_settings.get("users") or [])]

    if not users:
        raise HTTPException(status_code=400, detail="Nenhum usuário configurado. Passe 'users' no body ou configure nas settings.")

    jid = str(uuid.uuid4())[:8]
    _jobs[jid] = {"status": "running", "started_at": dt.datetime.utcnow().isoformat()}

    def _run():
        import lumio as ig_mod
        driver = None
        log_path = os.path.join(
            BASE_DIR, "ig_scrape_out", "logs",
            f"update_stats_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
        )
        os.makedirs(os.path.dirname(log_path), exist_ok=True)

        try:
            _send(jid, type="log", msg=f"[UPDATE-STATS] Iniciando para {len(users)} usuários: {users}")

            driver = ig_mod.init_driver(headless=True, log_path=log_path)
            ig_mod.login_driver(driver, log_path=log_path)

            for user in users:
                _send(jid, type="log", msg=f"[STATS] @{user}: abrindo /reels/…")
                try:
                    reels_ok = ig_mod.open_profile_reels(driver, user, log_path=log_path)
                    if not reels_ok:
                        _send(jid, type="log", msg=f"[STATS] @{user}: não conseguiu abrir /reels/")
                        continue

                    import time as _time
                    _time.sleep(2)
                    grid_cards = ig_mod.collect_reel_cards(
                        driver, limit_cards=300, scroll_rounds=8,
                        log_path=log_path, days=30, min_views=0
                    )
                    _send(jid, type="log", msg=f"[STATS] @{user}: {len(grid_cards)} cards no grid. Coletando datas…")

                    detailed = []
                    for i, c in enumerate(grid_cards):
                        c.user = user
                        try:
                            ig_mod.open_in_new_tab(driver, c.url)
                            if ig_mod.is_login_wall(driver):
                                _send(jid, type="log", msg=f"[STATS] @{user}: login wall, parando")
                                try: ig_mod.close_tab_go_back(driver)
                                except: pass
                                break
                            c = ig_mod.scrape_reel_date_quick(driver, c, log_path)
                            ig_mod.close_tab_go_back(driver)
                        except Exception as ed:
                            _send(jid, type="log", msg=f"[STATS] erro {c.url}: {ed}")
                            try: ig_mod.close_tab_go_back(driver)
                            except: pass
                        if not c.scraped_at:
                            c.scraped_at = dt.datetime.now(dt.timezone.utc).isoformat()
                        detailed.append(c)

                        if (i + 1) % 10 == 0:
                            _send(jid, type="log", msg=f"[STATS] @{user}: {i+1}/{len(grid_cards)} processados…")

                    if detailed:
                        ig_mod.db_upsert_all_stats(DEFAULT_DB_PATH, detailed)
                        _analytics_cache.clear()
                        new_count = sum(1 for c in detailed if c.post_date_iso)
                        _send(jid, type="log", msg=f"[STATS] @{user}: {len(detailed)} salvos ({new_count} com data)")
                    else:
                        _send(jid, type="log", msg=f"[STATS] @{user}: 0 reels processados")

                except Exception as eu:
                    _send(jid, type="log", msg=f"[ERRO] @{user}: {eu}")

            _send(jid, type="done", msg="Stats atualizados com sucesso!")
            _jobs[jid]["status"] = "done"

        except Exception as e:
            _send(jid, type="error", msg=str(e))
            _jobs[jid]["status"] = "error"
        finally:
            if driver:
                try: driver.quit()
                except: pass

    threading.Thread(target=_run, daemon=True).start()
    return {"job_id": jid, "users": users}


# ══════════════════════════════════════════════════════════════════════════════
#  WEEKLY PIPELINE — orquestra strategy + carrosseis + scripts + videos + reports
# ══════════════════════════════════════════════════════════════════════════════
EXPORTS_ROOT = BASE_DIR / "ig_scrape_out" / "exports"

def _slugify_pt(text: str) -> str:
    t = (text or "").lower()
    for a, b in [("á","a"),("à","a"),("ã","a"),("â","a"),("ä","a"),
                 ("é","e"),("è","e"),("ê","e"),("ë","e"),
                 ("í","i"),("ì","i"),("î","i"),("ï","i"),
                 ("ó","o"),("ò","o"),("õ","o"),("ô","o"),("ö","o"),
                 ("ú","u"),("ù","u"),("û","u"),("ü","u"),("ç","c")]:
        t = t.replace(a, b)
    t = re.sub(r"[^a-z0-9\s-]", "", t)
    t = re.sub(r"\s+", "-", t.strip())
    return t[:70] or "sem-titulo"

def _tc_to_sec(tc: str) -> int:
    parts = tc.strip().split(":")
    if len(parts) == 2: return int(parts[0]) * 60 + int(parts[1])
    return int(parts[0])

def _parse_duration_sec(timecode: str) -> int:
    if "-" in timecode:
        a, b = timecode.split("-")
        return _tc_to_sec(b.strip()) - _tc_to_sec(a.strip())
    return 60

def _gemini_generate_json(client, model, prompt, temperature=0.9, max_tokens=65536):
    """Chama Gemini com JSON mode + fallback pra texto puro."""
    from google.genai import types as _gtypes
    try:
        cfg = _gtypes.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=temperature, max_output_tokens=max_tokens,
        )
        resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
        return (getattr(resp, "text", "") or "").strip()
    except Exception:
        resp = client.models.generate_content(model=model, contents=prompt)
        return (getattr(resp, "text", "") or "").strip()

def _gemini_generate_text(client, model, prompt, temperature=0.9):
    resp = client.models.generate_content(model=model, contents=prompt)
    return (getattr(resp, "text", "") or "").strip()

def _pl_step(jid, step, name):
    _send(jid, type="step_start", step=step, name=name)

def _pl_done(jid, step, elapsed=None, extra=None):
    payload = {"type": "step_done", "step": step}
    if elapsed is not None: payload["elapsed"] = elapsed
    if extra: payload.update(extra)
    _send(jid, **payload)

def _pl_err(jid, step, msg):
    _send(jid, type="step_error", step=step, msg=str(msg))

def _pl_log(jid, msg):
    _send(jid, type="log", msg=msg)


@app.post("/api/weekly/run-full/{job_id}")
async def api_weekly_run_full(job_id: str, request: Request):
    """Orquestra: strategy → n_video_grande → n_carrosseis → n_scripts → analise → dashboard → pacote."""
    _job(job_id)
    body = await request.json()

    my_username     = (body.get("my_username") or "").strip()
    prompt_context  = (body.get("prompt_context") or "").strip()
    n_carrosseis    = max(0, int(body.get("n_carrosseis") or 0))
    n_scripts       = max(0, int(body.get("n_scripts") or 0))
    n_video_grande  = max(0, int(body.get("n_video_grande") or 0))
    include_analise = bool(body.get("include_analise", True))
    include_dashboard = bool(body.get("include_dashboard", False))  # fora da entrega desde 07/12/2026
    include_pacote  = bool(body.get("include_pacote", True))
    source          = body.get("source") or "top"
    selected_urls   = body.get("selected_urls") or []
    week_date       = (body.get("week_date") or dt.date.today().isoformat()).strip()
    # "Tentar de novo": roda só estas etapas, reaproveitando a estratégia da semana (_run.json)
    only            = set(body.get("only") or [])
    def quer(k): return not only or k in only

    if not my_username:
        raise HTTPException(400, "my_username obrigatório")

    gemini_key = os.environ.get("GEMINI_API_KEY", "") or (_boot_settings.get("geminiKey") or "")
    await _exigir_ia_texto(gemini_key)  # texto vai pelo Claude; a chave só é exigida sem ele

    # Pasta destino
    out_dir = EXPORTS_ROOT / week_date
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "carrosseis").mkdir(exist_ok=True)
    (out_dir / "scripts").mkdir(exist_ok=True)

    def _worker():
        import time as _time
        from google import genai as _genai_mod
        client = _ia.cliente(gemini_key, "pipeline")
        model  = "gemini-2.5-flash"

        strategy_obj = None
        strategy_path = None
        carousel_results = []
        n_ideas = max(n_carrosseis, n_scripts)
        deliverables = []

        run_json = out_dir / "_run.json"
        try:
            # Retentativa sem refazer a estratégia: carrega a que esta semana já usou
            if only and "strategy" not in only:
                try:
                    strategy_path = json.loads(run_json.read_text(encoding="utf-8"))["strategy_path"]
                    with open(strategy_path, encoding="utf-8") as f:
                        strategy_obj = json.load(f)
                    _pl_log(job_id, f"[RETRY] usando a estratégia {os.path.basename(strategy_path)}")
                except Exception as e:
                    raise RuntimeError(f"Não achei a estratégia desta semana para reaproveitar ({e}). Rode a semana completa.")
                cj0 = out_dir / "carousels.json"
                if cj0.exists() and "carrosseis" not in only:
                    carousel_results = json.loads(cj0.read_text(encoding="utf-8"))

            # ─── 1) STRATEGY ─────────────────────────────────────────
            if n_ideas > 0 and quer("strategy"):
                _pl_step(job_id, "strategy", "Gerar strategy (Gemini)")
                t0 = _time.time()
                try:
                    all_items = db_get_items(DEFAULT_DB_PATH, limit=2000)
                    items = ([x for x in all_items if x.get("url") in selected_urls]
                             if source == "selected" and selected_urls
                             else (reels_do_plano(DEFAULT_DB_PATH, my_username or _dono.arroba()) or all_items[:30]))
                    if not items:
                        raise RuntimeError("Sem items no DB. Rode o scraping antes.")
                    used_ideas = ideas_db_load()
                    prompt = build_strategy_prompt(
                        my_username, n_ideas, items,
                        prompt_context=prompt_context,
                        used_ideas=used_ideas,
                        include_video_grande=False,  # geramos vg separado abaixo
                    )
                    txt = _gemini_generate_json(client, model, prompt)
                    obj = _parse_gemini_json(txt)
                    if not obj.get("ideas"):
                        raise RuntimeError("Gemini retornou sem 'ideas'.")
                    obj["ideas"] = obj["ideas"][:n_ideas]
                    strategy_obj = obj
                    # Salva
                    ts = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                    strategy_path = os.path.join(STRATEGIES_DIR, f"strategy_{ts}.json")
                    with open(strategy_path, "w", encoding="utf-8") as f:
                        json.dump(strategy_obj, f, ensure_ascii=False, indent=2)
                    run_json.write_text(json.dumps({"strategy_path": strategy_path}, ensure_ascii=False), encoding="utf-8")
                    # Grava ideias no banco anti-repetição
                    ideas_db_save([{"title": i.get("title",""), "hook": i.get("hook",""), "angle": i.get("angle","")} for i in obj["ideas"]])
                    _pl_log(job_id, f"[STRATEGY] {len(obj['ideas'])} ideias geradas → {os.path.basename(strategy_path)}")
                    _pl_done(job_id, "strategy", elapsed=_time.time() - t0)
                except Exception as e:
                    _pl_err(job_id, "strategy", e); raise

            # ─── 2) VÍDEOS GRANDES via subprocess (gen_video_grande.py) ───
            import subprocess as _sp
            py_exe = sys.executable
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["GEMINI_API_KEY"] = gemini_key

            if n_video_grande > 0 and strategy_path and quer("video_grande_roteiro") and not strategy_obj.get("video_grande"):
                # A estratégia sai sem video_grande (etapa 1); aqui é a etapa 2, igual à geração manual.
                _pl_step(job_id, "video_grande_roteiro", "Roteiro do vídeo grande")
                t0 = _time.time()
                try:
                    titulos = [i.get("title", "") for i in strategy_obj.get("ideas", [])]
                    vg = _parse_gemini_json(_gemini_generate_json(
                        client, model, build_video_grande_prompt(my_username, titulos, prompt_context)))
                    if vg and "video_grande" in vg:
                        vg = vg["video_grande"]
                    if not vg:
                        raise RuntimeError("a IA não devolveu o roteiro do vídeo grande")
                    strategy_obj["video_grande"] = vg
                    with open(strategy_path, "w", encoding="utf-8") as f:
                        json.dump(strategy_obj, f, ensure_ascii=False, indent=2)
                    _pl_log(job_id, f"[VG] roteiro: {vg.get('title', '')}")
                    _pl_done(job_id, "video_grande_roteiro", elapsed=_time.time() - t0)
                except Exception as e:
                    _pl_err(job_id, "video_grande_roteiro", e); raise

            if n_video_grande > 0 and strategy_path:
                for i in range(1, n_video_grande + 1):
                    step_key = f"video_grande_{i}"
                    if not quer(step_key): continue
                    _pl_step(job_id, step_key, f"Vídeo grande #{i}")
                    t0 = _time.time()
                    try:
                        script = str(BASE_DIR / "pipeline" / "gen_video_grande.py")
                        proc = _sp.run(
                            [py_exe, script, strategy_path, str(out_dir / "scripts")],
                            capture_output=True, text=True, env=env, timeout=600
                        )
                        if proc.returncode != 0:
                            raise RuntimeError(f"gen_video_grande falhou: {proc.stderr[-500:] or proc.stdout[-500:]}")
                        _pl_log(job_id, f"[VG {i}/{n_video_grande}] gerado")
                        _pl_done(job_id, step_key, elapsed=_time.time() - t0)
                    except Exception as e:
                        _pl_err(job_id, step_key, e); raise

            # ─── 3) CARROSSEIS nos estilos atuais da Dra (skill carousel-dra v2 → PNG) ───
            carousel_results = carousel_results if only else []
            if n_carrosseis > 0 and strategy_path and quer("carrosseis"):
                _pl_step(job_id, "carrosseis", f"Gerar {n_carrosseis} carrosseis")
                t0 = _time.time()
                try:
                    script = str(BASE_DIR / "pipeline" / "gen_carrosseis_dra.py")
                    proc = _sp.run(
                        [py_exe, script, strategy_path, str(out_dir / "carrosseis"), str(n_carrosseis)],
                        capture_output=True, text=True, env=env, timeout=2400
                    )
                    if proc.returncode != 0:
                        raise RuntimeError(f"gen_carrosseis_dra falhou: {proc.stderr[-500:] or proc.stdout[-500:]}")
                    cj = out_dir / "carousels.json"
                    if not cj.exists():
                        raise RuntimeError("gen_carrosseis_dra não gravou carousels.json")
                    carousel_results = json.loads(cj.read_text(encoding="utf-8"))
                    _pl_log(job_id, f"[CARROSSEIS] {len(carousel_results.get('jobs', []))} gerados (PNG, estilos da Dra)")
                    _pl_done(job_id, "carrosseis", elapsed=_time.time() - t0)
                except Exception as e:
                    _pl_err(job_id, "carrosseis", e); raise

            # ─── 4) SCRIPTS DE REELS via subprocess (gen_full_scripts.py) ───
            if n_scripts > 0 and strategy_path and quer("scripts"):
                _pl_step(job_id, "scripts", f"Gerar {n_scripts} scripts de reels")
                t0 = _time.time()
                try:
                    script = str(BASE_DIR / "pipeline" / "gen_full_scripts.py")
                    proc = _sp.run(
                        [py_exe, script, strategy_path, str(out_dir / "scripts"), str(n_scripts)],
                        capture_output=True, text=True, env=env, timeout=1200
                    )
                    if proc.returncode != 0:
                        raise RuntimeError(f"gen_full_scripts falhou: {proc.stderr[-500:] or proc.stdout[-500:]}")
                    _pl_log(job_id, f"[SCRIPTS] {n_scripts} gerados")
                    _pl_done(job_id, "scripts", elapsed=_time.time() - t0)
                except Exception as e:
                    _pl_err(job_id, "scripts", e); raise

            # Se carousels.json não foi criado pelo subprocess, cria vazio
            if carousel_results and not (out_dir / "carousels.json").exists():
                (out_dir / "carousels.json").write_text(json.dumps(carousel_results, ensure_ascii=False, indent=2), encoding="utf-8")

            # ─── 5) ANÁLISE ────────────────────────────────────────────
            if include_analise and quer("analise"):
                _pl_step(job_id, "analise", "Análise de Concorrência")
                t0 = _time.time()
                try:
                    from starlette.testclient import TestClient
                    date_label = dt.datetime.strptime(week_date, "%Y-%m-%d").strftime("%d%b%Y").lower()
                    fname = f"Analise_Concorrencia_{_dono.get('prefixo_arquivos')}_{date_label}.html"
                    out_path = out_dir / fname
                    # "Como você está no seu nicho" (o mesmo da tarefa de domingo, sem mão humana).
                    # Se ele falhar, cai no relatório genérico antigo.
                    try:
                        from pipeline import analise_nicho as _nicho
                        rn = _nicho.montar(out_path, strategy_path, week_date)
                        _pl_log(job_id, f"[ANALISE] nicho: nota {rn['nota']} · textos {rn['textos']}")
                    except Exception as e_n:
                        _pl_log(job_id, f"[ANALISE] relatório do nicho falhou ({e_n}); usando o genérico")
                        with TestClient(app) as tc:
                            # simula login pra passar auth_gate
                            r = tc.get("/api/export/report", headers={"Cookie": "__internal=1"})
                            if r.status_code >= 400: raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
                            out_path.write_bytes(r.content)
                    kb = out_path.stat().st_size // 1024
                    deliverables.append({"type":"analise","name":"Análise","size_kb":kb,
                        "url": f"/api/weekly/serve?path={week_date}/{fname}"})
                    _pl_log(job_id, f"[ANALISE] {fname} ({kb} KB)")
                    _pl_done(job_id, "analise", elapsed=_time.time() - t0)
                except Exception as e:
                    _pl_err(job_id, "analise", e)  # não fatal

            # ─── 6) DASHBOARD REELS ────────────────────────────────────
            if include_dashboard and quer("dashboard"):
                _pl_step(job_id, "dashboard", "Dashboard de Reels")
                t0 = _time.time()
                try:
                    from starlette.testclient import TestClient
                    date_label = dt.datetime.strptime(week_date, "%Y-%m-%d").strftime("%d%b%Y").lower()
                    fname = f"Dashboard_Reels_{date_label}.html"
                    out_path = out_dir / fname
                    with TestClient(app) as tc:
                        todos = db_get_items(DEFAULT_DB_PATH, limit=2000)
                        reels = ([x for x in todos if x.get("url") in selected_urls]
                                 if source == "selected" and selected_urls else todos[:30])
                        r = tc.post("/api/export/reels", json={
                            "items": reels,
                            "my_username": my_username, "prompt_context": prompt_context})
                        if r.status_code >= 400: raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
                        out_path.write_bytes(r.content)
                    kb = out_path.stat().st_size // 1024
                    deliverables.append({"type":"dashboard","name":"Dashboard","size_kb":kb,
                        "url": f"/api/weekly/serve?path={week_date}/{fname}"})
                    _pl_log(job_id, f"[DASHBOARD] {fname} ({kb} KB)")
                    _pl_done(job_id, "dashboard", elapsed=_time.time() - t0)
                except Exception as e:
                    _pl_err(job_id, "dashboard", e)

            # ─── 7) PACOTE CLIENTE ─────────────────────────────────────
            if include_pacote and strategy_obj is not None and quer("pacote"):
                _pl_step(job_id, "pacote", "Pacote Cliente")
                t0 = _time.time()
                try:
                    import client_report as _cr
                    date_label = dt.datetime.strptime(week_date, "%Y-%m-%d").strftime("%d%b%Y").lower()
                    fname = f"Pacote_Cliente_{_dono.get('prefixo_arquivos')}_{date_label}.html"
                    out_path = out_dir / fname
                    _cr.generate_client_report(
                        strategy=strategy_obj,
                        carousel_results=carousel_results,
                        output_path=str(out_path),
                        week_start=week_date,
                        scripts_dir=str(out_dir / "scripts"),
                        embed=True,
                    )
                    kb = out_path.stat().st_size // 1024
                    deliverables.append({"type":"pacote","name":"Pacote Cliente","size_kb":kb,
                        "url": f"/api/weekly/serve?path={week_date}/{fname}"})
                    _pl_log(job_id, f"[PACOTE] {fname} ({kb} KB)")
                    _pl_done(job_id, "pacote", elapsed=_time.time() - t0)
                except Exception as e:
                    _pl_err(job_id, "pacote", e)

            _send(job_id, type="done", deliverables=deliverables, out_dir=str(out_dir))

        except Exception as fatal:
            _pl_log(job_id, f"[FATAL] {fatal}")
            _send(job_id, type="error", msg=str(fatal))

    threading.Thread(target=_worker, daemon=True).start()
    return {"job_id": job_id, "out_dir": str(out_dir)}


@app.get("/api/weekly/serve")
async def api_weekly_serve(path: str, dl: int = 0):
    """Serve arquivo dentro de exports/. dl=1 força download."""
    if ".." in path or path.startswith("/") or path.startswith("\\"):
        raise HTTPException(400, "path invalido")
    full = EXPORTS_ROOT / path
    if not full.exists() or not full.is_file():
        raise HTTPException(404, "arquivo não encontrado")
    ext = full.suffix.lower()
    mime = {
        ".html":"text/html; charset=utf-8", ".md":"text/markdown; charset=utf-8",
        ".json":"application/json", ".png":"image/png", ".jpg":"image/jpeg", ".jpeg":"image/jpeg",
        ".pptx":"application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }.get(ext, "application/octet-stream")
    if dl:
        return FileResponse(str(full), media_type=mime, filename=full.name)
    return FileResponse(str(full), media_type=mime, content_disposition_type="inline")


# ══════════════════════════════════════════════════════════════════════════════
#  ESTÚDIO DA DRA — dados das telas dela (Minha semana / Semanas / Perfil)
# ══════════════════════════════════════════════════════════════════════════════
_WEEK_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _dra_week_dirs():
    if not EXPORTS_ROOT.exists():
        return []
    return sorted([p for p in EXPORTS_ROOT.iterdir() if p.is_dir() and _WEEK_RE.match(p.name)],
                  key=lambda p: p.name, reverse=True)


def _md_meta(path: Path) -> dict:
    """Lê título/gancho/duração do cabeçalho de um roteiro .md."""
    out = {"titulo": "", "gancho": "", "duracao": ""}
    try:
        txt = path.read_text(encoding="utf-8", errors="replace")[:3000]
    except Exception:
        return out
    m = re.search(r"^#\s+(.+)$", txt, re.M)
    if m:
        t = re.sub(r"^[^\wÀ-ú]+", "", m.group(1)).strip()           # tira emoji inicial
        t = re.sub(r"^(Reel\s+\d+|Vídeo Grande)\s*[—-]\s*", "", t)   # tira "Reel 01 —"
        out["titulo"] = t.strip()
    for key, pats in (("gancho", [r"\*\*Gancho:\*\*\s*(.+)", r"\*\*Hook de abertura:\*\*\s*(.+)"]),
                      ("duracao", [r"\*\*Duração alvo:\*\*\s*([^|\n]+)", r"\*\*Duração:\*\*\s*(.+)"])):
        for p in pats:
            mm = re.search(p, txt)
            if mm:
                out[key] = mm.group(1).strip()
                break
    return out


def _miniatura(png: Path) -> Path:
    """JPEG 540px de um slide (cache em _mini/), para a tela não puxar o PNG de 1 MB."""
    mini = png.parent / "_mini" / (png.stem + ".jpg")
    try:
        if not mini.exists() or mini.stat().st_mtime < png.stat().st_mtime:
            from PIL import Image
            mini.parent.mkdir(exist_ok=True)
            im = Image.open(png).convert("RGB")
            im.thumbnail((540, 675))
            im.save(mini, "JPEG", quality=84, optimize=True, progressive=True)
        return mini
    except Exception:
        return png


def _dra_week(dirp: Path, mini: bool = True) -> dict:
    rel = dirp.name
    files = {f.name: f for f in dirp.iterdir() if f.is_file()}
    def _doc(prefix):
        hit = sorted([n for n in files if n.startswith(prefix) and n.endswith(".html")])
        return f"{rel}/{hit[-1]}" if hit else None

    # Carrosséis (carousels.json tem 2 formatos históricos)
    carros = []
    cj = dirp / "carousels.json"
    jobs = []
    if cj.exists():
        try:
            data = json.loads(cj.read_text(encoding="utf-8"))
            jobs = data.get("jobs", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        except Exception:
            jobs = []
    nomes_estilo = {"A": "Listra", "B": "Numerado", "C": "Denso"}
    for n, j in enumerate(jobs, 1):
        if not isinstance(j, dict) or not j.get("file"):
            continue
        if j.get("formato") == "png" and j.get("dir"):
            # carousel-dra v2: pasta com 01.png, 02.png… prontos para postar
            pasta = dirp / j["dir"]
            pngs = sorted(pasta.glob("[0-9][0-9].png")) if pasta.is_dir() else []
            st = j.get("style_used") or j.get("style") or ""
            minis = [_miniatura(p) for p in pngs] if mini else pngs
            carros.append({"titulo": j.get("title", ""), "estilo": st.capitalize(), "formato": "png",
                           "slides": len(pngs) or j.get("slides"),
                           "path": f"{rel}/{j['file']}",
                           "capa": minis[0].relative_to(EXPORTS_ROOT).as_posix() if minis else None,
                           "imagens": [f"{rel}/{j['dir']}/{p.name}" for p in pngs],
                           "miniaturas": [m.relative_to(EXPORTS_ROOT).as_posix() for m in minis],
                           "zip": f"/api/dra/carrossel/zip?data={rel}&n={j.get('idx') or n}"})
            continue
        st = (j.get("style_used") or j.get("style") or "")[:1].upper()
        carros.append({"titulo": j.get("title", ""), "estilo": nomes_estilo.get(st, st), "formato": "pptx",
                       "slides": j.get("slides"), "path": f"{rel}/carrosseis/{j['file']}"})
    if not carros and (dirp / "carrosseis").exists():
        for f in sorted((dirp / "carrosseis").glob("*.pptx")):
            st = f.name.split("_")[1][:1] if "_" in f.name else ""
            carros.append({"titulo": f.stem, "estilo": nomes_estilo.get(st, st), "slides": None,
                           "formato": "pptx", "path": f"{rel}/carrosseis/{f.name}"})

    # Roteiros
    reels, video = [], None
    sd = dirp / "scripts"
    if sd.exists():
        for f in sorted(sd.glob("*.md")):
            meta = _md_meta(f)
            meta["path"] = f"{rel}/scripts/{f.name}"
            if f.name.startswith("video_grande"):
                video = meta
            else:
                mnum = re.match(r"reel_(\d+)", f.name)
                meta["n"] = int(mnum.group(1)) if mnum else len(reels) + 1
                reels.append(meta)

    # Calendário: semana começa na segunda seguinte à geração; dia i = ideia i (reel + carrossel)
    gerado = dt.date.fromisoformat(rel)
    inicio = gerado + dt.timedelta(days=(7 - gerado.weekday()) % 7 or 7) if gerado.weekday() != 0 else gerado
    nomes = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
    cal = []
    for i in range(7):
        d = inicio + dt.timedelta(days=i)
        titulo = (reels[i]["titulo"] if i < len(reels) else (carros[i]["titulo"] if i < len(carros) else ""))
        cal.append({"dia": nomes[i], "data": d.isoformat(), "titulo": titulo,
                    "reel": i < len(reels), "carrossel": i < len(carros),
                    "video_grande": (i == 6 and video is not None)})

    return {
        "data": rel, "inicio": inicio.isoformat(),
        "gerado_em": dt.datetime.fromtimestamp(
            (files[_doc("Pacote_Cliente_").split("/")[-1]] if _doc("Pacote_Cliente_")
             else (cj if cj.exists() else dirp)).stat().st_mtime).isoformat(timespec="minutes"),
        "carrosseis": carros, "reels": reels, "video_grande": video, "calendario": cal,
        "documentos": {"pacote": _doc("Pacote_Cliente_"), "analise": _doc("Analise_Concorrencia_"),
                       "dashboard": _doc("Dashboard_"), "perfil": _doc("Auto_Analise_"),
                       "mes": _ultimo_relatorio_mes()},
    }


def _ultimo_relatorio_mes() -> str:
    """O Relatório do mês mais novo (fica na pasta do dia em que foi gerado, não na da semana)."""
    if not EXPORTS_ROOT.exists():
        return ""
    achados = sorted(EXPORTS_ROOT.glob("mensal/*/Relatorio_do_mes_*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
    return achados[0].relative_to(EXPORTS_ROOT).as_posix() if achados else ""


@app.post("/api/relatorio/mes")
def api_relatorio_mes(dias: int = 30):
    """Gera o Relatório do mês (oficial + público + concorrentes + testes). Leva poucos segundos."""
    import relatorio_conta as _rel
    r = _rel.gerar(max(7, min(int(dias), 180)))
    if not r.get("ok"):
        return {"ok": False, "erro": r.get("erro") or "Não consegui gerar o relatório."}
    return {"ok": True, "path": Path(r["path"]).resolve().relative_to(EXPORTS_ROOT.resolve()).as_posix()}


THUMBS_DIR = Path(DEFAULT_OUT_DIR) / "thumbs"
_THUMB_LOCK = threading.Lock()


@app.get("/api/thumb")
def api_thumb(url: str):
    """Capa do reel guardada no PC.

    O link de imagem do Instagram vence em poucos dias, por isso a tabela de
    Resultados perdia as fotinhas. Aqui a capa é baixada uma vez (enquanto o link
    vale) ou tirada do próprio vídeo baixado (ffmpeg), e fica em ig_scrape_out/thumbs/.
    """
    import hashlib, subprocess, urllib.request
    nome = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20] + ".jpg"
    alvo = THUMBS_DIR / nome
    if alvo.is_file() and alvo.stat().st_size > 0:
        return FileResponse(str(alvo), media_type="image/jpeg", headers={"Cache-Control": "max-age=604800"})
    item = next((x for x in db_get_items(DEFAULT_DB_PATH, limit=5000) if x.get("url") == url), None)
    if not item:
        raise HTTPException(404, "Reel não encontrado.")
    with _THUMB_LOCK:
        THUMBS_DIR.mkdir(parents=True, exist_ok=True)
        if not alvo.is_file():
            tmp = alvo.with_suffix(".tmp.jpg")
            vid = item.get("video_path") or ""
            try:
                if vid and os.path.isfile(vid):
                    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", vid,
                                    "-frames:v", "1", "-vf", "scale=240:-2", "-q:v", "4", str(tmp)],
                                   timeout=30, check=True)
                elif item.get("thumb"):
                    req = urllib.request.Request(item["thumb"], headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=15) as r:
                        tmp.write_bytes(r.read())
                if tmp.is_file() and tmp.stat().st_size > 0:
                    tmp.replace(alvo)
            except Exception:
                pass
            finally:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
    if not alvo.is_file():
        raise HTTPException(404, "Sem capa para este reel.")
    return FileResponse(str(alvo), media_type="image/jpeg", headers={"Cache-Control": "max-age=604800"})


@app.get("/api/dra/semanas")
def api_dra_semanas():
    # Duas pastas podem cair na mesma semana (ex.: gerada no domingo e refeita na
    # segunda). A lista mostra a mais nova; as outras viram "versões anteriores".
    out, por_inicio = [], {}
    for d in _dra_week_dirs():   # mais nova primeiro
        w = _dra_week(d, mini=False)   # lista só conta; miniatura é feita quando a semana abre
        if w["inicio"] in por_inicio:
            por_inicio[w["inicio"]]["anteriores"].append(w["data"])
            continue
        item = {"data": w["data"], "inicio": w["inicio"], "carrosseis": len(w["carrosseis"]),
                "reels": len(w["reels"]), "video_grande": bool(w["video_grande"]),
                "documentos": w["documentos"], "anteriores": []}
        por_inicio[w["inicio"]] = item
        out.append(item)
    return {"semanas": out}


@app.get("/api/dra/semana")
def api_dra_semana(data: str = ""):
    dirs = _dra_week_dirs()
    if not dirs:
        raise HTTPException(404, "Nenhuma semana preparada ainda.")
    if data:
        if not _WEEK_RE.match(data) or not (EXPORTS_ROOT / data).is_dir():
            raise HTTPException(404, "Semana não encontrada.")
        pasta = EXPORTS_ROOT / data
    else:
        pasta = dirs[0]
    w = _dra_week(pasta)
    p = _arquivo_estrategia_da_semana(pasta)
    w["plano"] = p.name if p else None   # o plano (estratégia) que gerou a semana
    return w


@app.get("/api/dra/semana/baixar")
def api_dra_semana_baixar(data: str):
    """O que a Dra baixa da semana: o Pacote em HTML (tudo dentro, com o editor de carrossel).
    Pacote antigo sem o editor ganha o editor aqui (o resto do arquivo fica igual; o anterior
    vai para _historico/). Semana sem pacote cai no zip."""
    if not _WEEK_RE.match(data) or not (EXPORTS_ROOT / data).is_dir():
        raise HTTPException(404, "Semana não encontrada.")
    base = EXPORTS_ROOT / data
    pacotes = sorted(base.glob("Pacote_Cliente_*.html"))
    if not pacotes:
        return api_dra_semana_zip(data)
    pac = pacotes[-1]
    html = pac.read_text(encoding="utf-8")
    if 'id="edc-dados"' not in html:
        import shutil
        novo = _ed.embutir_no_pacote(html, base)
        if novo != html:
            hist = base / "_historico"
            hist.mkdir(exist_ok=True)
            shutil.copy2(pac, hist / f"{pac.stem}_sem_editor_{dt.datetime.now():%Y-%m-%d_%H-%M-%S}.html")
            pac.write_text(novo, encoding="utf-8")
    return FileResponse(str(pac), media_type="text/html; charset=utf-8", filename=pac.name,
                        headers={"Cache-Control": "no-store"})


@app.get("/api/dra/semana/zip")
def api_dra_semana_zip(data: str):
    import zipfile, io
    if not _WEEK_RE.match(data) or not (EXPORTS_ROOT / data).is_dir():
        raise HTTPException(404, "Semana não encontrada.")
    base = EXPORTS_ROOT / data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in base.rglob("*"):
            if (f.is_file() and "_novo_visual" not in f.parts and "_historico" not in f.parts
                    and "livre" not in f.parts
                    and not f.name.startswith("Dashboard_")
                    and f.suffix.lower() in (".pptx", ".md", ".html", ".png")):
                z.write(f, f.relative_to(base))
    # Response direto: StreamingResponse(BytesIO) manda o binário "linha a linha" (40 s para 35 MB)
    from fastapi.responses import Response
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="semana_{data}.zip"'})


@app.get("/api/dra/carrossel/zip")
def api_dra_carrossel_zip(data: str, n: int):
    """Os PNGs de UM carrossel, prontos para postar."""
    import zipfile, io
    if not _WEEK_RE.match(data) or not (EXPORTS_ROOT / data).is_dir():
        raise HTTPException(404, "Semana não encontrada.")
    car = [c for c in _dra_week(EXPORTS_ROOT / data, mini=False)["carrosseis"] if c.get("formato") == "png"]
    alvo = next((c for c in car if c["zip"].endswith(f"&n={n}")), None)
    if not alvo or not alvo["imagens"]:
        raise HTTPException(404, "Carrossel não encontrado.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for p in alvo["imagens"]:
            z.write(EXPORTS_ROOT / p, Path(p).name)
    nome = re.sub(r"[^\w-]+", "_", Path(alvo["imagens"][0]).parent.name)[:60]
    # Response direto: StreamingResponse(BytesIO) manda o binário "linha a linha" (lento)
    from fastapi.responses import Response
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="carrossel_{nome}.zip"'})


# ══════════════════════════════════════════════════════════════════════════════
#  EDITOR DE CARROSSEL — a Dra edita o carrossel pronto e o Lumio refaz PNGs e pacote
# ══════════════════════════════════════════════════════════════════════════════
import editor_carrossel as _ed


def _arquivo_estrategia_da_semana(semana: Path):
    """O arquivo da estratégia que gerou a semana: _run.json (semanas novas) ou o que mais bate nos títulos."""
    rj = semana / "_run.json"
    if rj.exists():
        try:
            p = Path(json.loads(rj.read_text(encoding="utf-8"))["strategy_path"])
            if p.is_file():
                return p
        except Exception:
            pass
    cj = semana / "carousels.json"
    if not cj.exists():
        return None
    try:
        d = json.loads(cj.read_text(encoding="utf-8"))
    except Exception:
        return None
    norm = lambda t: re.sub(r"\W+", " ", (t or "").lower()).strip()
    alvo = {norm(j.get("title")) for j in (d.get("jobs", []) if isinstance(d, dict) else d) if isinstance(j, dict)}
    melhor, nota = None, 0
    for p in sorted(Path(STRATEGIES_DIR).glob("strategy_*.json")):
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        n = sum(norm(i.get("title")) in alvo for i in s.get("ideas", []))
        if n >= nota and n:
            melhor, nota = p, n
    return melhor


def _estrategia_da_semana(semana: Path):
    p = _arquivo_estrategia_da_semana(semana)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p else None
    except Exception:
        return None


def _refazer_pacote(semana: Path) -> bool:
    """Refaz o Pacote_Cliente da semana com os carrosséis como estão agora."""
    pacotes = sorted(semana.glob("Pacote_Cliente_*.html"))
    estr = _estrategia_da_semana(semana)
    if not pacotes or not estr:
        return False
    import importlib
    import client_report as _cr
    importlib.reload(_cr)
    d = dt.date.fromisoformat(semana.name)
    inicio = d if d.weekday() == 0 else d + dt.timedelta(days=(7 - d.weekday()) % 7 or 7)
    _cr.generate_client_report(
        strategy=estr, carousel_results=json.loads((semana / "carousels.json").read_text(encoding="utf-8")),
        output_path=str(pacotes[-1]), week_start=inicio.isoformat(),
        scripts_dir=str(semana / "scripts") if (semana / "scripts").is_dir() else None, embed=True)
    return True


def _ed_erro(e):
    raise HTTPException(400 if isinstance(e, _ed.ErroEditor) else 500, str(e))


@app.get("/api/editor/abrir")
def api_editor_abrir(pasta: str):
    try:
        return _ed.abrir(pasta)
    except Exception as e:
        _ed_erro(e)


@app.post("/api/editor/previa")
def api_editor_previa(body: dict):
    try:
        return {"html": _ed.previa(body.get("roteiro") or {}, int(body.get("i") or 1))}
    except Exception as e:
        _ed_erro(e)


@app.get("/api/editor/fonte/{nome}")
def api_editor_fonte(nome: str):
    try:
        return FileResponse(_ed.arquivo_fonte(nome), headers={"Cache-Control": "max-age=86400"})
    except Exception as e:
        _ed_erro(e)


@app.get("/api/editor/foto/{nome}")
def api_editor_foto(nome: str):
    try:
        return FileResponse(_ed.arquivo_foto(nome), headers={"Cache-Control": "max-age=3600"})
    except Exception as e:
        _ed_erro(e)


@app.post("/api/editor/salvar")
def api_editor_salvar(body: dict):
    try:
        return _ed.salvar(body.get("pasta", ""), body.get("roteiro") or {}, body.get("titulo") or "",
                          refazer_pacote=_refazer_pacote)
    except Exception as e:
        _ed_erro(e)


@app.post("/api/editor/original")
def api_editor_original(body: dict):
    try:
        return _ed.restaurar_original(body.get("pasta", ""), refazer_pacote=_refazer_pacote)
    except Exception as e:
        _ed_erro(e)


@app.get("/api/editor/livre/abrir")
def api_editor_livre_abrir(pasta: str):
    try:
        r = _ed.livre_abrir(pasta)
        r["imagens"] = _ed.livre_imagens(pasta)
        return r
    except Exception as e:
        _ed_erro(e)


@app.post("/api/editor/livre/salvar")
def api_editor_livre_salvar(body: dict):
    try:
        return _ed.livre_salvar(body.get("pasta", ""), body.get("slides") or [], body.get("titulo") or "",
                                refazer_pacote=_refazer_pacote)
    except Exception as e:
        _ed_erro(e)


@app.post("/api/editor/livre/descartar")
def api_editor_livre_descartar(body: dict):
    try:
        return _ed.livre_descartar(body.get("pasta", ""), refazer_pacote=_refazer_pacote)
    except Exception as e:
        _ed_erro(e)


@app.post("/api/editor/livre/imagem")
def api_editor_livre_imagem(body: dict):
    try:
        return _ed.livre_imagem(body.get("pasta", ""), body.get("nome", ""), body.get("dados", ""))
    except Exception as e:
        _ed_erro(e)


@app.get("/api/editor/livre/img")
def api_editor_livre_img(pasta: str, nome: str):
    try:
        return FileResponse(_ed.arquivo_img_livre(pasta, nome), headers={"Cache-Control": "max-age=86400"})
    except Exception as e:
        _ed_erro(e)


_VENDOR = {"grapes.min.js": "application/javascript", "grapes.min.css": "text/css"}


@app.get("/vendor/grapesjs/{nome}")
def vendor_grapesjs(nome: str):
    """GrapesJS (BSD-3) guardado no projeto: o editor livre funciona sem internet."""
    if nome not in _VENDOR:
        raise HTTPException(404, "Arquivo não encontrado.")
    return FileResponse(str(BASE_DIR / "vendor" / "grapesjs" / nome), media_type=_VENDOR[nome],
                        headers={"Cache-Control": "max-age=604800"})


@app.get("/api/dra/perfil")
def api_dra_perfil(user: str = ""):
    import importlib
    sys.path.insert(0, str(BASE_DIR))
    mod = importlib.import_module("pipeline.auto_analysis")
    importlib.reload(mod)
    data = mod.build_analysis((user or _dono.arroba()).lstrip("@"))
    if not data:
        raise HTTPException(404, "Ainda não há reels suficientes para analisar.")
    return data


# ══════════════════════════════════════════════════════════════════════════════
#  INSIGHTS PRIVADOS — scraping via Selenium logado como dono da conta
# ══════════════════════════════════════════════════════════════════════════════
def _ensure_insights_table():
    con = sqlite3.connect(DEFAULT_DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS ig_items_insights (
        url TEXT PRIMARY KEY,
        user TEXT,
        views INTEGER,
        reach INTEGER,
        total_interactions INTEGER,
        reel_interactions INTEGER,
        likes INTEGER,
        comments INTEGER,
        saves INTEGER,
        shares INTEGER,
        engaged_accounts INTEGER,
        profile_activity INTEGER,
        follows_from_post INTEGER,
        scraped_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    con.commit()
    con.close()

_ensure_insights_table()

@app.get("/api/insights/list")
async def api_insights_list(user: Optional[str] = None):
    """Lista insights ja coletados."""
    con = sqlite3.connect(DEFAULT_DB_PATH)
    con.row_factory = sqlite3.Row
    q = "SELECT * FROM ig_items_insights"
    params: list = []
    if user:
        q += " WHERE user = ?"
        params.append(user.lstrip("@"))
    q += " ORDER BY scraped_at DESC"
    rows = con.execute(q, params).fetchall()
    con.close()
    return {"insights": [dict(r) for r in rows]}


def _insights_prof(user: str) -> Path:
    """Chrome só da conta dona dos Insights. Separado do Chrome do scraping (maquina.conta_scraping()):
    se a conta do dono ficasse no Chrome do scraping, seria a conta dele vasculhando concorrentes."""
    return BASE_DIR / f"chrome_profile_insights_{user}"


def _insights_conectado(user: str) -> bool:
    d = _insights_prof(user)
    return d.exists() and ((d / "Default" / "Network" / "Cookies").exists() or (d / "Default" / "Cookies").exists())


@app.get("/api/insights/status")
async def api_insights_status(user: str):
    user = user.strip().lstrip("@")
    return {"user": user, "conectado": _insights_conectado(user) or (bool(user) and user == maquina.conta_scraping()),
            "perfil": str(_insights_prof(user))}


@app.post("/api/insights/conectar/{job_id}")
async def api_insights_conectar(job_id: str, request: Request):
    """Abre um Chrome separado para a dona da conta entrar UMA vez (login manual, 15 min)."""
    _job(job_id)
    body = await request.json()
    user = (body.get("user") or "").strip().lstrip("@")
    if not user:
        raise HTTPException(400, "Informe a conta")
    out = BASE_DIR / "insights_sessoes" / user
    out.mkdir(parents=True, exist_ok=True)
    params = {"profile_dir": str(_insights_prof(user)), "out_dir": str(out)}
    asyncio.get_event_loop().run_in_executor(_pool, _do_login, job_id, params)
    return {"ok": True, "perfil": params["profile_dir"]}


@app.post("/api/insights/scrape/{job_id}")
async def api_insights_scrape(job_id: str, request: Request):
    """
    Roda scraping de Insights privados nos reels do usuário logado (owner do Chrome profile).
    Body: {"user": "<conta>", "limit": 20, "urls": [...] (opt)}
    """
    _job(job_id)
    body = await request.json()
    user = (body.get("user") or "").strip().lstrip("@")
    limit = int(body.get("limit") or 20)
    urls_override = body.get("urls") or []

    if not user and not urls_override:
        raise HTTPException(400, "Informe 'user' ou 'urls'")

    # Determina URLs a raspar
    if urls_override:
        urls = urls_override[:limit]
    else:
        con = sqlite3.connect(DEFAULT_DB_PATH)
        rows = con.execute(
            "SELECT url FROM ig_items_all WHERE user = ? ORDER BY views DESC LIMIT ?",
            (user, limit)
        ).fetchall()
        con.close()
        urls = [r[0] for r in rows]

    if not urls:
        raise HTTPException(400, f"Nenhum reel encontrado para @{user}")

    def _worker():
        import time as _time
        try:
            import lumio as ig_mod
            sys.path.insert(0, str(BASE_DIR / "pipeline"))
            from insights_scraper import scrape_reel_insights

            if _insights_conectado(user):
                profile_dir = str(_insights_prof(user))
            elif user and user == maquina.conta_scraping():
                profile_dir = _boot_settings.get("profileDir") or DEFAULT_PROF_DIR
            else:
                _send(job_id, type="error", msg=f"A conta @{user} ainda não foi conectada. Clique em 'Conectar conta' e entre nela uma vez.")
                return
            _send(job_id, type="log", msg=f"[INSIGHTS] Abrindo Chrome ({profile_dir})...")
            driver = ig_mod.make_driver(profile_dir, None, headless=False)

            _send(job_id, type="log", msg=f"[INSIGHTS] Rodando em {len(urls)} reels de @{user}")
            con = sqlite3.connect(DEFAULT_DB_PATH)
            ok, fail = 0, 0
            for i, url in enumerate(urls, 1):
                pct = int(i / len(urls) * 100)
                _send(job_id, type="progress", pct=pct, msg=f"[{i}/{len(urls)}] {url}")
                try:
                    m = scrape_reel_insights(driver, url,
                                            log=lambda s: _send(job_id, type="log", msg=s))
                    # Só grava se pelo menos 1 métrica veio
                    numeric = {k: v for k, v in m.items()
                               if k in ("views","reach","total_interactions","reel_interactions",
                                       "likes","comments","saves","shares","engaged_accounts",
                                       "profile_activity","follows_from_post")}
                    if not numeric:
                        _send(job_id, type="log", msg=f"   ✗ Nada extraído (talvez não seja dono?)")
                        fail += 1
                        continue
                    fields = ["url","user"] + list(numeric.keys())
                    vals = [url, user] + list(numeric.values())
                    placeholders = ",".join("?" for _ in fields)
                    update_set = ",".join(f"{f}=excluded.{f}" for f in fields if f != "url")
                    con.execute(
                        f"INSERT INTO ig_items_insights({','.join(fields)}) VALUES ({placeholders}) "
                        f"ON CONFLICT(url) DO UPDATE SET {update_set}, scraped_at=CURRENT_TIMESTAMP",
                        vals
                    )
                    con.commit()
                    ok += 1
                except Exception as e:
                    _send(job_id, type="log", msg=f"   ✗ ERRO: {e}")
                    fail += 1
                _time.sleep(3)  # delay entre reels
            con.close()
            try: driver.quit()
            except: pass
            _send(job_id, type="done", msg=f"OK: {ok} sucesso, {fail} falha")
        except Exception as fatal:
            _send(job_id, type="error", msg=str(fatal))

    threading.Thread(target=_worker, daemon=True).start()
    return {"job_id": job_id, "urls_count": len(urls)}


# ══════════════════════════════════════════════════════════════════════════════
#  FILL TRANSCRIPTS — roda gemini_analyze_video em items que estao sem transcript
# ══════════════════════════════════════════════════════════════════════════════
@app.post("/api/transcripts/fill/{job_id}")
async def api_transcripts_fill(job_id: str, request: Request):
    """Baixa video + Gemini pra items sem transcript. Body: {user?, only_missing: true, limit: 20}"""
    _job(job_id)
    body = await request.json()
    user = (body.get("user") or "").strip().lstrip("@")
    only_missing = bool(body.get("only_missing", True))
    limit = int(body.get("limit") or 20)
    import transcricao_local as _tl
    modo = body.get("modo") or "visual"
    if modo not in _tl.MODOS:
        raise HTTPException(400, f"Modo desconhecido: {modo}")

    con = sqlite3.connect(DEFAULT_DB_PATH)
    q = "SELECT url, user, views FROM ig_items"
    conds = []
    params: list = []
    if user:
        conds.append("user = ?"); params.append(user)
    if only_missing:
        conds.append("(transcript IS NULL OR transcript = '')")
    if conds:
        q += " WHERE " + " AND ".join(conds)
    q += " ORDER BY views DESC LIMIT ?"
    params.append(limit)
    rows = con.execute(q, params).fetchall()
    con.close()

    if not rows:
        raise HTTPException(400, "Nenhum reel a processar")

    def _worker():
        import tempfile
        import lumio as ig_mod
        import yt_dlp
        gemini_key = os.environ.get("GEMINI_API_KEY","") or (_boot_settings.get("geminiKey") or "")
        if modo == "gemini" and not gemini_key:
            _send(job_id, type="error", msg="Gemini API Key ausente"); return
        _send(job_id, type="log", msg=f"Modo: {_tl.MODOS[modo]}")
        cookie = str(BASE_DIR / "cookie.txt")
        con = sqlite3.connect(DEFAULT_DB_PATH)
        ok, fail = 0, 0
        for i, (url, u, views) in enumerate(rows, 1):
            pct = int(i / len(rows) * 100)
            _send(job_id, type="progress", pct=pct, msg=f"[{i}/{len(rows)}] @{u} · {views} views")
            with tempfile.TemporaryDirectory() as tmp:
                fpath = os.path.join(tmp, "v.mp4")
                opts = {
                    "outtmpl": fpath, "noplaylist": True, "quiet": True, "no_warnings": True,
                    "merge_output_format": "mp4",
                    "format": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
                    "http_headers": {"User-Agent": "Mozilla/5.0", "Accept-Language": "pt-BR,pt;q=0.9"},
                }
                if os.path.exists(cookie): opts["cookiefile"] = cookie
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        ydl.extract_info(url, download=True)
                except Exception as e:
                    _send(job_id, type="log", msg=f"   ✗ yt-dlp: {e}"); fail += 1; continue
                mp4 = fpath if (os.path.exists(fpath) and os.path.getsize(fpath) > 10_000) else None
                if not mp4:
                    cands = list(Path(tmp).glob("*.mp4"))
                    mp4 = str(cands[0]) if cands else None
                if not mp4:
                    _send(job_id, type="log", msg="   ✗ SKIP: sem mp4"); fail += 1; continue
                try:
                    r = _tl.analisar(mp4, modo, gemini_key, tmp=tmp,
                                     log=lambda m: _send(job_id, type="log", msg=m))
                    tx = (r.get("transcript") or "").strip()
                    ha = (r.get("hook_analysis") or "").strip()
                    if not tx and not ha:
                        _send(job_id, type="log", msg="   ✗ resposta vazia"); fail += 1; continue
                    con.execute(
                        "UPDATE ig_items SET transcript=?, hook_analysis=? WHERE url=?",
                        (tx, ha, url),
                    )
                    con.commit()
                    ok += 1
                    _send(job_id, type="log", msg=f"   ✓ {r.get('motor', '')} · tx={len(tx)} ha={len(ha)}")
                except Exception as e:
                    _send(job_id, type="log", msg=f"   ✗ {e}"); fail += 1
        con.close()
        _send(job_id, type="done", msg=f"OK: {ok} sucesso · {fail} falha")

    threading.Thread(target=_worker, daemon=True).start()
    return {"job_id": job_id, "count": len(rows)}


if __name__ == "__main__":
    import socket
    try:
        local_ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        local_ip = "127.0.0.1"

    # Windows cp1252 nao aguenta chars unicode "wide" - uso ASCII plain pra
    # nao quebrar em `python server.py` sem PYTHONIOENCODING=utf-8.
    bar = "=" * 55
    print("\n" + bar)
    print("  Lumio - Plataforma de Inteligencia Instagram")
    print(bar)
    print(f"  Local:      http://localhost:{PORT}")
    print(f"  Rede local: http://{local_ip}:{PORT}")
    print(f"  lumio.py: {'[OK]' if INSTAOS_OK else '[FALTA] (coloque na mesma pasta)'}")
    print(f"  Gemini:     {'[OK]' if _genai else '[FALTA] pip install google-genai'}")
    print("  Ctrl+C para encerrar")
    print(bar + "\n")

    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
