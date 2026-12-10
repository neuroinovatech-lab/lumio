#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
#  Instalar (ou atualizar) o Lumio no Mac.  Clique duas vezes neste arquivo.
#
#  O que ele faz, nesta ordem:
#   1. instala o Homebrew, o Python, o ffmpeg e o Google Chrome (se faltar)
#   2. copia o Lumio para a pasta Lumio da sua pasta pessoal (~/Lumio)
#      (numa atualização, troca só o código: dados, semanas e logins ficam)
#   3. cria o ambiente do Python e instala o que o Lumio usa
#   4. baixa o conector do Claude (CLIProxyAPI) para Mac, conferindo a assinatura
#   5. deixa o Lumio ligado sozinho e agenda a rotina das 05:30
#   6. põe o ícone "Lumio" na Mesa e abre o Lumio no navegador
#
#  Senhas: o Mac pode pedir a SUA senha do computador (para o Homebrew e para
#  acordar às 05:25). Ela é digitada por você, aqui na janela; nada é guardado.
# ─────────────────────────────────────────────────────────────────────────────
set -u

ORIGEM="$(cd "$(dirname "$0")/.." && pwd)"
LUMIO="${LUMIO_HOME:-$HOME/Lumio}"
PORTA="${LUMIO_PORT:-8100}"
# LUMIO_SEM_PERGUNTAS=1: modo para o Claude Code instalar (nada espera o teclado; o que
# precisa da senha do Mac é pulado e explicado no fim). Ver INSTALAR_COM_CLAUDE.md.
SEM_PERGUNTAS="${LUMIO_SEM_PERGUNTAS:-0}"
CLIPROXY_VERSAO="8.1.18"
# sha256 publicados no release oficial (github.com/router-for-me/CLIProxyAPI, v8.1.18)
SHA_ARM="dedbb5b69e4f84dfc3624a9f3daff60b185df7e88c358c42948fe858b0cbaafb"
SHA_INTEL="0d964c9d6ead108f9e95a2d5637bb77b17e991b14506f51b5625151d191cb136"

passo() { printf "\n\033[1m%s\033[0m\n" "$1"; }
ok()    { printf "   ok: %s\n" "$1"; }
falha() {
  printf "\n\033[31mNão deu certo: %s\033[0m\n" "$1"
  if [ "$SEM_PERGUNTAS" = "1" ]; then
    printf "LUMIO_FALHA: %s\n" "$1"
    exit "${2:-1}"
  fi
  printf "Tire uma foto desta janela e mande para o suporte.\n"
  read -r -p "Aperte Enter para fechar." _
  exit 1
}

clear
echo "Instalando o Lumio. Leva de 5 a 20 minutos na primeira vez."
echo "Pode deixar a janela aberta e ir fazendo outra coisa."

# ── 1. Homebrew, Python, ffmpeg, Chrome ─────────────────────────────────────
passo "1/6  Programas de base"
if [ -x /opt/homebrew/bin/brew ]; then eval "$(/opt/homebrew/bin/brew shellenv)"
elif [ -x /usr/local/bin/brew ]; then eval "$(/usr/local/bin/brew shellenv)"; fi
if ! command -v brew >/dev/null 2>&1 && [ "$SEM_PERGUNTAS" = "1" ]; then
  # o Homebrew pede a senha do Mac: só a própria pessoa pode digitar
  falha "PRECISA_HOMEBREW: falta o Homebrew, e ele pede a senha do Mac. A pessoa roda no Terminal: /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\"" 2
fi
if ! command -v brew >/dev/null 2>&1; then
  echo "   Vou instalar o Homebrew. Ele vai pedir a SUA senha do Mac (a de ligar o computador)."
  echo "   Ao digitar, nada aparece na tela: é normal. Depois aperte Enter."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" \
    || falha "o Homebrew não instalou."
  if [ -x /opt/homebrew/bin/brew ]; then eval "$(/opt/homebrew/bin/brew shellenv)"
  else eval "$(/usr/local/bin/brew shellenv)"; fi
fi
ok "Homebrew"
brew install python@3.12 ffmpeg >/dev/null || falha "não consegui instalar o Python ou o ffmpeg."
PY312="$(brew --prefix python@3.12)/bin/python3.12"
[ -x "$PY312" ] || falha "o Python 3.12 não apareceu em $PY312."
ok "Python e ffmpeg"
if [ ! -d "/Applications/Google Chrome.app" ]; then
  brew install --cask google-chrome >/dev/null || falha "não consegui instalar o Google Chrome."
