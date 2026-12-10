# Instalar o Lumio com o Claude Code (Mac)

Este guia é para o **Claude Code** que está rodando no Mac de quem vai usar o Lumio.
A pessoa pediu para você instalar. Siga os passos na ordem e fale com ela em português
simples, com acentos, sem termos técnicos.

## Regras (valem do começo ao fim)

- **Senhas, códigos e chaves são da pessoa.** Nunca peça, nunca digite e nunca
  guarde a senha do Mac, o login do Instagram, o login do Claude nem a chave do Gemini.
  Se a pessoa colar uma chave ou senha no chat, peça que ela cole direto na tela do
  Lumio e não repita o valor.
- **Nada de `sudo`.** O que precisa da senha do Mac, a própria pessoa roda no app
  **Terminal** (fora do Claude). Você dá o comando pronto e espera ela dizer "pronto".
- **Não instale Xcode, git nem Python por fora.** O instalador cuida do que precisa.
  Neste guia, use só `curl`, `tar` e `bash`, que todo Mac já tem.
- Instalar de novo por cima **não apaga nada**: os dados, os logins e as configurações
  ficam como estão.

## Passo 1: conferir o Mac

```bash
sw_vers -productVersion; uname -m
ls /opt/homebrew/bin/brew /usr/local/bin/brew 2>/dev/null
ls -d ~/Lumio 2>/dev/null && curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8100/
```

- Se não for Mac (`sw_vers` não existe), pare e diga que este instalador é só para Mac.
- Se `~/Lumio` já existe e a porta 8100 responde 200, **o Lumio já está instalado**.
  Pergunte se a pessoa quer reinstalar. Para receber versão nova não precisa: o próprio
  Lumio mostra um aviso verde.

## Passo 2: Homebrew (só se o `ls` acima não achou o `brew`)

O Homebrew pede a senha do Mac, então quem roda é a pessoa. Diga:

> Preciso que você instale uma ferramenta chamada Homebrew. Abra o app **Terminal**
> (Cmd + Espaço, digite Terminal, Enter), cole a linha abaixo e aperte Enter. Ele vai
> pedir a senha do Mac, a de ligar o computador. Ao digitar, nada aparece na tela: é
> normal. Pode levar uns 10 minutos. No fim, me diga "pronto".
>
> `/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"`

Quando ela disser "pronto", confira de novo com o `ls` do Passo 1.

## Passo 3: baixar e instalar

Baixe a versão exata que está no GitHub agora e rode o instalador sem perguntas. Leva de
5 a 20 minutos: rode em segundo plano ou com tempo limite de 25 minutos.

```bash
SHA="$(curl -fsSL -H 'Accept: application/vnd.github.sha' https://api.github.com/repos/neuroinovatech-lab/lumio/commits/main)"
echo "$SHA" | grep -Eq '^[0-9a-f]{40}$' || echo "não consegui ler a versão"
D="$HOME/Downloads/lumio-instalar"; rm -rf "$D"; mkdir -p "$D"
curl -fsSL "https://github.com/neuroinovatech-lab/lumio/archive/$SHA.tar.gz" | tar xz -C "$D"
TERM=dumb LUMIO_SEM_PERGUNTAS=1 LUMIO_VERSAO="$SHA" bash "$D"/lumio-*/mac/"Instalar Lumio.command" < /dev/null
```

Leia o fim da saída:

| Linha | O que fazer |
|---|---|
| `LUMIO_INSTALADO_OK` | Deu certo. Vá para o Passo 4. |
| `LUMIO_FALHA: PRECISA_HOMEBREW` | Volte ao Passo 2. |
| `LUMIO_FALHA: ...` | Mostre a mensagem à pessoa e consulte **Se der errado**, no fim. |
| `LUMIO_DESPERTAR_PENDENTE` | Não é erro. Fica para o Passo 7. |

Confira:

```bash
curl -s http://localhost:8100/api/dono; echo
launchctl list | grep com.lumio
```

Os dois `com.lumio.servidor` e `com.lumio.rotina` têm que aparecer.

## Passo 4: quem é o dono deste Lumio

O Lumio usa estas respostas em tudo o que escreve. Pergunte uma coisa de cada vez,
em conversa:

1. **@ do Instagram** dela(e), sem o @. Obrigatório.
2. **Nome** como aparece no perfil (ex.: "Dra. Maria Souza", "João Lima").
3. **Como quer ser chamada(o)** nas telas (ex.: "Maria", "Dr. João").
4. **Feminino ou masculino**, para os textos ("dela"/"dele"): `f` ou `m`.
5. **Profissão**, numa frase (ex.: "dermatologista").
6. **Algo que NUNCA podem dizer** que a pessoa é (ex.: "esteticista"). Pode ficar vazio.
7. **Assunto do perfil** (ex.: "cuidados com a pele").
8. **Para quem fala**: o público (ex.: "mulheres de 25 a 45 anos").
9. **O que oferece** (ex.: "consulta dermatológica").
10. **Registro profissional** para o rodapé dos carrosséis (ex.: "CRM-SP 12345"). Pode ficar vazio.
11. **De 1 a 3 perfis para acompanhar**: o @ de cada um, o nome, o que fazem, e se é
    `referência` (quem se quer imitar) ou `concorrente`.

