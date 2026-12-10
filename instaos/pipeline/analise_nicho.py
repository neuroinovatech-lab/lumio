"""Análise de Concorrência "Como você está no seu nicho" — gerada sem mão humana.

Mesmo relatório que a tarefa de domingo do Claude montava à mão a partir de
`pipeline/templates/analise_concorrencia_TEMPLATE.html` (o <head>/CSS vem de lá, intacto).
Números: direto dos bancos (lumio.sqlite3 e profiles.sqlite3), só dado medido.
Textos ("O que os números dizem" e "O que fazer esta semana"): Claude da assinatura (ia.py);
se ele não responder, textos montados por regra a partir dos mesmos números.

Uso:
  python -m pipeline.analise_nicho <saida.html> [--strategy <strategy.json>] [--semana YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DB = BASE / "ig_scrape_out" / "lumio.sqlite3"
DB_PERFIS = BASE / "ig_scrape_out" / "profiles.sqlite3"
TEMPLATE = BASE / "pipeline" / "templates" / "analise_concorrencia_TEMPLATE.html"

if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import dono  # quem é o dono deste Lumio (dono/dono.json, fora do git)

# Os três cards, nesta ordem: o dono, a referência e o concorrente (do dono.json).
# "cor" é a variável CSS do template para aquela posição; "hex"/"rgba" vêm da cor de cada perfil no dono.json.
_POSICOES = (("pink", "#8E1F1F"), ("amber", "#2E6B7A"), ("violet", "#C96024"))  # cor padrão se o perfil não tiver
_BADGE = {"voce": ("badge-focus", "VOCÊ"), "referencia": ("badge-3", "REFERÊNCIA"), "concorrente": ("badge-2", "CONCORRENTE")}
_COR_TEXTO = {"#C96024": "#9C4A17"}  # tijolo do DESIGN.md: escurecido quando vira texto sobre o papel


def _rgba(hexa: str) -> str:
    h = hexa.strip().lstrip("#")
    return ",".join(str(int(h[i:i + 2], 16)) for i in (0, 2, 4))


def _papel(c: dict) -> str:
    v = (c.get("papel") or "").lower()
    return "referencia" if v.startswith("refer") else "concorrente"


def _titulo(nome: str):
    """'Dra.' ou 'Dr.' do começo do nome (None se não tiver)."""
    m = re.match(r"\s*(Dra?)\.", nome or "")
    return m.group(1) if m else None


def _curto(nome: str) -> str:
    """'Dr. João Silva' -> 'João'."""
    n = re.sub(r"^\s*(Dra?\.)\s*", "", nome or "").strip()
    return n.split(" ")[0] if n else ""


def _perfil(user, nome, desc, curto_de, posicao, cor, badge) -> dict:
    t = _titulo(curto_de)
    art = {"Dra": "a", "Dr": "o"}.get(t, "")
    hexa = (cor or _POSICOES[posicao][1]).upper()
    return {"user": user, "nome": nome, "desc": desc, "cor": _POSICOES[posicao][0], "hex": hexa,
            "rgba": _rgba(hexa), "badge": _BADGE[badge], "curto": _curto(curto_de) or "@" + user,
            "art": art, "de": {"a": "da", "o": "do"}.get(art, "de")}


def perfis() -> list:
    """[dono, referência, concorrente], lidos do dono.json agora (a tela de Configurações pode ter mudado)."""
    d = dono.carregar()
    concs = list(d["concorrentes"])
    ref = next((c for c in concs if _papel(c) == "referencia"), concs[0] if concs else None)
    resto = [c for c in concs if c is not ref]
    conc = next((c for c in resto if _papel(c) == "concorrente"), resto[0] if resto else None)
    if not d["arroba"] or ref is None or conc is None:
        raise ValueError("A análise de concorrência compara três perfis: o dono e dois concorrentes "
                         "(dono/dono.json, campo concorrentes).")
    desc_neutra = (d["profissao"].split(",")[0].strip()[:1].upper() + d["profissao"].split(",")[0].strip()[1:]
                   if d["profissao"] else "")
    out = [_perfil(d["arroba"], d["nome"] or "@" + d["arroba"],
                   dono.texto("NICHO_DESC_VOCE", desc_neutra).strip(),
                   d["nome_curto"] or d["nome"], 0, d.get("cor"), "voce")]
    for i, c in ((1, ref), (2, conc)):
        out.append(_perfil(c["user"], c.get("nome") or "@" + c["user"], c.get("desc", ""), c.get("nome", ""),
                           i, c.get("cor"), _papel(c)))
    return out


def _carregar_perfis():
    global PERFIS, EU
    PERFIS = perfis()
    EU = PERFIS[0]["user"]


try:
    _carregar_perfis()
except ValueError:
    PERFIS, EU = [], ""


def _o(p) -> str:
    """'o João', 'a Ana', 'Fernando'."""
    return f"{p['art']} {p['curto']}".strip()


def _O(p) -> str:
    x = _o(p)
    return x[:1].upper() + x[1:]


def _da(p) -> str:
    """'do João', 'da Ana', 'de Fernando'."""
    return f"{p['de']} {p['curto']}"


def _pronome() -> str:
    """Como o prompt fala do dono: 'ela' (Dra.), 'ele' (Dr.) ou o nome."""
    t = _titulo(dono.get("nome") or dono.get("nome_curto"))
    return {"Dra": "ela", "Dr": "ele"}.get(t) or (PERFIS[0]["curto"] if PERFIS else "o dono")


def _quem_conserta() -> str:
    """'a Dra', 'o Dr' ou o nome curto."""
    t = _titulo(dono.get("nome"))
    return {"Dra": "a Dra", "Dr": "o Dr"}.get(t) or (PERFIS[0]["curto"] if PERFIS else "o dono")


def _template_preenchido() -> str:
    """O template com os marcadores do dono preenchidos (só o <head>/CSS é usado no relatório)."""
    eu, ref, con = PERFIS
    cores_neutras = (f"  --pink: {eu['hex']};    /* você */\n"
                     f"  --amber: {ref['hex']};   /* referência */\n"
                     f"  --violet: {_COR_TEXTO.get(con['hex'], con['hex'])};  /* concorrente */")
    marcas = {
        "{{CSS_CORES_PERFIS}}": dono.texto("NICHO_CSS_CORES", cores_neutras).rstrip("\n"),
        "{{NOME}}": esc(eu["nome"]),
        "{{NOME_CURTO}}": esc(dono.get("nome_curto") or eu["nome"]),
        "{{ESTUDIO}}": esc(dono.get("estudio", "Lumio")),
    }
    for chave, p in (("VOCE", eu), ("REF", ref), ("CONC", con)):
        marcas.update({f"{{{{{chave}_ARROBA}}}}": esc(p["user"]), f"{{{{{chave}_NOME}}}}": esc(p["nome"]),
                       f"{{{{{chave}_DESC}}}}": esc(p["desc"]), f"{{{{{chave}_CURTO}}}}": esc(p["curto"])})
    tpl = TEMPLATE.read_text(encoding="utf-8")
    for k_, v in marcas.items():
        tpl = tpl.replace(k_, v)
    return tpl
MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
MESES_LONGO = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]

I_REELS = ('<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/>'
           '<path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/></svg>')
I_ESTRELA = ('<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l2.6 5.6 6.1.7-4.5 4.2 1.2 6L12 '
             '16.6 6.6 19.5l1.2-6L3.3 9.3l6.1-.7z"/></svg>')
I_INFO = ('<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/>'
          '<path d="M12 16v-4M12 8h.01"/></svg>')
I_SOBE = ('<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 17l6-6 4 4 8-8"/>'
          '<path d="M15 7h6v6"/></svg>')
I_DESCE = ('<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7l6 6 4-4 8 8"/>'
           '<path d="M15 17h6v-6"/></svg>')
I_MEDALHA = ('<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="9" r="6"/>'
             '<path d="M8.5 14.2L7 22l5-3 5 3-1.5-7.8"/></svg>')
ICONES_INSIGHT = {
    "positive": '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M8 12l3 3 5-6"/></svg>',
    "warning": '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
    "info": '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 21h18M6 17V10M12 17V5M18 17v-4"/></svg>',
    "negative": '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>',
}


# ── formatação pt-BR ─────────────────────────────────────────────────────────
def dec(x: float, n: int = 1) -> str:
    return f"{x:,.{n}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def inteiro(x: float) -> str:
    return f"{int(round(x)):,}".replace(",", ".")


def sinal(x: float) -> str:
    return ("+" if x >= 0 else "") + inteiro(x)


def k(x: float) -> str:
    return dec(x / 1000, 1) + "k" if x >= 1000 else inteiro(x)


def ddmm(d: dt.date) -> str:
    return d.strftime("%d/%m")


def esc(s) -> str:
    return html.escape(str(s), quote=False)


# ── dados ────────────────────────────────────────────────────────────────────
def _data(iso: str | None):
    if not iso:
        return None
    try:
        return dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        return None


def hook_score(analise: str | None):
    m = re.search(r"[Nn]ota.*?(\d+)\s*/\s*10", analise or "")
    return int(m.group(1)) if m else None


def metricas_reels(con) -> tuple[dict, dt.date]:
    """Por perfil: reels coletados, média de views, eng rate (sem outliers), hook e frequência 30d."""
    linhas = con.execute("SELECT user, views, likes, eng_rate, post_date_iso, scraped_at FROM ig_items_all "
                         "WHERE views > 0").fetchall()
    coletas = [_data(r[5]) for r in linhas if r[0] in {p["user"] for p in PERFIS}]
    ultima = max((c for c in coletas if c), default=dt.date.today())
    ini30 = ultima - dt.timedelta(days=30)
    m = {}
    for p in PERFIS:
        rs = [r for r in linhas if r[0] == p["user"]]
        eng = [r[3] * 100 for r in rs if r[3] is not None and 0 < r[3] <= 0.25 and (r[2] or 0) <= r[1]]
        no30 = [r for r in rs if (d := _data(r[4])) and ini30 < d <= ultima]
        hooks = [h for (a,) in con.execute("SELECT hook_analysis FROM ig_items WHERE user = ?", (p["user"],))
                 if (h := hook_score(a)) is not None]
        datas = [d for r in rs if (d := _data(r[4]))]
        rec = [r for r in rs if (d := _data(r[4])) and ultima - d <= dt.timedelta(days=90)]
        m[p["user"]] = {
            "ultimo_post": max(datas) if datas else None,
            "dias_sem_postar": (ultima - max(datas)).days if datas else None,
            # média só dos reels dos últimos 90 dias: a de todos mistura viral antigo com o que rende hoje
            "reels_90d": len(rec), "avg_views_90d": sum(r[1] for r in rec) / len(rec) if rec else None,
            "reels": len(rs),
            "avg_views": sum(r[1] for r in rs) / len(rs) if rs else 0.0,
            "eng": sum(eng) / len(eng) if eng else 0.0,
            "eng_base": len(eng), "eng_fora": len(rs) - len(eng),
            "hook": sum(hooks) / len(hooks) if hooks else None, "hook_n": len(hooks),
            "freq30": len(no30),
        }
    # Dono com o Instagram oficial ligado: a data do último post vem de lá (exata, todos os posts datados)
    eu = PERFIS[0]["user"]
    of = numeros_oficiais(eu)
    ult = of.get("_ultimo_post") if of else None
    if ult and (not m[eu]["ultimo_post"] or ult > m[eu]["ultimo_post"]):
        m[eu]["ultimo_post"], m[eu]["dias_sem_postar"] = ult, (ultima - ult).days
    return m, ultima


def _situacao(x: dict) -> tuple[str, str] | None:
    """(classe, texto) do aviso do cartão: perfil sem leitura ou parado há mais de 60 dias."""
    if not x["reels"]:
        return "red", "Nunca lido: sem reels coletados"
    if x["dias_sem_postar"] is not None and x["dias_sem_postar"] > 60:
        return "red", f"Parado: último reel em {x['ultimo_post']:%d/%m/%Y}"
    return None


def crescimento(hoje: dt.date) -> dict:
    """Janela de ~30 dias mais recente em que os DOIS extremos foram medidos, para os três perfis.
    Nada estimado: se a leitura parou, a janela fica na última que existe e o relatório avisa."""
    con = sqlite3.connect(DB_PERFIS)
    por = {}
    for p in PERFIS:
        rows = con.execute("SELECT COALESCE(day, date(scraped_at)) d, MAX(followers) FROM profile_snapshots "
                           "WHERE user = ? GROUP BY d ORDER BY d", (p["user"],)).fetchall()
        por[p["user"]] = {dt.date.fromisoformat(d): f for d, f in rows if d and f}
    con.close()
    dias_comuns = sorted(set.intersection(*(set(v) for v in por.values())))
    melhor = None
    for fim in reversed(dias_comuns):
        for n in (30, 29, 31, 28, 32):
            ini = fim - dt.timedelta(days=n)
            if ini in dias_comuns:
                melhor = (ini, fim)
                break
        if melhor:
            break
    if not melhor:
        return {"ok": False, "ultima_leitura": dias_comuns[-1] if dias_comuns else None}
    ini, fim = melhor
    dias = (fim - ini).days
    labels = [d for d in dias_comuns if ini <= d <= fim]
    res = {"ok": True, "ini": ini, "fim": fim, "dias": dias, "labels": labels,
           "ultima_leitura": dias_comuns[-1], "atraso": (hoje - fim).days, "por": {}}
    for p in PERFIS:
        s = por[p["user"]]
        f0, f1 = s[ini], s[fim]
        res["por"][p["user"]] = {
            "seguidores": s[max(s)], "ganho": f1 - f0, "pct": (f1 - f0) / f0 * 100, "dia": (f1 - f0) / dias,
            "serie": [round((s[d] - f0) / f0 * 100, 3) if d in s else None for d in labels],
        }
    return res


def notas(m: dict, g: dict) -> dict:
    """Nota 0-10 por dimensão: líder = 10, os outros proporcionais a ele."""
    def prop(campo, fonte):
        vals = {u: max(fonte[u][campo], 0) for u in fonte}
        top = max(vals.values()) or 1
        return {u: min(10.0, v / top * 10) for u, v in vals.items()}
    n = {"alcance": prop("avg_views", m), "eng": prop("eng", m), "freq": prop("freq30", m)}
    n["hook"] = {u: (m[u]["hook"] if m[u]["hook"] is not None else None) for u in m}
    n["cresc"] = prop("pct", g["por"]) if g.get("ok") else {u: None for u in m}
    final = {}
    for u in m:
        partes = [(n["alcance"][u], .30), (n["eng"][u], .25), (n["hook"][u], .20), (n["cresc"][u], .25)]
        partes = [(v, w) for v, w in partes if v is not None]
        final[u] = sum(v * w for v, w in partes) / sum(w for _, w in partes)
    n["final"] = final
    return n


def ideias_da_semana(strategy_path: str | None) -> dict:
    if not strategy_path or not Path(strategy_path).exists():
        return {}
    try:
        s = json.loads(Path(strategy_path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    s = s.get("strategy", s)
    ideias = [{"titulo": i.get("title") or i.get("titulo"), "gancho": i.get("hook") or i.get("gancho")}
              for i in (s.get("ideas") or s.get("ideias") or [])][:7]
    vg = s.get("big_video") or s.get("video_grande") or {}
    if isinstance(vg, list):
        vg = vg[0] if vg else {}
    return {"ideias": ideias, "video_grande": vg.get("title") or vg.get("titulo")}


# ── textos ───────────────────────────────────────────────────────────────────
def _fatos(m, g, n, ultima, semana) -> dict:
    f = {"ultima_coleta_reels": ultima.isoformat(), "perfis": {}}
    for p in PERFIS:
        u = p["user"]
        d = {"nome": p["nome"], "reels_coletados": m[u]["reels"], "media_views_por_reel": round(m[u]["avg_views"]),
             "eng_rate_pct": round(m[u]["eng"], 2), "hook_medio_0a10": None if m[u]["hook"] is None else round(m[u]["hook"], 1),
             "reels_publicados_30d": m[u]["freq30"], "nota_final_0a10": round(n["final"][u], 1),
             "ultimo_reel_publicado": m[u]["ultimo_post"].strftime("%d/%m/%Y") if m[u]["ultimo_post"] else None,
             "dias_sem_postar": m[u]["dias_sem_postar"],
             "reels_ultimos_90d": m[u]["reels_90d"],
             "media_views_reels_ultimos_90d": None if m[u]["avg_views_90d"] is None else round(m[u]["avg_views_90d"])}
        if not m[u]["reels"]:
            d["situacao"] = "nunca lido: sem nenhum reel coletado, não dá para comparar"
        elif (m[u]["dias_sem_postar"] or 0) > 60:
            d["situacao"] = (f"parado: não publica reel desde {d['ultimo_reel_publicado']} "
                             f"({m[u]['dias_sem_postar']} dias); a média de views vem de reels antigos")
        if g.get("ok"):
            d.update(seguidores=g["por"][u]["seguidores"], ganho_seguidores_janela=g["por"][u]["ganho"],
                     crescimento_pct_janela=round(g["por"][u]["pct"], 2))
        f["perfis"][u] = d
    if g.get("ok"):
        f["janela_seguidores"] = f"{ddmm(g['ini'])} a {ddmm(g['fim'])}"
        f["dias_desde_a_janela_de_seguidores"] = g["atraso"]
        if g["atraso"] > 14:
            volta = g["ultima_leitura"] + dt.timedelta(days=30)
            f["situacao_da_coleta_de_seguidores"] = (
                f"A leitura diária de seguidores está funcionando de novo (última: {ddmm(g['ultima_leitura'])}). "
                f"Houve um buraco sem leitura antes disso e nada foi estimado. A janela de 30 dias medidos volta "
                f"sozinha por volta de {ddmm(volta)}. Não há nada para {_quem_conserta()} consertar.")
    of = numeros_oficiais(PERFIS[0]["user"])
    if of:
        ult = of.pop("_ultimo_post", None)
        d0 = f["perfis"][PERFIS[0]["user"]]
        if ult and (not m[PERFIS[0]["user"]]["ultimo_post"] or ult > m[PERFIS[0]["user"]]["ultimo_post"]):
            # a data do oficial é exata; a leitura pública só data parte dos reels
            d0["ultimo_reel_publicado"] = ult.strftime("%d/%m/%Y")
            d0["dias_sem_postar"] = (ultima - ult).days
            if d0["dias_sem_postar"] > 60:
                d0["situacao"] = f"parado: não publica desde {d0['ultimo_reel_publicado']} ({d0['dias_sem_postar']} dias)"
            else:
                d0.pop("situacao", None)
        f["numeros_oficiais_do_dono"] = of
    f.update(semana)
    return f


def numeros_oficiais(user: str) -> dict | None:
    """Números que só o dono enxerga (Instagram oficial ligado): 30 dias da conta + o que separa os reels
    que renderam dos que não renderam. Nada daqui existe para os concorrentes."""
    try:
        import meta_oficial as M
        st = M.status()
        if not st.get("conectado") or (st.get("username") or "").lower() != user.lower():
            return None
        con = sqlite3.connect(f"file:{M.DB_PATH}?mode=ro", uri=True)
    except Exception:
        return None
    try:
        ini = (dt.date.today() - dt.timedelta(days=30)).isoformat()
        soma = dict(con.execute("SELECT metrica, SUM(valor) FROM conta_dia WHERE day >= ? GROUP BY metrica",
                                (ini,)).fetchall())
        reels = []
        for mid, ts, leg in con.execute("SELECT id, timestamp, legenda FROM midia WHERE produto='REELS'"):
            mm = dict(con.execute("SELECT metrica, valor FROM midia_metrica WHERE id=?", (mid,)).fetchall())
            if mm.get("views") is not None:
                reels.append((mm, ts, (leg or "").split(chr(10))[0][:70]))
    finally:
        con.close()
    out = {"fonte": "API oficial da Meta (só existe para o dono)"}
    datas = [a for r in reels if (a := _data(r[1]))]
    if datas:
        out["_ultimo_post"] = max(datas)
    if soma.get("views") is not None:
        v, nf = soma.get("views") or 0, soma.get("views:NON_FOLLOWER")
        out["conta_30d"] = {"visualizacoes": round(v), "alcance": round(soma.get("reach") or 0),
                            "interacoes": round(soma.get("total_interactions") or 0),
                            "pct_views_de_quem_nao_segue": round(nf / v * 100, 1) if nf is not None and v else None,
                            "seguiu": round(soma.get("follows_and_unfollows:FOLLOWER") or 0),
                            "deixou_de_seguir": round(soma.get("follows_and_unfollows:NON_FOLLOWER") or 0)}
    if len(reels) >= 3:
        reels.sort(key=lambda r: r[0]["views"], reverse=True)
        t = max(1, len(reels) // 3)
        def med(lst, k, f=1):
            vals = sorted(x[0][k] * f for x in lst if x[0].get(k) is not None)
            return round(vals[len(vals) // 2], 1) if vals else None
        pulo = lambda lst: med(lst, "reels_skip_rate") if all((x[0].get("reels_skip_rate") or 0) > 1 for x in lst)             else med(lst, "reels_skip_rate", 100)
        out["reels_medidos"] = len(reels)
        out["melhores_reels"] = [{"legenda": l, "views": round(mm["views"]),
                                  "tempo_medio_assistido_s": round((mm.get("ig_reels_avg_watch_time") or 0) / 1000, 1),
                                  "taxa_de_pulo_pct": mm.get("reels_skip_rate")} for mm, _, l in reels[:3]]
        out["taxa_de_pulo_mediana_pct"] = {"terco_que_mais_rendeu": pulo(reels[:t]), "terco_que_menos_rendeu": pulo(reels[-t:])}
        out["tempo_assistido_mediano_s"] = {"terco_que_mais_rendeu": med(reels[:t], "ig_reels_avg_watch_time", .001),
                                            "terco_que_menos_rendeu": med(reels[-t:], "ig_reels_avg_watch_time", .001)}
    return out if len([k for k in out if not k.startswith("_")]) > 1 else None


def textos_claude(fatos: dict) -> dict | None:
    try:
        sys.path.insert(0, str(BASE))
        import ia
    except Exception:
        return None
    eu, ref, con = PERFIS
    d = dono.carregar()
    abertura = (f"Você escreve a parte final da Análise de Concorrência semanal de {eu['nome']}\n(@{eu['user']})"
                + (f", {d['profissao']}" if d["profissao"] else "")
                + (f", que fala de {d['nicho']}" if d["nicho"] else "") + "."
                + (f" NUNCA chame de {d['nunca_chamar_de']}." if d["nunca_chamar_de"] else "") + "\n"
                f"Os outros perfis: {ref['nome']} (@{ref['user']}, {ref['badge'][1].lower()}) e "
                f"{con['nome']} (@{con['user']}, {con['badge'][1].lower()}).")
    ela = _pronome()
    regras = f"""Regras:
