# trailtropical-videos-tmp

Robô de publicação da Trail Tropical.

- `fila.json`: posts aprovados, enviados pelo Mac (`publicar.py enviar-nuvem`).
- `robo.py`: roda no GitHub Actions a cada 15 min (acordado pelo Worker do Cloudflare em `despertador/`) e publica no Instagram o que já chegou na hora.
- `estado.json`: o que já saiu (gravado pelo robô).

Cada vídeo fica numa release `post-ID` só até ser publicado. Depois a release é apagada.
