// Despertador do robô de publicação da Trail Tropical (Cloudflare Workers, plano grátis).
// A cada 15 min (gatilho "*/15 * * * *"), manda o GitHub rodar o workflow "publicar".
// Segredo necessário no Worker: GH_TOKEN (token fine-grained só deste repositório, Actions: read and write).

const REPO = "trailtropical/trailtropical-videos-tmp";
const WORKFLOW = "publicar.yml";

async function acordar(env) {
  const r = await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`, {
    method: "POST",
    headers: {
      "Authorization": `Bearer ${env.GH_TOKEN}`,
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "despertador-trailtropical",
    },
    body: JSON.stringify({ ref: "main" }),
  });
  if (r.status !== 204) {
    throw new Error(`GitHub respondeu ${r.status}: ${(await r.text()).slice(0, 300)}`);
  }
  return "robô acordado";
}

export default {
  async scheduled(evento, env, ctx) {
    ctx.waitUntil(acordar(env).then(console.log));
  },
  // abrir o endereço do Worker no navegador só mostra que ele está no ar (não aciona nada)
  async fetch() {
    return new Response("despertador do robô: no ar\n");
  },
};
