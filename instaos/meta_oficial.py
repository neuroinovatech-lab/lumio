"""
Números oficiais do Instagram da Dra — API oficial da Meta ("Instagram API com login do Instagram").

O mesmo caminho que o Windsor.ai usa: lê o que só a dona da conta enxerga (alcance, quem é ou não
seguidor, salvamentos, compartilhamentos, tempo assistido, quantos pularam o reel, quem seguiu depois).
Só funciona para a conta DELA. Concorrentes continuam no scraping público, porque a Meta não libera
dados de outras contas para ninguém.

Diferença a favor do Lumio: a Meta só entrega os números diários da conta dos últimos 30 dias e os
Stories só nas 24 h em que estão no ar. Aqui tudo é guardado em ig_scrape_out/oficial.sqlite3,
então o histórico não some.

Regras:
- SÓ dado medido. Dia sem leitura fica sem linha; nada é estimado.
- O código de acesso (token) fica só em meta_config.json, neste computador. Nunca vai para tela,
  log, relatório exportado ou repositório. Renova sozinho (vale 60 dias; renovamos a cada 7).
- Sem dependência nova: só urllib.

Uso direto:  python meta_oficial.py coletar      (tudo)
             python meta_oficial.py stories      (só os Stories no ar)
             python meta_oficial.py status
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _quem_e_o_dono() -> str:
    """Quem é o dono, para o prompt das perguntas (texto próprio em dono/textos/ ou montado)."""
    import dono
    d = dono.carregar()
    quem = d.get("profissao") or "um perfil"
    if d.get("nicho"):
        quem += f" que fala sobre {d['nicho']}"
    return dono.texto("OFICIAL_PERGUNTAS_QUEM", quem)
CFG_PATH = BASE / "meta_config.json"
DB_PATH = BASE / "ig_scrape_out" / "oficial.sqlite3"
LOG_PATH = BASE / "logs" / "oficial.log"

API = "https://graph.instagram.com"
# Apps novos da Meta só têm o "login unificado": o código começa com EAA e a API é a do Facebook,
# com as mesmas métricas do Instagram. meta_config.json → "api": "facebook" escolhe esta.
API_FACEBOOK = "https://graph.facebook.com"
VERSAO = "v27.0"
BRT = dt.timezone(dt.timedelta(hours=-3))   # Brasília, sem horário de verão desde 2019

# Métricas por tipo de publicação (doc da Meta, dez/2026). As que a Meta recusar são descobertas
# sozinhas e lembradas em meta_config.json → "metricas_ok", sem quebrar a coleta.
METRICAS_MIDIA = {
    "REELS": ["reach", "views", "likes", "comments", "saved", "shares", "total_interactions", "reposts",
              "ig_reels_avg_watch_time", "ig_reels_video_view_total_time", "reels_skip_rate",
              "crossposted_views", "facebook_views"],
    "FEED":  ["reach", "views", "likes", "comments", "saved", "shares", "total_interactions", "reposts",
              "follows", "profile_visits", "profile_activity"],
    "STORY": ["reach", "views", "replies", "shares", "total_interactions", "follows", "profile_visits",
              "link_clicks", "navigation"],
}
# Conta, por dia (metric_type=total_value).
METRICAS_CONTA = ["reach", "views", "accounts_engaged", "total_interactions", "likes", "comments",
                  "saves", "shares", "replies", "reposts", "profile_links_taps"]
# (métrica, quebra) → guardadas como "metrica:VALOR_DA_QUEBRA", ex.: reach:NON_FOLLOWER
# views: pelo login do Instagram a quebra se chama follower_type; pelo do Facebook, follow_type.
# As duas dão as mesmas chaves (views:FOLLOWER…); a que a Meta recusar sai da lista sozinha.
QUEBRAS_CONTA = [("reach", "follow_type"), ("views", "follower_type"), ("views", "follow_type"),
                 ("follows_and_unfollows", "follow_type")]
# Só existem em reel que também foi postado no Facebook; nos outros a Meta recusa o pedido inteiro.
_METRICAS_SO_CRUZADO = ("crossposted_views", "facebook_views")

ERROS_LIMITE = {4, 17, 32, 613, 80002}
_PERFIL = ("seguidores", "seguindo", "publicacoes")   # medidos na hora da leitura, não são métricas do dia
_lock = threading.Lock()
_retestado: set = set()


class ErroMeta(Exception):
    def __init__(self, msg, code=None, sub=None):
        super().__init__(msg)
        self.code, self.sub = code, sub


class TokenInvalido(ErroMeta):
    pass


class LimiteMeta(ErroMeta):
    pass


# ── config ────────────────────────────────────────────────────────────────────
def _cfg() -> dict:
    try:
        return json.loads(CFG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _salvar_cfg(c: dict):
    tmp = CFG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CFG_PATH)


def _agora() -> dt.datetime:
    return dt.datetime.now(BRT)


def _iso(d: dt.datetime) -> str:
    return d.astimezone(BRT).isoformat(timespec="seconds")


def _log(msg: str):
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"{_agora():%Y-%m-%d %H:%M:%S} {msg}\n")


# ── HTTP ──────────────────────────────────────────────────────────────────────
def _get(caminho: str, params: dict | None = None, token: str | None = None, versao=True,
         api: str | None = None) -> dict:
    c = _cfg() if (not token or not api) else {}
    token = token or c.get("token")
    raiz = API_FACEBOOK if (api or c.get("api")) == "facebook" else API
    if not token:
        raise TokenInvalido("A conta do Instagram não está ligada.")
    p = dict(params or {})
    p["access_token"] = token
    url = f"{raiz}/{VERSAO + '/' if versao else ''}{caminho.lstrip('/')}?{urllib.parse.urlencode(p)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Lumio/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8")).get("error", {})
        except Exception:
            err = {}
        code, sub = err.get("code"), err.get("error_subcode")
        msg = err.get("error_user_msg") or err.get("message") or f"HTTP {e.code}"
        if code == 190:
            raise TokenInvalido(f"O código de acesso não vale mais ({msg}).", code, sub)
        if code in ERROS_LIMITE:
            raise LimiteMeta(f"Limite de chamadas da Meta ({msg}).", code, sub)
        raise ErroMeta(msg, code, sub)
    except urllib.error.URLError as e:
        raise ErroMeta(f"Sem conexão com a Meta ({e.reason}).")


# ── banco ─────────────────────────────────────────────────────────────────────
def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS conta_dia (
            day TEXT NOT NULL, metrica TEXT NOT NULL, valor REAL,
            coletado_em TEXT NOT NULL, PRIMARY KEY (day, metrica));
        CREATE TABLE IF NOT EXISTS midia (
            id TEXT PRIMARY KEY, produto TEXT, tipo TEXT, timestamp TEXT, permalink TEXT,
            legenda TEXT, curtidas INTEGER, comentarios INTEGER,
            primeira_coleta TEXT, insights_em TEXT, insights_erro TEXT);
        CREATE TABLE IF NOT EXISTS midia_metrica (
            id TEXT NOT NULL, metrica TEXT NOT NULL, valor REAL,
            coletado_em TEXT NOT NULL, PRIMARY KEY (id, metrica));
        -- Foto dos números de cada publicação quando ela completa 24 h e 7 dias, para comparar
        -- posts na MESMA idade (um post de ontem não pode ser comparado com um de um mês atrás).
        CREATE TABLE IF NOT EXISTS midia_marco (
            id TEXT NOT NULL, marco_h INTEGER NOT NULL, metrica TEXT NOT NULL, valor REAL,
            idade_h REAL, coletado_em TEXT NOT NULL, PRIMARY KEY (id, marco_h, metrica));
        -- Texto dos comentários (sem nome de quem comentou: só o que precisamos para achar as perguntas).
        CREATE TABLE IF NOT EXISTS comentario (
            id TEXT PRIMARY KEY, midia_id TEXT, texto TEXT, timestamp TEXT, curtidas INTEGER,
            coletado_em TEXT NOT NULL);
    """)
    return con


