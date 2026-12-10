# Lumio

Sistema de Instagram para quem cria conteúdo: acompanha o próprio perfil e os concorrentes,
lê os números oficiais da conta, monta o plano da semana, os roteiros e os carrosséis prontos
para postar. Roda no próprio computador (Mac), sem login e sem servidor na internet.

Cada instalação tem um **dono** (nome, @, profissão, concorrentes, fotos), guardado só naquele
computador, na pasta `instaos/dono/`. Nada pessoal fica neste repositório.

---

## Instalar no Mac

### Com o Claude Code (o jeito mais fácil)

No Mac, abra o Claude Code e mande esta mensagem:

> Instale o Lumio neste Mac. Rode `curl -fsSL https://raw.githubusercontent.com/neuroinovatech-lab/lumio/main/INSTALAR_COM_CLAUDE.md`, leia o guia inteiro e siga à risca.

O Claude instala tudo e pergunta quem é o dono do perfil. Senhas, o login do Claude, o do
Instagram e a chave do Gemini ficam com você: ele diz onde clicar.

### Sem o Claude Code

1. Baixe o Lumio em https://github.com/neuroinovatech-lab/lumio: botão verde **Code** >
   **Download ZIP**. Abra o arquivo baixado (ele vira a pasta **lumio-main**) e entre na pasta **mac**.
2. Clique duas vezes em **Instalar Lumio.command**.
   - Se o Mac disser que não pode abrir: clique com o botão direito no arquivo, escolha
     **Abrir** e confirme em **Abrir**.
3. Uma janela preta vai abrir e trabalhar sozinha por 5 a 20 minutos.
   - Se ela pedir **senha**, é a senha do seu Mac (a de ligar o computador). Ao digitar, nada
     aparece na tela: é normal. Depois aperte Enter.
   - Ela pergunta se o Mac pode **acordar sozinho às 05:25**. Responda **s** e deixe o Mac na tomada.
4. No fim, o Lumio abre no navegador. Faça estas coisas **uma vez só**:
   - **Configurações > Dono deste Lumio**: o seu @, o seu nome, como as telas te chamam, a sua
     profissão, o assunto do perfil e os perfis que você quer acompanhar. Clique em **Salvar**.
   - **Configurações > Inteligência > Conectar conta Claude**: entre com a sua conta Claude.
   - **Scraping > Login (salvar cookies)**: na janela do Chrome que abrir, entre no Instagram.

Depois disso:

