FROM python:3.12-slim
WORKDIR /app
COPY graphql_gateway/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY graphql_gateway/main.py graphql_gateway/schema.graphql json_logging.py tracing.py metrics.py ./
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]