FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app/payment

ENV PYTHONPATH=/app
ENV PAYMENT_HOST=0.0.0.0
ENV PAYMENT_PORT=8005
ENV PAYMENT_DB_PATH=/app/payment/payment_tbc.db

EXPOSE 8005

HEALTHCHECK --interval=15s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8005/health').read()"

CMD ["uvicorn", "payment.main:app", "--host", "0.0.0.0", "--port", "8005"]
