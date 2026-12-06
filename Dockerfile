FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

COPY pyproject.toml ./
COPY app ./app
RUN pip install .
# VirtualBox can expose a CPU without the instructions required by standard Polars.
RUN pip install "polars[rtcompat]"

COPY alembic.ini ./
COPY alembic ./alembic
# Веб-интерфейс: статические файлы, раздаются тем же процессом с того же origin
COPY frontend ./frontend
ENV FRONTEND_DIR=/srv/frontend

# Приложение не работает от root
RUN useradd --create-home --uid 10001 appuser \
    && chmod -R a+rX /srv
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health')"

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
