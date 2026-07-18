# Imagen de DESARROLLO del backend (con recarga automática).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app/backend

# Capa de dependencias, cacheada aparte del código.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-install-project

COPY backend/ ./
RUN uv sync --frozen

# No ejecutar como root (ver AGENTS.md).
RUN useradd --create-home --uid 1000 aifactory && chown -R aifactory /app
USER aifactory

ENV PATH="/app/backend/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--reload"]
