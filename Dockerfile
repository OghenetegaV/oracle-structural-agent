# Oracle — the hosted web version (python -m oracle.studio.web_main)
# Build:  docker build -t oracle-agent .
# Run:    docker run -p 8000:8000 -e ANTHROPIC_API_KEY=... -e ORACLE_ACCESS_CODE=... -v oracle-data:/data oracle-agent
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    ORACLE_WORK_DIR=/data/workspaces \
    ORACLE_ANALYSIS=auto \
    MPLBACKEND=Agg

WORKDIR /app
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt

COPY oracle ./oracle
COPY samples ./samples

RUN useradd --create-home oracle && mkdir -p /data && chown -R oracle /data /app
USER oracle

EXPOSE 8000
CMD ["python", "-m", "oracle.studio.web_main"]
