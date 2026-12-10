# -*- coding: utf-8 -*-
"""
Relatório do mês do próprio perfil do dono: um HTML único, offline, em português.

O que ele faz que um painel de números (Windsor.ai e parecidos) não faz:
- cada número vem com a fonte e a data da última leitura; fonte parada há mais de 3 dias ganha aviso;
- cada número do período é comparado com a FAIXA NORMAL do próprio perfil (25% a 75% dos períodos
  anteriores do mesmo tamanho), e não fica solto;
- posts comparados na mesma idade (foto de 7 dias em meta_oficial.midia_marco), quando há;
- o dono contra os concorrentes no mesmo período (leitura pública);
- dia da semana e horário (Brasília) que renderam mais, avisando quando a amostra é pequena;
- 3 próximos passos montados por regra, cada um citando o número que o justifica (sem IA).

Fontes:
- Instagram oficial (API da Meta): ig_scrape_out/oficial.sqlite3 (meta_oficial.py). Pode estar vazio.
- Leitura pública: ig_scrape_out/lumio.sqlite3 (reels, tabela ig_items_all) e profiles.sqlite3
  (seguidores, profile_snapshots). A profile_snapshots do lumio.sqlite3 está morta desde 03/2026.
- Testes: testes_lumio.py.

Regras:
- Dado quebrado (interação > 25% ou curtidas > visualizações) fica fora das contas.
- Seguidores: só o medido. Dia sem leitura fica em branco, nunca estimado nem interpolado.
- Os bancos são abertos só para leitura.

Uso:  python relatorio_conta.py [dias] [--fim AAAA-MM-DD]

Variáveis de ambiente (para testar sem tocar nos dados reais):
  LUMIO_OFICIAL_DB    outro oficial.sqlite3 (o cache das perguntas vai para a mesma pasta)
  LUMIO_TESTES_ARQ    outro testes.json
  LUMIO_EXPORTS_DIR   outra pasta de saída (padrão ig_scrape_out/exports)
  LUMIO_DONO_DIR      outro dono (ver dono.py)
"""
from __future__ import annotations

import datetime as dt
import html as _html
import math
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import dono  # noqa: E402  (quem é o dono: dono/dono.json, fora do git)

OUT = BASE / "ig_scrape_out"
DB_PUBLICO = OUT / "lumio.sqlite3"
DB_PERFIS = OUT / "profiles.sqlite3"
EXPORTS = OUT / "exports" / "mensal"  # pasta própria: uma pasta com nome de data em exports/ viraria "semana"
BRT = dt.timezone(dt.timedelta(hours=-3))

LIMITE_PARADO_DIAS = 3      # fonte sem dado novo há mais que isso = parada
MIN_IDADE_DIAS = 7          # reel mais novo que isso ainda está juntando visualizações
MIN_JANELAS = 3             # períodos anteriores necessários para existir uma "faixa normal"
MAX_JANELAS = 12
COBERTURA_MIN = 0.8         # período anterior só entra na faixa se 80% dele foi medido
MIN_AMOSTRA = 3             # menos que isso num grupo (dia, horário) = não concluir
MIN_POSTS_FAIXA = 5         # faixa normal por post (oficial) precisa de 5 posts antes
ENG_MAX = 0.25
_PERFIL = ("seguidores", "seguindo", "publicacoes")

MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
MESES_LONGO = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
               "setembro", "outubro", "novembro", "dezembro"]
DIAS_SEMANA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
DIAS_CURTO = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
DIAS_ART_PL = ["às segundas", "às terças", "às quartas", "às quintas", "às sextas", "aos sábados", "aos domingos"]
CORES_EXTRA = ["#2E6B7A", "#C96024", "#6E8B6B", "#7A5600", "#5B4A7A"]


# ── formatação pt-BR ─────────────────────────────────────────────────────────
def esc(s) -> str:
    return _html.escape("" if s is None else str(s), quote=True)


def inteiro(x) -> str:
    return f"{int(round(x)):,}".replace(",", ".")


def dec(x, n: int = 1) -> str:
    return f"{x:,.{n}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def compacto(x) -> str:
    a = abs(x)
    if a >= 1_000_000:
        return dec(x / 1_000_000, 1) + " mi"
    if a >= 10_000:
        return dec(x / 1000, 1) + " mil"
    return inteiro(x)


def curto(x) -> str:
    """Número bem curto para rótulo de barra: 66 mil, 1,2 mi."""
    a = abs(x)
    if a >= 1_000_000:
        return dec(x / 1_000_000, 1) + " mi"
    if a >= 10_000:
        return inteiro(x / 1000) + " mil"
    return inteiro(x)


def sinal(x) -> str:
    return ("+" if x > 0 else ("-" if x < 0 else "")) + inteiro(abs(x))


def vezes(x) -> str:
    return dec(x, 1) + "x"


def fmt(v, tipo: str = "int") -> str:
    if v is None:
        return "—"
    return {"sinal": sinal, "pct": lambda x: dec(x, 1) + "%", "seg": lambda x: dec(x, 1) + " s",
            "compacto": compacto, "curto": curto, "dec": lambda x: dec(x, 1)}.get(tipo, inteiro)(v)


def ddmm(d) -> str:
    return f"{d.day:02d}/{d.month:02d}"


def data_curta(d) -> str:
    return f"{d.day:02d}/{MESES[d.month - 1]}"


def data_longa(d) -> str:
    return f"{d.day} de {MESES_LONGO[d.month - 1]} de {d.year}"


def quando_lido(t: dt.datetime | None) -> str:
    return f"{ddmm(t)} às {t:%H:%M}" if t else "nunca"


def plural(n, um: str, varios: str) -> str:
    return f"{inteiro(n)} {um if n == 1 else varios}"


# ── estatística ──────────────────────────────────────────────────────────────
def quantil(v, q: float):
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    pos = (len(v) - 1) * q
    a, b = math.floor(pos), math.ceil(pos)
    return v[a] + (v[b] - v[a]) * (pos - a)


def mediana(v):
    return quantil(v, .5)


def _ts(s) -> dt.datetime | None:
    """Qualquer data ISO do banco (UTC, +0000, Z, sem fuso = UTC) → horário de Brasília."""
    if s in (None, ""):
        return None
    t = str(s).strip().replace("Z", "+00:00")
    if t.endswith("+0000"):
        t = t[:-5] + "+00:00"
    if "T" not in t and " " in t:
        t = t.replace(" ", "T", 1)
    try:
        d = dt.datetime.fromisoformat(t)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(BRT)


def _ro(p: Path) -> sqlite3.Connection:
    """Banco só para leitura: o relatório nunca escreve em nada."""
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)


_EMOJI = re.compile("[🀀-🫿☀-➿⬀-⯿🇦-🇿"
                    "︎️‍⃣←-⇿⌀-⏿〰〽]")


def _legenda(t, n: int = 80) -> str:
    """Primeira linha da legenda, sem emoji (o relatório não usa emoji) e curta."""
    t = _EMOJI.sub("", t or "")
    linhas = [x.strip() for x in t.splitlines() if x.strip()]
    t = " ".join(linhas[0].split()) if linhas else ""
    return (t[: n - 1].rstrip() + "…") if len(t) > n else t


class Janela:
    def __init__(self, ini_d: dt.date, dias: int):
        self.ini_d, self.n = ini_d, dias
        self.fim_d = ini_d + dt.timedelta(days=dias - 1)
        self.ini = dt.datetime.combine(ini_d, dt.time(), BRT)
        self.fim = dt.datetime.combine(self.fim_d + dt.timedelta(days=1), dt.time(), BRT)

    def tem(self, quando: dt.datetime | None) -> bool:
        return quando is not None and self.ini <= quando < self.fim

    def dias(self) -> list:
        return [self.ini_d + dt.timedelta(days=i) for i in range(self.n)]

    def rotulo(self) -> str:
        return f"{data_curta(self.ini_d)} a {data_curta(self.fim_d)}"


# ── fontes (com troca por variável de ambiente, para testes) ─────────────────
@contextmanager
def _fontes(oficial_db=None, testes_arq=None):
    import meta_oficial as M
    import testes_lumio as T
    antes = (M.DB_PATH, M.PERGUNTAS_CACHE, T.ARQ)
    db = oficial_db or os.getenv("LUMIO_OFICIAL_DB")
    ta = testes_arq or os.getenv("LUMIO_TESTES_ARQ")
    try:
        if db:
            M.DB_PATH = Path(db)
            M.PERGUNTAS_CACHE = Path(db).parent / "perguntas_publico.json"
        if ta:
            T.ARQ = Path(ta)
        yield M, T
    finally:
        M.DB_PATH, M.PERGUNTAS_CACHE, T.ARQ = antes


# ── leitura pública ──────────────────────────────────────────────────────────
def _carregar_reels(users: list) -> tuple[dict, dict]:
    posts = {u: [] for u in users}
    lido = {u: None for u in users}
    if not users or not DB_PUBLICO.exists():
        return posts, lido
    con = _ro(DB_PUBLICO)
    try:
        ph = ",".join("?" * len(users))
        rows = con.execute(f"SELECT user, url, caption, views, likes, comments, post_date_iso, eng_rate, scraped_at "
                           f"FROM ig_items_all WHERE user IN ({ph})", users).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    for u, url, cap, v, l, c, iso, eng, sa in rows:
        lt = _ts(sa)
        if lt and (lido.get(u) is None or lt > lido[u]):
            lido[u] = lt
        q = _ts(iso)
        if q is None:
            continue
        v, l, c = v or 0, l or 0, c or 0
        quebrado = v > 0 and ((eng or 0) > ENG_MAX or l > v or (l + c) / v > ENG_MAX)
        valido = v > 0 and not quebrado
        posts[u].append({"url": url, "legenda": _legenda(cap), "quando": q, "lido": lt,
                         "views": v if v > 0 else None, "likes": l, "comments": c,
                         "valido": valido, "quebrado": quebrado,
                         "interacao": (l + c) / v * 100 if valido else None,
                         "idade": (lt - q).total_seconds() / 86400 if lt else None})
    return posts, lido


def _carregar_seguidores(users: list) -> tuple[dict, dict]:
    serie = {u: {} for u in users}
    lido = {u: None for u in users}
    if not users or not DB_PERFIS.exists():
        return serie, lido
    con = _ro(DB_PERFIS)
    try:
        ph = ",".join("?" * len(users))
        rows = con.execute(f"SELECT user, COALESCE(day, substr(scraped_at, 1, 10)), followers, scraped_at "
                           f"FROM profile_snapshots WHERE user IN ({ph}) AND followers > 0 ORDER BY scraped_at",
                           users).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    for u, day, f, sa in rows:
        try:
            d = dt.date.fromisoformat(str(day)[:10])
        except ValueError:
            continue
        serie[u][d] = int(f)                     # mais de uma leitura no dia: vale a última
        lt = _ts(sa)
        if lt and (lido[u] is None or lt > lido[u]):
            lido[u] = lt
    return serie, lido


# ── leitura oficial ──────────────────────────────────────────────────────────
def _carregar_oficial(M) -> dict:
    vazio = {"tem": False, "dias": {}, "posts": [], "lido": None, "comentarios": 0, "stories": 0, "desde": None}
    p = Path(M.DB_PATH)
    if not p.exists():
        return vazio
    con = _ro(p)
    try:
        dias, lido = {}, None
        for day, met, val, col in con.execute("SELECT day, metrica, valor, coletado_em FROM conta_dia"):
            try:
                d = dt.date.fromisoformat(str(day)[:10])
            except ValueError:
                continue
            dias.setdefault(d, {})[met] = val
            t = _ts(col)
            if t and (lido is None or t > lido):
                lido = t
        posts = []
        for mid, prod, tipo, ts, link, leg, curt, com, ins in con.execute(
                "SELECT id, produto, tipo, timestamp, permalink, legenda, curtidas, comentarios, insights_em "
                "FROM midia WHERE produto != 'STORY'").fetchall():
            q = _ts(ts)
            atual = dict(con.execute("SELECT metrica, valor FROM midia_metrica WHERE id=?", (mid,)).fetchall())
            if q is None or not (atual or ins):
                continue
            if curt is not None:
                atual.setdefault("likes", curt)
            if com is not None:
                atual.setdefault("comments", com)
            m7rows = con.execute("SELECT metrica, valor, idade_h FROM midia_marco WHERE id=? AND marco_h=168",
                                 (mid,)).fetchall()
            t = _ts(ins)
            if t and (lido is None or t > lido):
                lido = t
            formato = "Reel" if prod == "REELS" else ("Carrossel" if tipo == "CAROUSEL_ALBUM" else "Post")
            posts.append({"id": mid, "quando": q, "link": link, "legenda": _legenda(leg), "formato": formato,
                          "atual": atual, "m7": {m: v for m, v, _ in m7rows if v is not None} or None,
                          "idade7_h": m7rows[0][2] if m7rows else None, "lido": t})
        ncom = con.execute("SELECT COUNT(*) FROM comentario").fetchone()[0]
        nst = con.execute("SELECT COUNT(*) FROM midia WHERE produto='STORY'").fetchone()[0]
    except sqlite3.Error:
        return vazio
    finally:
        con.close()
    desde = min(list(dias) + [p["quando"].date() for p in posts], default=None)
    return {"tem": bool(dias or posts), "dias": dias, "posts": posts, "lido": lido, "comentarios": ncom,
            "stories": nst, "desde": desde}


def _valor_oficial(p: dict, k: str):
    """(valor, 'mesma idade' True/False). Prefere a foto de 7 dias; senão o número de hoje."""
    if p.get("m7") and p["m7"].get(k) is not None:
        v, igual = p["m7"][k], True
    else:
        v, igual = p["atual"].get(k), False
    if v is None:
        return None, igual
    if k == "ig_reels_avg_watch_time":
        v = v / 1000.0                               # a Meta manda em milissegundos
    elif k == "reels_skip_rate" and v <= 1:
        v = v * 100
    return v, igual


