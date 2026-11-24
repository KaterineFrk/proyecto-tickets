# ---------------------------------------------------------------- etapa runtime (API)
FROM python:3.13-slim AS runtime

# Sin .pyc y con logs sin buffer (se ven al instante en `docker compose logs`)
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencias primero: esta capa se cachea mientras requirements.txt y constraints.txt
# no cambien. constraints.txt fija también las dependencias transitivas.
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY scripts ./scripts
COPY app ./app

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# ------------------------------------------------------------------ etapa test (pytest)
# Agrega pytest y httpx sobre la imagen de la API. La etapa runtime no los lleva.
FROM runtime AS test

COPY requirements-dev.txt pytest.ini ./
RUN pip install --no-cache-dir -r requirements-dev.txt -c constraints.txt

COPY tests ./tests

CMD ["pytest"]