- Português do Brasil com TODOS os acentos. Zero emoji. Fale com {ela} por "você".
- Insights: o que os números mostram (pontos fortes, ponto fraco, diferença para {_o(ref)} e {_o(con)}). Título curto, texto de 1 a 3 frases.
  Se a janela de seguidores for antiga (mais de 14 dias), diga isso num deles sem tirar conclusão nova de crescimento.
- Recomendações: ações concretas para ESTA semana, amarradas nas ideias e no vídeo grande da semana quando houver (cite pelo título).
  Atacar primeiro a pior nota. Nada de "pauta" nem lista de posts nova.
  Cite título de reel ou vídeo sempre entre aspas curvas (“ ”). Datas sempre como dd/mm.
  Não peça para {ela} mexer em coleta, sistema ou dados: isso não é tarefa de quem cria o conteúdo.
- Use vírgula decimal (3,9%), "k" para milhar de views (58,4k). Pode usar <strong> para destacar; nenhuma outra tag.
- Perfil com "situacao" parado ou nunca lido: diga isso num insight e NÃO o use como modelo do que funciona hoje.
  Para comparar alcance, prefira media_views_reels_ultimos_90d (a média geral mistura viral antigo).
- Se houver numeros_oficiais_do_dono: use-os em pelo menos um insight (retenção e taxa de pulo dizem por que um
  reel segurou a pessoa) e deixe claro que esses números só existem para o próprio perfil."""
    # Abertura e regras escritas para o dono (dono/textos/NICHO_PROMPT_*.txt), palavra por palavra; sem elas, as neutras.
    prompt = f"""{dono.texto("NICHO_PROMPT_ABERTURA", abertura).rstrip()}