# ── conectar / status ─────────────────────────────────────────────────────────
_CAMPOS_PERFIL = "username,followers_count,follows_count,media_count"


def _achar_conta_facebook(token: str, conta_id: str = "") -> dict:
    """Código do login unificado (EAA): descobre a conta do Instagram que ele lê.
    Tenta, nesta ordem: o ID informado, o próprio "me" e as Páginas ligadas a contas do Instagram."""
    tentativas = []
    if conta_id:
        tentativas.append(conta_id)
    try:
        me = _get("me", {"fields": "id," + _CAMPOS_PERFIL}, token=token, api="facebook")
        if me.get("username"):
            return me
    except TokenInvalido:
        raise
    except ErroMeta:
        pass
    try:  # login unificado: o "me" é o usuário do sistema; as contas liberadas ficam aqui
        lib = _get("me/assigned_instagram_accounts", {"fields": "id"}, token=token, api="facebook")
        tentativas += [a["id"] for a in lib.get("data", []) if a.get("id")]
    except TokenInvalido:
        raise
    except ErroMeta:
        pass
    try:
        pags = _get("me/accounts", {"fields": "instagram_business_account{id}"}, token=token, api="facebook")
        tentativas += [p["instagram_business_account"]["id"] for p in pags.get("data", [])
                       if p.get("instagram_business_account")]
    except TokenInvalido:
        raise
    except ErroMeta:
        pass
    ultimo = None
    for i in dict.fromkeys(tentativas):
        try:
            return _get(str(i), {"fields": "id," + _CAMPOS_PERFIL}, token=token, api="facebook")
        except TokenInvalido:
            raise
        except ErroMeta as e:
            ultimo = e
    raise ErroMeta("Não achei a conta do Instagram desse código. Preencha o ID da conta (o número que "
                   "aparece embaixo do nome da conta no painel da Meta) e clique em Ligar de novo."
                   + (f" ({ultimo})" if ultimo else ""))


