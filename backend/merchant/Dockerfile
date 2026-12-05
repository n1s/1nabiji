FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app/merchant

ENV PYTHONPATH=/app
ENV MERCHANT_HOST=0.0.0.0
ENV MERCHANT_PORT=8003
ENV MERCHANT_CACHE_FILE=/app/merchant/cache.json

EXPOSE 8003

HEALTHCHECK --interval=15s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8003/health').read()"

CMD ["uvicorn", "merchant.main:app", "--host", "0.0.0.0", "--port", "8003"]