def _agg_oficial(dias_map: dict, jan: Janela) -> dict | None:
    ds = [d for d in jan.dias() if any(k not in _PERFIL for k in dias_map.get(d, {}))]
    seg = [(d, dias_map[d]["seguidores"]) for d in jan.dias() if (dias_map.get(d) or {}).get("seguidores") is not None]
    if not ds and len(seg) < 2:
        return None

    def soma(k):
        vals = [dias_map[d][k] for d in ds if dias_map[d].get(k) is not None]
        return sum(vals) if vals else None

    alc = [dias_map[d]["reach"] for d in ds if dias_map[d].get("reach") is not None]
    vf, vn, base_nf = soma("views:FOLLOWER"), soma("views:NON_FOLLOWER"), "visualizações"
    if not (vf or vn):
        vf, vn, base_nf = soma("reach:FOLLOWER"), soma("reach:NON_FOLLOWER"), "alcance"
    tot_nf = (vf or 0) + (vn or 0)
    r = {"medidos": len(ds), "cobertura": len(ds) / jan.n, "dias": ds,
         "alcance_dia": sum(alc) / len(alc) if alc else None,
         "views": soma("views"), "interacoes": soma("total_interactions"),
         "salvamentos": soma("saves"), "compartilhamentos": soma("shares"),
         "nao_seguem": (vn or 0) / tot_nf * 100 if tot_nf else None, "nao_seguem_base": base_nf, "seg": None}
    if len(seg) >= 2:
        r["seg"] = {"ganho": seg[-1][1] - seg[0][1], "de": seg[0][0], "ate": seg[-1][0], "medidos": len(seg),
                    "inicio": seg[0][1], "vao": (seg[-1][0] - seg[0][0]).days + 1}
    return r


# ── contas por período ───────────────────────────────────────────────────────
def _pub_janela(posts: list, jan: Janela) -> dict:
    dentro = [p for p in posts if jan.tem(p["quando"])]
    validos = [p for p in dentro if p["valido"]]
    assent = [p for p in validos if (p["idade"] or 0) >= MIN_IDADE_DIAS]
    inter = [p["interacao"] for p in validos]
    return {"posts": len(dentro), "dentro": dentro, "validos": validos, "assentados": assent,
            "quebrados": sum(1 for p in dentro if p["quebrado"]),
            "views_tipicas": mediana([p["views"] for p in assent]) if len(assent) >= MIN_AMOSTRA else None,
            "n_views": len(assent),
            "idade_med": mediana([p["idade"] for p in assent]),
            "interacao": mediana(inter) if len(inter) >= MIN_AMOSTRA else None}


def _ganho_seg(serie: dict, jan: Janela) -> dict | None:
    ds = sorted(d for d in serie if jan.ini_d <= d <= jan.fim_d)
    if len(ds) < 2:
        return None
    return {"ganho": serie[ds[-1]] - serie[ds[0]], "de": ds[0], "ate": ds[-1], "medidos": len(ds),
            "inicio": serie[ds[0]], "fim": serie[ds[-1]], "vao": (ds[-1] - ds[0]).days + 1}


def _comparar(atual, base: list) -> dict | None:
    vals = [v for v in base if v is not None]
    if atual is None or len(vals) < MIN_JANELAS:
        return None
    p25, p75 = quantil(vals, .25), quantil(vals, .75)
    ver = "acima" if atual > p75 else ("abaixo" if atual < p25 else "dentro")
    return {"p25": p25, "p75": p75, "med": mediana(vals), "n": len(vals), "valores": vals, "veredito": ver}


# ── SVG (gerado aqui, sem biblioteca) ────────────────────────────────────────
def _t(x, y, txt, cls="st", anchor="start"):
    return f'<text x="{x:.1f}" y="{y:.1f}" class="{cls}" text-anchor="{anchor}">{esc(txt)}</text>'


def _ancora(x, x0, x1):
    """Rótulo perto da borda encosta para dentro (não corta em tela pequena, com letra maior)."""
    larg = x1 - x0
    if x < x0 + larg * .22:
        return max(x, x0), "start"
    if x > x1 - larg * .22:
        return min(x, x1), "end"
    return x, "middle"


# Gráficos largos usam viewBox de 900 (classe g9); os que ficam em meia coluna, 600 (g6).
# O tamanho das letras é do CSS, que aumenta no celular.
def svg_faixa(atual: float, cmp_: dict, tipo: str, rotulo_atual="este período") -> str:
    """Régua com a faixa normal (p25–p75), os períodos anteriores (pontos) e o período atual (ponto vinho)."""
    vals = cmp_["valores"] + [atual]
    lo, hi = min(vals), max(vals)
    if hi == lo:
        hi = lo + (abs(lo) or 1)
    pad = (hi - lo) * .08
    lo, hi = lo - pad, hi + pad
    if min(vals) >= 0:
        lo = max(lo, 0)
    x0, x1 = 12, 888

    def X(v):
        return x0 + (v - lo) / (hi - lo) * (x1 - x0)

    a, b = X(cmp_["p25"]), X(cmp_["p75"])
    xa, anc_a = _ancora((a + b) / 2, x0, x1)
    xb, anc_b = _ancora(X(atual), x0, x1)
    s = ['<svg viewBox="0 0 900 100" class="g g9" role="img" aria-label="Faixa normal e valor do período">',
         f'<line x1="{x0}" y1="50" x2="{x1}" y2="50" class="g-trilho"/>',
         f'<rect x="{a:.1f}" y="40" width="{max(b - a, 4):.1f}" height="20" rx="5" class="g-faixa"/>',
         _t(xa, 30, f"seu normal: {fmt(cmp_['p25'], tipo)} a {fmt(cmp_['p75'], tipo)}", "st st-m", anc_a)]
    for v in cmp_["valores"]:
        s.append(f'<circle cx="{X(v):.1f}" cy="50" r="3.6" class="g-ant"/>')
    s.append(f'<circle cx="{X(atual):.1f}" cy="50" r="8.5" class="g-atual"/>')
    s.append(_t(xb, 90, f"{rotulo_atual}: {fmt(atual, tipo)}", "st st-f", anc_b))
    s.append("</svg>")
    return "".join(s)


def svg_barras(itens: list, tipo: str, cor: str, uid: str) -> str:
    """Barras verticais. itens = [(rótulo, valor|None, n)]. Grupo com menos de 3 posts fica hachurado."""
    W, H, top, base = 600, 240, 36, 178
    n = len(itens)
    larg = (W - 20) / max(n, 1)
    vmax = max([v for _, v, _ in itens if v is not None] or [1]) or 1
    s = [f'<svg viewBox="0 0 {W} {H}" class="g g6" role="img" aria-label="Gráfico de barras">',
         f'<defs><pattern id="h{uid}" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
         f'<rect width="7" height="7" fill="#E5D7B7"/><line x1="0" y1="0" x2="0" y2="7" stroke="{cor}" stroke-width="2.4" opacity=".55"/>'
         f'</pattern></defs>',
         f'<line x1="10" y1="{base}" x2="{W - 10}" y2="{base}" class="g-trilho"/>']
    for i, (rot, v, k) in enumerate(itens):
        cx = 10 + larg * i + larg / 2
        bw = min(larg * .62, 64)
        if v is not None:
            h = max(2, (v / vmax) * (base - top))
            fill = cor if k >= MIN_AMOSTRA else f"url(#h{uid})"
            s.append(f'<rect x="{cx - bw / 2:.1f}" y="{base - h:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="4" fill="{fill}"/>')
            s.append(_t(cx, base - h - 8, fmt(v, tipo), "st st-f", "middle"))
        s.append(_t(cx, base + 22, rot, "st st-r", "middle"))
        s.append(_t(cx, base + 44, str(k) if k else "—", "st st-m", "middle"))
    s.append("</svg>")
    return "".join(s)


def svg_hbarras(itens: list, uid: str) -> str:
    """Barras horizontais: nome à esquerda e valor à direita, em cima de cada barra.
    itens = [(rótulo, valor|None, cor, texto do valor)]."""
    lin, x0, x1 = 58, 4, 596                     # meia coluna: escala de 600 (g6)
    H = lin * len(itens) + 4
    vmax = max([v for _, v, _, _ in itens if v is not None] or [1]) or 1
    s = [f'<svg viewBox="0 0 600 {H}" class="g g6 gh" role="img" aria-label="Comparação entre perfis">']
    for i, (rot, v, cor, txt) in enumerate(itens):
        y = i * lin
        s.append(_t(x0, y + 24, rot, "st st-r"))
        s.append(_t(x1, y + 24, txt, "st st-f", "end"))
        s.append(f'<rect x="{x0}" y="{y + 32}" width="{x1 - x0}" height="14" rx="4" class="g-fundo"/>')
        w = max(4, v / vmax * (x1 - x0)) if (v is not None and v > 0) else 0
        if w:
            s.append(f'<rect x="{x0}" y="{y + 32}" width="{w:.1f}" height="14" rx="4" fill="{cor}"/>')
    s.append("</svg>")
    return "".join(s)


