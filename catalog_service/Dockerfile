FROM python:3.12-slim
WORKDIR /app
COPY catalog_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY catalog_service/main.py json_logging.py tracing.py metrics.py ./
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]