FROM python:3.12-slim

WORKDIR /app

COPY notification_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY shared.py json_logging.py tracing.py ./
COPY notification_service/main.py .

ENV PYTHONUNBUFFERED=1

CMD ["python", "main.py"]