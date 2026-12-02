# API comercial (rtc-api) com os seis agentes e o servidor MCP. Contexto: mcp-server/.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src src
RUN pip install ".[api]" && useradd --system --uid 10001 --home-dir /app rtc
COPY deploy/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh
ENV RTC_API_BANCO=/data/rtc-api.db
EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
