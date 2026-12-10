FROM python:3.12-slim

WORKDIR /app
COPY mcp/bridgebell_mcp.py /app/mcp/bridgebell_mcp.py

RUN useradd --create-home --shell /usr/sbin/nologin bridgebell \
    && chmod +x /app/mcp/bridgebell_mcp.py

USER bridgebell
ENV PYTHONUNBUFFERED=1

ENTRYPOINT ["python3", "/app/mcp/bridgebell_mcp.py"]
