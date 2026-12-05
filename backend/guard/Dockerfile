FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app/guard

ENV PYTHONPATH=/app
ENV GUARD_HOST=0.0.0.0
ENV GUARD_PORT=8004
ENV GUARD_DB_PATH=/app/guard/audit_guard.db
ENV GUARD_KEYS_DIR=/app/guard/keys

EXPOSE 8004

HEALTHCHECK --interval=15s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8004/health').read()"

CMD ["uvicorn", "guard.main:app", "--host", "0.0.0.0", "--port", "8004"]