DADOS (únicos números permitidos; não invente nem estime nenhum outro):
{json.dumps(fatos, ensure_ascii=False, indent=1)}

Devolva SÓ um JSON:
{{"insights": [6 itens {{"tipo": "positive|warning|info|negative", "titulo": "...", "texto": "..."}}],
  "recomendacoes": [5 itens {{"titulo": "...", "texto": "..."}}]}}

{dono.texto("NICHO_PROMPT_REGRAS", regras).rstrip()}"""
    try:
        txt, _ = ia.claude_texto(prompt, json_mode=True, temperatura=0.4, max_tokens=4000, origem="analise_nicho")
        d = json.loads(txt)
        ins, rec = d.get("insights") or [], d.get("recomendacoes") or []
        if len(ins) >= 4 and len(rec) >= 3:
            return {"insights": ins[:6], "recomendacoes": rec[:5], "fonte": "claude"}
    except Exception as e:
        print(f"[analise_nicho] Claude não respondeu, textos por regra: {e}", file=sys.stderr)
    return None


def textos_regra(m, g, n, semana) -> dict:
    eu, ref, con = (p["user"] for p in PERFIS)
    R, C = PERFIS[1], PERFIS[2]
    dims = {"Views por Reel": n["alcance"][eu], "Engajamento": n["eng"][eu], "Frequência": n["freq"][eu]}
    if n["hook"][eu] is not None:
        dims["Hook"] = n["hook"][eu]
    if n["cresc"][eu] is not None:
        dims["Crescimento"] = n["cresc"][eu]
    fraca = min(dims, key=dims.get)
    forte = max(dims, key=dims.get)
    ins = [
        {"tipo": "positive", "titulo": f"Seu ponto mais forte: {forte}",
         "texto": f"Nota {dec(dims[forte])}/10 nessa dimensão, na comparação com os outros dois perfis."},
        {"tipo": "warning", "titulo": f"O ponto que mais puxa a nota para baixo: {fraca}",
         "texto": f"Nota {dec(dims[fraca])}/10. É onde a semana rende mais se houver ajuste."},
        {"tipo": "info", "titulo": f"Views por reel: {k(m[eu]['avg_views'])} contra {k(m[ref]['avg_views'])} {_da(R)}",
         "texto": f"{_O(C)} está em {k(m[con]['avg_views'])}. Média de todos os reels coletados de cada perfil."},
        {"tipo": "info", "titulo": f"Engajamento em {dec(m[eu]['eng'], 2)}%",
         "texto": f"{R['curto']} {dec(m[ref]['eng'], 2)}%, {C['curto']} {dec(m[con]['eng'], 2)}%. Reels com engajamento acima de 25% ficam fora da conta."},
        {"tipo": "positive" if m[eu]["freq30"] >= m[ref]["freq30"] else "warning",
         "titulo": f"Frequência: {m[eu]['freq30']} reels em 30 dias",
         "texto": f"{R['curto']} publicou {m[ref]['freq30']} e {C['curto']} {m[con]['freq30']} no mesmo período."},
    ]
    if g.get("ok"):
        ins.append({"tipo": "info", "titulo": f"Crescimento de {dec(g['por'][eu]['pct'], 2)}% na janela medida",
                    "texto": f"Janela de {ddmm(g['ini'])} a {ddmm(g['fim'])}. {R['curto']} {dec(g['por'][ref]['pct'], 2)}%, "
                             f"{C['curto']} {dec(g['por'][con]['pct'], 2)}%."})
    ideias = semana.get("ideias") or []
    t = lambda i: f"&ldquo;{esc(ideias[i]['titulo'])}&rdquo;" if len(ideias) > i and ideias[i].get("titulo") else "um dos reels da semana"
    rec = [
        {"titulo": f"Atacar {fraca.lower()} primeiro", "texto": f"É a menor nota da semana ({dec(dims[fraca])}/10). Escolha 2 reels do lote para testar um ajuste só nisso."},
        {"titulo": "Pedir compartilhamento em 2 reels", "texto": f"Compartilhamento leva o reel para fora da sua base. Bons candidatos: {t(0)} e {t(2)}."},
        {"titulo": "Fechar com pergunta que convida relato", "texto": f"Em pelo menos 4 dos 7 reels, terminar com uma pergunta que a pessoa responde com a própria experiência. Ex.: {t(1)}."},
        {"titulo": "Gancho que cabe em 2 segundos", "texto": "Uma pergunta curta só, no primeiro quadro, sem introdução."},
    ]
    if semana.get("video_grande"):
        rec.append({"titulo": "Ancorar a semana no vídeo grande",
                    "texto": f"Use os reels como porta de entrada para &ldquo;{esc(semana['video_grande'])}&rdquo;."})
    else:
        rec.append({"titulo": "Manter a frequência", "texto": "Publicar todos os dias da semana, no horário em que seus reels mais rodam."})
    return {"insights": ins[:6], "recomendacoes": rec[:5], "fonte": "regra"}


def _limpa(s: str) -> str:
    """Só <strong> passa; o resto vira texto."""
    s = esc(s).replace("&lt;strong&gt;", "<strong>").replace("&lt;/strong&gt;", "</strong>")
    return s.replace("&amp;ldquo;", "&ldquo;").replace("&amp;rdquo;", "&rdquo;")


# ── HTML ─────────────────────────────────────────────────────────────────────
def _cor_nota(v):
    return "var(--green)" if v >= 7.5 else ("var(--amber)" if v >= 5.5 else "var(--red)")


def _barras(titulo, valores, fmt):
    top = max((v for _, v in valores), default=0) or 1
    itens = "".join(
        f'<div class="bar-item"><div class="bar-header"><span class="bar-name" style="color:var(--{p["cor"]})">@{p["user"]}</span>'
        f'<span class="bar-value" style="color:var(--{p["cor"]})">{fmt(v)}</span></div><div class="bar-track">'
        f'<div class="bar-fill" style="width:{max(0, round(v / top * 100))}%;background:var(--{p["cor"]})"></div></div></div>'
        for p, v in sorted(valores, key=lambda x: -x[1]))
    return (f'<div><div class="card-title" style="margin-bottom:18px;">{titulo}</div>'
            f'<div class="bar-section">{itens}</div></div>')


def montar(saida: Path, strategy_path: str | None = None, semana_ini: str | None = None) -> dict:
    _carregar_perfis()  # o dono.json pode ter mudado desde o import
    hoje = dt.date.today()
    con = sqlite3.connect(DB)
    m, ultima = metricas_reels(con)
    con.close()
    g = crescimento(hoje)
    n = notas(m, g)
    semana = ideias_da_semana(strategy_path)
    ini_sem = dt.date.fromisoformat(semana_ini) if semana_ini else hoje + dt.timedelta(days=(7 - hoje.weekday()) % 7)
    fim_sem = ini_sem + dt.timedelta(days=6)
    txt = textos_claude(_fatos(m, g, n, ultima, semana)) or textos_regra(m, g, n, semana)

    eu = EU
    PU = {p["user"]: p for p in PERFIS}
    ordem_final = sorted(n["final"], key=lambda u: -n["final"][u])
    pos = ordem_final.index(eu) + 1
    veredito = {1: "Top do nicho", 2: "Segunda do nicho", 3: "Terceira do nicho"}[pos]
    fraca_lbl, fraca_v = min([("Views/Reel", n["alcance"][eu]), ("Engajamento", n["eng"][eu])]
                             + ([("Hook", n["hook"][eu])] if n["hook"][eu] is not None else [])
                             + ([("Crescimento", n["cresc"][eu])] if n["cresc"][eu] is not None else []),
                             key=lambda x: x[1])
    forte_lbl = max([("Frequência", n["freq"][eu]), ("Engajamento", n["eng"][eu]), ("Views/Reel", n["alcance"][eu])]
                    + ([("Crescimento", n["cresc"][eu])] if n["cresc"][eu] is not None else []), key=lambda x: x[1])[0]
    sub_veredito = f"{forte_lbl} é o ponto mais forte; {fraca_lbl} é o que mais puxa a nota para baixo"

    ref, conc = PERFIS[1]["user"], PERFIS[2]["user"]
    P0, R, C = PERFIS
    gp = g["por"] if g.get("ok") else {}

    def linha_nota(rot, v):
        if v is None:
            return (f'<div class="score-row"><div class="score-row-label">{rot}</div><div class="score-row-val" '
                    f'style="color:var(--dim)">sem dado</div><div class="score-bar-mini"><div class="score-bar-fill" '
                    f'style="width:0%"></div></div></div>')
        return (f'<div class="score-row"><div class="score-row-label">{rot}</div><div class="score-row-val" '
                f'style="color:{_cor_nota(v)}">{dec(v)}/10</div><div class="score-bar-mini"><div class="score-bar-fill" '
                f'style="width:{round(v * 10)}%"></div></div></div>')

    b = []
    b.append(f'''<div class="wrap">
  <div class="header">
    <div>
      <div class="header-label">Análise de concorrência &middot; Reels do Instagram &middot; {MESES_LONGO[hoje.month - 1]} {hoje.year}</div>
      <h1 class="header-title">Como <span>você</span> está<br>no seu nicho</h1>
    </div>
    <div class="header-meta">
      <div class="header-date">Gerado em {hoje.strftime("%d/%m/%Y")}</div>
      <div class="verdict-pill" style="background:rgba({R["rgba"]},.12);color:var(--amber);border:1px solid rgba({R["rgba"]},.25);">{I_ESTRELA} {veredito}</div>
      <div style="font-family:var(--font-mono);font-size:0.58rem;letter-spacing:1.5px;text-transform:uppercase;color:var(--dim);margin-top:4px;display:flex;align-items:center;gap:5px;">{I_REELS} Somente Reels</div>
    </div>
  </div>''')

    # 2. posição geral
    cresc_txt = (f'{"+" if gp[eu]["pct"] >= 0 else ""}{dec(gp[eu]["pct"], 2)}% '
                 f'na janela ({inteiro(gp[eu]["dia"])}/dia) &mdash; {R["curto"]} {dec(gp[ref]["pct"], 2)}%, {C["curto"]} {dec(gp[conc]["pct"], 2)}%'
                 if gp else "sem leitura de seguidores com 30 dias medidos")
    hook_txt = (f'{dec(m[eu]["hook"])}/10 &mdash; {R["curto"]} {dec(m[ref]["hook"]) if m[ref]["hook"] is not None else "sem dado"}, '
                f'{C["curto"]} {dec(m[conc]["hook"]) if m[conc]["hook"] is not None else "sem dado"}; '
                f'{m[eu]["hook_n"]} reels analisados {_da(P0)}' if m[eu]["hook"] is not None else "sem reels com gancho analisado")
    b.append(f'''
  <div class="section">
    <div class="section-title">Sua posição geral</div>
    <div class="score-block">
      <div class="score-big">
        <div class="score-num">{dec(n["final"][eu])}</div>
        <div class="score-label">Score / 10</div>
        <div style="margin-top:12px;font-size:0.72rem;color:var(--med);">{veredito}<br>{sub_veredito}</div>
      </div>
      <div class="score-breakdown">
        {linha_nota("Crescimento de Seguidores", n["cresc"][eu])}
        {linha_nota("Engajamento (Eng Rate)", n["eng"][eu])}
        {linha_nota("Views por Reel", n["alcance"][eu])}
        {linha_nota("Hook Score", n["hook"][eu])}
        {linha_nota("Frequência de Publicação", n["freq"][eu])}
      </div>
    </div>
    <div style="margin-top:-16px;margin-bottom:28px;padding:14px 20px;background:var(--s2);border:1px solid var(--border);border-radius:var(--r);font-size:0.72rem;color:var(--med);line-height:1.7;">
      <strong style="color:var(--dim);font-family:var(--font-mono);font-size:0.6rem;letter-spacing:2px;text-transform:uppercase;">Como a nota é calculada</strong><br>
      Cada parte recebe uma nota de 0 a 10, comparando o <strong style="color:var(--text)">seu perfil</strong> com os outros dois (quem lidera fica com 10).<br>
      <span style="color:var(--dim)">&#8226;</span> <strong style="color:var(--text)">Crescimento</strong> &mdash; {cresc_txt}<br>
      <span style="color:var(--dim)">&#8226;</span> <strong style="color:var(--text)">Engajamento</strong> &mdash; {dec(m[eu]["eng"], 2)}% &mdash; {R["curto"]} {dec(m[ref]["eng"], 2)}%, {C["curto"]} {dec(m[conc]["eng"], 2)}%<br>
      <span style="color:var(--dim)">&#8226;</span> <strong style="color:var(--text)">Views/Reel</strong> &mdash; {k(m[eu]["avg_views"])} &mdash; {R["curto"]} {k(m[ref]["avg_views"])}, {C["curto"]} {k(m[conc]["avg_views"])}<br>
      <span style="color:var(--dim)">&#8226;</span> <strong style="color:var(--text)">Hook Score</strong> &mdash; {hook_txt}<br>
      <span style="color:var(--dim)">&#8226;</span> <strong style="color:var(--text)">Frequência</strong> &mdash; {m[eu]["freq30"]} reels em 30d &mdash; {R["curto"]} {m[ref]["freq30"]}, {C["curto"]} {m[conc]["freq30"]}<br>
      <span style="color:var(--dim);font-size:0.65rem;">Nota final = média ponderada: Alcance 30%, Engajamento 25%, Hook 20%, Crescimento 25% (a parte sem dado sai e as outras se redistribuem). Eng Rate calculado reel a reel, descartando outliers acima de 25% (posts em que o Instagram reporta mais likes que views).</span>
    </div>
  </div>''')

    # 3. três perfis
    cards = []
    for p in PERFIS:
        u = p["user"]
        x = m[u]
        seg = k(gp[u]["seguidores"]) if gp else "sem dado"
        ganho = (f'<div class="stat-val {"green" if gp[u]["ganho"] >= 0 else "red"}">{sinal(gp[u]["ganho"])}</div>'
                 if gp else '<div class="stat-val">sem dado</div>')
        pdia = (f'<div class="stat-val {"green" if gp[u]["dia"] >= 0 else "red"}">{sinal(gp[u]["dia"])}/dia</div>'
                if gp else '<div class="stat-val">sem dado</div>')
        cor = p["cor"]
        sit = _situacao(x)
        if sit:
            aviso = f'<div class="stat-label" style="margin-top:10px;color:var(--{sit[0]})">{sit[1]}</div>'
        elif x["ultimo_post"]:
            v90 = f' &middot; {k(x["avg_views_90d"])} views/reel em 90 dias' if x["avg_views_90d"] is not None else ""
            aviso = f'<div class="stat-label" style="margin-top:10px">Último reel {x["ultimo_post"]:%d/%m}{v90}</div>'
        else:
            aviso = ""
        cards.append(f'''
      <div class="profile-card{" featured" if u == eu else ""}">
        <div class="profile-handle" style="color:var(--{cor})">@{u}</div>
        <div class="profile-name">{p["nome"]}</div>
        <div class="profile-badge {p["badge"][0]}">{p["badge"][1]}</div>
        <div class="stat-grid">
          <div><div class="stat-label">Seguidores</div><div class="stat-val">{seg}</div></div>
          <div><div class="stat-label">Ganho 30d</div>{ganho}</div>
          <div><div class="stat-label">Avg Views</div><div class="stat-val{"" if u == eu else " " + cor}">{k(x["avg_views"])}</div></div>
          <div><div class="stat-label">Eng Rate</div><div class="stat-val {cor}">{dec(x["eng"], 2)}%</div></div>
          <div><div class="stat-label">Hook Score</div><div class="stat-val">{dec(x["hook"]) + "/10" if x["hook"] is not None else "sem dado"}</div></div>
          <div><div class="stat-label">Media/dia</div>{pdia}</div>
        </div>
        {aviso}
      </div>''')
    hooks_n = ", ".join(f'{m[p["user"]]["hook_n"]} {_da(p)}' for p in PERFIS)
    b.append(f'''
  <div class="section">
    <div class="section-title">Os três perfis <span style="font-family:var(--font-mono);font-size:0.55rem;background:rgba({P0["rgba"]},.1);color:var(--pink);border:1px solid rgba({P0["rgba"]},.2);border-radius:10px;padding:2px 8px;letter-spacing:1px;font-weight:400;">{I_REELS} REELS</span></div>
    <div class="profiles-grid">{"".join(cards)}
    </div>
    <div class="disclaimer">
      {I_REELS} <strong>Só Reels entram nesta análise.</strong> Carrosséis, fotos e outros formatos não foram incluídos. Avg Views e Eng Rate são calculados com base em <strong>todos os reels coletados</strong> ({P0["curto"]}: {m[eu]["reels"]}, {R["curto"]}: {m[ref]["reels"]}, {C["curto"]}: {m[conc]["reels"]} reels), até a coleta de <strong>{ddmm(ultima)}</strong>. Hook Score vem da análise dos top reels ({hooks_n}).{f' Seguidores: leitura de <strong>{ddmm(g["ultima_leitura"])}</strong>; ganho 30d na janela {ddmm(g["ini"])} &rarr; {ddmm(g["fim"])}.' if gp else ""}
    </div>
  </div>''')

    # 4. ranking
    seg_de = (lambda u: gp[u]["seguidores"]) if gp else (lambda u: m[u]["avg_views"])
    rank = sorted(PERFIS, key=lambda p: -seg_de(p["user"]))
    linhas = []
    for i, p in enumerate(rank, 1):
        u, cor = p["user"], p["cor"]
        linhas.append(f'''
      <div class="position-row{" highlight" if u == eu else ""}">
        <div class="rank-num r{i}">{i}</div>
        <div><div class="user-handle" style="color:var(--{cor})">@{u}{" " + I_ESTRELA if u == eu else ""}</div><div class="user-desc">{p["nome"]} &middot; {p["desc"]}</div></div>
        <div class="metric-cell"><div class="metric-val">{k(gp[u]["seguidores"]) if gp else "sem dado"}</div></div>
        <div class="metric-cell"><div class="metric-val" style="color:var(--{cor})">{k(m[u]["avg_views"])}</div></div>
        <div class="metric-cell"><div class="metric-val" style="color:var(--{cor})">{dec(m[u]["eng"], 2)}%</div></div>
        <div class="metric-cell"><div class="metric-val" style="color:var(--green)">{sinal(gp[u]["ganho"]) if gp else "sem dado"}</div></div>
        <div class="metric-cell"><div class="metric-val">{dec(m[u]["hook"]) if m[u]["hook"] is not None else "sem dado"}</div></div>
      </div>''')
    b.append(f'''
  <div class="section">
    <div class="section-title">Ranking por métricas <span style="font-family:var(--font-mono);font-size:0.55rem;background:rgba({P0["rgba"]},.1);color:var(--pink);border:1px solid rgba({P0["rgba"]},.2);border-radius:10px;padding:2px 8px;letter-spacing:1px;font-weight:400;">{I_REELS} REELS</span></div>
    <div class="position-block">
      <div class="position-row header-row">
        <div>#</div><div>Perfil</div>
        <div style="text-align:right">Seguidores</div>
        <div style="text-align:right">Avg Views</div>
        <div style="text-align:right">Eng Rate</div>
        <div style="text-align:right">Ganho 30d</div>
        <div style="text-align:right">Hook</div>
      </div>{"".join(linhas)}
    </div>
  </div>''')

    # 5. crescimento 30 dias
    if gp:
        lider = max(gp, key=lambda u: gp[u]["pct"])
        gc = []
        for p in sorted(PERFIS, key=lambda p: -gp[p["user"]]["pct"]):
            u, cor = p["user"], p["cor"]
            ic = I_SOBE if gp[u]["ganho"] >= 0 else I_DESCE
            if u != eu and gp[u]["ganho"] >= 0 and u == ref:
                ic = I_MEDALHA
            gc.append(f'''
      <div class="growth-card" style="border-color:rgba({p["rgba"]},{".3" if u == eu else ".2"})">
        <div class="growth-icon">{ic}</div>
        <div class="growth-handle" style="color:var(--{cor})">@{u}{" " + I_ESTRELA if u == eu else ""}</div>
        <div class="growth-num" style="color:var(--{cor})">{sinal(gp[u]["ganho"])}</div>
        <div class="growth-sub">{"+" if gp[u]["pct"] >= 0 else ""}{dec(gp[u]["pct"], 2)}% &middot; {sinal(gp[u]["dia"])}/dia{' &middot; <strong style="color:var(--green)">LÍDER %</strong>' if u == lider else ""}</div>
      </div>''')
        aviso = ""
        if g["atraso"] > 14:
            aviso = (f'''
    <div class="disclaimer" style="margin-top:14px;">
      {I_INFO} <strong>Atenção:</strong> a janela mais recente com os dois extremos medidos termina em <strong>{ddmm(g["fim"])}</strong>, há <strong>{g["atraso"]} dias</strong>. Depois disso houve um período sem leitura de seguidores, e nada foi estimado para cobrir o buraco. A última leitura é de <strong>{ddmm(g["ultima_leitura"])}</strong>; quando houver 30 dias medidos depois dela, a janela anda sozinha.
    </div>''')
        b.append(f'''
  <div class="section">
    <div class="section-title">Crescimento 30 dias ({ddmm(g["ini"])} &rarr; {ddmm(g["fim"])})</div>
    <div class="growth-grid">{"".join(gc)}
    </div>{aviso}
  </div>''')
    else:
        b.append(f'''
  <div class="section">
    <div class="section-title">Crescimento 30 dias</div>
    <div class="disclaimer">{I_INFO} Ainda não há 30 dias de seguidores medidos para os três perfis. Nada foi estimado.</div>
  </div>''')

    # 6. comparação
    b.append(f'''
  <div class="section">
    <div class="section-title">Comparação de métricas <span style="font-family:var(--font-mono);font-size:0.55rem;background:rgba({P0["rgba"]},.1);color:var(--pink);border:1px solid rgba({P0["rgba"]},.2);border-radius:10px;padding:2px 8px;letter-spacing:1px;font-weight:400;">{I_REELS} REELS</span></div>
    <div class="card">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:28px;">
        {_barras("Avg Views / Reel", [(p, m[p["user"]]["avg_views"]) for p in PERFIS], inteiro)}
        {_barras("Engajamento Médio", [(p, m[p["user"]]["eng"]) for p in PERFIS], lambda v: dec(v, 2) + "%")}
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:28px;margin-top:10px;">
        {_barras("Crescimento % (30d)", [(p, gp[p["user"]]["pct"]) for p in PERFIS], lambda v: ("+" if v >= 0 else "") + dec(v, 2) + "%") if gp else "<div></div>"}
        {_barras("Frequência (Posts em 30d)", [(p, m[p["user"]]["freq30"]) for p in PERFIS], lambda v: str(int(v)))}
      </div>
    </div>
  </div>''')

    # 7. gráfico
    b.append('''
  <div class="section">
    <div class="section-title">Crescimento proporcional &middot; últimos 30 dias (%)</div>
    <div class="card">
      <div class="chart-wrap" style="height:240px"><canvas id="chartGrowth"></canvas></div>
    </div>
  </div>''')

    # 8. frequência
    cols = "".join(f'''
        <div>
          <div style="font-family:var(--font-mono);font-size:0.7rem;color:var(--{p["cor"]});margin-bottom:6px;">@{p["user"]}</div>
          <div style="font-family:var(--font-display);font-size:1.6rem;font-weight:800;color:var(--text);">{m[p["user"]]["freq30"]}</div>
          <div style="font-size:0.68rem;color:var(--dim);">posts em 30d &middot; {dec(m[p["user"]]["freq30"] / 30, 2)}/dia</div>
        </div>''' for p in PERFIS)
    b.append(f'''
  <div class="section">
    <div class="section-title">Frequência de publicação (últimos 30 dias)</div>
    <div class="card">
      <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:16px;text-align:center;">{cols}
      </div>
      <div class="disclaimer" style="margin-top:14px;">
        {I_INFO} Contagem real de reels com data de publicação nos <strong>30 dias que terminam na última coleta</strong> ({ddmm(ultima - dt.timedelta(days=29))} &rarr; {ddmm(ultima)}), conferida reel a reel no banco.
      </div>
    </div>
  </div>''')

    # 9 e 10. textos
    ins = "".join(f'''
<div class="insight-card {i.get("tipo") if i.get("tipo") in ICONES_INSIGHT else "info"}">
<div class="insight-icon">{ICONES_INSIGHT.get(i.get("tipo"), ICONES_INSIGHT["info"])}</div>
<div class="insight-title">{_limpa(i.get("titulo", ""))}</div>
<div class="insight-text">{_limpa(i.get("texto", ""))}</div>
</div>''' for i in txt["insights"])
    rec = "".join(f'''
<div class="reco-item">
<div class="reco-num">{j:02d}</div>
<div>
<div class="reco-title">{_limpa(r.get("titulo", ""))}</div>
<div class="reco-desc">{_limpa(r.get("texto", ""))}</div>
</div>
</div>''' for j, r in enumerate(txt["recomendacoes"], 1))
    b.append(f'''
  <div class="section">
    <div class="section-title">O que os números dizem</div>
    <div class="insights-grid">{ins}
    </div>
  </div>

  <div class="section">
    <div class="section-title">O que fazer esta semana</div>
    <div class="reco-list">{rec}
    </div>
  </div>

  <div class="footer">
    <div>Lumio &middot; {esc(dono.get("estudio", "Lumio"))}</div>
    <div>Gerado em {hoje.strftime("%d/%m/%Y")} &middot; semana de {ini_sem.day:02d}/{MESES[ini_sem.month - 1]} a {fim_sem.day:02d}/{MESES[fim_sem.month - 1]}</div>
  </div>

</div>''')

    # gráfico
    if gp:
        ds = ",\n      ".join(
            f"{{ label: '@{p['user']}', data: {json.dumps(gp[p['user']]['serie'])}, borderColor: '{p['hex']}', "
            f"backgroundColor: 'rgba({p['rgba']},{'0.08' if p['user'] == eu else '0.05'})', tension: 0.4, pointRadius: 0, "
            f"fill: true, borderWidth: 2, spanGaps: true }}" for p in PERFIS)
        labels = json.dumps([d.isoformat() for d in g["labels"]])
    else:
        ds, labels = "", "[]"
    b.append(f'''
<script>
const ctx = document.getElementById('chartGrowth').getContext('2d');
new Chart(ctx, {{
  type: 'line',
  data: {{
    labels: {labels},
    datasets: [
      {ds}
    ]
  }},
  options: {{
    animation: false,
    responsive: true, maintainAspectRatio: false,
    plugins: {{ legend: {{ labels: {{ color: '#5E574B', font: {{ family: 'Courier Prime', size: 10 }} }} }},
                tooltip: {{ callbacks: {{ label: (c) => c.dataset.label + ': ' + c.parsed.y.toFixed(2) + '%' }} }} }},
    scales: {{
      x: {{ ticks: {{ color: '#6B6457', font: {{ family: 'Courier Prime', size: 9 }}, maxRotation: 0, autoSkip: true, maxTicksLimit: 8 }}, grid: {{ display: false }} }},
      y: {{ ticks: {{ color: '#6B6457', font: {{ family: 'Courier Prime', size: 9 }}, callback: (v) => v.toFixed(1) + '%' }}, grid: {{ color: 'rgba(27,27,27,0.1)' }} }}
    }}
  }}
}});
</script>''')

    tpl = _template_preenchido()
    head = tpl[: tpl.index("<body")]
    titulo = f"<title>Análise de Concorrência — {esc(P0['nome'])}</title>"
    head = re.sub(r"<title>.*?</title>", lambda _m: titulo, head, flags=re.S)
    doc = head + "<body>\n" + "\n".join(b) + "\n</body>\n</html>\n"
    saida = Path(saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(doc, encoding="utf-8")
    return {"arquivo": str(saida), "nota": round(n["final"][eu], 1), "textos": txt["fonte"],
            "kb": saida.stat().st_size // 1024}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("saida")
    ap.add_argument("--strategy")
    ap.add_argument("--semana")
    a = ap.parse_args()
    r = montar(Path(a.saida), a.strategy, a.semana)
    print(f"OK: {r['arquivo']} ({r['kb']} KB) · nota {dec(r['nota'])} · textos: {r['textos']}")


if __name__ == "__main__":
    main()
