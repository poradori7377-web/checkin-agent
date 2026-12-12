FROM greenmail/standalone:2.1.17 AS mail
FROM python:3.12-slim-trixie

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && addgroup --system app && adduser --system --ingroup app --no-create-home app \
    && mkdir -p /data && chown app:app /data && chmod 1777 /data
COPY --from=mail /usr/lib/jvm /usr/lib/jvm
RUN ln -s /usr/lib/jvm/zulu21 /opt/java && /opt/java/bin/java -version
COPY --from=mail /home/greenmail/greenmail-standalone.jar /opt/greenmail.jar
COPY app.py booking.py builder_start.py mail_delivery.py reservation_mail.py ./
COPY static ./static
ENV CHECKIN_DB=/data/checkin.sqlite3 PYTHONUNBUFFERED=1
EXPOSE 8765
USER app
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=2)"]
CMD ["python", "-B", "builder_start.py"]
