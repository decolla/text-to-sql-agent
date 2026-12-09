# syntax=docker/dockerfile:1

# ---------- build: instala o pacote num venv isolado ----------
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[api]"

# ---------- runtime: só o venv + perguntas de avaliação, usuário não-root ----------
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH"
RUN useradd --create-home --uid 10001 app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY --chown=app:app eval/questions.yaml ./eval/questions.yaml
RUN mkdir -p /app/eval/results && chown app:app /app/eval/results
USER app
ENTRYPOINT ["python", "-m", "sqlagent"]
CMD ["--help"]
