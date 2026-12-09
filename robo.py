#!/usr/bin/env python3
"""
Robô de publicação da Trail Tropical: roda no GitHub Actions a cada 15 min.

Lê fila.json (montada pelo Mac com `publicar.py enviar-nuvem`) e publica no Instagram
o que já chegou na hora, baixando o vídeo da release do GitHub. Depois apaga a release
e grava o resultado em estado.json (o workflow faz o commit).

O Facebook normalmente já foi agendado direto na Meta pelo Mac (fb_agendado=true).
Se não foi, o robô publica no Facebook também, na hora.

Variáveis: META_TOKEN (secret), IG_USER_ID, FB_PAGE_ID, GRAPH_VERSION, GITHUB_REPOSITORY, GH_TOKEN.
Só biblioteca padrão + o comando gh (já vem no runner do GitHub).
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

PASTA = os.path.dirname(os.path.abspath(__file__))
ARQ_FILA = os.path.join(PASTA, "fila.json")
ARQ_ESTADO = os.path.join(PASTA, "estado.json")
TENTATIVAS_MAX = 3
MAX_ATRASO = timedelta(hours=6)
ADIANTAR = timedelta(minutes=5)      # pode sair até 5 min antes (o agendador do GitHub costuma atrasar)


def log(msg):
    print("[%s] %s" % (datetime.now(timezone.utc).strftime("%H:%M:%S UTC"), msg), flush=True)


def ler(caminho, padrao):
    if not os.path.exists(caminho):
        return padrao
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def salvar(caminho, dados):
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
        f.write("\n")


def commit(msg):
    """Grava o estado no repositório na hora (se o job cair depois, o post não sai de novo)."""
    if os.environ.get("ROBO_SEM_COMMIT"):
        return
    subprocess.run(["git", "add", "estado.json"], cwd=PASTA, check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=PASTA).returncode == 0:
        return
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=PASTA, check=True)
    for _ in range(3):
        if subprocess.run(["git", "pull", "-q", "--rebase"], cwd=PASTA).returncode == 0 and \
           subprocess.run(["git", "push", "-q"], cwd=PASTA).returncode == 0:
            return
        time.sleep(5)
    log("AVISO: não consegui gravar o estado no repositório")


class ErroMeta(Exception):
    pass


class Meta:
    def __init__(self):
        self.token = os.environ["META_TOKEN"]
        self.versao = os.environ.get("GRAPH_VERSION", "v27.0")
        self.ig_id = os.environ["IG_USER_ID"]
        self.page_id = os.environ.get("FB_PAGE_ID", "")

    def graph(self, caminho, metodo="GET", **params):
        url = "https://graph.facebook.com/%s/%s" % (self.versao, caminho)
        params = {k: (json.dumps(v) if isinstance(v, (dict, list)) else str(v))
                  for k, v in params.items() if v is not None}
        corpo = None
        if metodo == "GET":
            if params:
                url += "?" + urllib.parse.urlencode(params)
        else:
            corpo = urllib.parse.urlencode(params).encode()
        req = urllib.request.Request(url, data=corpo, method=metodo,
                                     headers={"Authorization": "OAuth " + self.token})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            try:
                err = json.loads(txt).get("error", {})
                msg = "%s (código %s)" % (err.get("message", txt), err.get("code"))
            except ValueError:
                msg = txt[:300]
            raise ErroMeta("HTTP %s: %s" % (e.code, msg))

    def instagram(self, post):
        params = {"media_type": "REELS", "caption": post["legenda"], "share_to_feed": "true",
                  "video_url": post["video_url"]}
        if post["instagram"] == "trial":
            params["trial_params"] = {"graduation_strategy": post.get("graduacao", "MANUAL")}
        if post.get("capa_ms") is not None:
            params["thumb_offset"] = int(post["capa_ms"])
        cid = self.graph("%s/media" % self.ig_id, "POST", **params)["id"]
        log("  contêiner %s criado, aguardando o Instagram processar..." % cid)
        inicio = time.time()
        while True:
            st = self.graph(cid, fields="status_code,status")
            if st.get("status_code") == "FINISHED":
                break
            if st.get("status_code") in ("ERROR", "EXPIRED"):
                raise ErroMeta("Instagram recusou o vídeo: %s" % st.get("status"))
            if time.time() - inicio > 20 * 60:
                raise ErroMeta("Instagram demorou mais de 20 min processando (contêiner %s)" % cid)
            time.sleep(15)
        inicio_pub = datetime.now(timezone.utc)
        try:
            mid = self.graph("%s/media_publish" % self.ig_id, "POST", creation_id=cid)["id"]
        except ErroMeta as e:
            # 09/12/2026: o media_publish devolveu HTTP 500 mas o reel SAIU, e a nova tentativa duplicou o post.
            # Antes de dar como erro, espera um pouco e confere no perfil se ele apareceu.
            log("  media_publish deu erro (%s); conferindo se o reel saiu mesmo assim..." % e)
            for _ in range(4):
                time.sleep(20)
                achado = self.ja_publicado(post, inicio_pub - timedelta(minutes=2))
                if achado:
                    log("  o reel saiu apesar do erro")
                    return achado
            raise
        try:
            link = self.graph(mid, fields="permalink").get("permalink")
        except ErroMeta:
            link = None
        return {"id": mid, "link": link}

    def ja_publicado(self, post, desde):
        """Procura no perfil um reel com a mesma legenda publicado depois de `desde` (evita post duplicado)."""
        def norm(t):
            return " ".join((t or "").split())[:200]
        alvo = norm(post["legenda"])
        try:
            midias = self.graph("%s/media" % self.ig_id, fields="id,timestamp,permalink,caption", limit=15).get("data", [])
        except ErroMeta as e:
            log("  não consegui conferir o perfil: %s" % e)
            raise
        for m in midias:
            quando = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
            if quando >= desde and norm(m.get("caption")) == alvo:
                return {"id": m["id"], "link": m.get("permalink")}
        return None

    def facebook(self, post):
        r = self.graph("%s/videos" % self.page_id, "POST", file_url=post["video_url"],
                       description=post.get("legenda_facebook") or post["legenda"])
        return {"id": r.get("id"), "tipo": "video"}


def apagar_release(tag):
    r = subprocess.run(["gh", "release", "delete", tag, "--yes", "--cleanup-tag",
                        "--repo", os.environ["GITHUB_REPOSITORY"]], capture_output=True, text=True)
    if r.returncode != 0:
        log("  aviso: não consegui apagar a release %s: %s" % (tag, r.stderr.strip()[:200]))
        return False
    log("  release %s apagada" % tag)
    return True


def destinos(post):
    d = []
    if post.get("instagram") in ("reel", "trial"):
        d.append("instagram")
    if post.get("facebook") and not post.get("fb_agendado"):
        d.append("facebook")
    return d


def main():
    simular = "--simular" in sys.argv
    if simular:
        # só leitura: confere se o token funciona a partir do GitHub (não publica nada)
        meta = Meta()
        ig = meta.graph(meta.ig_id, fields="username")
        pg = meta.graph(meta.page_id, fields="name")
        log("token ok: @%s / página %s" % (ig.get("username"), pg.get("name")))
    fila = ler(ARQ_FILA, {"posts": []})
    estado = ler(ARQ_ESTADO, {})
    agora = datetime.now(timezone.utc)
    meta = None
    falhas = 0
    for post in fila.get("posts", []):
        quando = datetime.fromisoformat(post["quando"])
        if agora < quando - ADIANTAR:
            continue
        reg = estado.setdefault(post["id"], {})
        pend = [d for d in destinos(post) if not reg.get(d, {}).get("ok")]
        if not pend:
            if not reg.get("release_apagada") and post.get("tag") and not simular:
                reg["release_apagada"] = apagar_release(post["tag"])
                salvar(ARQ_ESTADO, estado)
                commit("release apagada: %s" % post["id"])
            continue
        if agora - quando > MAX_ATRASO:
            if simular:
                log("[simulação] %s: passou de 6 h do horário, não publicaria" % post["id"])
            elif not reg.get("atrasado"):
                reg["atrasado"] = True
                log("%s: passou de 6 h do horário, NÃO publiquei" % post["id"])
                salvar(ARQ_ESTADO, estado)
                commit("atrasado: %s" % post["id"])
                falhas += 1
            continue
        for destino in pend:
            r = reg.setdefault(destino, {})
            if r.get("tentativas", 0) >= TENTATIVAS_MAX:
                continue
            if simular:
                log("[simulação] %s → %s às %s" % (post["id"], destino, post["quando"]))
                continue
            meta = meta or Meta()
            if destino == "instagram" and r.get("tentativas", 0) > 0:
                # nova tentativa: antes confere se a anterior não publicou mesmo tendo dado erro
                try:
                    achado = meta.ja_publicado(post, quando - ADIANTAR)
                except ErroMeta:
                    falhas += 1
                    continue
                if achado:
                    r.update(ok=True, resultado=achado, publicado_em=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                             obs="já estava no perfil; a tentativa anterior deu erro mas publicou")
                    r.pop("erro", None)
                    log("%s → instagram: já estava publicado (%s), não repito" % (post["id"], achado["link"]))
                    salvar(ARQ_ESTADO, estado)
                    commit("%s instagram: ok (já estava no perfil)" % post["id"])
                    continue
            r["tentativas"] = r.get("tentativas", 0) + 1
            log("%s → %s (tentativa %d)" % (post["id"], destino, r["tentativas"]))
            try:
                res = meta.instagram(post) if destino == "instagram" else meta.facebook(post)
                r.update(ok=True, resultado=res, publicado_em=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                r.pop("erro", None)
                log("  ✓ publicado: %s" % res)
            except Exception as e:
                r["erro"] = str(e)[:500]
                log("  ✗ erro: %s" % e)
                falhas += 1
            salvar(ARQ_ESTADO, estado)
            commit("%s %s: %s" % (post["id"], destino, "ok" if r.get("ok") else "erro"))
        if all(reg.get(d, {}).get("ok") for d in destinos(post)) and post.get("tag") and not simular:
            reg["release_apagada"] = apagar_release(post["tag"])
            salvar(ARQ_ESTADO, estado)
            commit("release apagada: %s" % post["id"])
    # falha faz o job ficar vermelho: o GitHub manda e-mail para a conta trailtropical
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