def svg_linha(serie: dict, jan: Janela, cor: str) -> str:
    """Seguidores dia a dia. Só dias medidos; a linha só liga dois dias seguidos (dia sem leitura = em branco)."""
    dias = jan.dias()
    pts = [(i, serie[d]) for i, d in enumerate(dias) if d in serie]
    if len(pts) < 2:
        return ""
    W, H, x0, x1, top, base = 900, 250, 14, 886, 48, 196
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    if hi == lo:
        hi, lo = hi + 1, lo - 1

    def X(i):
        return x0 + i / max(len(dias) - 1, 1) * (x1 - x0)

    def Y(v):
        return base - (v - lo) / (hi - lo) * (base - top)

    s = [f'<svg viewBox="0 0 {W} {H}" class="g g9" role="img" aria-label="Seguidores por dia medido">']
    for v in (lo, hi):
        s.append(f'<line x1="{x0}" y1="{Y(v):.1f}" x2="{x1}" y2="{Y(v):.1f}" class="g-grade"/>')
    s.append(_t(x0, Y(hi) - 10, f"{inteiro(hi)} seguidores", "st st-m"))
    s.append(_t(x0, Y(lo) - 10, inteiro(lo), "st st-m"))
    for i in range(len(dias)):                          # marca de "sem leitura" no eixo
        if dias[i] not in serie:
            s.append(f'<line x1="{X(i):.1f}" y1="{base + 6}" x2="{X(i):.1f}" y2="{base + 13}" class="g-sem"/>')
    for (i, v), (j, w) in zip(pts, pts[1:]):
        if j == i + 1:
            s.append(f'<line x1="{X(i):.1f}" y1="{Y(v):.1f}" x2="{X(j):.1f}" y2="{Y(w):.1f}" stroke="{cor}" stroke-width="3" stroke-linecap="round"/>')
    for i, v in pts:
        s.append(f'<circle cx="{X(i):.1f}" cy="{Y(v):.1f}" r="4.5" fill="{cor}"/>')
    for i, anc in ((0, "start"), (len(dias) // 2, "middle"), (len(dias) - 1, "end")):
        s.append(_t(X(i), base + 42, ddmm(dias[i]), "st st-m", anc))
    s.append("</svg>")
    return "".join(s)


def svg_dias(valores: dict, jan: Janela, cor: str) -> str:
    """Barras por dia do período (números oficiais da conta). Dia sem leitura fica sem barra."""
    dias = jan.dias()
    vs = [valores.get(d) for d in dias]
    if not any(v is not None for v in vs):
        return ""
    W, H, x0, x1, top, base = 900, 240, 14, 886, 44, 190
    vmax = max(v for v in vs if v is not None) or 1
    larg = (x1 - x0) / len(dias)
    s = [f'<svg viewBox="0 0 {W} {H}" class="g g9" role="img" aria-label="Números por dia">',
         f'<line x1="{x0}" y1="{base}" x2="{x1}" y2="{base}" class="g-trilho"/>',
         f'<line x1="{x0}" y1="{top}" x2="{x1}" y2="{top}" class="g-grade"/>',
         _t(x0, top - 10, f"máximo: {inteiro(vmax)}", "st st-m")]
    for i, v in enumerate(vs):
        x = x0 + i * larg
        if v is None:
            s.append(f'<line x1="{x + larg / 2:.1f}" y1="{base + 6}" x2="{x + larg / 2:.1f}" y2="{base + 13}" class="g-sem"/>')
            continue
        h = max(1.5, v / vmax * (base - top))
        s.append(f'<rect x="{x + larg * .15:.1f}" y="{base - h:.1f}" width="{larg * .7:.1f}" height="{h:.1f}" rx="2" fill="{cor}"/>')
    for i, anc in ((0, "start"), (len(dias) // 2, "middle"), (len(dias) - 1, "end")):
        xx = x0 + i * larg + (0 if anc == "start" else larg if anc == "end" else larg / 2)
        s.append(_t(xx, base + 40, ddmm(dias[i]), "st st-m", anc))
    s.append("</svg>")
    return "".join(s)


# ── ícones (line-art, estilo Lucide) ─────────────────────────────────────────
_IC = {
    "calendario": '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
    "pessoas": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
    "olho": '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "regua": '<path d="M3 12h18M7 8v8M17 8v8"/><circle cx="12" cy="12" r="2.2"/>',
    "lista": '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    "barras": '<path d="M3 21h18M6 17V10M12 17V5M18 17v-4"/>',
    "relogio": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "pergunta": '<path d="M21 11.5a8.4 8.4 0 0 1-9 8.4 8.6 8.6 0 0 1-3.8-.9L3 21l1.9-5.2A8.4 8.4 0 1 1 21 11.5z"/><path d="M9.6 9.2a2.5 2.5 0 0 1 4.8.8c0 1.7-2.4 2.2-2.4 3.5M12 16.5h.01"/>',
    "frasco": '<path d="M9 3h6M10 3v6L4.5 19a1.5 1.5 0 0 0 1.3 2h12.4a1.5 1.5 0 0 0 1.3-2L14 9V3"/><path d="M7 15h10"/>',
    "seta": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "alerta": '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
    "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    "banco": '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 1.7 4 3 9 3s9-1.3 9-3V5M3 12c0 1.7 4 3 9 3s9-1.3 9-3"/>',
    "sobe": '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
    "desce": '<path d="M3 7l6 6 4-4 8 8"/><path d="M15 17h6v-6"/>',
    "ok": '<circle cx="12" cy="12" r="10"/><path d="M8 12l3 3 5-6"/>',
    "estrela": '<path d="M12 3l2.6 5.6 6.1.7-4.5 4.2 1.2 6L12 16.6 6.6 19.5l1.2-6L3.3 9.3l6.1-.7z"/>',
    "bussola": '<circle cx="12" cy="12" r="10"/><path d="M16.2 7.8l-2.1 6.3-6.3 2.1 2.1-6.3z"/>',
    "cadeado": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
}


def ic(nome: str) -> str:
    return f'<svg class="i" viewBox="0 0 24 24" aria-hidden="true">{_IC[nome]}</svg>'


def chip(cmp_: dict | None, melhor: str = "maior", nota: str = "", sem: str = "sem histórico para comparar") -> str:
    if not cmp_:
        return f'<span class="chip chip-mudo">{esc(sem)}</span>'
    v = cmp_["veredito"]
    txt = {"acima": "acima do seu normal", "dentro": "dentro do seu normal", "abaixo": "abaixo do seu normal"}[v]
    if v == "dentro":
        cls = "chip-neutro"
    else:
        bom = (v == "acima") == (melhor == "maior")
        cls = "chip-bom" if bom else "chip-ruim"
    return f'<span class="chip {cls}">{txt}{esc(nota)}</span>'


def vazio(texto: str, icone: str = "info") -> str:
    return f'<div class="vazio">{ic(icone)}<span>{texto}</span></div>'


def secao(icone: str, titulo: str, corpo: str, sub: str = "", sid: str = "") -> str:
    s = f'<p class="sec-sub">{sub}</p>' if sub else ""
    return (f'<section class="sec"{f" id={chr(34)}{sid}{chr(34)}" if sid else ""}>'
            f'<h2 class="sec-t">{ic(icone)}<span>{esc(titulo)}</span></h2>{s}{corpo}</section>')


def explica(txt: str) -> str:
    return f'<p class="explica">{ic("info")}<span>{txt}</span></p>'


# ── o relatório ──────────────────────────────────────────────────────────────
def gerar(dias: int = 30, fim=None, oficial_db=None, testes_arq=None, pasta_saida=None) -> dict:
    """Gera o HTML. Devolve {"ok", "path", "html"} (ou {"ok": False, "erro"})."""
    try:
        with _fontes(oficial_db, testes_arq) as (M, T):
            doc, nome_dir, nome_arq = _montar(int(dias), fim, M, T)
        pasta = Path(pasta_saida or os.getenv("LUMIO_EXPORTS_DIR") or EXPORTS) / nome_dir
        pasta.mkdir(parents=True, exist_ok=True)
        path = pasta / nome_arq
        path.write_text(doc, encoding="utf-8")
        return {"ok": True, "path": str(path), "html": doc}
    except Exception as e:  # o servidor mostra o erro; nunca derruba
        import traceback
        return {"ok": False, "path": None, "html": "", "erro": f"{type(e).__name__}: {e}",
                "detalhe": traceback.format_exc()}


def _montar(dias: int, fim, M, T):
    dias = max(7, min(dias, 120))
    agora = dt.datetime.now(BRT)
    hoje = agora.date()
    if fim is None:
        fim_d = hoje
    elif isinstance(fim, dt.datetime):
        fim_d = fim.astimezone(BRT).date()
    elif isinstance(fim, dt.date):
        fim_d = fim
    else:
        fim_d = dt.date.fromisoformat(str(fim)[:10])
    ref = min(fim_d, hoje)                              # data contra a qual se mede "fonte parada"
    jan = Janela(fim_d - dt.timedelta(days=dias - 1), dias)
    anteriores = [Janela(jan.ini_d - dt.timedelta(days=dias * k), dias) for k in range(1, MAX_JANELAS + 1)]

    D = dono.carregar()
    eu = D["arroba"]
    conc = [c for c in D["concorrentes"] if c["user"] != eu]
    cores = dono.cores()
    cor_eu = D.get("cor") or "#8E1F1F"
    for i, c in enumerate(conc):
        cores.setdefault(c["user"], CORES_EXTRA[i % len(CORES_EXTRA)])
    nome_eu = D.get("nome") or (f"@{eu}" if eu else "Seu perfil")
    saud = D.get("saudacao") or (D.get("nome_assinatura") or "").split(" ")[0] or D.get("chamada") or ""
    perfis = ([eu] if eu else []) + [c["user"] for c in conc]

    reels, lido_reels = _carregar_reels(perfis)
    segs, lido_seg = _carregar_seguidores(perfis)
    of = _carregar_oficial(M)
    meus = reels.get(eu, []) if eu else []
    minha_serie = segs.get(eu, {}) if eu else {}

    # ── frescura de cada fonte ──
    fontes = []

    def _fonte(nome, lido, ligado=True, como_ligar=""):
        dd = (ref - lido.date()).days if lido else None
        f = {"nome": nome, "lido": lido, "dias": dd, "ligado": ligado, "como": como_ligar,
             "parada": ligado and (lido is None or dd > LIMITE_PARADO_DIAS)}
        fontes.append(f)
        return f

    if eu:
        f_seg = _fonte("Seguidores (leitura pública)", lido_seg.get(eu))
        f_reels = _fonte("Reels (leitura pública)", lido_reels.get(eu))
    else:
        f_seg = f_reels = None
    f_of = _fonte("Instagram oficial (Meta)", of["lido"], ligado=of["tem"],
                  como_ligar="Ligue em Configurações › Instagram oficial.")
    for c in conc:
        _fonte(f"Reels de @{c['user']} (leitura pública)", lido_reels.get(c["user"]))

    # ── métricas do período contra o normal ──
    met = []          # cada item: chave, rótulo, valor, tipo, sub, fonte, lido, cmp, melhor, nota

    def add(chave, rotulo, valor, tipo, sub, fonte, lido, cmp_, melhor="maior", nota="", destaque=False):
        met.append({"chave": chave, "rotulo": rotulo, "valor": valor, "tipo": tipo, "sub": sub, "fonte": fonte,
                    "lido": lido, "cmp": cmp_, "melhor": melhor, "nota": nota, "destaque": destaque})

    # seguidores: oficial exato se houver 2 leituras no período; senão leitura pública
    a_of = _agg_oficial(of["dias"], jan) if of["tem"] else None
    ant_of = [_agg_oficial(of["dias"], j) for j in anteriores] if of["tem"] else []
    g_of = a_of["seg"] if a_of else None
    seg_info = None
    if g_of:
        base = [x["seg"]["ganho"] for x in ant_of if x and x["seg"] and x["seg"]["vao"] >= COBERTURA_MIN * dias]
        comparavel = g_of["vao"] >= COBERTURA_MIN * dias
        seg_info = {**g_of, "fonte": "Instagram oficial", "lido": of["lido"]}
        add("seguidores", "Seguidores ganhos", g_of["ganho"], "sinal",
            f"de {ddmm(g_of['de'])} a {ddmm(g_of['ate'])} · {plural(g_of['medidos'], 'dia medido', 'dias medidos')} de {dias}",
            "Instagram oficial", of["lido"], _comparar(g_of["ganho"], base) if comparavel else None,
            nota="" if comparavel else f"as leituras só cobrem {g_of['vao']} dos {dias} dias, então não dá para comparar com períodos inteiros", destaque=True)
    elif eu:
        g = _ganho_seg(minha_serie, jan)
        if g:
            base = [x["ganho"] for x in (_ganho_seg(minha_serie, j) for j in anteriores)
                    if x and x["vao"] >= COBERTURA_MIN * dias]
            comparavel = g["vao"] >= COBERTURA_MIN * dias
            seg_info = {**g, "fonte": "leitura pública", "lido": lido_seg.get(eu)}
            add("seguidores", "Seguidores ganhos", g["ganho"], "sinal",
                f"de {ddmm(g['de'])} a {ddmm(g['ate'])} · {plural(g['medidos'], 'dia medido', 'dias medidos')} de {dias}",
                "Leitura pública do perfil", lido_seg.get(eu), _comparar(g["ganho"], base) if comparavel else None,
                nota="" if comparavel else f"as leituras só cobrem {g['vao']} dos {dias} dias, então não dá para comparar com períodos inteiros", destaque=True)

    # publicações / reels
    pub = _pub_janela(meus, jan) if eu else None
    primeiro_pub = min((p["quando"].date() for p in meus), default=None)
    ant_pub = [(_pub_janela(meus, j) if primeiro_pub and j.ini_d >= primeiro_pub else None) for j in anteriores]
    of_posts_j = [p for p in of["posts"] if jan.tem(p["quando"])]
    if of["posts"]:
        primeiro_of = min(p["quando"].date() for p in of["posts"])
        base = [sum(1 for p in of["posts"] if j.tem(p["quando"])) for j in anteriores if j.ini_d >= primeiro_of]
        formatos = {}
        for p in of_posts_j:
            formatos[p["formato"]] = formatos.get(p["formato"], 0) + 1
        add("posts", "Publicações", len(of_posts_j), "int",
            " · ".join(f"{plural(v, k.lower(), k.lower() + 's')}" for k, v in sorted(formatos.items())) or "nenhuma",
            "Instagram oficial", of["lido"], _comparar(len(of_posts_j), base))
    elif pub is not None and (pub["posts"] or meus):
        add("posts", "Reels publicados", pub["posts"], "int",
            f"{dec(pub['posts'] / (dias / 7), 1)} por semana",
            "Leitura pública dos reels", lido_reels.get(eu), _comparar(pub["posts"], [x["posts"] for x in ant_pub if x]))

    # visualizações típicas por reel: oficial na mesma idade (7 dias) quando houver
    v7 = [p["m7"]["views"] for p in of_posts_j if p["formato"] == "Reel" and p.get("m7") and p["m7"].get("views") is not None]
    if len(v7) >= MIN_AMOSTRA:
        base = []
        for j in anteriores:
            vv = [p["m7"]["views"] for p in of["posts"] if j.tem(p["quando"]) and p["formato"] == "Reel"
                  and p.get("m7") and p["m7"].get("views") is not None]
            base.append(mediana(vv) if len(vv) >= MIN_AMOSTRA else None)
        add("views_tipicas", "Visualizações típicas por reel", mediana(v7), "int",
            f"mediana de {plural(len(v7), 'reel', 'reels')}, todos com 7 dias de vida",
            "Instagram oficial", of["lido"], _comparar(mediana(v7), base), destaque=True)
    elif pub and pub["views_tipicas"] is not None:
        base_idade = mediana([x["idade_med"] for x in ant_pub if x and x["views_tipicas"] is not None])
        nota = ""
        if base_idade and pub["idade_med"] and pub["idade_med"] < base_idade / 2:
            nota = (f"os reels deste período tinham {inteiro(pub['idade_med'])} dias na leitura; os de antes, "
                    f"{inteiro(base_idade)}. Parte da diferença é só idade")
        add("views_tipicas", "Visualizações típicas por reel", pub["views_tipicas"], "int",
            f"mediana de {plural(pub['n_views'], 'reel', 'reels')} com 7 dias ou mais",
            "Leitura pública dos reels", lido_reels.get(eu),
            _comparar(pub["views_tipicas"], [x["views_tipicas"] for x in ant_pub if x]), nota=nota, destaque=True)

    if pub and pub["interacao"] is not None:
        add("interacao", "Interação por visualização", pub["interacao"], "pct",
            "curtidas + comentários a cada 100 visualizações (mediana por reel)",
            "Leitura pública dos reels", lido_reels.get(eu),
            _comparar(pub["interacao"], [x["interacao"] for x in ant_pub if x]))

    if a_of and a_of["medidos"]:
        base_ok = [x for x in ant_of if x and x["cobertura"] >= COBERTURA_MIN]
        sub_dias = f"{plural(a_of['medidos'], 'dia medido', 'dias medidos')} de {dias}"
        for chave, rot, tipo, sub, melhor in (
                ("alcance_dia", "Alcance médio por dia", "int", "contas diferentes alcançadas por dia", "maior"),
                ("views", "Visualizações da conta", "compacto", "soma dos dias medidos (posts, reels e stories)", "maior"),
                ("interacoes", "Interações", "int", "curtidas, comentários, salvamentos e compartilhamentos", "maior"),
                ("nao_seguem", "Quem viu e não segue", "pct", f"parte das {a_of['nao_seguem_base']} vinda de quem não segue", "maior"),
                ("salvamentos", "Salvamentos", "int", "soma dos dias medidos", "maior"),
                ("compartilhamentos", "Compartilhamentos", "int", "soma dos dias medidos", "maior")):
            v = a_of.get(chave)
            if v is None:
                continue
            comp = a_of["cobertura"] >= COBERTURA_MIN or chave in ("alcance_dia", "nao_seguem")
            add(chave, rot, v, tipo, f"{sub} · {sub_dias}", "Instagram oficial", of["lido"],
                _comparar(v, [x[chave] for x in base_ok]) if comp else None, melhor,
                nota="" if comp else "poucos dias medidos neste período",
                destaque=chave in ("alcance_dia", "views", "nao_seguem"))

    # ── posts do mês ──
    if of_posts_j:
        modo = "oficial"
        base_posts = [p for p in of["posts"] if jan.ini - dt.timedelta(days=90) <= p["quando"] < jan.ini]
        lista = sorted(of_posts_j, key=lambda p: p["quando"])
        tem_views = any(_valor_oficial(p, "views")[0] is not None for p in lista)
        k_rank = "views" if tem_views else "reach"
    else:
        modo = "publico"
        base_posts = []
        lista = sorted(pub["dentro"], key=lambda p: p["quando"]) if pub else []
        k_rank = "views"

    COLS_OF = [("reach", "Alcance", "int", "maior"), ("views", "Visualizações", "int", "maior"),
               ("saved", "Salvamentos", "int", "maior"), ("shares", "Compartilhamentos", "int", "maior"),
               ("follows", "Seguiram depois", "int", "maior"),
               ("ig_reels_avg_watch_time", "Tempo médio assistido", "seg", "maior"),
               ("reels_skip_rate", "Taxa de pulo", "pct", "menor")]
    faixa_post = {}
    if modo == "oficial":
        for k, _, _, _ in COLS_OF:
            vals = [v for v, igual in (_valor_oficial(p, k) for p in base_posts) if v is not None and igual]
            if len(vals) < MIN_POSTS_FAIXA:          # sem foto de 7 dias suficiente: usa o número atual
                vals = [v for v, _ in (_valor_oficial(p, k) for p in base_posts) if v is not None]
            if len(vals) >= MIN_POSTS_FAIXA:
                faixa_post[k] = (quantil(vals, .25), quantil(vals, .75), len(vals))

    def valor_rank(p):
        return _valor_oficial(p, k_rank)[0] if modo == "oficial" else (p["views"] if p["valido"] else None)

    def assentado(p):
        if modo == "oficial":
            return bool(p.get("m7")) or (agora - p["quando"]).days >= MIN_IDADE_DIAS
        return p["valido"] and (p["idade"] or 0) >= MIN_IDADE_DIAS

    settled = [p for p in lista if assentado(p) and valor_rank(p) is not None]
    med_mes = mediana([valor_rank(p) for p in settled])

    # ── concorrentes ──
    comp_linhas = []
    for u in perfis:
        info = next((c for c in conc if c["user"] == u), None)
        r = _pub_janela(reels.get(u, []), jan)
        g = _ganho_seg(segs.get(u, {}), jan)
        comp_linhas.append({"user": u, "nome": (info or {}).get("nome") or (D.get("nome") if u == eu else "") or f"@{u}",
                            "papel": "você" if u == eu else ((info or {}).get("papel") or "concorrente"),
                            "cor": cor_eu if u == eu else cores.get(u, CORES_EXTRA[0]), "r": r, "g": g,
                            "lido": lido_reels.get(u), "lido_seg": lido_seg.get(u),
                            "tem": bool(reels.get(u)) or bool(segs.get(u))})

    # ── padrões ──
    def grupos(chave_fn, rotulos):
        out = []
        for i, rot in enumerate(rotulos):
            vv = [valor_rank(p) for p in settled if chave_fn(p) == i]
            out.append((rot, mediana(vv), len(vv)))
        return out

    g_dia = grupos(lambda p: p["quando"].weekday(), DIAS_CURTO)
    rot_h = [f"{h:02d}h–{(h + 3) % 24:02d}h" for h in range(0, 24, 3)]
    g_hora = grupos(lambda p: p["quando"].hour // 3, rot_h)

    # ── testes ──
    testes = []
    try:
        for t in T.listar():
            r = T.resultado(t["id"])
            if not r.get("ok") or r["estado"] == "agendado":
                continue
            fim_t = dt.date.fromisoformat(t["fim"])
            if r["estado"] == "terminado" and (ref - fim_t).days > 120:
                continue
            testes.append(r)
    except Exception:
        testes = []

    # ── perguntas do público ──
    perg = None
    if of["comentarios"]:
        try:
            perg = M.perguntas_frequentes(dias)
        except Exception as e:
            perg = {"grupos": [], "erro": str(e), "comentarios": of["comentarios"], "perguntas_lidas": 0}
        if not perg.get("grupos"):
            perg["soltas"] = _perguntas_soltas(M, dias)

    # ── próximos passos (regras, sem IA) ──
    passos = _passos(fontes, met, comp_linhas, eu, g_dia, g_hora, settled, valor_rank, med_mes, modo, k_rank,
                     a_of, perg, testes, of, seg_info, dias, lista)

    # ── HTML ──
    corpo = []
    cab = (f'<header class="cab"><div><div class="rot">{ic("calendario")} Relatório do mês · {esc(jan.rotulo())}</div>'
           f'<h1>{esc(f"{saud}, este é o seu mês no Instagram." if saud else "O seu mês no Instagram.")}</h1>'
           f'<p class="cab-sub"><strong>{esc(nome_eu)}</strong>{f" · @{esc(eu)}" if eu else ""} · '
           f'{esc(data_longa(jan.ini_d))} a {esc(data_longa(jan.fim_d))} ({dias} dias)</p></div>'
           f'<div class="cab-meta"><span>Gerado em {agora:%d/%m/%Y} às {agora:%H:%M}</span>'
           f'<span>{esc(D.get("estudio") or "Lumio")}</span></div></header>')
    corpo.append(cab)

    if not eu:
        corpo.append(vazio("Este Lumio ainda não sabe quem é o dono do perfil. Preencha o @ em "
                           "<strong>Configurações</strong> e rode a leitura para o relatório ter números.", "alerta"))

    paradas = [f for f in fontes if f["parada"]]
    if paradas:
        itens = "".join(
            f"<li><strong>{esc(f['nome'])}</strong>: "
            + (f"sem dado novo desde {ddmm(f['lido'])} ({f['dias']} dias)." if f["lido"] else "ainda não foi lido nenhuma vez.")
            + "</li>" for f in paradas)
        corpo.append(f'<div class="aviso">{ic("alerta")}<div><strong>Atenção: leitura parada.</strong> Os números '
                     f'abaixo que vêm destas fontes podem estar velhos:<ul>{itens}</ul></div></div>')

    # resumo
    tiles = []
    for m in met:
        nota = f'<div class="kpi-nota">{esc(m["nota"])}.</div>' if m["nota"] else ""
        tiles.append(f'<div class="kpi{" kpi-d" if m["destaque"] else ""}"><div class="kpi-r">{esc(m["rotulo"])}</div>'
                     f'<div class="kpi-v">{fmt(m["valor"], m["tipo"])}</div><div class="kpi-s">{esc(m["sub"])}</div>'
                     f'{chip(m["cmp"], m["melhor"], sem="sem comparação" if m["nota"] else "sem histórico para comparar")}{nota}'
                     f'<div class="kpi-f">{ic("banco")}{esc(m["fonte"])} · lido {esc(quando_lido(m["lido"]))}</div></div>')
    if not of["tem"]:
        tiles.append(f'<div class="kpi kpi-liberar">{ic("cadeado")}<div><strong>Alcance, visualizações da conta, '
                     f'salvamentos e % de quem não segue</strong> só aparecem com o Instagram oficial. Ligue em '
                     f'<strong>Configurações › Instagram oficial</strong>.</div></div>')
    resumo = f'<div class="kpis">{"".join(tiles)}</div>' if met else vazio(
        "Ainda não há nenhum número deste perfil no período. Confira se o @ em Configurações está certo e se a "
        "leitura diária está rodando.")
    def _situacao(f):
        if not f["ligado"]:
            return f'<span class="chip chip-mudo">{esc(f["como"]) or "não ligado"}</span>'
        if f["parada"] and f["lido"]:
            return f'<span class="chip chip-ruim">parada há {f["dias"]} dias</span>'
        if f["parada"]:
            return '<span class="chip chip-ruim">nunca lida</span>'
        quando = " (hoje)" if f["dias"] == 0 else " (há " + plural(f["dias"], "dia", "dias") + ")"
        return f'<span class="chip chip-bom">em dia{quando}</span>'

    fontes_html = "".join(
        f'<tr><td>{esc(f["nome"])}</td><td>{esc(quando_lido(f["lido"])) if f["ligado"] else "não ligado"}</td>'
        f'<td>{_situacao(f)}</td></tr>' for f in fontes)
    resumo += (f'<h3 class="sub-t">Quando cada fonte foi lida pela última vez</h3><div class="tw"><table class="t">'
               f'<thead><tr><th>Fonte</th><th>Última leitura</th><th>Situação</th></tr></thead><tbody>{fontes_html}'
               f'</tbody></table></div>')
    corpo.append(secao("olho", "Resumo do período", resumo,
                       "Cada número diz de onde veio e quando foi lido. Fonte sem leitura há mais de "
                       f"{LIMITE_PARADO_DIAS} dias aparece em vermelho."))

    sem_nada = bool(eu) and not meus and not minha_serie and not of["tem"]

    # seguidores: gráfico
    if sem_nada:
        corpo.append(secao("lista", "Seguidores, posts e padrões", vazio(
            f"Ainda não existe nenhuma leitura de @{esc(eu)}: nem seguidores, nem reels, nem números oficiais. "
            "Confira se o @ em <strong>Configurações</strong> está escrito certo e rode a leitura do Instagram. "
            "Depois da primeira leitura, estas seções se preenchem sozinhas.")))
    elif seg_info:
        serie_graf = minha_serie if seg_info["fonte"] == "leitura pública" else {
            d: v["seguidores"] for d, v in of["dias"].items() if v.get("seguidores") is not None}
        g_svg = svg_linha(serie_graf, jan, cor_eu)
        n_sem = sum(1 for d in jan.dias() if d not in serie_graf)
        txt = (f"Seguidores em cada dia medido ({seg_info['fonte']}). Dia sem leitura fica em branco, com um tracinho "
               f"no eixo; a linha só liga dois dias seguidos. {plural(n_sem, 'dia ficou', 'dias ficaram')} sem leitura.")
        if g_svg:
            corpo.append(secao("pessoas", "Seguidores dia a dia",
                               f'<div class="card">{explica(esc(txt))}{g_svg}</div>'))
    elif eu:
        corpo.append(secao("pessoas", "Seguidores dia a dia", vazio(
            "Menos de 2 dias com leitura de seguidores neste período, então não dá para medir o ganho. "
            "Nada é estimado: quando a leitura diária voltar, o número aparece.")))

    # números oficiais por dia
    if a_of and a_of["medidos"]:
        chave_d = "views" if any(v.get("views") is not None for v in of["dias"].values()) else "reach"
        vals = {d: of["dias"][d].get(chave_d) for d in a_of["dias"]}
        svg = svg_dias(vals, jan, "#2E6B7A")
        if svg:
            nome_d = "visualizações" if chave_d == "views" else "contas alcançadas"
            corpo.append(secao("barras", "Instagram oficial dia a dia",
                               f'<div class="card">{explica(f"Total de {nome_d} da conta em cada dia (Meta). Dia sem barra e com tracinho = sem leitura guardada. O dia de hoje só entra depois que fecha.")}{svg}</div>'))

    # comparado com o normal
    linhas = []
    sem_hist = []
    for m in met:
        if not m["cmp"]:
            sem_hist.append(m["rotulo"].lower() + (" (" + m["nota"] + ")" if m["nota"] else ""))
            continue
        c = m["cmp"]
        frase = {"acima": "ficou <strong>acima</strong> do seu normal",
                 "dentro": "ficou <strong>dentro</strong> do seu normal",
                 "abaixo": "ficou <strong>abaixo</strong> do seu normal"}[c["veredito"]]
        rel = ""
        if c["med"]:
            rel = f" ({vezes(m['valor'] / c['med'])} a mediana dos períodos anteriores)" if c["med"] > 0 and m["valor"] >= 0 else ""
        nota = f' <span class="obs">Atenção: {esc(m["nota"])}.</span>' if m["nota"] else ""
        linhas.append(f'<div class="cmp"><div class="cmp-cab"><div><div class="cmp-r">{esc(m["rotulo"])}</div>'
                      f'<div class="cmp-txt">{fmt(m["valor"], m["tipo"])} {frase}: de {fmt(c["p25"], m["tipo"])} a '
                      f'{fmt(c["p75"], m["tipo"])} nos {c["n"]} períodos de {dias} dias antes deste{rel}.{nota}</div></div>'
                      f'{chip(c, m["melhor"])}</div>{svg_faixa(m["valor"], c, m["tipo"])}</div>')
    if linhas:
        corpo_cmp = explica("Em cada régua, a faixa clara é o seu normal (do 25º ao 75º percentil dos períodos "
                            f"anteriores de {dias} dias), os pontos pequenos são esses períodos e o ponto vinho é este. "
                            "Cada perfil tem a sua escala: aqui você é comparado só com você.") + "".join(linhas)
        if sem_hist:
            corpo_cmp += vazio("Ainda sem histórico suficiente para comparar: " + esc("; ".join(sem_hist)) +
                               f". A faixa normal precisa de {MIN_JANELAS} períodos anteriores medidos.")
        corpo.append(secao("regua", "Comparado com o seu normal", corpo_cmp,
                           "Um número sozinho não diz se o mês foi bom. Aqui ele é posto ao lado do que é comum "
                           "para o seu próprio perfil."))
    elif met:
        extra = (f" O Instagram oficial guarda dados desde {ddmm(of['desde'])}; a comparação aparece quando houver "
                 f"{MIN_JANELAS} períodos de {dias} dias guardados.") if of["tem"] and of["desde"] else ""
        corpo.append(secao("regua", "Comparado com o seu normal", vazio(
            f"Ainda não há {MIN_JANELAS} períodos anteriores medidos para montar a sua faixa normal.{esc(extra)}")))

    # posts do mês
    if not sem_nada:
        corpo.append(_secao_posts(lista, settled, modo, k_rank, valor_rank, med_mes, faixa_post, COLS_OF, agora, pub, eu))

    # todos os reels guardados pelo oficial (o mês pode estar vazio, a história não)
    corpo.append(_secao_historico_oficial(of, eu, agora))

    # concorrentes
    corpo.append(_secao_concorrentes(comp_linhas, conc, eu, jan, dias))

    # padrões
    if not sem_nada:
        corpo.append(_secao_padroes(g_dia, g_hora, settled, modo, k_rank, med_mes, cor_eu, eu))

    # perguntas
    corpo.append(_secao_perguntas(perg, of))

    # testes
    corpo.append(_secao_testes(testes))

    # próximos passos (o único bloco escuro)
    if passos:
        itens = "".join(f'<li><div class="p-n">{i}</div><div><div class="p-t">{esc(p["titulo"])}</div>'
                        f'<div class="p-d">Por quê: {esc(p["porque"])}</div></div></li>'
                        for i, p in enumerate(passos, 1))
        corpo.append(f'<section class="sec"><div class="passos"><div class="rot rot-claro">{ic("bussola")} '
                     f'3 próximos passos</div><p class="passos-sub">Montados por regra a partir dos números deste '
                     f'relatório, sem inteligência artificial. Cada passo diz o número que o justifica.</p>'
                     f'<ol>{itens}</ol></div></section>')

    corpo.append(_rodape(fontes, of, pub, eu, agora, D, conc))

    titulo = f"Relatório do mês — {nome_eu} — {jan.rotulo()}"
    doc = _documento(titulo, "".join(corpo), cor_eu)
    nome_arq = f"Relatorio_do_mes_{D.get('prefixo_arquivos') or 'Lumio'}_{fim_d.day:02d}{MESES[fim_d.month - 1]}{fim_d.year}.html"
    return doc, fim_d.isoformat(), nome_arq


def _perguntas_soltas(M, dias: int) -> list:
    """Sem agrupamento (IA fora do ar): as perguntas mais curtidas, como foram escritas."""
    try:
        con = _ro(Path(M.DB_PATH))
        corte = (dt.datetime.now(BRT) - dt.timedelta(days=dias)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
        rows = con.execute("SELECT texto, curtidas FROM comentario WHERE timestamp >= ? ORDER BY curtidas DESC",
                           (corte,)).fetchall()
        con.close()
    except sqlite3.Error:
        return []
    return [(t.strip(), c or 0) for t, c in rows if M._parece_pergunta(t)][:5]


# ── seções ───────────────────────────────────────────────────────────────────
def _secao_posts(lista, settled, modo, k_rank, valor_rank, med_mes, faixa_post, COLS_OF, agora, pub, eu):
    if not eu:
        return ""
    if not lista:
        return secao("lista", "Posts do mês", vazio("Nenhum post deste perfil foi lido neste período. "
                                                    "Se você publicou, a leitura pode estar parada (veja o resumo)."))
    nome_rank = {"views": "visualizações", "reach": "alcance"}[k_rank]
    partes = []

    def marca(k, v):
        f = faixa_post.get(k)
        if v is None or not f:
            return ""
        melhor = next((m for kk, _, _, m in COLS_OF if kk == k), "maior")
        if f[0] <= v <= f[1]:
            return ""
        acima = v > f[1]
        bom = acima == (melhor == "maior")
        return f' <span class="tag {"tag-bom" if bom else "tag-ruim"}">{"acima" if acima else "abaixo"}</span>'

    # destaques
    if len(settled) >= 2:
        ordem = sorted(settled, key=valor_rank, reverse=True)
        k = 3 if len(ordem) >= 6 else len(ordem) // 2
        top, fundo = ordem[:k], list(reversed(ordem[-k:]))

        def porque(p, bom):
            v = valor_rank(p)
            r = v / med_mes if med_mes else None
            idade = "com 7 dias de vida" if modo == "oficial" and p.get("m7") else ""
            frases = [f"{fmt(v)} {nome_rank} {idade}".strip() + (f", {vezes(r)} a mediana do mês ({fmt(med_mes)})" if r else "")]
            if modo == "oficial":
                for kk, rot, tipo, melhor in COLS_OF:
                    if kk == k_rank:
                        continue
                    vv, _ = _valor_oficial(p, kk)
                    f = faixa_post.get(kk)
                    if vv is None or not f:
                        continue
                    acima, abaixo = vv > f[1], vv < f[0]
                    if (bom and ((acima and melhor == "maior") or (abaixo and melhor == "menor"))) or \
                       (not bom and ((abaixo and melhor == "maior") or (acima and melhor == "menor"))):
                        frases.append(f"{rot.lower()}: {fmt(vv, tipo)} (seu normal: {fmt(f[0], tipo)} a {fmt(f[1], tipo)})")
            else:
                mi = mediana([x["interacao"] for x in lista if x.get("interacao") is not None])
                if p.get("interacao") is not None and mi:
                    frases.append(f"interação de {dec(p['interacao'], 1)}% (mediana do mês: {dec(mi, 1)}%)")
            return "; ".join(frases[:3]) + "."

        def card(p, i, bom):
            link = p.get("link") or p.get("url")
            leg = p["legenda"] or "(sem legenda)"
            return (f'<div class="pc {"pc-bom" if bom else "pc-ruim"}"><div class="pc-n">{i}</div><div>'
                    f'<div class="pc-d">{DIAS_CURTO[p["quando"].weekday()]} {ddmm(p["quando"])} · {p["quando"]:%H:%M}'
                    f'{" · " + esc(p["formato"]) if p.get("formato") else ""}</div>'
                    f'<a class="pc-l" href="{esc(link)}" target="_blank" rel="noopener">{esc(leg)}</a>'
                    f'<div class="pc-p">{esc(porque(p, bom))}</div></div></div>')

        partes.append(f'<div class="duo"><div><h3 class="sub-t">{ic("sobe")} Os {len(top)} que mais renderam</h3>'
                      + "".join(card(p, i, True) for i, p in enumerate(top, 1))
                      + f'</div><div><h3 class="sub-t">{ic("desce")} Os {len(fundo)} que menos renderam</h3>'
                      + "".join(card(p, i, False) for i, p in enumerate(fundo, 1)) + "</div></div>")
        fora = len(lista) - len(settled)
        partes.append(explica(
            f"Ordem por {nome_rank}"
            + (", na foto de 7 dias de cada post quando ela existe (mesma idade para todos)" if modo == "oficial" else
               ", só de reels com 7 dias ou mais na leitura (os mais novos ainda estão juntando visualizações)")
            + (f". {plural(fora, 'post ficou', 'posts ficaram')} fora da ordem por ser novo demais ou ter dado quebrado." if fora else ".")))
    else:
        partes.append(vazio("Menos de 2 posts com 7 dias ou mais neste período: ainda não dá para dizer quais "
                            "renderam mais. Os números de todos estão na tabela abaixo."))

    # tabela
    if modo == "oficial":
        cols = [c for c in COLS_OF if any(_valor_oficial(p, c[0])[0] is not None for p in lista)]
        curto = {"reach": "Alcance", "views": "Visualiz.", "saved": "Salvam.", "shares": "Compart.",
                 "follows": "Seguiram", "ig_reels_avg_watch_time": "Tempo médio", "reels_skip_rate": "Pulo"}
        cab = "".join(f'<th class="n" title="{esc(r)}">{esc(curto.get(k, r))}</th>' for k, r, _, _ in cols)
        linhas = []
        for p in lista:
            celulas = []
            for k, _, tipo, _ in cols:
                v, _ = _valor_oficial(p, k)
                celulas.append(f'<td class="n">{fmt(v, tipo)}{marca(k, v)}</td>')
            idade = ("7 dias" if p.get("m7") else
                     f"hoje ({plural((agora - p['quando']).days, 'dia', 'dias')})")
            linhas.append(f'<tr><td class="dt">{DIAS_CURTO[p["quando"].weekday()]} {ddmm(p["quando"])}<br>'
                          f'<span>{p["quando"]:%H:%M}</span></td><td class="lg"><a href="{esc(p["link"])}" target="_blank" '
                          f'rel="noopener">{esc(p["legenda"] or "(sem legenda)")}</a><span>{esc(p["formato"])}</span></td>'
                          f'{"".join(celulas)}<td class="id">{esc(idade)}</td></tr>')
        tabela = (f'<div class="tw"><table class="t t-posts"><thead><tr><th>Quando</th><th>Post</th>{cab}'
                  f'<th class="n">Números de</th></tr></thead><tbody>{"".join(linhas)}</tbody></table></div>')
        nfx = ", ".join(f"{r.lower()} ({fmt(faixa_post[k][0], t)} a {fmt(faixa_post[k][1], t)})"
                        for k, r, t, _ in cols if k in faixa_post)
        nota = ("Números oficiais da Meta. “7 dias” = foto tirada quando o post completou 7 dias (mesma idade para "
                "todos); “hoje” = número de agora, de um post que ainda não tem essa foto. "
                + (f"As etiquetas “acima” e “abaixo” comparam com o seu normal por post nos 90 dias antes: {nfx}."
                   if nfx else "As etiquetas de acima/abaixo do normal aparecem quando houver 5 posts anteriores medidos."))
    else:
        linhas = []
        for p in lista:
            r = (p["views"] / med_mes) if (p["valido"] and med_mes) else None
            novo = (p["idade"] or 0) < MIN_IDADE_DIAS
            obs = ("dado quebrado, fora das contas" if p["quebrado"] else
                   f"novo ({plural(int(p['idade'] or 0), 'dia', 'dias')} na leitura)" if novo else "")
            linhas.append(f'<tr><td class="dt">{DIAS_CURTO[p["quando"].weekday()]} {ddmm(p["quando"])}<br>'
                          f'<span>{p["quando"]:%H:%M}</span></td><td class="lg"><a href="{esc(p["url"])}" target="_blank" '
                          f'rel="noopener">{esc(p["legenda"] or "(sem legenda)")}</a>'
                          f'{f"<span>{esc(obs)}</span>" if obs else ""}</td>'
                          f'<td class="n">{fmt(p["views"])}</td><td class="n">{fmt(p["likes"])}</td>'
                          f'<td class="n">{fmt(p["comments"])}</td>'
                          f'<td class="n">{fmt(p["interacao"], "pct") if p["interacao"] is not None else "—"}</td>'
                          f'<td class="n">{vezes(r) if r and not novo else "—"}</td></tr>')
        tabela = (f'<div class="tw"><table class="t t-posts"><thead><tr><th>Quando</th><th>Reel</th><th class="n">Visualizações</th>'
                  f'<th class="n">Curtidas</th><th class="n">Comentários</th><th class="n">Interação</th>'
                  f'<th class="n">vs. mediana do mês</th></tr></thead>'
                  f'<tbody>{"".join(linhas)}</tbody></table></div>')
        nota = ("Leitura pública dos reels: só visualizações, curtidas e comentários. Alcance, salvamentos, "
                "compartilhamentos, quem seguiu depois, tempo assistido e taxa de pulo só existem com o Instagram "
                "oficial ligado (Configurações › Instagram oficial). Cada número é o do dia da última leitura, "
                "então reels mais velhos tiveram mais tempo para juntar visualizações.")
        if pub and pub["quebrados"]:
            nota += f" {plural(pub['quebrados'], 'reel tinha', 'reels tinham')} dado quebrado (curtidas maiores que visualizações ou interação acima de 25%) e ficou fora das contas."
    partes.append(f'<h3 class="sub-t">Todos os posts do período ({len(lista)})</h3>{tabela}{explica(esc(nota))}')
    return secao("lista", "Posts do mês", "".join(partes))


def _secao_historico_oficial(of, eu, agora):
    """Todos os posts que o Instagram oficial já mediu, separados por formato. Cada post é comparado com o
    normal DAQUELE formato (carrossel com carrossel, reel com reel): diz quais bombaram e quais não.
    Responde "o que já funcionou com o meu público", mesmo num mês sem post novo."""
    if not eu or not of.get("posts"):
        return ""
    def v(p, k):
        x, _ = _valor_oficial(p, k)
        return x
    posts = [p for p in of["posts"] if v(p, "views") is not None or v(p, "reach") is not None]
    if len(posts) < 3:
        return ""
    ultimo = max(p["quando"] for p in of["posts"])
    parado = (agora.date() - ultimo.date()).days
    resumo = (f"Seu último post foi em {ddmm(ultimo)}/{ultimo:%Y}"
              + (f", há {plural(parado, 'dia', 'dias')}." if parado > 0 else ", hoje."))
    if parado > 30:
        resumo += " Sem post novo, o Instagram só continua mostrando os antigos; as tabelas dizem quais deles merecem uma continuação."
    grupos = {}
    for p in posts:
        grupos.setdefault(p["formato"], []).append(p)
    ordem = sorted(grupos, key=lambda f: -len(grupos[f]))
    blocos = "".join(_bloco_formato(f, grupos[f], v) for f in ordem)
    corpo = (f'<p class="hist-p">{esc(resumo)}</p>'
             + _formatos_oficial(posts, v)
             + blocos
             + explica(esc("Números oficiais da Meta, com tudo o que o Lumio já guardou (não só o mês). Cada post é "
                           "comparado com a mediana do próprio formato: “bombou” = 1,5 vez o seu normal ou mais; "
                           "“fraco” = 60% do normal ou menos. Posts de antes de a conta virar profissional não têm "
                           "números e ficam de fora. Taxa de pulo (só reels): parte de quem pulou nos primeiros "
                           "segundos; quanto menor, melhor.")))
    return secao("estrela", "Seus posts pelos números oficiais", corpo,
                 f"{plural(len(posts), 'post medido', 'posts medidos')} pela Meta, de todos os tempos, "
                 "separados por formato.")


_PLURAL_FMT = {"Reel": "Reels", "Carrossel": "Carrosséis", "Post": "Posts de foto"}


def _bloco_formato(formato, lista, v) -> str:
    reel = formato == "Reel"
    # régua do formato: alcance (pessoas diferentes) quando existe; no carrossel, "views" conta cada slide
    chave = "reach" if sum(v(p, "reach") is not None for p in lista) >= len(lista) * .8 else "views"
    nome_chave = {"reach": "alcance", "views": "visualizações"}[chave]
    lista = sorted(lista, key=lambda p: v(p, chave) or 0, reverse=True)
    vals = [x for x in (v(p, chave) for p in lista) if x is not None]
    med = mediana(vals) if len(vals) >= 3 else None
    cols = ([("views", "Visualizações", "int"), ("reach", "Alcance", "int"),
             ("ig_reels_avg_watch_time", "Tempo médio assistido", "seg"), ("reels_skip_rate", "Taxa de pulo", "pct")]
            if reel else [("reach", "Alcance", "int"), ("views", "Visualizações", "int")])
    cols += [("saved", "Salvamentos", "int"), ("shares", "Compartilhamentos", "int"),
             ("follows", "Seguiram depois", "int"), ("profile_visits", "Visitas ao perfil", "int")]
    cols = [c for c in cols if any(v(p, c[0]) is not None for p in lista)]

    def selo(p):
        x = v(p, chave)
        if med is None or not med or x is None:
            return None, ""
        r = x / med
        if r >= 1.5:
            return r, "bombou"
        if r <= 0.6:
            return r, "fraco"
        return r, ""

    linhas, bombou, fraco = [], [], []
    for p in lista:
        q = p["quando"]
        r, s = selo(p)
        (bombou if s == "bombou" else fraco if s == "fraco" else []).append(p)
        etq = (' <span class="tag tag-bom">bombou</span>' if s == "bombou"
               else ' <span class="tag tag-ruim">fraco</span>' if s == "fraco" else "")
        cel = "".join(f'<td class="n">{fmt(v(p, k), t)}</td>' for k, _, t in cols)
        linhas.append(f'<tr><td class="dt">{ddmm(q)}/{q:%y}</td><td class="lg"><a href="{esc(p["link"] or "#")}" '
                      f'target="_blank" rel="noopener">{esc(p["legenda"] or "(sem legenda)")}</a></td>'
                      f'<td class="n">{vezes(r) if r is not None else "—"}{etq}</td>{cel}</tr>')
    cab = "".join(f'<th class="n">{esc(rot)}</th>' for _, rot, _ in cols)
    tabela = (f'<div class="tw"><table class="t t-posts"><thead><tr><th>Quando</th><th>Post</th>'
              f'<th class="n">vs. seu normal</th>{cab}</tr></thead><tbody>{"".join(linhas)}</tbody></table></div>')

    frases = []
    if med is not None:
        frases.append(f"Seu normal de {_PLURAL_FMT.get(formato, formato).lower()}: {fmt(med)} de {nome_chave} por post.")
        if bombou:
            frases.append(f"{plural(len(bombou), 'bombou', 'bombaram')} (1,5 vez o normal ou mais): "
                          + "; ".join(f"“{_legenda(p['legenda'] or '(sem legenda)', 50)}”" for p in bombou[:3])
                          + ("…" if len(bombou) > 3 else "") + ".")
        if fraco:
            frases.append(f"{plural(len(fraco), 'ficou fraco', 'ficaram fracos')} (60% do normal ou menos).")
    else:
        frases.append(f"Menos de 3 {_PLURAL_FMT.get(formato, formato).lower()} medidos: ainda não dá para dizer o que é o seu normal.")
    if reel and len(lista) >= 3:  # o que separa os reels que renderam dos que não renderam
        terco = max(1, len(lista) // 3)
        top, fundo = lista[:terco], lista[-terco:]
        for k, t in (("reels_skip_rate", "pct"), ("ig_reels_avg_watch_time", "seg")):
            a = [x for x in (v(p, k) for p in top) if x is not None]
            b = [x for x in (v(p, k) for p in fundo) if x is not None]
            if len(a) >= 2 and len(b) >= 2:
                if k == "reels_skip_rate":
                    frases.append(f"Nos {len(top)} que mais renderam, {fmt(mediana(a), t)} pularam logo no começo; "
                                  f"nos {len(fundo)} que menos renderam, {fmt(mediana(b), t)}.")
                else:
                    frases.append(f"Tempo médio assistido: {fmt(mediana(a), t)} nos que mais renderam, contra "
                                  f"{fmt(mediana(b), t)} nos que menos renderam.")
    return (f'<h3 class="sub-t">{ic("lista")} {esc(_PLURAL_FMT.get(formato, formato))} ({len(lista)})</h3>'
            f'<p class="hist-p">{esc(" ".join(frases))}</p>{tabela}')


def _formatos_oficial(posts, v) -> str:
    """Reels x Carrosséis x Posts, pela mediana por post de cada número oficial. Diz em que formato apostar.
    Só entra formato com 3 posts ou mais medidos; com um formato só, não há o que comparar."""
    MIN = 3
    grupos = {}
    for p in posts:
        grupos.setdefault(p["formato"], []).append(p)
    grupos = {f: g for f, g in grupos.items() if len(g) >= MIN}
    if len(grupos) < 2:
        return ""
    cols = [("views", "Visualizações"), ("reach", "Alcance"), ("saved", "Salvamentos"),
            ("shares", "Compartilhamentos"), ("follows", "Seguiram depois")]
    med = {f: {k: (mediana(x) if len(x := [y for y in (v(p, k) for p in g) if y is not None]) >= MIN else None)
               for k, _ in cols} for f, g in grupos.items()}
    cols = [c for c in cols if any(med[f][c[0]] is not None for f in grupos)]
    ordem = sorted(grupos, key=lambda f: -len(grupos[f]))
    linhas = []
    for f in ordem:
        cel = []
        for k, _ in cols:
            vals = [med[g][k] for g in grupos if med[g][k] is not None]
            x = med[f][k]
            top = x is not None and len(vals) >= 2 and x == max(vals) and x > 0
            cel.append(f'<td class="n">{"<strong>" if top else ""}{fmt(x)}{"</strong>" if top else ""}</td>')
        linhas.append(f'<tr><td class="lg">{esc(f)}<span>{plural(len(grupos[f]), "post medido", "posts medidos")}'
                      f'</span></td>{"".join(cel)}</tr>')
    cab = "".join(f'<th class="n">{esc(r)}</th>' for _, r in cols)
    # uma frase por número em que um formato ganha com folga (pelo menos 1,5x o segundo)
    frases = []
    for k, rot in cols:
        vals = sorted(((med[f][k], f) for f in grupos if med[f][k] is not None), reverse=True)
        if len(vals) >= 2 and vals[1][0] > 0 and vals[0][0] >= 1.5 * vals[1][0]:
            frases.append(f"{rot.lower()}: {vals[0][1].lower()} ({fmt(vals[0][0])} por post) contra "
                          f"{vals[1][1].lower()} ({fmt(vals[1][0])})")
    txt = ("Onde cada formato ganha com folga, por post: " + "; ".join(frases) + "."
           if frases else "Nenhum formato ganha com folga (1,5 vez o outro) em nenhum número: a diferença está no assunto, não no formato.")
    return (f'<h3 class="sub-t">{ic("regua")} Formato por formato</h3><p class="hist-p">{esc(txt)}</p>'
            f'<div class="tw"><table class="t"><thead><tr><th>Formato</th>{cab}</tr></thead>'
            f'<tbody>{"".join(linhas)}</tbody></table></div>'
            + explica(esc("Mediana por post de cada formato (o post do meio, não a média, para um viral não distorcer). "
                          "Em negrito, o formato que vai melhor em cada número. Salvamentos e compartilhamentos dizem "
                          "o que o público quer guardar e mandar para alguém; seguiram depois, o que traz seguidor."))
)


def _secao_concorrentes(linhas, conc, eu, jan, dias):
    if not eu:
        return ""
    if not conc:
        return secao("pessoas", "Você e os concorrentes", vazio(
            "Nenhum concorrente cadastrado. Cadastre os perfis que você acompanha em <strong>Configurações</strong> "
            "e a leitura diária passa a trazer os números deles para cá."))
    com = [x for x in linhas if x["tem"] and x["user"] != eu]
    sem = [x for x in linhas if not x["tem"] and x["user"] != eu]
    if not com:
        return secao("pessoas", "Você e os concorrentes", vazio(
            "Os concorrentes cadastrados (" + esc(", ".join("@" + x["user"] for x in sem)) + ") ainda não têm "
            "nenhuma leitura guardada. Eles entram aqui depois da próxima leitura pública."))
    vis = [x for x in linhas if x["tem"]]
    sem_txt = (vazio("Sem leitura guardada para: " + esc(", ".join("@" + x["user"] for x in sem)) + ".")) if sem else ""

    def pct(x):
        g = x["g"]
        return g["ganho"] / g["inicio"] * 100 if g and g["inicio"] else None

    tab = []
    for x in vis:
        r, g = x["r"], x["g"]
        seg = (f"{sinal(g['ganho'])} ({dec(pct(x), 2)}%)<br><span>{plural(g['medidos'], 'dia medido', 'dias medidos')}, "
               f"{ddmm(g['de'])} a {ddmm(g['ate'])}</span>") if g else "—<br><span>menos de 2 dias medidos</span>"
        tab.append(f'<tr{" class=eu" if x["user"] == eu else ""}><td><span class="bolinha" style="background:{x["cor"]}"></span>'
                   f'<strong>@{esc(x["user"])}</strong><br><span>{esc(x["papel"])}</span></td>'
                   f'<td class="n">{r["posts"]}<br><span>{dec(r["posts"] / (dias / 7), 1)} por semana</span></td>'
                   f'<td class="n">{fmt(r["views_tipicas"])}<br><span>{plural(r["n_views"], "reel", "reels")} com 7+ dias</span></td>'
                   f'<td class="n">{fmt(r["interacao"], "pct")}</td><td class="n">{seg}</td>'
                   f'<td class="dt">{esc(quando_lido(x["lido"]))}</td></tr>')
    tabela = (f'<div class="tw"><table class="t"><thead><tr><th>Perfil</th><th class="n">Reels no período</th>'
              f'<th class="n">Visualizações típicas</th><th class="n">Interação</th><th class="n">Seguidores</th>'
              f'<th>Última leitura</th></tr></thead>'
              f'<tbody>{"".join(tab)}</tbody></table></div>')

    graf = []
    itens_v = [(f"@{x['user']}", x["r"]["views_tipicas"], x["cor"], fmt(x["r"]["views_tipicas"], "compacto") if x["r"]["views_tipicas"] is not None else "sem dado") for x in vis]
    if sum(1 for _, v, _, _ in itens_v if v) >= 2:
        eu_v = next((x["r"]["views_tipicas"] for x in vis if x["user"] == eu), None)
        frase = "Visualizações típicas por reel (mediana dos reels com 7 dias ou mais, publicados no período)."
        if eu_v:
            outros = [(x["user"], x["r"]["views_tipicas"]) for x in vis if x["user"] != eu and x["r"]["views_tipicas"]]
            if outros:
                u, v = max(outros, key=lambda t: t[1])
                frase += f" O seu reel típico fez {vezes(eu_v / v)} o de @{u}."
        graf.append(f'<div class="card">{explica(esc(frase))}{svg_hbarras(itens_v, "v")}</div>')
    itens_f = [(f"@{x['user']}", x["r"]["posts"] / (dias / 7), x["cor"], f"{dec(x['r']['posts'] / (dias / 7), 1)} por semana") for x in vis]
    if any(v for _, v, _, _ in itens_f):
        graf.append(f'<div class="card">{explica("Frequência: reels publicados por semana no período.")}{svg_hbarras(itens_f, "f")}</div>')
    itens_g = [(f"@{x['user']}", pct(x), x["cor"], f"{dec(pct(x), 2)}%" if pct(x) is not None else "sem leitura") for x in vis]
    if sum(1 for _, v, _, _ in itens_g if v is not None) >= 2:
        frase = ("Crescimento: seguidores ganhos em % do tamanho de cada perfil, entre o primeiro e o último dia "
                 "medido no período (os dias medidos de cada um estão na tabela).")
        graf.append(f'<div class="card">{explica(esc(frase))}{svg_hbarras([(a, max(v or 0, 0), c, t) for a, v, c, t in itens_g], "g")}</div>')
    nota = explica("Tudo aqui vem da leitura pública, a única que existe para perfis de outras pessoas: a Meta não "
                   "libera alcance, salvamentos nem compartilhamentos de outras contas. Reels com dado quebrado ficam "
                   "fora das contas. Visualizações são as do dia da última leitura de cada perfil.")
    return secao("pessoas", "Você e os concorrentes", sem_txt + tabela + '<div class="grafs">' + "".join(graf) + "</div>" + nota,
                 f"Os mesmos {dias} dias para todos, com a mesma régua.")


def _secao_padroes(g_dia, g_hora, settled, modo, k_rank, med_mes, cor, eu):
    if not eu:
        return ""
    nome = {"views": "visualizações", "reach": "alcance"}[k_rank]
    if len(settled) < MIN_AMOSTRA:
        qtos = ("Nenhum post" if not settled else "Só " + plural(len(settled), "post", "posts")) + " com 7 dias ou mais"
        return secao("relogio", "Padrões do mês", vazio(
            f"{qtos} neste período (precisa de {MIN_AMOSTRA} ou mais). Com tão pouco, qualquer padrão de dia ou "
            "horário seria sorte."))

    def frase(gr, como):
        ok = [(r, v, n) for r, v, n in gr if v is not None and n >= MIN_AMOSTRA]
        poucos = [r for r, v, n in gr if v is not None and n < MIN_AMOSTRA]
        if not ok:
            return (f"Nenhum {como} teve {MIN_AMOSTRA} posts ou mais neste período, então não dá para concluir qual "
                    f"rende mais. Todas as barras estão hachuradas (menos de {MIN_AMOSTRA} posts).")
        if len(ok) == 1:
            return (f"Só {ok[0][0]} teve {MIN_AMOSTRA} posts ou mais. Sem outro {como} para comparar, não dá para "
                    f"concluir. As barras hachuradas têm menos de {MIN_AMOSTRA} posts.")
        best = max(ok, key=lambda t: t[1])
        worst = min(ok, key=lambda t: t[1])
        s = (f"Melhor {como}: {best[0]}, com mediana de {fmt(best[1])} {nome} por post ({plural(best[2], 'post', 'posts')}); "
             f"o mais fraco foi {worst[0]}, com {fmt(worst[1])} ({plural(worst[2], 'post', 'posts')}).")
        if poucos:
            s += f" Barras hachuradas ({', '.join(poucos)}) têm menos de {MIN_AMOSTRA} posts: não conclua nada delas."
        return s

    corpo = (f'<div class="duo"><div class="card"><h3 class="sub-t">Dia da semana</h3>'
             f'{explica(esc(frase(g_dia, "dia")))}{svg_barras(g_dia, "curto", cor, "d")}</div>'
             f'<div class="card"><h3 class="sub-t">Faixa de horário (Brasília)</h3>'
             f'{explica(esc(frase(g_hora, "horário")))}{svg_barras([(r[:3], v, n) for r, v, n in g_hora], "curto", "#2E6B7A", "h")}</div></div>')
    base = ("na foto de 7 dias quando existe" if modo == "oficial" else "só reels com 7 dias ou mais na leitura")
    corpo += explica(esc(f"Mediana de {nome} por post em cada grupo, {base}. Cada barra de horário é uma faixa de 3 horas "
                         f"que começa na hora escrita; o número embaixo da barra é quantos posts ela tem. "
                         f"{plural(len(settled), 'post entrou', 'posts entraram')} na conta; a mediana geral foi "
                         f"{fmt(med_mes)}. Padrão de um mês só é pista, não regra."))
    return secao("relogio", "Padrões do mês", corpo)


def _secao_perguntas(perg, of):
    if not of["tem"]:
        return secao("pergunta", "O que o público mais pergunta", vazio(
            "As perguntas vêm dos comentários, que só chegam com o Instagram oficial ligado "
            "(<strong>Configurações › Instagram oficial</strong>, com a permissão de comentários)."))
    if not perg:
        return secao("pergunta", "O que o público mais pergunta", vazio(
            "Nenhum comentário guardado ainda. Se a leitura oficial está ligada, confira se o código de acesso tem a "
            "permissão de comentários."))
    grupos = perg.get("grupos") or []
    if grupos:
        itens = "".join(f'<li><div class="q-n">{g["vezes"]}x</div><div><div class="q-t">{esc(g["pergunta"])}</div>'
                        + (f'<div class="q-e">Ex.: “{esc(g["exemplos"][0])}”</div>' if g.get("exemplos") else "")
                        + "</div></li>" for g in grupos[:6])
        corpo = (explica(esc(f"Perguntas dos comentários dos últimos {perg.get('dias', 30)} dias, juntadas quando pedem a "
                             f"mesma coisa. O número é a contagem real de comentários ({perg.get('comentarios', 0)} lidos, "
                             f"{perg.get('perguntas_lidas', 0)} com cara de pergunta)."))
                 + f'<ol class="perg">{itens}</ol>')
    elif perg.get("soltas"):
        itens = "".join(f'<li><div class="q-n">{c}</div><div><div class="q-t">“{esc(t[:200])}”</div>'
                        f'<div class="q-e">{plural(c, "curtida", "curtidas")}</div></div></li>' for t, c in perg["soltas"])
        corpo = (explica("Não consegui juntar as perguntas parecidas agora, então aqui estão as mais curtidas, como "
                         "foram escritas.") + f'<ol class="perg">{itens}</ol>')
    else:
        corpo = vazio(esc(f"{perg.get('comentarios', 0)} comentários lidos, sem nenhuma pergunta que se repita."))
    return secao("pergunta", "O que o público mais pergunta", corpo)


def _secao_testes(testes):
    if not testes:
        return secao("frasco", "Testes", vazio(
            "Nenhum teste em andamento ou terminado. Na tela <strong>Testes</strong> você registra uma mudança "
            "(ex.: postar em outro horário) e o Lumio diz se ela mudou algo de verdade."))
    cards = []
    for r in testes:
        t = r["teste"]
        vs = [m["veredito"] for m in r["metricas"]]
        if not vs:
            geral = "sem base para comparar"
        elif all(v == "poucos" for v in vs):
            geral = "poucos posts para concluir"
        elif "melhor" in vs and "pior" not in vs:
            geral = "melhorou"
        elif "pior" in vs and "melhor" not in vs:
            geral = "piorou"
        elif "melhor" in vs and "pior" in vs:
            geral = "resultado misto"
        else:
            geral = "sem diferença clara"
        cls = {"melhorou": "chip-bom", "piorou": "chip-ruim"}.get(geral, "chip-neutro")
        estado = "em andamento" if r["estado"] == "andamento" else "terminado"
        if r["estado"] == "andamento" and geral in ("melhorou", "piorou", "resultado misto"):
            geral = "até agora: " + geral
        mets = "".join(
            f'<li><strong>{esc(m["rotulo"])}</strong>: '
            + {"melhor": "melhor", "pior": "pior", "igual": "dentro da variação normal", "poucos": "poucos posts"}[m["veredito"]]
            + (f' (mediana {fmt(m["teste"]["mediana"])}; seu normal {fmt(m["base"]["p25"])} a {fmt(m["base"]["p75"])})'
               if m["teste"]["mediana"] is not None else "")
            + (f', p = {dec(m["p"], 2)}' if m.get("p") is not None else "") + "</li>" for m in r["metricas"])
        obs = []
        if r.get("preliminar"):
            obs.append("preliminar: nem todo post do teste tem 7 dias")
        obs.append(f"{plural(r['teste_n'], 'post', 'posts')} no teste contra {r['base_n']} antes")
        obs.append("números oficiais" if r["fonte"] == "oficial" else "leitura pública")
        cards.append(f'<div class="card teste"><div class="teste-cab"><div><div class="teste-n">{esc(t["nome"])}</div>'
                     f'<div class="teste-m">{esc(t.get("mudanca") or "")}</div>'
                     f'<div class="teste-d">{ddmm(dt.date.fromisoformat(t["inicio"]))} a {ddmm(dt.date.fromisoformat(t["fim"]))} · {estado}</div></div>'
                     f'<span class="chip {cls}">{esc(geral)}</span></div>'
                     + (f'<ul class="teste-l">{mets}</ul>' if mets else "")
                     + f'<div class="teste-o">{esc(" · ".join(obs))}</div></div>')
    return secao("frasco", "Testes", explica(
        "Cada teste é comparado com a sua faixa normal dos 30 dias antes dele. “Melhor” ou “pior” só quando a diferença "
        "passa no teste estatístico (Mann-Whitney, p menor que 0,10); senão, cabe na variação de sempre.")
        + "".join(cards))


def _rodape(fontes, of, pub, eu, agora, D, conc):
    def lin(f):
        if not f["ligado"]:
            return f"<li><strong>{esc(f['nome'])}</strong>: não ligado. {esc(f['como'])}</li>"
        if not f["lido"]:
            return f"<li><strong>{esc(f['nome'])}</strong>: ainda não foi lida nenhuma vez.</li>"
        return f"<li><strong>{esc(f['nome'])}</strong>: última leitura {esc(quando_lido(f['lido']))}.</li>"

    origem = "".join(lin(f) for f in fontes)
    nao_sabe = [
        "Idade, cidade e gênero de quem segue você (demografia): o Lumio ainda não lê esses números.",
        "Seguidores nos dias sem leitura: ficam em branco. Nada é estimado nem preenchido.",
        "Alcance, salvamentos, compartilhamentos e tempo assistido dos concorrentes: a Meta não libera números de outras contas.",
        "Por que um post foi bem ou mal: o relatório mostra números, não causas.",
    ]
    if not of["tem"]:
        nao_sabe.insert(0, "Alcance, visualizações da conta, salvamentos, compartilhamentos, quem viu e não segue, "
                           "tempo assistido, taxa de pulo, Stories e comentários: só com o Instagram oficial ligado.")
        nao_sabe.append("Carrosséis e fotos: a leitura pública só lê reels.")
        nao_sabe.append("Reels na mesma idade: sem o oficial, cada reel tem o número do dia em que foi lido, então "
                        "reels mais velhos tiveram mais tempo para juntar visualizações.")
    else:
        nao_sabe.append("Stories que ficaram no ar enquanto o Lumio estava desligado: a Meta só os mostra por 24 horas.")
    if pub and pub["quebrados"]:
        nao_sabe.append(f"{plural(pub['quebrados'], 'reel', 'reels')} do período com dado quebrado (ficaram fora das contas).")
    return (f'<footer class="rodape"><div class="duo"><div><h3 class="sub-t">{ic("banco")} De onde vem cada número</h3>'
            f'<ul>{origem}<li><strong>Testes</strong>: tela Testes do Lumio.</li></ul></div>'
            f'<div><h3 class="sub-t">{ic("info")} O que este relatório não sabe</h3><ul>'
            + "".join(f"<li>{esc(x)}</li>" for x in nao_sabe)
            + f'</ul></div></div><div class="rodape-l"><span>Lumio · {esc(D.get("estudio") or "Lumio")}</span>'
              f'<span>Gerado em {agora:%d/%m/%Y} às {agora:%H:%M} · horários de Brasília</span></div></footer>')


# ── próximos passos ──────────────────────────────────────────────────────────
def _passos(fontes, met, comp, eu, g_dia, g_hora, settled, valor_rank, med_mes, modo, k_rank, a_of, perg,
            testes, of, seg_info, dias, lista) -> list:
    c = []                                         # (prioridade, título, porquê)
    nome = {"views": "visualizações", "reach": "alcance"}[k_rank]
    mm = {m["chave"]: m for m in met}

    paradas = [f for f in fontes if f["parada"] and f["ligado"]]
    if paradas:
        f = max(paradas, key=lambda x: (x["dias"] is None, x["dias"] or 0))
        extra = f" (e mais {plural(len(paradas) - 1, 'fonte', 'fontes')} na mesma situação)" if len(paradas) > 1 else ""
        if f["lido"]:
            c.append((100, f"Faça a leitura de “{f['nome']}” voltar a rodar",
                      f"ela está sem dado novo há {f['dias']} dias, desde {ddmm(f['lido'])}{extra}."))
        else:
            c.append((100, "Rode a primeira leitura do Instagram",
                      f"“{f['nome']}” ainda tem 0 leituras guardadas{extra}; confira o @ em Configurações."))

    if seg_info and seg_info["vao"] < COBERTURA_MIN * dias and not paradas:
        c.append((85, "Deixe a leitura de seguidores rodar todos os dias",
                  f"as leituras de seguidores só cobrem {seg_info['vao']} dos {dias} dias do período ({ddmm(seg_info['de'])} a "
                  f"{ddmm(seg_info['ate'])}), então o ganho do mês não pode ser comparado com o seu normal."))

    ordem_t = {"views": 0, "reach": 1, "saved": 2, "shares": 3, "likes": 4, "comments": 5}
    for r in testes:
        if r["estado"] != "terminado":
            continue
        for m in sorted(r["metricas"], key=lambda x: ordem_t.get(x["chave"], 9)):
            if m["veredito"] in ("melhor", "pior") and m["teste"]["mediana"] is not None:
                t = r["teste"]
                if m["veredito"] == "melhor":
                    c.append((90, f"Mantenha a mudança do teste “{t['nome']}”",
                              f"{m['rotulo']} no teste: mediana de {fmt(m['teste']['mediana'])}, acima do seu normal de "
                              f"{fmt(m['base']['p25'])} a {fmt(m['base']['p75'])} (p = {dec(m['p'], 2)})."))
                else:
                    c.append((90, f"Volte ao jeito de antes do teste “{t['nome']}”",
                              f"{m['rotulo']} no teste: mediana de {fmt(m['teste']['mediana'])}, abaixo do seu normal de "
                              f"{fmt(m['base']['p25'])} a {fmt(m['base']['p75'])} (p = {dec(m['p'], 2)})."))
                break

    p = mm.get("posts")
    if p and p["cmp"] and p["cmp"]["veredito"] == "abaixo":
        c.append((80, "Volte ao seu ritmo de publicação",
                  f"foram {p['valor']} posts no período; o seu normal é de {fmt(p['cmp']['p25'])} a {fmt(p['cmp']['p75'])}."))

    for gr, como in ((g_hora, "horário"), (g_dia, "dia")):
        ok = [(r, v, n) for r, v, n in gr if v is not None and n >= MIN_AMOSTRA]
        if len(ok) >= 2 and med_mes:
            best = max(ok, key=lambda t: t[1])
            worst = min(ok, key=lambda t: t[1])
            if best[1] >= 1.25 * med_mes:
                rot = best[0] if como == "horário" else DIAS_ART_PL[DIAS_CURTO.index(best[0])]
                c.append((75 if como == "horário" else 72, f"Dê prioridade {('à faixa das ' + rot) if como == 'horário' else ('aos posts ' + rot)}",
                          f"mediana de {fmt(best[1])} {nome} por post ({plural(best[2], 'post', 'posts')}), contra "
                          f"{fmt(med_mes)} no geral; o pior {como} ({worst[0]}) ficou em {fmt(worst[1])}."))

    nf = mm.get("nao_seguem")
    if nf and (nf["valor"] < 40 or (nf["cmp"] and nf["cmp"]["veredito"] == "abaixo")):
        c.append((70, "Faça posts pensados para quem ainda não segue você",
                  f"só {dec(nf['valor'], 1)}% das {a_of['nao_seguem_base'] if a_of else 'visualizações'} vieram de quem não segue"
                  + (f" (seu normal: {dec(nf['cmp']['p25'], 1)}% a {dec(nf['cmp']['p75'], 1)}%)." if nf["cmp"] else ".")))

    if perg and perg.get("grupos"):
        g = perg["grupos"][0]
        c.append((66, f"Responda num post: “{g['pergunta']}”",
                  f"essa pergunta apareceu {g['vezes']} vezes nos comentários do período."))

    if modo == "oficial":
        skip = [v for v in (_valor_oficial(x, "reels_skip_rate")[0] for x in lista) if v is not None]
        if len(skip) >= MIN_AMOSTRA and mediana(skip) >= 50:
            c.append((64, "Reforce os 3 primeiros segundos dos reels",
                      f"a taxa de pulo mediana do período foi {dec(mediana(skip), 1)}%: metade ou mais das pessoas passou direto."))

    vt = mm.get("views_tipicas")
    if settled and med_mes:
        best = max(settled, key=valor_rank)
        r = valor_rank(best) / med_mes
        if r >= 1.5:
            pr = 68 if (vt and vt["cmp"] and vt["cmp"]["veredito"] == "abaixo") else 62
            leg = best["legenda"][:60] + ("…" if len(best["legenda"]) > 60 else "") if best["legenda"] else "o melhor post do mês"
            c.append((pr, f"Faça uma continuação de “{leg}”",
                      f"foi o post que mais rendeu: {fmt(valor_rank(best))} {nome}, {vezes(r)} a mediana do mês ({fmt(med_mes)})."))

    if eu:
        eu_l = next((x for x in comp if x["user"] == eu), None)
        if eu_l and eu_l["r"]["views_tipicas"]:
            melhores = [x for x in comp if x["user"] != eu and x["r"]["views_tipicas"]
                        and x["r"]["views_tipicas"] > eu_l["r"]["views_tipicas"] * 1.5 and x["r"]["n_views"] >= MIN_AMOSTRA]
            if melhores:
                x = max(melhores, key=lambda y: y["r"]["views_tipicas"])
                c.append((50, f"Estude os reels de @{x['user']} deste período",
                          f"o reel típico de @{x['user']} fez {fmt(x['r']['views_tipicas'])} visualizações, "
                          f"{vezes(x['r']['views_tipicas'] / eu_l['r']['views_tipicas'])} o seu ({fmt(eu_l['r']['views_tipicas'])})."))

    if not of["tem"]:
        c.append((40, "Ligue o Instagram oficial em Configurações",
                  "hoje há 0 dias de números oficiais guardados: sem eles o relatório não vê alcance, salvamentos, "
                  "compartilhamentos nem quem viu e não segue."))

    c.sort(key=lambda t: -t[0])
    vistos, out = set(), []
    for _, titulo, porque in c:
        if titulo in vistos:
            continue
        vistos.add(titulo)
        out.append({"titulo": titulo, "porque": porque})
        if len(out) == 3:
            break
    return out


# ── documento ────────────────────────────────────────────────────────────────
CSS = """
:root{--papel:#EFE6CC;--papel-2:#F7F0DD;--papel-3:#E5D7B7;--tinta:#1B1B1B;--tinta-2:rgba(27,27,27,.7);
--tinta-3:rgba(27,27,27,.55);--linha:rgba(27,27,27,.14);--linha-2:rgba(27,27,27,.24);--vinho:#8E1F1F;--ouro:#E0A017;
--ouro-escuro:#7A5600;--tijolo:#C96024;--salvia:#6E8B6B;--salvia-esc:#3F5E3C;--petroleo:#2E6B7A;--erro:#B0442A;--erro-esc:#9E3B24;
--arco:linear-gradient(90deg,#E0A017,#F0BD47,#C96024,#B0442A,#6E8B6B,#2E6B7A);
--titulo:'Fraunces',Georgia,'Times New Roman',serif;--texto:'Newsreader',Georgia,'Times New Roman',serif;
--dado:'Courier Prime','Courier New',Courier,monospace;--raio:14px}
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
html{-webkit-text-size-adjust:100%}
body{background:var(--papel);color:var(--tinta);font-family:var(--texto);font-size:17px;line-height:1.55;
background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3'/><feColorMatrix type='saturate' values='0'/></filter><rect width='160' height='160' filter='url(%23n)' opacity='.06'/></svg>")}
body::before{content:'';display:block;height:5px;background:var(--arco)}
a{color:var(--vinho)}
svg.i{width:1.05em;height:1.05em;stroke:currentColor;fill:none;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;vertical-align:-.16em;flex-shrink:0}
.wrap{max-width:1120px;margin:0 auto;padding:40px 24px 70px}
.rot{font-family:var(--dado);font-size:.76rem;font-weight:700;letter-spacing:.18em;text-transform:uppercase;color:var(--vinho);display:flex;align-items:center;gap:8px;margin-bottom:12px}
.cab{display:grid;grid-template-columns:1fr auto;gap:24px;align-items:end;padding-bottom:26px;margin-bottom:28px;border-bottom:1px solid var(--linha-2)}
.cab h1{font-family:var(--titulo);font-weight:900;font-size:clamp(1.9rem,4.2vw,3rem);line-height:1.06;letter-spacing:-.8px}
.cab-sub{margin-top:10px;color:var(--tinta-2);font-size:1.02rem}
.cab-meta{display:flex;flex-direction:column;align-items:flex-end;gap:4px;font-family:var(--dado);font-size:.8rem;color:var(--tinta-2);text-align:right}
.aviso{display:flex;gap:14px;background:#F6DCCF;border:1px solid rgba(176,68,42,.45);border-left:5px solid var(--erro);border-radius:var(--raio);padding:16px 18px;margin-bottom:28px;color:#5A1E10}
.aviso>svg.i{width:24px;height:24px;color:var(--erro-esc);margin-top:2px}
.aviso ul{margin:6px 0 0 18px}
.sec{margin-bottom:42px}
.sec-t{font-family:var(--titulo);font-weight:800;font-size:1.45rem;letter-spacing:-.3px;display:flex;align-items:center;gap:10px;margin-bottom:6px}
.sec-t svg.i{color:var(--vinho)}
.sec-t::after{content:'';flex:1;height:1px;background:var(--linha);min-width:30px}
.sec-sub{color:var(--tinta-2);margin-bottom:16px;max-width:760px}
.sub-t{font-family:var(--dado);font-size:.78rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--tinta-2);margin:22px 0 10px;display:flex;align-items:center;gap:7px}
.card{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--raio);padding:20px 22px;box-shadow:0 1px 0 rgba(27,27,27,.04)}
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(235px,1fr));gap:14px;margin-top:14px}
.kpi{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--raio);padding:18px 18px 14px;display:flex;flex-direction:column;gap:6px}
.kpi-d{border-top:4px solid var(--dono)}
.kpi-r{font-family:var(--dado);font-size:.74rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--tinta-2)}
.kpi-v{font-family:var(--titulo);font-weight:900;font-size:2.15rem;line-height:1.05;letter-spacing:-.8px}
.kpi-s{font-size:.9rem;color:var(--tinta-2);line-height:1.4}
.kpi-nota{font-size:.84rem;color:var(--tinta-2);font-style:italic;line-height:1.35}
.kpi-f{margin-top:auto;padding-top:8px;border-top:1px dashed var(--linha);font-family:var(--dado);font-size:.72rem;color:var(--tinta-3);display:flex;gap:6px;align-items:center}
.kpi-liberar{grid-column:1/-1;flex-direction:row;align-items:flex-start;gap:12px;background:transparent;border:1.5px dashed var(--linha-2);font-size:.95rem;color:var(--tinta-2)}
.kpi-liberar>svg.i{width:22px;height:22px;color:var(--petroleo);margin-top:3px}
.chip{display:inline-flex;align-self:flex-start;align-items:center;font-family:var(--dado);font-size:.72rem;font-weight:700;letter-spacing:.06em;padding:3px 9px;border-radius:6px;border:1px solid transparent;white-space:normal}
.chip-bom{background:rgba(110,139,107,.18);color:var(--salvia-esc);border-color:rgba(110,139,107,.45)}
.chip-ruim{background:rgba(176,68,42,.12);color:var(--erro-esc);border-color:rgba(176,68,42,.38)}
.chip-neutro{background:rgba(46,107,122,.11);color:#1F5361;border-color:rgba(46,107,122,.35)}
.chip-mudo{background:transparent;color:var(--tinta-2);border-color:var(--linha-2);font-weight:400}
.tw{overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid var(--linha);border-radius:var(--raio);background:var(--papel-2)}
table.t{width:100%;border-collapse:collapse;font-size:.95rem}
.t th{font-family:var(--dado);font-size:.7rem;letter-spacing:.12em;text-transform:uppercase;text-align:left;color:var(--tinta-2);background:#F2E9D2;padding:10px 12px;border-bottom:1px solid var(--linha-2);white-space:nowrap}
.t td{padding:8px 12px;border-bottom:1px solid var(--linha);vertical-align:top}
.t tr:last-child td{border-bottom:none}
.t td span{font-size:.8rem;color:var(--tinta-2);font-family:var(--dado)}
.t td.n{text-align:right;font-family:var(--titulo);font-weight:700;white-space:nowrap}
.t td.n span{font-family:var(--dado);font-weight:400}
.t th.n{text-align:right}
.t td.dt{font-family:var(--dado);font-size:.85rem;white-space:nowrap}
.t td.lg{min-width:220px;max-width:360px;line-height:1.35}
.t td.lg a{color:var(--tinta);text-decoration:none;border-bottom:1px solid var(--linha-2)}
.t td.lg span{display:block;margin-top:2px}
.t td.id{font-family:var(--dado);font-size:.8rem;color:var(--tinta-2);white-space:nowrap;text-align:right}
.t tr.eu td{background:rgba(142,31,31,.05)}
.t tr.eu td:first-child{box-shadow:inset 4px 0 0 var(--dono)}
.tag{display:block;width:max-content;margin:2px 0 0 auto;font-family:var(--dado);font-size:.62rem;font-weight:700;padding:0 5px;border-radius:4px}
.tag-bom{background:rgba(110,139,107,.2);color:var(--salvia-esc)}
.tag-ruim{background:rgba(176,68,42,.13);color:var(--erro-esc)}
.bolinha{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:7px}
.hist-p{margin:0 0 10px;font-size:15px;line-height:1.55}
.explica{display:flex;gap:8px;align-items:flex-start;font-size:.93rem;color:var(--tinta-2);margin:10px 0 12px;line-height:1.45}
.explica svg.i{color:var(--petroleo);margin-top:3px}
.vazio{display:flex;gap:10px;align-items:flex-start;border:1.5px dashed var(--linha-2);border-radius:12px;padding:14px 16px;color:var(--tinta-2);font-size:.97rem;margin:10px 0}
.vazio svg.i{color:var(--petroleo);margin-top:3px;width:20px;height:20px}
.cmp{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--raio);padding:16px 20px 8px;margin-bottom:12px}
.cmp-cab{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}
.cmp-r{font-family:var(--titulo);font-weight:800;font-size:1.1rem}
.cmp-txt{color:var(--tinta-2);font-size:.95rem;margin-top:2px}
.cmp-txt strong{color:var(--tinta)}
.obs{display:block;font-style:italic;margin-top:3px}
svg.g{width:100%;height:auto;display:block;overflow:visible}
.st{font-family:var(--dado);fill:#1B1B1B}
.st-m{fill:rgba(27,27,27,.66)}
.st-f,.st-r{font-weight:700}
.g9 .st{font-size:13px}.g9 .st-f{font-size:14px}
.g6 .st{font-size:14.5px}.g6 .st-m{font-size:13.5px}.g6 .st-f{font-size:15px}
.gh .st{font-size:18px}.gh .st-f{font-size:18px}
.g-trilho{stroke:rgba(27,27,27,.25);stroke-width:1.4}
.g-grade{stroke:rgba(27,27,27,.12);stroke-width:1;stroke-dasharray:3 4}
.g-faixa{fill:rgba(46,107,122,.22);stroke:rgba(46,107,122,.55);stroke-width:1}
.g-ant{fill:rgba(27,27,27,.42)}
.g-atual{fill:var(--dono);stroke:#F7F0DD;stroke-width:2.5}
.g-fundo{fill:#E5D7B7}
.g-sem{stroke:rgba(176,68,42,.6);stroke-width:1.6}
.duo{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.grafs{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}
.pc{display:grid;grid-template-columns:34px 1fr;gap:10px;background:var(--papel-2);border:1px solid var(--linha);border-left:4px solid var(--linha-2);border-radius:12px;padding:12px 14px;margin-bottom:10px}
.pc-bom{border-left-color:var(--salvia)}
.pc-ruim{border-left-color:var(--erro)}
.pc-n{font-family:var(--titulo);font-weight:900;font-size:1.4rem;line-height:1;color:var(--tinta-2)}
.pc-d{font-family:var(--dado);font-size:.76rem;color:var(--tinta-2)}
.pc-l{display:block;color:var(--tinta);font-weight:600;text-decoration:none;margin:2px 0 4px;line-height:1.35}
.pc-p{font-size:.9rem;color:var(--tinta-2);line-height:1.4}
.perg{list-style:none;display:flex;flex-direction:column;gap:10px}
.perg li{display:grid;grid-template-columns:54px 1fr;gap:12px;background:var(--papel-2);border:1px solid var(--linha);border-radius:12px;padding:12px 16px}
.q-n{font-family:var(--titulo);font-weight:900;font-size:1.35rem;color:var(--vinho)}
.q-t{font-weight:600}
.q-e{font-size:.88rem;color:var(--tinta-2);font-style:italic}
.teste{margin-bottom:12px}
.teste-cab{display:flex;justify-content:space-between;gap:12px;align-items:flex-start}
.teste-n{font-family:var(--titulo);font-weight:800;font-size:1.1rem}
.teste-m{color:var(--tinta-2)}
.teste-d,.teste-o{font-family:var(--dado);font-size:.78rem;color:var(--tinta-2);margin-top:4px}
.teste-l{margin:10px 0 0 18px;font-size:.95rem}
.passos{background:var(--tinta);color:#EFE6CC;border-radius:var(--raio);padding:28px 30px 32px;position:relative;overflow:hidden}
.passos::after{content:'';position:absolute;left:0;right:0;bottom:0;height:5px;background:var(--arco)}
.rot-claro{color:var(--ouro)}
.passos-sub{color:rgba(239,230,204,.78);font-size:.95rem;margin-bottom:16px}
.passos ol{list-style:none;display:flex;flex-direction:column;gap:14px}
.passos li{display:grid;grid-template-columns:44px 1fr;gap:12px;align-items:start}
.p-n{font-family:var(--titulo);font-weight:900;font-size:2rem;line-height:1;color:var(--ouro)}
.p-t{font-family:var(--titulo);font-weight:800;font-size:1.18rem;line-height:1.25}
.p-d{color:rgba(239,230,204,.82);font-size:.95rem;margin-top:3px}
.rodape{border-top:1px solid var(--linha-2);padding-top:10px;font-size:.92rem;color:var(--tinta-2)}
.rodape ul{margin-left:18px}
.rodape li{margin-bottom:4px}
.rodape-l{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-top:22px;font-family:var(--dado);font-size:.74rem;letter-spacing:.05em}
@media screen and (max-width:760px){
 body{font-size:16px}
 .wrap{padding:24px 14px 56px}
 .cab{grid-template-columns:1fr}
 .cab-meta{align-items:flex-start;text-align:left}
 .duo,.grafs{grid-template-columns:1fr}
 .kpis{grid-template-columns:1fr 1fr;gap:10px}
 .kpi{padding:14px}
 .kpi-v{font-size:1.7rem}
 .cmp-cab{flex-direction:column;gap:6px}
 .passos{padding:22px 18px 26px}
 .g9 .st{font-size:33px}.g9 .st-f{font-size:34px}
 .g6 .st{font-size:18px}.g6 .st-m{font-size:17px}.g6 .st-f{font-size:18px}
 .gh .st,.gh .st-f{font-size:24px}
 .t td,.t th{padding:8px 9px}
}
@media screen and (max-width:420px){.kpis{grid-template-columns:1fr}}
@media print{
 @page{size:A4;margin:12mm}
 body{background:#fff;font-size:11.5pt}
 body::before,.passos,.passos::after,.chip,.tag,.g-faixa,.kpi-d{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 .wrap{max-width:none;padding:0}
 .sec,.kpi,.card,.cmp,.pc,.passos,.perg li,tr{break-inside:avoid}
 .sec-t{break-after:avoid}
 .tw{overflow:visible;border:none}
 a{text-decoration:none;color:inherit}
 .kpis{grid-template-columns:repeat(3,1fr)}
 .duo{grid-template-columns:1fr 1fr}
 table.t{font-size:8.5pt}.t td,.t th{padding:5px 6px}.t td.lg{min-width:0;max-width:none}.t th{white-space:normal}
}
"""


def _documento(titulo: str, corpo: str, cor: str) -> str:
    return (f'<!DOCTYPE html>\n<html lang="pt-BR">\n<head>\n<meta charset="UTF-8">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{esc(titulo)}</title>\n'
            # fontes do Lumio: opcionais. Sem internet, cai em Georgia / Courier New e nada quebra.
            '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
            '<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600;9..144,800;'
            '9..144,900&family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;0,6..72,600;1,6..72,400&family=Courier+Prime:'
            'wght@400;700&display=swap" rel="stylesheet">\n'
            f'<style>{CSS}:root{{--dono:{esc(cor)}}}</style>\n</head>\n<body>\n<main class="wrap">{corpo}</main>\n</body>\n</html>\n')


# ── linha de comando ─────────────────────────────────────────────────────────
if __name__ == "__main__":
    args = sys.argv[1:]
    fim_arg = None
    if "--fim" in args:
        i = args.index("--fim")
        fim_arg = args[i + 1]
        del args[i:i + 2]
    n = int(args[0]) if args else 30
    r = gerar(n, fim_arg)
    if r["ok"]:
        print(f"OK: {r['path']} ({len(r['html']) // 1024} KB)")
    else:
        print("ERRO:", r["erro"])
        print(r.get("detalhe", ""))
        sys.exit(1)