def conectar(token: str, conta_id: str = "", api: str | None = None) -> dict:
    token = (token or "").strip()
    conta_id = "".join(ch for ch in str(conta_id or "") if ch.isdigit())
    if not token:
        return {"ok": False, "erro": "Cole o código de acesso."}
    # O botão Conectar (login unificado) sempre manda api="facebook". Um código colado à mão:
    # adivinha pelo começo e, se aquele caminho não reconhecer o código, tenta o outro.
    ordem = [api] if api in ("facebook", "instagram") else (
        ["facebook", "instagram"] if token.startswith("EAA") else ["instagram", "facebook"])
    me, erro = None, None
    for api in ordem:
        try:
            if api == "facebook":
                me = _achar_conta_facebook(token, conta_id)
            else:
                me = _get("me", {"fields": "user_id,username,account_type,followers_count,media_count"},
                          token=token, api="instagram")
            break
        except ErroMeta as e:
            erro = e
    if me is None:
        return {"ok": False, "erro": str(erro)}
    c = _cfg()
    c.update({
        "token": token, "api": api, "ig_user_id": str(me.get("user_id") or me.get("id") or ""),
        "username": me.get("username"), "account_type": me.get("account_type"),
        "token_salvo_em": _iso(_agora()),
        # Login do Instagram: o código do painel vale 60 dias e renova sozinho.
        # Login unificado: o do painel é de usuário do sistema e não vence.
        "expira_em": _iso(_agora() + dt.timedelta(days=60)) if api == "instagram" else None,
        "token_renovado_em": None, "ultimo_erro": None, "comentarios_sem_permissao": None,
        "metricas_ok": {},  # acesso novo pode ter outras permissões: testa todas as métricas de novo
    })
    _salvar_cfg(c)
    _log(f"conectado como @{me.get('username')} ({me.get('account_type') or api})")
    return {"ok": True, "username": me.get("username"), "account_type": me.get("account_type")}


def desconectar() -> dict:
    c = _cfg()
    for k in ("token", "token_salvo_em", "token_renovado_em", "expira_em"):
        c.pop(k, None)
    _salvar_cfg(c)
    _log("desconectado (dados guardados continuam no banco)")
    return {"ok": True}


def status() -> dict:
    c = _cfg()
    con = _db()
    dias = con.execute("SELECT COUNT(DISTINCT day), MIN(day), MAX(day) FROM conta_dia").fetchone()
    posts = con.execute("SELECT COUNT(*) FROM midia WHERE produto!='STORY' AND insights_em IS NOT NULL").fetchone()[0]
    stories = con.execute("SELECT COUNT(*) FROM midia WHERE produto='STORY'").fetchone()[0]
    comentarios = con.execute("SELECT COUNT(*) FROM comentario").fetchone()[0]
    con.close()
    exp = c.get("expira_em")
    dias_rest = None
    if exp:
        dias_rest = (dt.datetime.fromisoformat(exp) - _agora()).days
    return {
        "conectado": bool(c.get("token")), "username": c.get("username"),
        "account_type": c.get("account_type"), "expira_em": exp, "dias_para_expirar": dias_rest,
        "ultima_coleta": c.get("ultima_coleta"), "ultima_coleta_stories": c.get("ultima_coleta_stories"),
        "ultimo_erro": c.get("ultimo_erro"), "rodando": _lock.locked(),
        "comentarios_sem_permissao": c.get("comentarios_sem_permissao"),
        "guardado": {"dias": dias[0], "de": dias[1], "ate": dias[2], "posts": posts, "stories": stories,
                     "comentarios": comentarios},
    }


def _renovar_token_se_preciso(c: dict):
    """Renova a cada 7 dias (a Meta exige token com 24 h ou mais). Cada renovação vale 60 dias."""
    if c.get("api") == "facebook":
        return  # código do login unificado: não se renova assim (o de usuário do sistema não vence)
    ref = c.get("token_renovado_em") or c.get("token_salvo_em")
    if ref and _agora() - dt.datetime.fromisoformat(ref) < dt.timedelta(days=7):
        return
    try:
        r = _get("refresh_access_token", {"grant_type": "ig_refresh_token"}, token=c["token"], versao=False)
    except TokenInvalido:
        raise
    except ErroMeta as e:
        _log(f"renovação do token adiada: {e}")
        return
    if r.get("access_token"):
        c["token"] = r["access_token"]
        c["token_renovado_em"] = _iso(_agora())
        c["expira_em"] = _iso(_agora() + dt.timedelta(seconds=int(r.get("expires_in") or 5184000)))
        _salvar_cfg(c)
        _log("token renovado")


