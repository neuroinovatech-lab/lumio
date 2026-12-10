# Lumio — identidade visual

Vale para o app (`index.html`) e para TODO documento entregue ao dono do Lumio
(Pacote Cliente, Análise de Concorrência, Dashboard de Reels, Auto-Análise).

Fonte da identidade: carrosséis reais de Instagram (serifa pesada vinho + mostarda), templates
de carrossel (creme #F5E6C8, marrom #64381F, dourado #CD7F13) e um site editorial (papel, tinta,
tijolo, faixa arco-íris).

## Cores (CSS custom properties)

```css
--papel:#EFE6CC;      /* fundo da página */
--papel-2:#F7F0DD;    /* cartões */
--papel-3:#E5D7B7;    /* trilhas de barra, áreas internas */
--tinta:#1B1B1B;      /* texto principal */
--tinta-2:rgba(27,27,27,.68);  /* texto secundário */
--tinta-3:rgba(27,27,27,.45);  /* rótulos, terciário (só ≥ 13px) */
--linha:rgba(27,27,27,.14);    /* bordas */
--linha-2:rgba(27,27,27,.24);  /* bordas de botão */
--vinho:#8E1F1F;      /* destaque principal = o dono / ação primária */
--ouro:#E0A017;       /* preenchimentos, barras, badges (NUNCA texto pequeno sobre papel) */
--ouro-escuro:#7A5600;/* texto sobre fundo ouro claro */
--tijolo:#C96024;     /* rótulos de seção (texto ≥ 12px bold), detalhes */
--salvia:#6E8B6B;     /* positivo / ok / crescimento */
--petroleo:#2E6B7A;   /* informação / secundário */
--erro:#B0442A;       /* negativo / queda */
--arco:linear-gradient(90deg,#E0A017,#F0BD47,#C96024,#B0442A,#6E8B6B,#2E6B7A); /* faixa anos 90: 4–5px no topo da barra lateral / rodapé de cartão escuro. Só decoração. */
```

Bloco escuro de destaque (1 por tela, no máximo): fundo `--tinta`, texto `#EFE6CC`,
número grande em `--ouro`, faixa `--arco` embaixo.

Cores dos 3 perfis em gráficos e rankings (sempre as mesmas):
- o dono → `--vinho` #8E1F1F
- o perfil de referência → `--petroleo` #2E6B7A
- o concorrente → `--tijolo` #C96024
(as cores de cada perfil ficam no `dono/dono.json`)

## Tipografia (Google Fonts)

```
https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600;9..144,800;9..144,900&family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;0,6..72,600;1,6..72,400&family=Courier+Prime:wght@400;700&display=swap
```
- **Fraunces** (800/900): títulos, números grandes, capas. Letter-spacing levemente negativo.
- **Newsreader** (400–600): texto corrido, botões, itens de menu. Base 17px, line-height 1.55.
- **Courier Prime** (400/700): rótulos em CAIXA ALTA com letter-spacing .16–.22em, datas, dados pequenos. É o toque "máquina de escrever / anos 90".

## Forma
- Raio: 14px cartões, 10px botões, 6px tags.
- Bordas finas `--linha`, sem sombra pesada (no máximo `0 1px 0 rgba(27,27,27,.04)`).
- Fundo com grão ESTÁTICO bem leve (SVG feTurbulence, opacidade ≤ .08). Nunca animado.
- Ícones: SVG line-art (estilo Lucide), stroke 1.7, `currentColor`. **NUNCA emoji colorido.**

## Regras sensoriais (calma visual: o produto é usado todo dia por quem cria conteúdo)
- Sem animação contínua, sem piscar, sem autoplay, sem carrossel automático, sem pop-up surpresa.
- Transições só quando o usuário age, ≤ 150ms, e desligadas em `prefers-reduced-motion`.
- Layout previsível: nada muda de lugar sozinho; mesma estrutura em toda tela/documento.
- Contraste de texto ≥ 4.5:1 sobre o papel. Ouro e tijolo NÃO são cor de texto pequeno.
- Rótulos explícitos (escrever "Baixar carrossel", não só um ícone).

## Voz
- Fala COM ela, em português com acentos: "Bom dia, <saudação do dono>", "Sua semana está pronta", "você".
- Sem jargão técnico na interface dela:
  scraping → "leitura do Instagram" · strategy → "ideias" · hook → "gancho" ·
  engagement/eng rate → "interação" · reach → "alcance" · views → "visualizações" ·
  job/pipeline → "preparo da semana".
- Profissão, como NUNCA chamar o dono e a assinatura: vêm do `dono/dono.json` (campos `profissao`,
  `nunca_chamar_de`, `frase_assinatura`). Nunca escrever isso fixo no código.