Grave pela API (o arquivo fica só neste Mac):

```bash
cat > /tmp/lumio_dono.json <<'JSON'
{
  "arroba": "usuario", "nome": "Nome", "chamada": "Como chamar", "genero": "f",
  "profissao": "...", "nunca_chamar_de": "", "nicho": "...", "publico": "...",
  "servico": "...", "registro": "",
  "concorrentes": [
    {"user": "perfil1", "nome": "Nome", "desc": "o que faz", "papel": "referência"},
    {"user": "perfil2", "nome": "Nome", "desc": "o que faz", "papel": "concorrente"}
  ]
}
JSON
curl -s -X POST -H 'Content-Type: application/json' --data-binary @/tmp/lumio_dono.json http://localhost:8100/api/dono; echo
rm -f /tmp/lumio_dono.json
```

A resposta tem que trazer `"ok": true`. Depois ela pode mudar tudo em
**Configurações › Dono deste Lumio**.

## Passo 5: o que só a pessoa pode fazer

Abra o Lumio com `open http://localhost:8100` e guie a pessoa por estas quatro coisas,
uma de cada vez. Você não clica nem digita nada nelas.

1. **Conta Claude:** em **Configurações › Inteligência**, clicar em **Conectar conta Claude**
   e entrar com a conta Claude dela(e) no navegador que abrir. Precisa ser Pro ou Max: é com
   essa assinatura que o Lumio escreve. Confira depois com
   `curl -s http://localhost:8100/api/ia/status`: deve vir `"conectado": true`.
2. **Chave do Gemini** (analisa os vídeos e serve de reserva se o Claude falhar): é de graça
   em https://aistudio.google.com, em **Get API key**. A pessoa cola a chave em
   **Configurações › Chaves de API**, no campo **Gemini API Key**. Grava sozinho: aparece
   "✓ Salvo" ao lado do título.
3. **Instagram:** em **Scraping**, clicar em **Login (salvar cookies)**. Na janela do Chrome
   que abrir, entrar no Instagram e fechar a janela depois. De preferência com uma conta
   secundária: é ela que visita os perfis acompanhados.
4. **Números oficiais do Instagram** (alcance, quem não segue, tempo assistido, quantos pulam
   o reel): em **Configurações › Instagram oficial**, clicar em **Conectar com o Instagram**.
   Na tela da Meta, entrar no Instagram **da própria conta** (a principal, não a secundária),
   escolher ou criar o portfólio empresarial, marcar a conta e clicar em **Continue**. Volta
   sozinho para o Lumio, já ligado. Só funciona se a conta for profissional (Criador ou
   Empresa) e se a pessoa tiver aceitado o convite de testador do app Lumio. Se a Meta
   disser que o app não está disponível, é isso que falta: avise quem passou o Lumio.
   Confira com `curl -s http://localhost:8100/api/oficial/status`: deve vir `"conectado": true`.

## Passo 6: primeira coleta

Com o Instagram conectado, a pessoa pode clicar em **Iniciar Scraping** na tela **Scraping** para
ver os primeiros números hoje. Se não clicar, o Lumio coleta sozinho todo dia às 05:30.
No domingo, ele também monta a semana em **Semana atual**.

## Passo 7: acordar o Mac às 05:25 (opcional)

A rotina das 05:30 só roda com o Mac acordado. Se a pessoa quiser, ela roda no app
**Terminal** (pede a senha do Mac):

```
sudo pmset repeat wakeorpoweron MTWRFSU 05:25:00
```

E deixa o Mac na tomada.

## Passo 8: arrumar e avisar

```bash
rm -rf "$HOME/Downloads/lumio-instalar"
```

Diga à pessoa, em poucas linhas:

- **Para abrir:** o ícone **Lumio** na Mesa, ou http://localhost:8100.
- **Sozinho:** ele liga quando o Mac liga e coleta os números às 05:30.
- **Atualizações:** quando sair versão nova, aparece um aviso verde no topo. É só
  clicar em **Atualizar agora**.

## Se der errado

- **Log do servidor:** `tail -50 ~/Library/Logs/Lumio/servidor.log`
- **Log da rotina:** `tail -50 ~/Library/Logs/Lumio/rotina.log`
- **Rodar o instalador de novo** (Passo 3) resolve a maioria dos problemas e não apaga dados.
- **Porta 8100 ocupada por outro programa:** instale com `LUMIO_PORT=8110` antes do `bash`
  e use http://localhost:8110.
- **Não mexa no código do Lumio** para "consertar". Ele é atualizado pelo GitHub, e uma
  mudança local se perde na próxima atualização. Mostre o erro à pessoa e sugira que ela
  avise quem passou o Lumio.
