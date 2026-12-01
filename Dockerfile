FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

# Všechny závislosti mají binární balíčky (wheels), kompilátor není potřeba.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Aplikace neběží pod rootem.
RUN useradd --system --uid 10001 --no-create-home api
COPY app ./app
COPY scripts ./scripts
USER api

EXPOSE 8000

# FORWARDED_ALLOW_IPS = adresa, ze které se připojuje reverzní proxy (viz
# .env.example a docker-compose.yml). V kontejneru to není 127.0.0.1, ale brána
# sítě Dockeru. Jinak API vidí místo klienta proxy a limity přihlášení jsou společné.
# --no-control-socket: gunicorn od verze 25.1 zakládá řídicí socket v domovské
# složce uživatele; uživatel api ji nemá (useradd --no-create-home) a socket
# nepotřebujeme.
CMD ["gunicorn", "-k", "uvicorn.workers.UvicornWorker", "app.main:app", \
     "-w", "2", "-b", "0.0.0.0:8000", "--timeout", "60", "--graceful-timeout", "30", \
     "--max-requests", "2000", "--max-requests-jitter", "200", "--no-control-socket"]
