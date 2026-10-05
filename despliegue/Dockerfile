# La web de la demo (diseño 2026-10-01-demo-web §7). Ni datos ni modelo dentro:
# la base es el servicio `db` y el modelo, el Ollama del Mac.
FROM ghcr.io/astral-sh/uv:0.11-python3.12-trixie-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
COPY src ./src
RUN uv sync --frozen --extra web
EXPOSE 8000
CMD ["uv", "run", "--no-sync", "python", "-m", "boe_agent.comandos.web", "--host", "0.0.0.0"]
