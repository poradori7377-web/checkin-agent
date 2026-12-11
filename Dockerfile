FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && addgroup --system app && adduser --system --ingroup app --no-create-home app \
    && mkdir -p /data && chown app:app /data
COPY booking.py app.py mail_delivery.py reservation_mail.py ./
COPY static ./static
ENV CHECKIN_DB=/data/checkin.sqlite3
EXPOSE 8765
USER app
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=2)"]
CMD ["python", "-B", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8765", "--no-access-log"]
