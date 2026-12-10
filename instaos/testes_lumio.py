"""
Modo teste do Lumio: registra uma mudança que a Dra quer testar (ex.: "postar às 18h30"), mede cada
publicação do período sozinho e diz, no fim, se mudou de verdade ou se a diferença cabe na variação normal.

Comparação justa:
- contra a FAIXA NORMAL dela (25% a 75% dos posts dos 30 dias antes do teste), não contra uma média só,
  que um único post viral distorce;
- na MESMA idade sempre que possível (foto de 7 dias de cada post, em meta_oficial.midia_marco).
  Sem essa foto, usa o número atual e marca o resultado como preliminar até todo post do teste ter 7 dias;
- teste de Mann-Whitney (não supõe curva normal; serve para poucos posts). Com menos de 3 posts no teste,
  não dá veredito.

Fonte: números oficiais (todos os formatos, salvamentos etc.) quando a conta está ligada; senão os reels
públicos do scraping (só curtidas, comentários e visualizações).

Os testes ficam em ig_scrape_out/testes.json.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
import uuid
from pathlib import Path

import dono

BASE = Path(__file__).resolve().parent
ARQ = BASE / "ig_scrape_out" / "testes.json"
DB_PUBLICO = BASE / "ig_scrape_out" / "lumio.sqlite3"
BRT = dt.timezone(dt.timedelta(hours=-3))
JANELA_BASE = 30

METRICAS = {  # chave: (rótulo, só na fonte oficial?)
    "likes": ("Curtidas", False),
    "comments": ("Comentários", False),
    "views": ("Visualizações", False),
    "saved": ("Salvamentos", True),
    "shares": ("Compartilhamentos", True),
    "reach": ("Alcance", True),
}


# ── cadastro ──────────────────────────────────────────────────────────────────
def _ler() -> list:
    try:
        return json.loads(ARQ.read_text(encoding="utf-8"))
    except Exception:
        return []


def _gravar(lista: list):
    ARQ.parent.mkdir(parents=True, exist_ok=True)
    ARQ.write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding="utf-8")


def listar() -> list:
    return sorted(_ler(), key=lambda t: t["inicio"], reverse=True)


def criar(nome: str, mudanca: str, inicio: str, fim: str) -> dict:
    nome, mudanca = (nome or "").strip(), (mudanca or "").strip()
    try:
        a, b = dt.date.fromisoformat(inicio), dt.date.fromisoformat(fim)
    except ValueError:
        return {"ok": False, "erro": "Datas inválidas."}
    if not nome:
        return {"ok": False, "erro": "Dê um nome ao teste."}
    if b < a:
        return {"ok": False, "erro": "O fim vem antes do início."}
    t = {"id": uuid.uuid4().hex[:10], "nome": nome[:120], "mudanca": mudanca[:600],
         "inicio": a.isoformat(), "fim": b.isoformat(), "criado_em": dt.datetime.now(BRT).isoformat(timespec="seconds")}
    lista = _ler()
    lista.append(t)
    _gravar(lista)
    return {"ok": True, "teste": t}


def apagar(tid: str) -> dict:
    lista = _ler()
    nova = [t for t in lista if t["id"] != tid]
    _gravar(nova)
    return {"ok": len(nova) < len(lista)}


# ── dados das publicações ─────────────────────────────────────────────────────
def _ts(iso: str) -> dt.datetime:
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00").replace("+0000", "+00:00")).astimezone(BRT)


def _posts_oficiais(de: dt.datetime, ate: dt.datetime) -> list:
    import meta_oficial as M
    if not M.DB_PATH.exists():
        return []
    con = M._db()
    rows = con.execute("SELECT id, produto, tipo, timestamp, permalink, legenda, curtidas, comentarios FROM midia "
                       "WHERE produto!='STORY' AND insights_em IS NOT NULL").fetchall()
    out = []
    for mid, prod, tipo, ts, link, leg, curt, com in rows:
        quando = _ts(ts)
        if not (de <= quando < ate):
            continue
        atual = dict(con.execute("SELECT metrica, valor FROM midia_metrica WHERE id=?", (mid,)).fetchall())
        atual.setdefault("likes", curt)
        atual.setdefault("comments", com)
        m7 = dict(con.execute("SELECT metrica, valor FROM midia_marco WHERE id=? AND marco_h=168", (mid,)).fetchall())
        formato = "Reel" if prod == "REELS" else ("Carrossel" if tipo == "CAROUSEL_ALBUM" else "Post")
        out.append({"id": mid, "quando": quando, "formato": formato, "link": link, "legenda": (leg or "")[:120],
                    "atual": atual, "m7": m7 or None})
    con.close()
    return out


def _posts_publicos(de: dt.datetime, ate: dt.datetime) -> list:
    if not DB_PUBLICO.exists():
        return []
    con = sqlite3.connect(DB_PUBLICO)
    rows = con.execute("SELECT url, post_date_iso, views, likes, comments, caption FROM ig_items_all "
                       "WHERE user=? AND post_date_iso IS NOT NULL", (dono.arroba(),)).fetchall()
    con.close()
    out = []
    for url, iso, v, l, c, cap in rows:
        quando = _ts(iso)
        if de <= quando < ate:
            out.append({"id": url, "quando": quando, "formato": "Reel", "link": url, "legenda": (cap or "")[:120],
                        "atual": {"views": v, "likes": l, "comments": c}, "m7": None})
    return out


# ── estatística ───────────────────────────────────────────────────────────────
def _quantil(v: list, q: float):
    v = sorted(v)
    if not v:
        return None
    pos = (len(v) - 1) * q
    a, b = math.floor(pos), math.ceil(pos)
    return v[a] + (v[b] - v[a]) * (pos - a)


def _mann_whitney(x: list, y: list):
    """p bilateral (aproximação normal, com correção de empate). x = teste, y = base."""
    n1, n2 = len(x), len(y)
    if n1 < 3 or n2 < 3:
        return None
    todos = sorted([(v, 0) for v in x] + [(v, 1) for v in y])
    ranks, i = [0.0] * len(todos), 0
    empates = 0.0
    while i < len(todos):
        j = i
        while j + 1 < len(todos) and todos[j + 1][0] == todos[i][0]:
            j += 1
        r = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[k] = r
        t = j - i + 1
        empates += t ** 3 - t
        i = j + 1
    r1 = sum(r for r, (_, g) in zip(ranks, todos) if g == 0)
    u1 = r1 - n1 * (n1 + 1) / 2
    mu = n1 * n2 / 2
    n = n1 + n2
    sigma = math.sqrt(n1 * n2 / 12 * ((n + 1) - empates / (n * (n - 1))))
    if sigma == 0:
        return 1.0
    z = (abs(u1 - mu) - 0.5) / sigma
    return max(0.0, min(1.0, math.erfc(z / math.sqrt(2))))


# ── resultado ─────────────────────────────────────────────────────────────────
def resultado(tid: str) -> dict:
    t = next((x for x in _ler() if x["id"] == tid), None)
    if not t:
        return {"ok": False, "erro": "Teste não encontrado."}
    ini = dt.datetime.combine(dt.date.fromisoformat(t["inicio"]), dt.time(), BRT)
    fim = dt.datetime.combine(dt.date.fromisoformat(t["fim"]) + dt.timedelta(days=1), dt.time(), BRT)
    base_ini = ini - dt.timedelta(days=JANELA_BASE)
    agora = dt.datetime.now(BRT)

    oficiais = _posts_oficiais(base_ini, fim)
    fonte = "oficial" if oficiais else "publica"
    posts = oficiais or _posts_publicos(base_ini, fim)
    base = [p for p in posts if p["quando"] < ini]
    teste = [p for p in posts if p["quando"] >= ini]

    # Mesma idade: foto de 7 dias de todos os posts, se houver; senão número atual (preliminar).
    usa_7d = bool(posts) and all(p["m7"] for p in posts)
    novos = [p for p in teste if (agora - p["quando"]).days < 7]
    preliminar = not usa_7d and (bool(novos) or agora < fim + dt.timedelta(days=7))
    estado = "agendado" if agora < ini else ("andamento" if agora < fim else "terminado")

    metricas = []
    for k, (rot, so_oficial) in METRICAS.items():
        if so_oficial and fonte != "oficial":
            continue
        val = lambda p: (p["m7"] if usa_7d else p["atual"]).get(k)
        vb = [val(p) for p in base if val(p) is not None]
        vt = [val(p) for p in teste if val(p) is not None]
        if len(vb) < 3:
            continue
        p25, med, p75 = _quantil(vb, .25), _quantil(vb, .5), _quantil(vb, .75)
        med_t = _quantil(vt, .5) if vt else None
        pv = _mann_whitney(vt, vb)
        if len(vt) < 3:
            veredito = "poucos"
        elif pv is not None and pv < 0.10:
            veredito = "melhor" if med_t > med else "pior"
        else:
            veredito = "igual"
        metricas.append({"chave": k, "rotulo": rot, "base": {"n": len(vb), "p25": p25, "mediana": med, "p75": p75},
                         "teste": {"n": len(vt), "mediana": med_t,
                                   "acima": sum(v > p75 for v in vt), "abaixo": sum(v < p25 for v in vt)},
                         "p": pv, "veredito": veredito})

    def _faixa(p):
        out = {}
        for m in metricas:
            v = (p["m7"] if usa_7d else p["atual"]).get(m["chave"])
            if v is None:
                continue
            b = m["base"]
            out[m["chave"]] = {"valor": v, "faixa": "acima" if v > b["p75"] else ("abaixo" if v < b["p25"] else "dentro")}
        return out

    lista = [{"quando": p["quando"].isoformat(timespec="minutes"), "formato": p["formato"], "link": p["link"],
              "legenda": p["legenda"], "idade_dias": (agora - p["quando"]).days, "m": _faixa(p)}
             for p in sorted(teste, key=lambda p: p["quando"])]
    return {"ok": True, "teste": t, "estado": estado, "fonte": fonte, "comparacao": "7 dias" if usa_7d else "atual",
            "preliminar": preliminar, "base_de": base_ini.date().isoformat(), "base_n": len(base),
            "teste_n": len(teste), "metricas": metricas, "posts": lista}
