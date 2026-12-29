FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMS_ENABLE_SAMPLE=0

WORKDIR /app

COPY requirements.txt requirements-docker.txt ./
RUN pip install --no-cache-dir -r requirements-docker.txt \
    && groupadd --gid 10001 tms \
    && useradd --uid 10001 --gid tms --no-create-home --home-dir /app --shell /usr/sbin/nologin tms \
    && mkdir -p /app/instance \
    && chown tms:tms /app/instance

COPY --chown=tms:tms *.py ./
COPY --chown=tms:tms static/ ./static/
COPY --chown=tms:tms templates/ ./templates/
COPY --chown=tms:tms VERSION CHANGELOG.md ./

USER tms
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/', timeout=3).close()"]

# Keep one worker: RobotFeed / StorageFeed share their cache within one process.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--worker-class", "gthread", "--threads", "8", "--timeout", "120", "--graceful-timeout", "120", "--access-logfile", "-", "--error-logfile", "-", "app:create_app()"]