# ── conta, por dia ────────────────────────────────────────────────────────────
def _limites_dia(day: dt.date) -> tuple[int, int]:
    ini = dt.datetime(day.year, day.month, day.day, tzinfo=BRT)
    return int(ini.timestamp()), int((ini + dt.timedelta(days=1)).timestamp())


def _valores_total(resp: dict) -> dict:
    """{'reach': 10, 'reach:FOLLOWER': 4, ...} a partir de uma resposta metric_type=total_value."""
    out = {}
    for item in resp.get("data", []):
        nome = item.get("name")
        tv = item.get("total_value") or {}
        if "value" in tv:
            out[nome] = tv["value"]
        for b in tv.get("breakdowns", []) or []:
            for res in b.get("results", []) or []:
                chave = ":".join(str(v) for v in res.get("dimension_values", []))
                out[f"{nome}:{chave}"] = res.get("value")
        if not tv and item.get("values"):
            out[nome] = item["values"][-1].get("value")
    return out


def _conta_dia(uid: str, day: dt.date, c: dict) -> dict:
    since, until = _limites_dia(day)
    base = {"period": "day", "metric_type": "total_value", "since": since, "until": until}
    ok = c.setdefault("metricas_ok", {})
    valores = {}

    lista = ok.get("CONTA") or METRICAS_CONTA
    try:
        valores.update(_valores_total(_get(f"{uid}/insights", {**base, "metric": ",".join(lista)})))
    except (TokenInvalido, LimiteMeta):
        raise
    except ErroMeta:
        validas = []
        for m in lista:
            try:
                valores.update(_valores_total(_get(f"{uid}/insights", {**base, "metric": m})))
                validas.append(m)
            except (TokenInvalido, LimiteMeta):
                raise
            except ErroMeta as e:
                _log(f"métrica da conta recusada: {m} ({e})")
                if e.code != 100:  # falta de permissão (#10) não aposenta a métrica: volta quando religar
                    validas.append(m)
        ok["CONTA"] = validas

    for metrica, quebra in QUEBRAS_CONTA:
        chave = f"{metrica}/{quebra}"
        if chave in ok.get("QUEBRAS_RECUSADAS", []):
            continue
        try:
            v = _valores_total(_get(f"{uid}/insights", {**base, "metric": metrica, "breakdown": quebra}))
            valores.update({k: x for k, x in v.items() if ":" in k})
        except (TokenInvalido, LimiteMeta):
            raise
        except ErroMeta as e:
            if e.code == 100:
                ok.setdefault("QUEBRAS_RECUSADAS", []).append(chave)
            _log(f"quebra recusada: {chave} ({e})")
    return valores


def _gravar_conta(con, day: str, valores: dict):
    agora = _iso(_agora())
    for k, v in valores.items():
        if v is None:
            continue
        con.execute("INSERT OR REPLACE INTO conta_dia(day, metrica, valor, coletado_em) VALUES (?,?,?,?)",
                    (day, k, v, agora))


# ── mídia ─────────────────────────────────────────────────────────────────────
def _valores_midia(resp: dict) -> dict:
    out = {}
    for item in resp.get("data", []):
        nome = item.get("name")
        if item.get("values"):
            out[nome] = item["values"][0].get("value")
        elif "value" in (item.get("total_value") or {}):
            out[nome] = item["total_value"]["value"]
    return out


def _insights_midia(mid: str, produto: str, c: dict) -> dict:
    ok = c.setdefault("metricas_ok", {})
    lista = ok.get(produto) or METRICAS_MIDIA.get(produto) or METRICAS_MIDIA["FEED"]
    try:
        return _valores_midia(_get(f"{mid}/insights", {"metric": ",".join(lista)}))
    except (TokenInvalido, LimiteMeta):
        raise
    except ErroMeta as e:
        sem_cruzado = [m for m in lista if m not in _METRICAS_SO_CRUZADO]
        if len(sem_cruzado) < len(lista) and any(m in str(e) for m in _METRICAS_SO_CRUZADO):
            return _valores_midia(_get(f"{mid}/insights", {"metric": ",".join(sem_cruzado)}))
        # Erro da própria publicação (story com < 5 pessoas, post antigo…) sobe. Métrica recusada
        # (a Meta aposenta métricas de tempos em tempos): testa uma por uma, 1x por tipo e execução.
        if e.code != 100 or "metric" not in str(e).lower() or produto in _retestado:
            raise
    _retestado.add(produto)
    valores, validas = {}, []
    for m in lista:
        try:
            valores.update(_valores_midia(_get(f"{mid}/insights", {"metric": m})))
            validas.append(m)
        except (TokenInvalido, LimiteMeta):
            raise
        except ErroMeta as e:
            _log(f"métrica de {produto} recusada: {m} ({e})")
    if validas:
        ok[produto] = validas
    return valores