fi
ok "Google Chrome"
BREW_BIN="$(brew --prefix)/bin"

# ── 2. Código em ~/Lumio (sem tocar nos dados) ──────────────────────────────
passo "2/6  Copiando o Lumio para $LUMIO"
mkdir -p "$LUMIO"
if [ "$ORIGEM" != "$LUMIO" ]; then
  rsync -a \
    --exclude ".git" --exclude ".venv" --exclude ".DS_Store" --exclude "__pycache__" \
    --exclude "instaos/ig_scrape_out" --exclude "instaos/logs" --exclude "instaos/backup" \
    --exclude "instaos/chrome_profile*" --exclude "instaos/insights_sessoes" \
    --exclude "instaos/lumio_settings.json" --exclude "instaos/ia_config.json" \
    --exclude "instaos/meta_config.json" --exclude "instaos/atualizacao_config.json" \
    --exclude "instaos/.versao_instalada" --exclude "instaos/.manifesto_instalado.json" \
    --exclude ".atualizacao_anterior" --exclude "lumio_atualiza_*" \
    --exclude "instaos/dono" \
    --exclude "instaos/.service_token" --exclude "instaos/.admin_senha" \
    --exclude "instaos/saved_users.json" --exclude "instaos/cookie*.txt" \
    --exclude "instaos/scheduled_tasks/rotina.json" --exclude "instaos/scheduled_tasks/logs" \
    --exclude "tools/cliproxy/config.yaml" --exclude "tools/cliproxy/cli-proxy-api" \
    "$ORIGEM/" "$LUMIO/" || falha "não consegui copiar os arquivos."
fi
cd "$LUMIO/instaos" || falha "a pasta $LUMIO/instaos não existe."
for f in lumio_settings ia_config saved_users; do
  [ -f "$f.json" ] || cp "$f.example.json" "$f.json"
done
[ -f scheduled_tasks/rotina.json ] || cp scheduled_tasks/rotina.example.json scheduled_tasks/rotina.json
mkdir -p logs scheduled_tasks/logs ig_scrape_out
# qual versão foi instalada (o botão "Atualizar" do Lumio parte daqui)
if [ -d "$ORIGEM/.git" ] && command -v git >/dev/null 2>&1; then
  git -C "$ORIGEM" rev-parse HEAD > .versao_instalada 2>/dev/null || rm -f .versao_instalada
elif [ -n "${LUMIO_VERSAO:-}" ]; then
  # baixado como pacote (sem .git): quem baixou informa o commit, e o aviso de atualização não aparece à toa
  printf "%s\n" "$LUMIO_VERSAO" > .versao_instalada
fi
ok "código no lugar (dados e logins de antes continuam)"

# ── 3. Ambiente Python ──────────────────────────────────────────────────────
passo "3/6  Ambiente do Python (a primeira vez demora)"
cd "$LUMIO" || exit 1
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
  rm -rf .venv
  "$PY312" -m venv .venv || falha "não consegui criar o ambiente do Python."
fi
.venv/bin/python -m pip install -q --upgrade pip >/dev/null
.venv/bin/python -m pip install -q -r requirements.txt || falha "a instalação dos pacotes do Python falhou."
PY="$LUMIO/.venv/bin/python"
ok "pacotes instalados"

# ── 4. Conector do Claude (CLIProxyAPI) para Mac ────────────────────────────
passo "4/6  Conector do Claude"
CP="$LUMIO/tools/cliproxy"
if [ ! -x "$CP/cli-proxy-api" ]; then  # para trocar de versão: apague o arquivo e rode de novo
  case "$(uname -m)" in
    arm64)  ARQ="darwin_aarch64"; SHA="$SHA_ARM" ;;
    x86_64) ARQ="darwin_amd64";   SHA="$SHA_INTEL" ;;
    *) falha "processador $(uname -m) não previsto." ;;
  esac
  NOME="CLIProxyAPI_${CLIPROXY_VERSAO}_${ARQ}.tar.gz"
  TMP="$(mktemp -d)"
  curl -fsSL -o "$TMP/$NOME" \
    "https://github.com/router-for-me/CLIProxyAPI/releases/download/v${CLIPROXY_VERSAO}/$NOME" \
    || falha "não consegui baixar o conector do Claude."
  [ "$(shasum -a 256 "$TMP/$NOME" | cut -d' ' -f1)" = "$SHA" ] \
    || falha "o arquivo baixado do conector não confere com o oficial. Nada foi instalado."
  tar -xzf "$TMP/$NOME" -C "$TMP" || falha "não consegui abrir o conector baixado."
  BIN="$(find "$TMP" -type f \( -name 'cli-proxy-api' -o -name 'CLIProxyAPI' \) | head -1)"
  [ -n "$BIN" ] || falha "o pacote do conector não tem o programa esperado."
  cp "$BIN" "$CP/cli-proxy-api" && chmod +x "$CP/cli-proxy-api"
  rm -rf "$TMP"
