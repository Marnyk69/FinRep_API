FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY worker/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Worker neběží pod rootem.
RUN useradd --system --uid 10002 --no-create-home worker
COPY worker ./worker
USER worker

# Port se nepublikuje ven: worker má připojení vlastníka tabulek a volá ho
# jen API po vnitřní síti (viz docker-compose.yml).
EXPOSE 8001

CMD ["uvicorn", "worker.main:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
