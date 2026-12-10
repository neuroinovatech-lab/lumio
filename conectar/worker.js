// Lumio · "Conectar com o Instagram" (Cloudflare Worker)
//
// Faz o mesmo que o Windsor: a pessoa clica em Conectar no Lumio dela, entra no Instagram dela na
// tela da Meta e o token cai direto no Lumio dela (http://localhost:<porta>). A chave secreta do app
// da Meta fica só aqui, cifrada no Cloudflare (wrangler secret put META_APP_SECRET). O token passa por
// aqui só de passagem: não é gravado nem escrito em log.
//
//   GET /conectar?porta=8100&n=<nonce>  → manda para o login da Meta
//   GET /retorno?code=...&state=...      → troca o código pelo token e entrega ao Lumio local
//
// O endereço de retorno https://<este worker>/retorno precisa estar cadastrado no app da Meta
// (API do Instagram › Configuração da API com login unificado › URL de redirecionamento).

const GRAPH = "https://graph.facebook.com/v27.0";
const DIALOG = "https://www.facebook.com/v27.0/dialog/oauth";

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    try {
      if (url.pathname === "/conectar") return conectar(url, env);
      if (url.pathname === "/retorno") return await retorno(url, env);
      if (url.pathname === "/") return pagina("Lumio", "Este endereço só serve para conectar o Instagram ao Lumio. Use o botão dentro do Lumio.");
      return new Response("Não encontrado", { status: 404 });
    } catch (e) {
      return pagina("Não deu certo", "Algo falhou no caminho. Feche esta aba e tente de novo pelo Lumio.", 500);
    }
  },
};

function retornoUrl(url) {
  return `${url.origin}/retorno`;
}

function portaValida(p) {
  const n = Number(p);
  return Number.isInteger(n) && n >= 1024 && n <= 65535 ? n : null;
}

function nonceValido(n) {
  return typeof n === "string" && /^[A-Za-z0-9_-]{16,80}$/.test(n) ? n : null;
}

function conectar(url, env) {
  const porta = portaValida(url.searchParams.get("porta"));
  const n = nonceValido(url.searchParams.get("n"));
  if (!porta || !n) return pagina("Link incompleto", "Abra o Conectar pelo botão dentro do Lumio.", 400);
  const q = new URLSearchParams({
    client_id: env.META_APP_ID,
    config_id: env.META_CONFIG_ID,
    redirect_uri: retornoUrl(url),
    response_type: "code",
    override_default_response_type: "true",
    state: `${porta}.${n}`,
    prompt: "login",  // deixa escolher outra conta, se o navegador já estiver logado numa
  });
  return Response.redirect(`${DIALOG}?${q}`, 302);
}

async function retorno(url, env) {
  const [p, n] = (url.searchParams.get("state") || "").split(".");
  const porta = portaValida(p), nonce = nonceValido(n);
  if (!porta || !nonce) return pagina("Link incompleto", "Abra o Conectar pelo botão dentro do Lumio.", 400);
  const local = `http://localhost:${porta}`;

  const erro = url.searchParams.get("error_description") || url.searchParams.get("error");
  const code = url.searchParams.get("code");
  if (erro || !code) {
    return entregar(local, { n: nonce, erro: erro || "A Meta não devolveu o código de acesso." });
  }

  const t = await fetch(`${GRAPH}/oauth/access_token?` + new URLSearchParams({
    client_id: env.META_APP_ID,
    client_secret: env.META_APP_SECRET,
    redirect_uri: retornoUrl(url),
    code,
  }));
  const tj = await t.json().catch(() => ({}));
  if (!t.ok || !tj.access_token) {
    return entregar(local, { n: nonce, erro: (tj.error && tj.error.message) || "A Meta recusou o código." });
  }

  // Contas do Instagram que a pessoa liberou (o /me do login unificado é o usuário do sistema).
  let conta = "";
  try {
    const c = await fetch(`${GRAPH}/me/assigned_instagram_accounts?` + new URLSearchParams({
      fields: "id", access_token: tj.access_token,
    }));
    const cj = await c.json();
    conta = ((cj.data || [])[0] || {}).id || "";
  } catch (_) { /* o Lumio procura sozinho */ }

  return entregar(local, { n: nonce, token: tj.access_token, conta_id: conta });
}

// Entrega ao Lumio local por um formulário POST: o token não fica no endereço nem no histórico.
function entregar(local, campos) {
  const inputs = Object.entries(campos)
    .map(([k, v]) => `<input type="hidden" name="${esc(k)}" value="${esc(v)}">`).join("");
  const html = `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer"><meta name="robots" content="noindex">
<title>Lumio · conectando…</title>${estilo()}</head><body><main>
<h1>Voltando para o Lumio…</h1><p>Se nada acontecer em alguns segundos, clique no botão.</p>
<form id="f" method="POST" action="${esc(local)}/api/oficial/retorno">${inputs}
<button type="submit">Voltar para o Lumio</button></form></main>
<script>document.getElementById("f").submit()</script></body></html>`;
  return new Response(html, { headers: cabecalhos() });
}

function pagina(titulo, texto, status = 200) {
  const html = `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="robots" content="noindex">
<title>${esc(titulo)}</title>${estilo()}</head><body><main><h1>${esc(titulo)}</h1><p>${esc(texto)}</p></main></body></html>`;
  return new Response(html, { status, headers: cabecalhos() });
}

function cabecalhos() {
  return {
    "content-type": "text/html; charset=utf-8",
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
  };
}

function estilo() {
  return `<style>body{margin:0;background:#F5EFE3;color:#2B2118;font:17px/1.5 Georgia,serif}
main{max-width:520px;margin:18vh auto;padding:0 24px}h1{color:#8E1F1F;font-size:1.6rem}
button{background:#8E1F1F;color:#fff;border:0;border-radius:6px;padding:10px 18px;font:inherit;cursor:pointer}</style>`;
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
