# Scraper do Bufos Promo. Construído pelo docker-compose.yml da raiz (contexto = raiz).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY services/scraper/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/scraper/ .
COPY --chmod=755 docker/entrypoint.sh /entrypoint.sh

# Sem root: o scraper só precisa de rede e de ler o próprio código.
RUN useradd --system --uid 10001 bot
USER bot

ENTRYPOINT ["/entrypoint.sh"]
CMD ["python", "-m", "interfaces.agendador", "--persistencia", "postgres", "--eventos", "postgres"]
