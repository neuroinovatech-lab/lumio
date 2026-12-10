"""Gera nova estrategia direto, sem passar pelo job system do server."""
import sys, os, json, datetime as dt
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import ia  # texto -> Claude pela assinatura; cai no Gemini se falhar
import maquina  # caminhos e chave por máquina
import dono  # quem é o dono deste Lumio (dono/dono.json, fora do git)


# Forca import sem rodar o uvicorn
os.environ["LUMIO_NO_AUTOSTART"] = "1"

# Import funcoes do server
from server import (
    db_get_items, reels_do_plano, build_strategy_prompt, build_video_grande_prompt,
    _parse_gemini_json, ideas_db_load, ideas_db_save, ideas_db_stats,
    STRATEGIES_DIR, DEFAULT_DB_PATH
)
from google import genai
from google.genai import types as gtypes

GEMINI_KEY = maquina.chave_gemini()  # env GEMINI_API_KEY ou Configurações; nunca no código
MY_USERNAME = "@" + dono.arroba()  # @ do dono (dono/dono.json)
IDEAS_N = 7

print(f"[1/4] Carregando items do DB...")
all_items = db_get_items(DEFAULT_DB_PATH, limit=2000)
items = reels_do_plano(DEFAULT_DB_PATH, MY_USERNAME) or all_items[:30]   # qualidade + cota fixa do dono
print(f"      {len(items)} items selecionados")

used_ideas = ideas_db_load()
print(f"      {len(used_ideas)} ideias anteriores no banco anti-repeticao")

print(f"[2/4] Etapa 1/2 - Gerando {IDEAS_N} ideias via Gemini...")
client = ia.cliente(GEMINI_KEY, "estrategia")

def gemini_call(prompt, label):
    cfg = gtypes.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.9,
        max_output_tokens=65536,
    )
    try:
        resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt, config=cfg)
    except Exception as e:
        print(f"      [{label}] JSON mode falhou ({e}), fallback")
        resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
    return getattr(resp, "text", "") or ""

prompt_ideas = build_strategy_prompt(MY_USERNAME, IDEAS_N, items, "", used_ideas, include_video_grande=False)
print(f"      Prompt ideas: {len(prompt_ideas)} chars")
text_ideas = gemini_call(prompt_ideas, "IDEAS")
print(f"      Resposta: {len(text_ideas)} chars")

obj = _parse_gemini_json(text_ideas)
if not obj:
    print(f"[ERRO] Gemini nao retornou JSON valido. Inicio: {text_ideas[:500]}")
    sys.exit(1)

ideas_count = len(obj.get("ideas", []))
print(f"      OK: {ideas_count} ideias geradas")
for i, idea in enumerate(obj.get("ideas", []), 1):
    print(f"        {i}. {idea.get('title','?')[:65]}")

print(f"[3/4] Etapa 2/2 - Gerando video grande...")
ideas_titles = [idea.get("title","") for idea in obj.get("ideas", [])]
prompt_vg = build_video_grande_prompt(MY_USERNAME, ideas_titles, "")
text_vg = gemini_call(prompt_vg, "VIDEO_GRANDE")
vg_obj = _parse_gemini_json(text_vg)
if vg_obj:
    if "video_grande" in vg_obj:
        vg_obj = vg_obj["video_grande"]
    obj["video_grande"] = vg_obj
    print(f"      OK: video '{vg_obj.get('title','')[:60]}'")
else:
    print(f"      [WARN] video grande nao gerado")

# Enriquece metadata
obj["based_on"] = [
    {"url": x.get("url",""), "creator": x.get("user",""),
     "views": x.get("views",0), "eng_rate": x.get("eng_rate",0)}
    for x in items
]
meta = obj.setdefault("meta", {})
meta["generated_at_utc"] = dt.datetime.utcnow().isoformat()
meta["my_username"] = MY_USERNAME
meta["ideas_n"] = IDEAS_N

ts = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
path = os.path.join(STRATEGIES_DIR, f"strategy_{ts}.json")
with open(path, "w", encoding="utf-8") as f:
    json.dump(obj, f, ensure_ascii=False, indent=2)

# Registra no banco anti-repeticao
new_ideas = [
    {"title": idea.get("title",""), "hook": idea.get("hook",""), "angle": idea.get("angle","")}
    for idea in obj.get("ideas", [])
]
ideas_db_save(new_ideas)
stats = ideas_db_stats()

print(f"[4/4] Salvo: {os.path.basename(path)}")
print(f"      Ideias: {ideas_count} | Video grande: {'sim' if 'video_grande' in obj else 'nao'}")
print(f"      Banco anti-repeticao: {stats['count']}/{stats['max']}")
print(f"      Path: {path}")
