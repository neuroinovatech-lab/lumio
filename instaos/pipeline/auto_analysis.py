# -*- coding: utf-8 -*-
"""
Auto-analise do proprio perfil (nao e concorrencia): o que acompanha os melhores reels.

Metodo (honesto com amostra pequena):
- Horarios convertidos para Brasilia (UTC-3). O banco guarda UTC.
- Posts com menos de 7 dias ficam FORA da comparacao (views ainda subindo).
- Compara o quartil de cima (25% mais vistos) com o quartil de baixo (25% menos vistos).
- Toda recomendacao vem do DIFERENCIAL: proporcao no topo menos proporcao no fundo,
  com suporte minimo. Mais frequente no topo NAO basta (18h aparecia igual nos dois).

Uso:
    python -m pipeline.auto_analysis [arroba] [saida.html]     (sem arroba: o dono, dono/dono.json)
"""
import html as _html
import os, re, sqlite3, statistics, sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
import dono  # quem é o dono deste Lumio (dono/dono.json, fora do git)

DB = str(BASE_DIR / "ig_scrape_out" / "lumio.sqlite3")
PROFILE_DB = str(BASE_DIR / "ig_scrape_out" / "profiles.sqlite3")
BRT = timezone(timedelta(hours=-3))
DIAS_PT = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
DIAS_PT_PLURAL = ["segundas", "terças", "quartas", "quintas", "sextas", "sábados", "domingos"]
DIAS_ART = ["na segunda", "na terça", "na quarta", "na quinta", "na sexta", "no sábado", "no domingo"]
DIAS_ART_PL = ["às segundas", "às terças", "às quartas", "às quintas", "às sextas", "aos sábados", "aos domingos"]
MIN_IDADE_DIAS = 7       # post mais novo que isso ainda esta acumulando views
MIN_SUPORTE = 5          # minimo de posts no grupo pra um padrao valer
MIN_DIFF_PP = 5.0        # diferenca minima (pontos percentuais) pra virar recomendacao

STOPWORDS = {
    "voce", "vocês", "voces", "você", "quando", "sobre", "porque", "estava", "muito", "ainda", "mesmo",
    "esses", "todos", "todas", "tambem", "também", "nossa", "nosso", "dessa", "desses", "aquela",
    "aquele", "entre", "porem", "porém", "dessas", "estamos", "estando", "dizer", "falar",
    "fazer", "fazendo", "coisa", "coisas", "gente", "sempre", "nunca", "assim", "depois", "antes",
    "onde", "como", "qual", "quais", "tudo", "nada", "algum", "alguns", "algumas", "pessoa",
    "pessoas", "outro", "outra", "outros", "outras", "porque", "pelos", "pelas", "minha", "sua",
}


def _dt_brt(iso):
    try:
        d = datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(BRT)
    except Exception:
        return None