def _gravar_midia(con, m: dict, produto: str):
    agora = _iso(_agora())
    con.execute("""INSERT INTO midia(id, produto, tipo, timestamp, permalink, legenda, curtidas, comentarios, primeira_coleta)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET produto=excluded.produto, tipo=excluded.tipo,
                     permalink=COALESCE(excluded.permalink, midia.permalink),
                     legenda=COALESCE(excluded.legenda, midia.legenda),
                     curtidas=COALESCE(excluded.curtidas, midia.curtidas),
                     comentarios=COALESCE(excluded.comentarios, midia.comentarios)""",
                (m["id"], produto, m.get("media_type"), m.get("timestamp"), m.get("permalink"),
                 (m.get("caption") or "")[:2000] or None, m.get("like_count"), m.get("comments_count"), agora))


def _gravar_insights(con, mid: str, valores: dict, erro: str | None = None):
    agora = _iso(_agora())
    for k, v in valores.items():
        if v is not None:
            con.execute("INSERT OR REPLACE INTO midia_metrica(id, metrica, valor, coletado_em) VALUES (?,?,?,?)",
                        (mid, k, v, agora))
    con.execute("UPDATE midia SET insights_em=?, insights_erro=? WHERE id=?",
                (agora if valores else None, erro, mid))


def _produto(m: dict) -> str:
    p = (m.get("media_product_type") or "").upper()
    if p in ("REELS", "STORY"):
        return p
    return "FEED"


def _listar_midias(uid: str, ate_dias: int | None) -> list[dict]:
    campos = "id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count"
    out, after = [], None
    limite = (_agora() - dt.timedelta(days=ate_dias)) if ate_dias else None
    for _ in range(100):  # 100 páginas × 50 = 5.000 publicações, mais que suficiente
        p = {"fields": campos, "limit": 50}
        if after:
            p["after"] = after
        r = _get(f"{uid}/media", p)
        lote = r.get("data", [])
        out.extend(lote)
        if limite and lote and dt.datetime.fromisoformat(lote[-1]["timestamp"].replace("+0000", "+00:00")) < limite:
            break
        after = (r.get("paging") or {}).get("cursors", {}).get("after")
        if not after or not (r.get("paging") or {}).get("next"):
            break
    return out


def _quando(ts: str) -> dt.datetime:
    return dt.datetime.fromisoformat(ts.replace("+0000", "+00:00"))


MARCOS_H = (24, 168)


def _gravar_marcos(con):
    """Quando a publicação passa de 24 h / 7 dias, guarda a foto dos números daquele momento (uma vez só).
    A leitura é diária, então a idade real fica anotada em idade_h (ex.: 31 h para o marco de 24 h)."""
    agora = _agora()
    for mid, ts, curt, com in con.execute(
            "SELECT id, timestamp, curtidas, comentarios FROM midia WHERE produto!='STORY' AND insights_em IS NOT NULL").fetchall():
        idade = (agora - _quando(ts)).total_seconds() / 3600
        for marco in MARCOS_H:
            if idade < marco or idade > marco + 72:      # só se a leitura caiu perto do marco
                continue
            if con.execute("SELECT 1 FROM midia_marco WHERE id=? AND marco_h=? LIMIT 1", (mid, marco)).fetchone():
                continue
            mets = dict(con.execute("SELECT metrica, valor FROM midia_metrica WHERE id=?", (mid,)).fetchall())
            mets.setdefault("likes", curt)
            mets.setdefault("comments", com)
            for k, v in mets.items():
                if v is not None:
                    con.execute("INSERT OR IGNORE INTO midia_marco VALUES (?,?,?,?,?,?)",
                                (mid, marco, k, v, round(idade, 1), _iso(agora)))


def _coletar_comentarios(con, ids: list, c: dict) -> int:
    """Comentários das publicações recentes (precisa da permissão de comentários no código de acesso)."""
    if c.get("comentarios_sem_permissao"):
        return 0
    n, agora = 0, _iso(_agora())
    for mid in ids:
        after = None
        for _ in range(6):                     # até 300 comentários por publicação
            p = {"fields": "id,text,timestamp,like_count", "limit": 50}
            if after:
                p["after"] = after
            try:
                r = _get(f"{mid}/comments", p)
            except (TokenInvalido, LimiteMeta):
                raise
            except ErroMeta as e:
                if e.code in (10, 200, 3):    # sem permissão para comentários
                    c["comentarios_sem_permissao"] = str(e)
                    _log(f"comentários sem permissão: {e}")
                    return n
                break
            for cm in r.get("data", []):
                con.execute("INSERT OR REPLACE INTO comentario VALUES (?,?,?,?,?,?)",
                            (cm["id"], mid, (cm.get("text") or "")[:1000], cm.get("timestamp"),
                             cm.get("like_count"), agora))
                n += 1
            after = (r.get("paging") or {}).get("cursors", {}).get("after")
            if not after or not (r.get("paging") or {}).get("next"):
                break
    return n


