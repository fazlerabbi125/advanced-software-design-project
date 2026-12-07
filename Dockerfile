# One image definition for every microservice. Build with:
#   docker build --build-arg SERVICE=identity -t bfs-identity .
# The service's uv project installs the shared package from ../../shared, so both are copied
# at the same relative paths as in the repository.
FROM ghcr.io/astral-sh/uv:0.9.26 AS uv

FROM python:3.13.11-slim-bookworm

ARG SERVICE
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY --from=uv /uv /uvx /bin/
WORKDIR /src/services/${SERVICE}

# Dependencies first, so code changes do not reinstall them.
COPY shared /src/shared
COPY services/${SERVICE}/pyproject.toml services/${SERVICE}/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY services/${SERVICE} ./
RUN uv sync --frozen --no-dev \
    && groupadd --system app && useradd --system --gid app --create-home app \
    && mkdir -p /app/uploads && chown -R app:app /src /app

ENV PATH="/src/services/${SERVICE}/.venv/bin:$PATH"
USER app
EXPOSE 8000

# Each service owns its database schema and applies its own migrations on start-up.
CMD ["sh", "-c", "alembic upgrade head && fastapi run app/main.py --host 0.0.0.0 --port 8000"]
