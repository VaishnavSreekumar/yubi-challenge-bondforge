# syntax=docker/dockerfile:1

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.12@sha256:9a080616fc96583cc7014041433121eec66b0e00d255a25b4d9ba81397716fbb /uv /uvx /bin/

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src

RUN uv sync --frozen --no-dev --no-editable && \
    chmod -R a+rX /app/.venv


FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

ARG GIT_SHA=unknown

RUN groupadd --system bondforge && \
    useradd --system --gid bondforge --home-dir /app --shell /sbin/nologin bondforge

WORKDIR /app

COPY --from=builder --chown=bondforge:bondforge /app/.venv /app/.venv
COPY --chown=bondforge:bondforge data ./data
COPY --chown=bondforge:bondforge evidence ./evidence

RUN chmod -R a+rX /app/data /app/evidence && \
    install -d -m 0755 -o bondforge -g bondforge /app/artifacts

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BONDFORGE_GIT_SHA=${GIT_SHA}

USER bondforge

ENTRYPOINT ["bondforge"]
