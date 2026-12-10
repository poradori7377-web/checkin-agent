FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY booking.py app.py mail_delivery.py reservation_mail.py ./
COPY static ./static
ENV CHECKIN_DB=/data/checkin.sqlite3
EXPOSE 8765
CMD ["python", "-B", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8765", "--no-access-log"]
