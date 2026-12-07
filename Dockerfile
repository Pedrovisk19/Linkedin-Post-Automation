FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY prompts ./prompts
COPY data ./data

# O .env NÃO vai na imagem: monte como volume (compose) ou use env vars
# da plataforma. O banco (data/linkedin.db) e o histórico ficam no volume.
CMD ["python", "-m", "app.main", "schedule"]