- Para abrir o Lumio: clique no ícone **Lumio** na Mesa (ou acesse http://localhost:8100).
- Todo dia às **05:30** o Lumio atualiza os números sozinho. No domingo ele também monta a
  semana completa. Você vê tudo em **Semana atual**.
- Não precisa deixar nenhuma janela aberta.
- Quando sair uma versão nova, aparece um aviso verde no topo: **Tem atualização nova do Lumio**.
  Clique em **Atualizar agora**. Em menos de um minuto a página recarrega na versão nova. Os
  números, os logins e as configurações continuam como estão.

---

## Parte técnica

### Como o repositório está organizado

```
instaos/                 código do Lumio (FastAPI server.py + SPA index.html, porta 8100)
  maquina.py             tudo que muda entre o Windows dele e o Mac dela (caminhos, chave, porta)
  pipeline/              estratégia, roteiros, vídeo grande, carrosséis, auto-análise
  scheduled_tasks/       rotina_diaria.py (Mac, 05:30), daily/weekly (Windows), _lumio.py
  *.example.json         modelos das configurações locais (as reais ficam fora do git)
skills/carousel-dra/     motor dos carrosséis (carrossel.py) + fontes e fotos em assets/
tools/cliproxy/          config do CLIProxyAPI (o binário é baixado pelo instalador)
mac/                     instalador, agendamentos do launchd e atalho
ferramentas/             sincronizar do zero-one, varredura de segredos, hook de pre-commit
requirements.txt         ambiente enxuto (o openvoice_gpu2 do Windows tem torch e muito mais)
```

### De onde vem o código

O Lumio continua sendo desenvolvido no Windows, em `zero-one/web/artifacts/instaos` e
`zero-one/skills/carousel-dra`. Este repositório recebe uma cópia **só dos arquivos de código
de uma lista fechada** (`ferramentas/sincronizar_do_zero_one.py`). Dados, vídeos, backups,
logs, perfis do Chrome e segredos nunca entram, mesmo que apareça um arquivo novo.

```
python ferramentas/sincronizar_do_zero_one.py --conferir   # o que mudaria
python ferramentas/sincronizar_do_zero_one.py              # copia
python ferramentas/varrer_segredos.py                      # roda sozinho no pre-commit
git add -A && git commit
```

Código novo no zero-one que não esteja nem na lista nem na lista de "fora de propósito" aparece
como `AVISO`: alguém decide se entra.

### O que fica fora do git (e por quê)

| Arquivo | O que é | No Mac |
|---|---|---|
| `instaos/dono/` | quem é o dono: `dono.json` (nome, @, profissão, concorrentes), `fotos/` dos carrosséis e `textos/` (blocos de prompt escritos para este dono, palavra por palavra) | preenchido em Configurações > Dono deste Lumio; fotos e textos são copiados para a pasta |
| `instaos/lumio_settings.json` | chave do Gemini, contexto do dono | criado do `.example`; a chave é colada em Configurações |
| `instaos/ia_config.json` | motor e modelo do Claude | criado do `.example` |
| `instaos/.service_token`, `.admin_senha` | token dos scripts, senha do admin | o servidor gera na 1ª vez |
| `instaos/saved_users.json` | perfis acompanhados | criado do `.example` |
| `instaos/ig_scrape_out/` | banco `lumio.sqlite3`, vídeos, semanas (3,1 GB no Windows) | começa vazio |
| `instaos/chrome_profile_instagram/` | login do Instagram (cookies) | ela faz o login pelo Lumio |
| `~/.cli-proxy-api/` | login da conta Claude (OAuth) | ela faz o login pelo Lumio |
| `tools/cliproxy/config.yaml`, binário | conector do Claude | instalador baixa a v8.1.18 e confere o sha256 |

### Instalar no Mac (o que o `mac/Instalar Lumio.command` faz)

1. Homebrew → `python@3.12`, `ffmpeg`, Google Chrome (se faltar).
2. Copia o código para `~/Lumio` com `rsync`, sem tocar em dados nem em configurações.
   Para **atualizar**, mande uma versão nova da pasta e rode o mesmo instalador.
3. `.venv` com o `requirements.txt`.
4. CLIProxyAPI v8.1.18 para `darwin_aarch64` (Apple Silicon) ou `darwin_amd64` (Intel),
   conferido contra o sha256 do release oficial. Escuta só em `127.0.0.1:8317`.
5. LaunchAgents em `~/Library/LaunchAgents/`:
   - `com.lumio.servidor`: sobe o Lumio no login e religa se cair (`LUMIO_HOST=127.0.0.1`:
     no Mac dela o Lumio, que não tem login, só abre no próprio computador).
   - `com.lumio.rotina`: `rotina_diaria.py` às 05:30, dentro do `caffeinate`. Se o Mac
     estiver dormindo, o launchd roda quando ele acordar.
   - Opcional (pergunta): `sudo pmset repeat wakeorpoweron MTWRFSU 05:25:00`.
6. `Lumio.app` na Mesa (AppleScript via `osacompile`): liga o servidor se precisar e abre o navegador.

Logs no Mac: `~/Library/Logs/Lumio/servidor.log`, `~/Library/Logs/Lumio/rotina.log` e
`~/Lumio/instaos/scheduled_tasks/logs/`.

Para levar a pasta ao Mac sem git: `git archive --format=zip -o Lumio.zip HEAD` e copiar o zip.

### Atualizações (`instaos/atualizacao.py`)

Cada versão é um commit no ramo `main` deste repositório (público) no GitHub. O Lumio instalado:

- guarda a versão que está rodando em `instaos/.versao_instalada` (o instalador escreve, se a
  pasta de origem for um clone do git; a atualização reescreve);
- confere a versão nova no máximo a cada 12 h (ou em **Procurar agora**) pela API do GitHub,
  sem login (repositório público). Se um dia o repositório for privado, cola-se um **código de
  atualização** (token *fine-grained*, só leitura de *Contents*, só deste repositório) em
  Configurações; ele fica em `instaos/atualizacao_config.json` (fora do git) e nunca aparece na tela;
- mostra os títulos dos commits desde a versão instalada (por isso o título do commit é escrito
  para quem usa o Lumio ler);
- em **Atualizar agora**: baixa o `.tar.gz` da versão, recusa caminho estranho ou link, compila
  todo `.py` e instala o `requirements.txt` novo ANTES de trocar qualquer arquivo. Depois troca
  só o código (dados, logins, chaves e configurações locais nunca são tocados), guarda o que
  trocou em `.atualizacao_anterior/` e encerra o processo. O launchd (`KeepAlive`) liga o servidor
  de novo já com o código novo.

O que a atualização NÃO faz: reinstalar os agendamentos do launchd (`mac/*.plist`) nem o
CLIProxyAPI. Mudou um desses? Rode o instalador de novo.

No Windows de desenvolvimento (pasta `zero-one`) a atualização fica desligada.

**Publicar uma versão** (no Windows, depois de testar no zero-one):

```
python ferramentas/sincronizar_do_zero_one.py
python ferramentas/varrer_segredos.py
git add -A && git commit -m "Título que quem usa o Lumio vai ler no aviso"
git push
```

### Rotina diária (`instaos/scheduled_tasks/rotina_diaria.py`)

Roda só com Python e o próprio Lumio, sem o Claude Code. O que roda em cada dia está em
`scheduled_tasks/rotina.json` (modelo em `rotina.example.json`):

| Etapa | O que faz |
|---|---|
| `perfis` | números dos 3 perfis (leve, sem IA): o mesmo do `daily_atualizar_perfis.py` |
| `scraping_completo` | top reels + transcrição + gancho: o mesmo do `weekly_scraping_completo.py` |
| `semana_completa` | estratégia, vídeo grande, carrosséis, roteiros, análise e Pacote: o botão "Rodar semana completa" (`/api/weekly/run-full`), acompanhado pelo WebSocket |
| `auto_analise` | "O que está funcionando" do perfil dela (`pipeline.auto_analysis`), na pasta da semana que a `semana_completa` acabou de gerar |

```
python instaos/scheduled_tasks/rotina_diaria.py --mostrar   # o que roda hoje
python instaos/scheduled_tasks/rotina_diaria.py perfis      # roda uma etapa agora
```

Padrão: todo dia `perfis`; no domingo também `scraping_completo`, `semana_completa` e `auto_analise`.

Se o `scraping_completo` falhar, a `semana_completa` não roda (seria com dados velhos).

### Variáveis de ambiente (todas opcionais)

| Variável | Padrão |
|---|---|
| `LUMIO_HOST` / `LUMIO_PORT` | `0.0.0.0` / `8100` (o Mac usa `127.0.0.1`) |
| `GEMINI_API_KEY` | `geminiKey` de `lumio_settings.json` |
| `LUMIO_SKILL_CARROSSEL` | `../skills/carousel-dra` ou `zero-one/skills/carousel-dra` |
| `LUMIO_CLIPROXY_DIR` | `../tools/cliproxy` ou `zero-one/tools/cliproxy` |
| `LUMIO_WHISPER_PY` | Windows: `~/anaconda3/envs/vtrans_clean/python.exe`; Mac: o Python do Lumio |
| `LUMIO_PYTHON` | o Python que está rodando |
| `LUMIO_ADMIN_SENHA` | `.admin_senha` (gerada na 1ª vez) |

### Desligar no Mac

```
launchctl bootout gui/$(id -u)/com.lumio.rotina
launchctl bootout gui/$(id -u)/com.lumio.servidor
rm ~/Library/LaunchAgents/com.lumio.*.plist
sudo pmset repeat cancel
```