# ── perguntas que mais se repetem nos comentários ─────────────────────────────
_INICIO_PERGUNTA = ("como ", "o que ", "oque ", "por que", "porque ", "pq ", "qual ", "quais ", "quando ",
                    "onde ", "será ", "sera ", "tem como", "dá pra", "da pra", "existe ", "é normal", "e normal",
                    "alguém ", "alguem ", "pode ", "posso ", "quem ")
PERGUNTAS_CACHE = BASE / "ig_scrape_out" / "perguntas_publico.json"


def _parece_pergunta(t: str) -> bool:
    t = (t or "").strip().lower()
    return len(t) >= 12 and ("?" in t or t.startswith(_INICIO_PERGUNTA))


def perguntas_frequentes(dias: int = 30, forcar: bool = False) -> dict:
    """Agrupa as perguntas dos comentários dos últimos N dias. A IA só AGRUPA (devolve os números dos
    comentários de cada grupo); a contagem é feita aqui, contando os comentários de verdade."""
    con = _db()
    corte = (_agora() - dt.timedelta(days=dias)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
    rows = con.execute("SELECT id, texto FROM comentario WHERE timestamp >= ? ORDER BY timestamp DESC", (corte,)).fetchall()
    total = len(rows)
    con.close()
    perguntas = [(i, t.strip()) for i, t in rows if _parece_pergunta(t)][:500]
    assinatura = f"{dias}:{len(perguntas)}:{perguntas[0][0] if perguntas else ''}"
    try:
        cache = json.loads(PERGUNTAS_CACHE.read_text(encoding="utf-8"))
        if not forcar and cache.get("assinatura") == assinatura:
            return cache
    except Exception:
        pass
    out = {"assinatura": assinatura, "dias": dias, "comentarios": total, "perguntas_lidas": len(perguntas),
           "grupos": [], "gerado_em": _iso(_agora()), "erro": None}
    if len(perguntas) >= 3:
        lista = "\n".join(f"[{k}] {t[:220]}" for k, (_, t) in enumerate(perguntas))
        prompt = (
            "Abaixo estão perguntas deixadas nos comentários do Instagram de " + _quem_e_o_dono() + ". "
            "Agrupe as que pedem a MESMA coisa, mesmo escritas de jeitos diferentes. "
            "Ignore elogios, marcações de amigos e perguntas sem relação com o conteúdo.\n\n"
            "Responda só JSON: {\"grupos\": [{\"pergunta\": \"a pergunta em uma frase curta, em português com "
            "acentos, como o público falaria\", \"ids\": [números dos comentários deste grupo]}]}. "
            "Só grupos com 2 ou mais comentários. Cada número em um grupo só. Não invente números.\n\n" + lista)
        try:
            import ia
            txt, _ = ia.claude_texto(prompt, json_mode=True, temperatura=0.1, max_tokens=6000,
                                     origem="perguntas do público")
            g = json.loads(txt[txt.find("{"): txt.rfind("}") + 1]).get("grupos", [])
            usados = set()
            for grp in g:
                ids = [k for k in grp.get("ids", []) if isinstance(k, int) and 0 <= k < len(perguntas) and k not in usados]
                usados.update(ids)
                if len(ids) >= 2:
                    out["grupos"].append({"pergunta": str(grp.get("pergunta", ""))[:200], "vezes": len(ids),
                                          "exemplos": [perguntas[k][1][:200] for k in ids[:3]]})
            out["grupos"].sort(key=lambda x: -x["vezes"])
        except Exception as e:
            out["erro"] = f"Não consegui agrupar agora ({e})."
    PERGUNTAS_CACHE.parent.mkdir(parents=True, exist_ok=True)
    PERGUNTAS_CACHE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ── coletas ───────────────────────────────────────────────────────────────────
def coletar_stories() -> dict:
    """Stories só existem por 24 h na Meta. Rodar a cada poucas horas e guardar para sempre."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "erro": "Já há uma leitura em andamento."}
    try:
        c = _cfg()
        if not c.get("token"):
            return {"ok": False, "erro": "A conta do Instagram não está ligada."}
        uid = c.get("ig_user_id") or "me"
        con = _db()
        n = 0
        try:
            r = _get(f"{uid}/stories", {"fields": "id,caption,media_type,media_product_type,timestamp,permalink"})
            for s in r.get("data", []):
                _gravar_midia(con, s, "STORY")
                try:
                    _gravar_insights(con, s["id"], _insights_midia(s["id"], "STORY", c))
                    n += 1
                except ErroMeta as e:
                    if isinstance(e, (TokenInvalido, LimiteMeta)):
                        raise
                    _gravar_insights(con, s["id"], {}, str(e)[:200])
            con.commit()
            c["ultima_coleta_stories"] = _iso(_agora())
            c["ultimo_erro"] = None
            return {"ok": True, "stories": n}
        except ErroMeta as e:
            con.commit()
            c["ultimo_erro"] = {"quando": _iso(_agora()), "msg": str(e),
                                "token": isinstance(e, TokenInvalido)}
            _log(f"stories: {e}")
            return {"ok": False, "erro": str(e)}
        finally:
            con.close()
            _salvar_cfg(c)
    finally:
        _lock.release()


def coletar(dias_conta: int = 30, max_midias_antigas: int = 100) -> dict:
    """Leitura completa: seguidores exatos, conta por dia (repete os 3 últimos dias, porque a Meta
    ajusta os números por até 48 h, e preenche dias faltando até 30 para trás), publicações e Stories."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "erro": "Já há uma leitura em andamento."}
    resumo = {"dias": 0, "posts": 0, "posts_erro": 0}
    c = _cfg()
    if not c.get("token"):
        _lock.release()
        return {"ok": False, "erro": "A conta do Instagram não está ligada."}
    con = _db()
    try:
        _renovar_token_se_preciso(c)
        if c.get("api") == "facebook":
            me = _get(str(c.get("ig_user_id")), {"fields": "id," + _CAMPOS_PERFIL})
        else:
            me = _get("me", {"fields": "user_id,username,followers_count,follows_count,media_count"})
        uid = str(me.get("user_id") or me.get("id") or c.get("ig_user_id") or "me")
        c["ig_user_id"], c["username"] = uid, me.get("username") or c.get("username")
        hoje = _agora().date()
        _gravar_conta(con, hoje.isoformat(), {"seguidores": me.get("followers_count"),
                                              "seguindo": me.get("follows_count"),
                                              "publicacoes": me.get("media_count")})
        con.commit()

        # Conta por dia: ontem para trás. Hoje ainda não fechou.
        ja = {r[0] for r in con.execute(
            f"SELECT DISTINCT day FROM conta_dia WHERE metrica NOT IN ({','.join('?' * len(_PERFIL))})", _PERFIL)}
        for i in range(1, dias_conta + 1):
            d = hoje - dt.timedelta(days=i)
            if i > 3 and d.isoformat() in ja:
                continue
            _gravar_conta(con, d.isoformat(), _conta_dia(uid, d, c))
            con.commit()
            resumo["dias"] += 1

        # Publicações: as dos últimos 45 dias sempre; as mais antigas aos poucos (histórico completo).
        primeira = not con.execute("SELECT 1 FROM midia WHERE produto!='STORY' LIMIT 1").fetchone()
        midias = _listar_midias(uid, None if primeira else 60)
        for m in midias:
            _gravar_midia(con, m, _produto(m))
        con.commit()
        recentes = [m for m in midias if _agora() - _quando(m["timestamp"]) <= dt.timedelta(days=45)]
        corte = _iso(_agora() - dt.timedelta(days=30))
        antigas = [r[0] for r in con.execute(
            "SELECT id FROM midia WHERE produto!='STORY' AND timestamp < ? AND insights_erro IS NULL "
            "AND (insights_em IS NULL OR insights_em < ?) ORDER BY timestamp DESC LIMIT ?",
            ((_agora() - dt.timedelta(days=45)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000"),
             corte, max_midias_antigas))]
        alvo = [(m["id"], _produto(m)) for m in recentes]
        prod = dict(con.execute("SELECT id, produto FROM midia").fetchall())
        alvo += [(i, prod.get(i, "FEED")) for i in antigas if i not in {a for a, _ in alvo}]
        for mid, produto in alvo:
            try:
                _gravar_insights(con, mid, _insights_midia(mid, produto, c))
                resumo["posts"] += 1
            except (TokenInvalido, LimiteMeta):
                raise
            except ErroMeta as e:
                _gravar_insights(con, mid, {}, str(e)[:200])
                resumo["posts_erro"] += 1
            if resumo["posts"] % 20 == 0:
                con.commit()
        con.commit()
        _gravar_marcos(con)
        con.commit()
        resumo["comentarios"] = _coletar_comentarios(con, [m["id"] for m in recentes], c)
        con.commit()
        c["ultima_coleta"] = _iso(_agora())
        c["ultimo_erro"] = None
        _log(f"coleta ok: {resumo}")
    except Exception as e:
        con.commit()
        c["ultimo_erro"] = {"quando": _iso(_agora()), "msg": str(e), "token": isinstance(e, TokenInvalido)}
        _log(f"coleta interrompida: {type(e).__name__}: {e} · {resumo}")
        resumo.update({"ok": False, "erro": str(e)})
        return resumo
    finally:
        con.close()
        _salvar_cfg(c)
        _lock.release()
    st = coletar_stories()
    resumo.update({"ok": True, "stories": st.get("stories", 0)})
    return resumo


# ── leitura para a tela ───────────────────────────────────────────────────────
_SOMAVEIS = ["views", "total_interactions", "likes", "comments", "saves", "shares", "replies",
             "profile_links_taps", "follows_and_unfollows:FOLLOWER", "follows_and_unfollows:NON_FOLLOWER",
             "views:FOLLOWER", "views:NON_FOLLOWER", "reach:FOLLOWER", "reach:NON_FOLLOWER"]


def dados(dias: int = 30) -> dict:
    con = _db()
    hoje = _agora().date()
    ini = (hoje - dt.timedelta(days=dias)).isoformat()
    linhas = con.execute("SELECT day, metrica, valor FROM conta_dia WHERE day >= ? ORDER BY day", (ini,)).fetchall()
    por_dia: dict[str, dict] = {}
    for day, met, val in linhas:
        por_dia.setdefault(day, {})[met] = val
    serie = [{"day": d, **v} for d, v in sorted(por_dia.items())]

    dias_com = [s for s in serie if any(k not in _PERFIL and k != "day" for k in s)]
    tot = {k: sum(s.get(k) or 0 for s in dias_com) for k in _SOMAVEIS}
    tot["dias_medidos"] = len(dias_com)
    com_alcance = [s["reach"] for s in dias_com if s.get("reach") is not None]
    tot["alcance_medio_dia"] = round(sum(com_alcance) / len(com_alcance)) if com_alcance else None
    seg = [s for s in serie if s.get("seguidores") is not None]
    crescimento = None
    if len(seg) >= 2:
        crescimento = {"de": seg[0]["day"], "ate": seg[-1]["day"], "inicio": seg[0]["seguidores"],
                       "fim": seg[-1]["seguidores"], "ganho": seg[-1]["seguidores"] - seg[0]["seguidores"]}
    seguidores_hoje = seg[-1]["seguidores"] if seg else None

    def _midias(where: str, params: tuple, limite: int):
        rows = con.execute(f"SELECT id, produto, tipo, timestamp, permalink, legenda, curtidas, comentarios, "
                           f"insights_em, insights_erro FROM midia WHERE {where} ORDER BY timestamp DESC LIMIT ?",
                           params + (limite,)).fetchall()
        out = []
        for r in rows:
            mets = dict(con.execute("SELECT metrica, valor FROM midia_metrica WHERE id=?", (r[0],)).fetchall())
            out.append({"id": r[0], "produto": r[1], "tipo": r[2], "timestamp": r[3], "permalink": r[4],
                        "legenda": (r[5] or "")[:160], "curtidas": r[6], "comentarios": r[7],
                        "atualizado_em": r[8], "erro": r[9], "m": mets})
        return out

    corte_utc = (dt.datetime.combine(hoje - dt.timedelta(days=dias), dt.time(), BRT)
                 .astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000"))
    posts = _midias("produto!='STORY' AND timestamp >= ?", (corte_utc,), 200)
    stories = _midias("produto='STORY' AND timestamp >= ?", (corte_utc,), 200)
    con.close()
    return {"status": status(), "dias": dias, "serie": serie, "totais": tot, "crescimento": crescimento,
            "seguidores_hoje": seguidores_hoje, "posts": posts, "stories": stories}


# ── agendamento dentro do servidor ────────────────────────────────────────────
def iniciar_agendador(intervalo_h: float = 3.0):
    """Enquanto o Lumio estiver no ar: Stories a cada 3 h; leitura completa 1x por dia (a partir das 06h)."""
    def _loop():
        time.sleep(90)
        while True:
            try:
                c = _cfg()
                if c.get("token"):
                    ult = c.get("ultima_coleta")
                    agora = _agora()
                    if agora.hour >= 6 and (not ult or dt.datetime.fromisoformat(ult).date() < agora.date()):
                        coletar()
                    else:
                        coletar_stories()
            except Exception as e:  # nunca derrubar o servidor
                _log(f"agendador: {e}")
            time.sleep(intervalo_h * 3600)
    threading.Thread(target=_loop, daemon=True, name="meta_oficial").start()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "coletar":
        print(json.dumps(coletar(), ensure_ascii=False, indent=2))
    elif cmd == "stories":
        print(json.dumps(coletar_stories(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(status(), ensure_ascii=False, indent=2))
