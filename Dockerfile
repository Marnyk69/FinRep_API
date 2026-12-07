FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Non-root user.
RUN useradd --system --uid 10001 --no-create-home api
COPY app ./app
COPY scripts ./scripts
USER api

EXPOSE 8000

# --no-control-socket: the api user has no home directory.
CMD ["gunicorn", "-k", "uvicorn.workers.UvicornWorker", "app.main:app", \
     "-w", "2", "-b", "0.0.0.0:8000", "--timeout", "60", "--graceful-timeout", "30", \
     "--max-requests", "2000", "--max-requests-jitter", "200", "--no-control-socket"]
