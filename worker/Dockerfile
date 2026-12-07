FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY worker/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Non-root user.
RUN useradd --system --uid 10002 --no-create-home worker
COPY worker ./worker
USER worker

# Internal port, called by the API only.
EXPOSE 8001

CMD ["uvicorn", "worker.main:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