def _faixa_hora(h):
    """Faixas de 3h no horario de Brasilia. Retorna inicio (0,3,...,21)."""
    return (h // 3) * 3


def _rotulo_faixa(h0):
    return f"{h0:02d}h–{(h0 + 3) % 24:02d}h"


def _words(text):
    w = re.findall(r"[a-záéíóúâêôãõç]{5,}", (text or "").lower())
    return {x for x in w if x not in STOPWORDS}


def _hashtags(text):
    return {t.lower() for t in re.findall(r"#([a-z0-9áéíóúâêôãõç_]{3,})", (text or "").lower())}


def _emojis(text):
    return re.findall(r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF]", text or "")


def _hook_score(con, url):
    row = con.execute("SELECT hook_analysis FROM ig_items WHERE url=?", (url,)).fetchone()
    if not row or not row[0]:
        return None
    m = re.search(r"[Nn]ota.*?(\d+)\s*/\s*10", row[0])
    return int(m.group(1)) if m else None


def _diff(top_counts, bot_counts, n_top, n_bot, keys):
    """Para cada chave: proporcao no topo, no fundo e diferenca em pontos percentuais."""
    out = []
    for k in keys:
        ct, cb = top_counts.get(k, 0), bot_counts.get(k, 0)
        st = ct / n_top * 100 if n_top else 0.0
        sb = cb / n_bot * 100 if n_bot else 0.0
        out.append({"key": k, "top": ct, "bottom": cb,
                    "top_pct": round(st, 1), "bottom_pct": round(sb, 1), "diff_pp": round(st - sb, 1)})
    return out


def _mediana(v):
    return int(statistics.median(v)) if v else 0


def build_analysis(user):
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute("""
        SELECT url, caption, views, likes, comments, post_date_iso, eng_rate
        FROM ig_items_all
        WHERE user=? AND views IS NOT NULL AND views > 0
          AND post_date_iso IS NOT NULL
        ORDER BY views DESC
    """, (user,)).fetchall()
    rows = [dict(r) for r in rows]
    agora = datetime.now(BRT)
    for r in rows:
        if r["eng_rate"] and r["eng_rate"] > 0.25:   # bug conhecido: likes > views
            r["eng_rate"] = None
        r["dt"] = _dt_brt(r["post_date_iso"])
    rows = [r for r in rows if r["dt"] is not None]

    n = len(rows)
    if n == 0:
        con.close()
        return None

    views = [r["views"] for r in rows]
    median_v = _mediana(views)
    p75 = int(statistics.quantiles(views, n=4)[2]) if n >= 4 else median_v
    p90 = int(statistics.quantiles(views, n=10)[8]) if n >= 10 else max(views)
    mean_v = int(statistics.mean(views))

    # ---- grupos de comparacao (so posts "assentados") ----
    assentados = [r for r in rows if (agora - r["dt"]).days >= MIN_IDADE_DIAS]
    excluidos_recentes = n - len(assentados)
    assentados.sort(key=lambda r: r["views"], reverse=True)
    q = max(MIN_SUPORTE, len(assentados) // 4)
    top = assentados[:q]
    bot = assentados[-q:] if len(assentados) >= 2 * q else assentados[len(assentados) // 2:]
    n_top, n_bot = len(top), len(bot)

    # ---- quando postar ----
    top_wd = Counter(r["dt"].weekday() for r in top)
    bot_wd = Counter(r["dt"].weekday() for r in bot)
    top_hr = Counter(_faixa_hora(r["dt"].hour) for r in top)
    bot_hr = Counter(_faixa_hora(r["dt"].hour) for r in bot)

    dias = _diff(top_wd, bot_wd, n_top, n_bot, range(7))
    for d in dias:
        d["label"] = DIAS_PT[d["key"]]
        d["median_views"] = _mediana([r["views"] for r in assentados if r["dt"].weekday() == d["key"]])
        d["n_posts"] = sum(1 for r in assentados if r["dt"].weekday() == d["key"])
    horas = _diff(top_hr, bot_hr, n_top, n_bot, range(0, 24, 3))
    for h in horas:
        h["label"] = _rotulo_faixa(h["key"])
        h["median_views"] = _mediana([r["views"] for r in assentados if _faixa_hora(r["dt"].hour) == h["key"]])
        h["n_posts"] = sum(1 for r in assentados if _faixa_hora(r["dt"].hour) == h["key"])

    def _melhor(lst):
        cand = [x for x in lst if x["top"] >= MIN_SUPORTE and x["diff_pp"] >= MIN_DIFF_PP]
        return max(cand, key=lambda x: x["diff_pp"]) if cand else None

    def _pior(lst):
        cand = [x for x in lst if x["bottom"] >= MIN_SUPORTE and x["diff_pp"] <= -MIN_DIFF_PP]
        return min(cand, key=lambda x: x["diff_pp"]) if cand else None

    best_day, avoid_day = _melhor(dias), _pior(dias)
    best_hour, avoid_hour = _melhor(horas), _pior(horas)

    # ---- hashtags e palavras (presenca por post, nao contagem bruta) ----
    def _presenca(group, fn):
        c = Counter()
        for r in group:
            for t in fn(r["caption"]):
                c[t] += 1
        return c

    top_tags, bot_tags = _presenca(top, _hashtags), _presenca(bot, _hashtags)
    top_wds, bot_wds = _presenca(top, _words), _presenca(bot, _words)

    def _vencedores(tc, bc, limite):
        lst = _diff(tc, bc, n_top, n_bot, [k for k, c in tc.items() if c >= 4])
        lst = [x for x in lst if x["diff_pp"] >= MIN_DIFF_PP]
        lst.sort(key=lambda x: x["diff_pp"], reverse=True)
        return lst[:limite]

    tags_win = _vencedores(top_tags, bot_tags, 10)
    words_win = _vencedores(top_wds, bot_wds, 12)

    # ---- jeito da legenda ----
    def cap_bucket(cap):
        l = len(cap or "")
        if l < 50:
            return "curta"
        if l < 200:
            return "media"
        return "longa"

    cap_vs_views = {"curta": [], "media": [], "longa": []}
    for r in assentados:
        cap_vs_views[cap_bucket(r["caption"])].append(r["views"])
    cap_stats = {b: {"n": len(v), "median": _mediana(v), "mean": int(statistics.mean(v)) if v else 0}
                 for b, v in cap_vs_views.items()}
    cap_validos = {b: s for b, s in cap_stats.items() if s["n"] >= 10}
    best_cap = max(cap_validos, key=lambda b: cap_validos[b]["median"]) if cap_validos else None

    com_pergunta = [r["views"] for r in assentados if "?" in (r["caption"] or "")]
    sem_pergunta = [r["views"] for r in assentados if "?" not in (r["caption"] or "")]
    perguntas = {"with": {"n": len(com_pergunta), "median": _mediana(com_pergunta)},
                 "without": {"n": len(sem_pergunta), "median": _mediana(sem_pergunta)}}

    # ---- ganchos (so os reels que tem analise do Gemini) ----
    top10 = rows[:10]
    top_hooks = []
    for r in top10:
        hs = _hook_score(con, r["url"])
        if hs is not None:
            top_hooks.append({"views": r["views"], "score": hs, "caption": (r["caption"] or "")[:100]})
    top_emojis = Counter(e for r in top for e in _emojis(r["caption"]))
    con.close()

    # ---- crescimento ----
    growth = None
    try:
        snap = sqlite3.connect(PROFILE_DB)
        snap_rows = snap.execute(
            "SELECT day, followers FROM profile_snapshots WHERE user=? AND followers>0 ORDER BY day DESC LIMIT 2",
            (user,)).fetchall()
        snap.close()
        if len(snap_rows) >= 2:
            d_to = datetime.fromisoformat(snap_rows[0][0])
            d_from = datetime.fromisoformat(snap_rows[1][0])
            growth = {"from": snap_rows[1][0], "to": snap_rows[0][0],
                      "prev": snap_rows[1][1], "curr": snap_rows[0][1],
                      "delta": snap_rows[0][1] - snap_rows[1][1],
                      "days": (d_to - d_from).days,
                      "pct": round((snap_rows[0][1] - snap_rows[1][1]) / snap_rows[1][1] * 100, 2) if snap_rows[1][1] else None}
    except Exception:
        growth = None

    # ---- recomendacoes (so com diferencial que se sustenta) ----
    recs = []
    if best_day:
        recs.append({
            "title": f"Prefira postar {DIAS_ART_PL[best_day['key']]}",
            "text": (f"{best_day['top_pct']:.0f}% dos seus reels que mais rodaram foram publicados {DIAS_ART[best_day['key']]}, "
                     f"contra {best_day['bottom_pct']:.0f}% dos que menos rodaram."),
        })
    if best_hour:
        recs.append({
            "title": f"Poste entre {best_hour['label']}",
            "text": (f"Essa faixa (horário de Brasília) aparece em {best_hour['top_pct']:.0f}% dos seus melhores reels "
                     f"e em {best_hour['bottom_pct']:.0f}% dos que menos rodaram."),
        })
    if avoid_hour:
        recs.append({
            "title": f"Evite {avoid_hour['label']}",
            "text": (f"Essa faixa aparece em {avoid_hour['bottom_pct']:.0f}% dos reels que menos rodaram "
                     f"e só em {avoid_hour['top_pct']:.0f}% dos melhores."),
        })
    if tags_win:
        t = tags_win[0]
        recs.append({
            "title": f"Continue usando #{t['key']}",
            "text": (f"Está em {t['top_pct']:.0f}% dos seus melhores reels e em {t['bottom_pct']:.0f}% dos que menos rodaram."),
        })
    if perguntas["with"]["n"] >= 10 and perguntas["without"]["n"] >= 10 \
            and perguntas["with"]["median"] > perguntas["without"]["median"] * 1.15:
        recs.append({
            "title": "Abra a legenda com uma pergunta",
            "text": (f"Reels com pergunta na legenda costumam ter {_fmt(perguntas['with']['median'])} visualizações; "
                     f"sem pergunta, {_fmt(perguntas['without']['median'])}."),
        })
    if best_cap:
        nomes = {"curta": "curtas (até 50 letras)", "media": "médias (50 a 200 letras)", "longa": "longas (mais de 200 letras)"}
        recs.append({
            "title": f"Legendas {nomes[best_cap].split(' ')[0]} rendem mais",
            "text": (f"Com legendas {nomes[best_cap]}, seus reels costumam ter {_fmt(cap_stats[best_cap]['median'])} "
                     f"visualizações — mais do que com os outros tamanhos."),
        })

    return {
        "user": user,
        "generated_at": datetime.now().isoformat(),
        "n_reels": n,
        "views_distribution": {"median": median_v, "mean": mean_v, "p75": p75, "p90": p90,
                               "max": max(views), "min": min(views)},
        "top_reels": [{
            "url": r["url"], "views": r["views"],
            "likes": r["likes"] or 0, "comments": r["comments"] or 0,
            "date": r["dt"].strftime("%Y-%m-%d"),
            "caption": (r["caption"] or "")[:200],
        } for r in top10],
        # chaves antigas mantidas (agora com grupos de quartil, horario de Brasilia, posts recentes fora)
        "temporal": {
            "top_weekdays": [{"day": DIAS_PT[w], "count": c} for w, c in top_wd.most_common()],
            "top_hours": [{"hour": h, "count": c} for h, c in top_hr.most_common()],
            "bottom_weekdays": [{"day": DIAS_PT[w], "count": c} for w, c in bot_wd.most_common()],
            "bottom_hours": [{"hour": h, "count": c} for h, c in bot_hr.most_common()],
        },
        "winning_hashtags": [{"tag": "#" + t["key"], "edge": t["diff_pp"],
                              "top_pct": t["top_pct"], "bottom_pct": t["bottom_pct"]} for t in tags_win],
        "winning_words": [{"word": w["key"], "edge": w["diff_pp"],
                           "top_pct": w["top_pct"], "bottom_pct": w["bottom_pct"]} for w in words_win],
        "top_emojis": [{"emoji": e, "count": c} for e, c in top_emojis.most_common(5)],
        "caption_length_stats": cap_stats,
        "hook_scores_top": top_hooks,
        "growth": growth,
        # chaves novas
        "temporal_diff": {
            "days": dias, "hours": horas,
            "best_day": best_day, "avoid_day": avoid_day,
            "best_hour": best_hour, "avoid_hour": avoid_hour,
        },
        "best_caption_length": best_cap,
        "question_captions": perguntas,
        "recommendations": recs,
        "method": {
            "group_size": q, "n_top": n_top, "n_bottom": n_bot,
            "n_compared": len(assentados), "excluded_recent": excluidos_recentes,
            "min_age_days": MIN_IDADE_DIAS, "min_support": MIN_SUPORTE, "min_diff_pp": MIN_DIFF_PP,
            "timezone": "America/Sao_Paulo (UTC-3)",
        },
    }


# ============================================================================
#  HTML (identidade visual do Lumio — design/DESIGN.md)
# ============================================================================
_FONTES = ("https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600;9..144,800;9..144,900"
           "&family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;0,6..72,600;1,6..72,400"
           "&family=Courier+Prime:wght@400;700&display=swap")

_ICON = {
    "seta":  '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
    "cal":   '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
    "relog": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "tag":   '<path d="M20.6 13.4l-7.2 7.2a2 2 0 0 1-2.8 0L2 12V2h10l8.6 8.6a2 2 0 0 1 0 2.8z"/><circle cx="7" cy="7" r="1.5"/>',
    "texto": '<path d="M4 6h16M4 12h16M4 18h10"/>',
    "check": '<path d="M20 6L9 17l-5-5"/>',
    "info":  '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    "olho":  '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "anzol": '<path d="M12 2v11a5 5 0 0 1-10 0v-2"/><path d="M2 11l3 3"/>',
}


def _svg(nome, cls="i"):
    return f'<svg class="{cls}" viewBox="0 0 24 24" aria-hidden="true">{_ICON[nome]}</svg>'


def _fmt(n):
    return f"{int(n):,}".replace(",", ".")


def _fmt_curto(n):
    n = int(n)
    if n >= 1_000_000:
        v = f"{n / 1_000_000:.1f}".replace(".", ",").replace(",0", "")
        return f"{v} mi"
    if n >= 1_000:
        v = f"{n / 1_000:.1f}".replace(".", ",").replace(",0", "")
        return f"{v} mil"
    return str(n)


_EMOJI_RE = re.compile("[🀀-🫿☀-➿⬀-⯿️‍]")


def _esc(s):
    """Escapa HTML e remove emoji colorido (regra da identidade: nunca emoji na tela)."""
    s = _EMOJI_RE.sub("", s or "")
    s = re.sub(r"\s{2,}", " ", s).strip()
    return _html.escape(s, quote=True)


_CSS = r"""
:root{
  --papel:#EFE6CC; --papel-2:#F7F0DD; --papel-3:#E5D7B7;
  --tinta:#1B1B1B; --tinta-2:rgba(27,27,27,.72); --tinta-3:#6B6457;
  --linha:rgba(27,27,27,.14); --linha-2:rgba(27,27,27,.24);
  --vinho:#8E1F1F; --ouro:#E0A017; --ouro-claro:#F0BD47; --ouro-escuro:#7A5600;
  --tijolo:#C96024; --salvia:#6E8B6B; --salvia-t:#4A6847; --petroleo:#2E6B7A; --erro:#9E3B24;
  --arco:linear-gradient(90deg,#E0A017,#F0BD47,#C96024,#B0442A,#6E8B6B,#2E6B7A);
  --titulo:"Fraunces",Georgia,serif; --leitura:"Newsreader",Georgia,serif; --dado:"Courier Prime","Courier New",monospace;
  --raio:14px;
}
*{box-sizing:border-box;margin:0;padding:0}
html{font-size:17px}
body{font-family:var(--leitura);color:var(--tinta);line-height:1.55;background:var(--papel);
  background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3'/><feColorMatrix type='saturate' values='0'/></filter><rect width='160' height='160' filter='url(%23n)' opacity='.07'/></svg>")}
body::before{content:"";display:block;height:5px;background:var(--arco)}
svg.i{width:20px;height:20px;stroke:currentColor;fill:none;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0}
.wrap{max-width:1040px;margin:0 auto;padding:40px 28px 72px}
.rotulo{font-family:var(--dado);font-size:.72rem;letter-spacing:.2em;text-transform:uppercase;color:var(--vinho);font-weight:700}
h1{font-family:var(--titulo);font-weight:900;font-size:2.7rem;line-height:1.03;letter-spacing:-1px;margin:8px 0 12px}
h1 em{font-style:normal;color:var(--vinho)}
.intro{font-size:1.08rem;color:var(--tinta-2);max-width:62ch}
.topo{padding-bottom:28px;border-bottom:1px solid var(--linha-2);margin-bottom:34px}
.secao{margin-bottom:38px}
h2{font-family:var(--titulo);font-weight:800;font-size:1.45rem;letter-spacing:-.3px;margin-bottom:6px;display:flex;align-items:center;gap:10px}
h2 svg.i{color:var(--vinho)}
.sub{color:var(--tinta-2);margin-bottom:16px;font-size:.98rem}
.cartao{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--raio);padding:22px 24px}
.escuro{background:var(--tinta);color:#EFE6CC;border-radius:var(--raio);padding:26px 28px;position:relative;overflow:hidden;margin-bottom:38px}
.escuro::after{content:"";position:absolute;left:0;right:0;bottom:0;height:5px;background:var(--arco)}
.escuro .rotulo{color:var(--ouro-claro)}
.grande{font-family:var(--titulo);font-weight:900;font-size:3.1rem;line-height:1;color:var(--ouro);letter-spacing:-1px;margin-top:10px}
.escuro .leg{margin-top:8px;font-size:1.02rem;color:rgba(239,230,204,.82);max-width:60ch}
.escuro .leg b{color:#EFE6CC}
.mini{display:flex;flex-wrap:wrap;gap:28px;margin-top:20px;padding-top:16px;border-top:1px solid rgba(239,230,204,.16)}
.mini .v{font-family:var(--titulo);font-weight:800;font-size:1.4rem}
.mini .l{font-family:var(--dado);font-size:.66rem;letter-spacing:.14em;text-transform:uppercase;color:rgba(239,230,204,.6)}
.lista{background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--raio);overflow:hidden}
.reel{display:grid;grid-template-columns:46px 1fr;gap:14px;padding:15px 20px;border-bottom:1px solid var(--linha)}
.reel:last-child{border-bottom:none}
.reel .n{font-family:var(--titulo);font-weight:900;font-size:1.35rem;color:var(--vinho);line-height:1.2}
.reel .cab{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:3px}
.reel .v{font-family:var(--titulo);font-weight:800;font-size:1.08rem}
.tag{font-family:var(--dado);font-size:.62rem;font-weight:700;letter-spacing:.12em;text-transform:uppercase;padding:2px 8px;border-radius:6px}
.tag.viral{background:var(--vinho);color:#fff}
.tag.alto{background:rgba(224,160,23,.22);color:var(--ouro-escuro)}
.tag.bom{background:var(--papel-3);color:var(--tinta-2)}
.reel .d{font-family:var(--dado);font-size:.72rem;color:var(--tinta-3)}
.reel .leg{font-size:.95rem;color:var(--tinta-2)}
.reel a{font-family:var(--dado);font-size:.74rem;color:var(--vinho);font-weight:700;text-decoration:none;letter-spacing:.04em}
.reel a:hover{text-decoration:underline}
.duas{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.achado{display:flex;gap:14px;align-items:flex-start}
.achado .ic{width:40px;height:40px;border-radius:10px;display:grid;place-items:center;flex-shrink:0;background:rgba(142,31,31,.08);color:var(--vinho)}
.achado .t{font-family:var(--titulo);font-weight:800;font-size:1.25rem;line-height:1.2;margin-bottom:4px}
.achado p{color:var(--tinta-2);font-size:.97rem}
.achado p b{color:var(--tinta)}
.evite{margin-top:12px;padding-top:12px;border-top:1px dashed var(--linha-2);font-size:.93rem;color:var(--tinta-2)}
.evite b{color:var(--erro)}
.barras{margin-top:16px;display:flex;flex-direction:column;gap:8px}
.barra{display:grid;grid-template-columns:84px 1fr 104px;gap:10px;align-items:center;font-size:.86rem}
.pares{display:flex;flex-direction:column;gap:3px}
.legenda-barras{display:flex;gap:16px;margin-top:14px;font-family:var(--dado);font-size:.7rem;color:var(--tinta-2)}
.legenda-barras span{display:inline-flex;align-items:center;gap:6px}
.legenda-barras i{display:inline-block;width:14px;height:6px;border-radius:3px}
.barra .nome{font-family:var(--dado);font-size:.74rem;color:var(--tinta-2)}
.barra .trilho{height:6px;background:var(--papel-3);border-radius:3px;overflow:hidden}
.barra .ench{display:block;height:100%;border-radius:3px;background:var(--petroleo)}
.barra .ench.fundo{background:#B9AE93}
.barra.destaque .ench:not(.fundo){background:var(--vinho)}
.barra.destaque .nome{color:var(--vinho);font-weight:700}
.barra .val{font-family:var(--dado);font-size:.74rem;text-align:right;color:var(--tinta-2);white-space:nowrap}
.fichas{display:flex;flex-wrap:wrap;gap:8px}
.ficha{font-family:var(--dado);font-size:.8rem;background:var(--papel-2);border:1px solid var(--linha-2);border-radius:8px;padding:6px 10px;display:inline-flex;gap:8px;align-items:baseline}
.ficha .pp{color:var(--salvia-t);font-weight:700;font-size:.72rem}
.ficha.palavra{font-family:var(--leitura);font-size:.95rem}
.tres{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.bloco{background:var(--papel-2);border:1px solid var(--linha);border-radius:12px;padding:16px 18px}
.bloco.melhor{border:2px solid var(--vinho)}
.bloco .q{font-family:var(--titulo);font-weight:900;font-size:1.6rem;line-height:1}
.bloco .l{font-family:var(--dado);font-size:.66rem;letter-spacing:.14em;text-transform:uppercase;color:var(--tinta-3);margin-bottom:6px}
.bloco .s{font-size:.88rem;color:var(--tinta-2);margin-top:4px}
.recs{list-style:none;display:flex;flex-direction:column;gap:10px;counter-reset:r}
.recs li{counter-increment:r;display:grid;grid-template-columns:42px 1fr;gap:12px;background:var(--papel-2);border:1px solid var(--linha);border-radius:var(--raio);padding:16px 18px}
.recs li::before{content:counter(r,decimal-leading-zero);font-family:var(--titulo);font-weight:900;font-size:1.3rem;color:var(--vinho);line-height:1.2}
.recs .rt{font-family:var(--titulo);font-weight:800;font-size:1.12rem;margin-bottom:2px}
.recs .rd{color:var(--tinta-2);font-size:.97rem}
.vazio{color:var(--tinta-2);font-style:italic}
.nota{margin-top:36px;padding:16px 20px;border:1px dashed var(--linha-2);border-radius:12px;font-size:.9rem;color:var(--tinta-2);display:flex;gap:12px}
.nota svg.i{color:var(--petroleo);margin-top:2px}
.nota b{color:var(--tinta)}
.rodape{margin-top:28px;padding-top:18px;border-top:1px solid var(--linha-2);display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;font-family:var(--dado);font-size:.72rem;color:var(--tinta-3);letter-spacing:.06em}
@media (max-width:760px){.duas,.tres{grid-template-columns:1fr}h1{font-size:2.05rem}.wrap{padding:28px 16px 56px}.barra{grid-template-columns:78px 1fr 56px}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
"""


def render_html(data, out_path):
    u = data["user"]
    v = data["views_distribution"]
    td = data.get("temporal_diff") or {}
    m = data.get("method") or {}
    hoje = datetime.now(BRT)
    meses = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
             "agosto", "setembro", "outubro", "novembro", "dezembro"]
    data_ext = f"{hoje.day} de {meses[hoje.month - 1]} de {hoje.year}"

    # --- bloco escuro: crescimento ---
    g = data.get("growth")
    if g and g.get("delta") is not None:
        sinal = "+" if g["delta"] >= 0 else "−"
        quando = f"em {g['days']} dias" if g.get("days") else "desde a última contagem"
        pct = f" ({g['pct']:+.1f}%)".replace(".", ",") if g.get("pct") is not None else ""
        bloco_cresc = (
            f'<div class="rotulo">Seu crescimento</div>'
            f'<div class="grande">{sinal}{_fmt(abs(g["delta"]))}</div>'
            f'<div class="leg">pessoas a mais seguindo você {quando}{pct}. Hoje são <b>{_fmt(g["curr"])}</b>.</div>'
        )
    else:
        bloco_cresc = (f'<div class="rotulo">Seus números</div>'
                       f'<div class="grande">{_fmt_curto(v["max"])}</div>'
                       f'<div class="leg">visualizações no seu reel recorde.</div>')
    bloco_cresc += (
        '<div class="mini">'
        f'<div><div class="v">{_fmt_curto(v["median"])}</div><div class="l">visualizações típicas</div></div>'
        f'<div><div class="v">{_fmt_curto(v["p75"])}</div><div class="l">um reel bom</div></div>'
        f'<div><div class="v">{_fmt_curto(v["p90"])}</div><div class="l">a partir daqui viraliza</div></div>'
        f'<div><div class="v">{_fmt_curto(v["max"])}</div><div class="l">seu recorde</div></div>'
        '</div>'
    )

    # --- top 10 ---
    def _tag(n):
        if n >= v["p90"]:
            return '<span class="tag viral">Viralizou</span>'
        if n >= v["p75"]:
            return '<span class="tag alto">Acima do normal</span>'
        return '<span class="tag bom">Na média</span>'

    reels = ""
    for i, r in enumerate(data["top_reels"], 1):
        d = datetime.fromisoformat(r["date"])
        leg = _esc((r["caption"] or "").replace("\n", " ").strip()[:170]) or '<span class="vazio">sem legenda</span>'
        reels += (
            f'<div class="reel"><div class="n">{i:02d}</div><div>'
            f'<div class="cab"><span class="v">{_fmt(r["views"])} visualizações</span>{_tag(r["views"])}'
            f'<span class="d">{d.day:02d}/{d.month:02d}/{d.year}</span></div>'
            f'<div class="leg">{leg}</div>'
            f'<a href="{_esc(r["url"])}" target="_blank" rel="noopener">Abrir no Instagram</a>'
            f'</div></div>'
        )

    # --- quando postar ---
    def _barras(lst, destaque_key):
        lst = [x for x in lst if x["top"] + x["bottom"] > 0]
        if not lst:
            return ""
        mx = max(max(x["top_pct"], x["bottom_pct"]) for x in lst) or 1
        linhas = ""
        for x in lst:
            cls = " destaque" if destaque_key is not None and x["key"] == destaque_key else ""
            wt, wb = x["top_pct"] / mx * 100, x["bottom_pct"] / mx * 100
            linhas += (f'<div class="barra{cls}"><span class="nome">{_esc(x["label"])}</span>'
                       f'<span class="pares"><span class="trilho"><span class="ench" style="width:{wt:.0f}%"></span></span>'
                       f'<span class="trilho"><span class="ench fundo" style="width:{wb:.0f}%"></span></span></span>'
                       f'<span class="val">{x["top_pct"]:.0f}% · {x["bottom_pct"]:.0f}%</span></div>')
        return (f'<div class="barras">{linhas}</div>'
                '<div class="legenda-barras"><span><i style="background:var(--petroleo)"></i>melhores reels</span>'
                '<span><i style="background:#B9AE93"></i>reels que menos rodaram</span></div>')

    bd, ad = td.get("best_day"), td.get("avoid_day")
    bh, ah = td.get("best_hour"), td.get("avoid_hour")
    if bd:
        txt_dia = (f'<b>{bd["top_pct"]:.0f}%</b> dos seus reels que mais rodaram foram publicados {DIAS_ART[bd["key"]]}, '
                   f'contra <b>{bd["bottom_pct"]:.0f}%</b> dos que menos rodaram.')
        tit_dia = DIAS_ART_PL[bd["key"]].capitalize()
    else:
        txt_dia = "Nenhum dia da semana se destaca de verdade — pode postar no dia que for melhor pra você."
        tit_dia = "Sem dia preferido"
    if bh:
        txt_hora = (f'<b>{bh["top_pct"]:.0f}%</b> dos seus melhores reels saíram nessa faixa, '
                    f'contra <b>{bh["bottom_pct"]:.0f}%</b> dos que menos rodaram.')
        tit_hora = bh["label"]
    else:
        txt_hora = "Nenhum horário se destaca de verdade."
        tit_hora = "Sem horário preferido"
    evite_dia = (f'<div class="evite">Menos favorável: <b>{DIAS_PT_PLURAL[ad["key"]]}</b> '
                 f'({ad["bottom_pct"]:.0f}% dos que menos rodaram, {ad["top_pct"]:.0f}% dos melhores).</div>') if ad else ""
    evite_hora = (f'<div class="evite">Menos favorável: <b>{ah["label"]}</b> '
                  f'({ah["bottom_pct"]:.0f}% dos que menos rodaram, {ah["top_pct"]:.0f}% dos melhores).</div>') if ah else ""

    quando = f"""
    <div class="duas">
      <div class="cartao"><div class="achado"><div class="ic">{_svg('cal')}</div><div>
        <div class="rotulo" style="color:var(--tinta-3)">Dia da semana</div><div class="t">{_esc(tit_dia)}</div><p>{txt_dia}</p></div></div>
        {_barras(td.get('days') or [], bd['key'] if bd else None)}{evite_dia}</div>
      <div class="cartao"><div class="achado"><div class="ic">{_svg('relog')}</div><div>
        <div class="rotulo" style="color:var(--tinta-3)">Horário de Brasília</div><div class="t">{_esc(tit_hora)}</div><p>{txt_hora}</p></div></div>
        {_barras(td.get('hours') or [], bh['key'] if bh else None)}{evite_hora}</div>
    </div>
    <p class="sub" style="margin-top:10px">Os números ao lado: primeiro, a parte dos seus melhores reels; depois, a parte dos que menos rodaram.</p>"""

    # --- hashtags e palavras ---
    tags = "".join(f'<span class="ficha">{_esc(t["tag"])}<span class="pp">+{t["edge"]:.0f} pts</span></span>'
                   for t in data["winning_hashtags"][:8])
    pals = "".join(f'<span class="ficha palavra">{_esc(w["word"])}<span class="pp">+{w["edge"]:.0f} pts</span></span>'
                   for w in data["winning_words"][:12])
    tags = tags or '<span class="vazio">Nenhuma hashtag se destaca o bastante.</span>'
    pals = pals or '<span class="vazio">Nenhuma palavra se destaca o bastante.</span>'

    # --- legenda ---
    cap = data["caption_length_stats"]
    best_cap = data.get("best_caption_length")
    nomes = {"curta": ("Curta", "até 50 letras"), "media": ("Média", "50 a 200 letras"), "longa": ("Longa", "mais de 200 letras")}
    blocos_cap = ""
    for k in ("curta", "media", "longa"):
        s = cap.get(k, {"n": 0, "median": 0})
        cls = " melhor" if k == best_cap else ""
        blocos_cap += (f'<div class="bloco{cls}"><div class="l">{nomes[k][0]} · {nomes[k][1]}</div>'
                       f'<div class="q">{_fmt_curto(s["median"])}</div>'
                       f'<div class="s">visualizações típicas · {s["n"]} reels</div></div>')
    qp = data.get("question_captions") or {}
    perg = ""
    if qp.get("with", {}).get("n", 0) >= 10 and qp.get("without", {}).get("n", 0) >= 10:
        perg = (f'<p class="sub" style="margin-top:12px">Com pergunta na legenda: <b>{_fmt_curto(qp["with"]["median"])}</b> '
                f'visualizações típicas ({qp["with"]["n"]} reels). Sem pergunta: <b>{_fmt_curto(qp["without"]["median"])}</b> '
                f'({qp["without"]["n"]} reels).</p>')

    # --- ganchos ---
    hooks = data.get("hook_scores_top") or []
    sec_hooks = ""
    if hooks:
        media = sum(h["score"] for h in hooks) / len(hooks)
        sec_hooks = f"""
    <section class="secao">
      <h2>{_svg('anzol')}Seus ganchos</h2>
      <div class="cartao"><p>Nos {len(hooks)} reels de topo que já tiveram o gancho avaliado, a nota média foi
      <b>{f"{media:.1f}".replace(".", ",")} de 10</b>.</p></div>
    </section>"""

    # --- recomendacoes ---
    recs = data.get("recommendations") or []
    if recs:
        lis = "".join(f'<li><div><div class="rt">{_esc(r["title"])}</div><div class="rd">{_esc(r["text"])}</div></div></li>'
                      for r in recs)
        sec_recs = f'<ol class="recs">{lis}</ol>'
    else:
        sec_recs = '<div class="cartao vazio">Por enquanto nenhum padrão é forte o bastante pra virar recomendação.</div>'

    html_out = f"""<!DOCTYPE html>
<html lang="pt-BR"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>O que está funcionando no seu perfil · @{_esc(u)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="{_FONTES}" rel="stylesheet">
<style>{_CSS}</style>
</head><body>
<div class="wrap">

  <header class="topo">
    <div class="rotulo">Seu perfil · @{_esc(u)} · {data_ext}</div>
    <h1>O que está funcionando<br><em>no seu perfil</em></h1>
    <p class="intro">Olhei os seus {data['n_reels']} reels e comparei os que mais rodaram com os que menos rodaram.
    Aqui está o que costuma acompanhar os seus melhores posts.</p>
  </header>

  <div class="escuro">{bloco_cresc}</div>

  <section class="secao">
    <h2>{_svg('seta')}Seus 10 reels que mais rodaram</h2>
    <p class="sub">Do mais visto para o menos visto.</p>
    <div class="lista">{reels}</div>
  </section>

  <section class="secao">
    <h2>{_svg('cal')}Quando postar</h2>
    <p class="sub">Comparação entre os seus {m.get('n_top', '?')} reels que mais rodaram e os {m.get('n_bottom', '?')} que menos rodaram.</p>
    {quando}
  </section>

  <section class="secao">
    <h2>{_svg('tag')}Hashtags que acompanham seus melhores reels</h2>
    <p class="sub">"+ pts" = quantos pontos percentuais a mais elas aparecem nos melhores do que nos que menos rodaram.</p>
    <div class="fichas">{tags}</div>
  </section>

  <section class="secao">
    <h2>{_svg('texto')}Palavras que mais aparecem nos seus melhores reels</h2>
    <div class="fichas">{pals}</div>
  </section>

  <section class="secao">
    <h2>{_svg('olho')}Tamanho da legenda</h2>
    <p class="sub">Visualizações típicas por tamanho de legenda. A borda vinho marca o que rende mais pra você.</p>
    <div class="tres">{blocos_cap}</div>
    {perg}
  </section>
  {sec_hooks}

  <section class="secao">
    <h2>{_svg('check')}O que fazer a partir de agora</h2>
    {sec_recs}
  </section>

  <div class="nota">{_svg('info')}<div><b>Como cheguei nisso.</b> Os horários estão no horário de Brasília.
  Reels com menos de {m.get('min_age_days', 7)} dias ficaram de fora da comparação ({m.get('excluded_recent', 0)} reels),
  porque ainda estão ganhando visualizações. Só vira recomendação o que aparece pelo menos
  {m.get('min_diff_pp', 5):.0f} pontos a mais nos melhores do que nos que menos rodaram.
  Isso mostra o que costuma acompanhar os seus melhores posts — não prova que é a causa.</div></div>

  <div class="rodape"><span>Lumio · {_esc(dono.get("estudio", "Lumio"))}</span><span>Gerado em {hoje.strftime('%d/%m/%Y')}</span></div>
</div>
</body></html>"""
    Path(out_path).write_text(html_out, encoding="utf-8")
    return out_path


if __name__ == "__main__":
    user = (sys.argv[1] if len(sys.argv) > 1 else dono.arroba()).lstrip("@")
    agora = datetime.now()
    default_out = str(BASE_DIR / "ig_scrape_out" / "exports" / agora.strftime("%Y-%m-%d")
                      / f"Auto_Analise_{user.replace('.', '_')}_{agora.strftime('%d%b%Y').lower()}.html")
    out = sys.argv[2] if len(sys.argv) > 2 else default_out
    Path(out).parent.mkdir(parents=True, exist_ok=True)

    data = build_analysis(user)
    if not data:
        print(f"Sem dados para @{user}")
        sys.exit(1)

    render_html(data, out)
    size_kb = os.path.getsize(out) // 1024
    print(f"OK: {out} ({size_kb} KB) · {data['n_reels']} reels analisados")