fi
[ -f "$CP/config.yaml" ] || cp "$CP/config.lumio.yaml" "$CP/config.yaml"
ok "conector do Claude v$CLIPROXY_VERSAO (só escuta no próprio Mac)"

# ── 5. Lumio sempre ligado + rotina das 05:30 ───────────────────────────────
passo "5/6  Deixando o Lumio ligado e agendando a rotina das 05:30"
AGENTS="$HOME/Library/LaunchAgents"
LOGS="$HOME/Library/Logs/Lumio"
mkdir -p "$AGENTS" "$LOGS"
for nome in com.lumio.servidor com.lumio.rotina; do
  sed -e "s#__LUMIO__#$LUMIO#g" -e "s#__PY__#$PY#g" -e "s#__LOGS__#$LOGS#g" \
      -e "s#__BREW_BIN__#$BREW_BIN#g" -e "s#__PORTA__#$PORTA#g" \
      "$LUMIO/mac/$nome.plist" > "$AGENTS/$nome.plist"
  plutil -lint "$AGENTS/$nome.plist" >/dev/null || falha "o agendamento $nome ficou inválido."
  launchctl bootout "gui/$(id -u)/$nome" 2>/dev/null
  launchctl bootstrap "gui/$(id -u)" "$AGENTS/$nome.plist" || falha "não consegui ligar $nome."
done
ok "Lumio liga sozinho quando você entra no Mac"
ok "rotina todo dia às 05:30"

echo
echo "   Para a rotina das 05:30 rodar, o Mac precisa estar acordado."
echo "   Posso programar o Mac para acordar sozinho às 05:25 (pede a senha do Mac)."
if [ "$SEM_PERGUNTAS" = "1" ]; then
  RESP="pular"
  echo "   LUMIO_DESPERTAR_PENDENTE: para acordar às 05:25, a pessoa roda no Terminal (pede a senha do Mac):"
  echo "   sudo pmset repeat wakeorpoweron MTWRFSU 05:25:00"
else
  read -r -p "   Programar o Mac para acordar às 05:25? (s/n) " RESP
fi
if [ "$RESP" = "s" ] || [ "$RESP" = "S" ]; then
  sudo pmset repeat wakeorpoweron MTWRFSU 05:25:00 && ok "o Mac vai acordar às 05:25 (deixe na tomada)" \
    || echo "   Não programei o despertar. Se o Mac estiver dormindo, a rotina roda quando ele acordar."
elif [ "$RESP" != "pular" ]; then
  echo "   Sem despertar: se o Mac estiver dormindo às 05:30, a rotina roda assim que ele acordar."
fi

# ── 6. Ícone na Mesa e abrir ────────────────────────────────────────────────
passo "6/6  Ícone do Lumio na Mesa"
rm -rf "$HOME/Desktop/Lumio.app"
osacompile -o "$HOME/Desktop/Lumio.app" \
  -e "do shell script \"/bin/bash '$LUMIO/mac/abrir_lumio.sh'\"" \
  -e "open location \"http://localhost:$PORTA\"" >/dev/null 2>&1 \
  && ok "clique em Lumio na Mesa para abrir" \
  || echo "   Não criei o ícone. Para abrir, use o endereço http://localhost:$PORTA no navegador."

/bin/bash "$LUMIO/mac/abrir_lumio.sh"
if curl -s -o /dev/null "http://localhost:$PORTA"; then
  open "http://localhost:$PORTA"
  echo
  echo "Pronto! O Lumio está aberto no navegador."
  echo
  echo "Falta só, uma vez, no próprio Lumio:"
  echo "  1. Configurações > Inteligência > Conectar conta Claude: entre com a SUA conta Claude."
  echo "  2. Scraping > Login (salvar cookies): entre no Instagram na janela do Chrome que abrir."
else
  falha "o Lumio não respondeu em http://localhost:$PORTA. Veja $LOGS/servidor.log"
fi
if [ "$SEM_PERGUNTAS" = "1" ]; then
  echo "LUMIO_INSTALADO_OK em $LUMIO (porta $PORTA)"
  exit 0
fi
read -r -p "Aperte Enter para fechar." _
