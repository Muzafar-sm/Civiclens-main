FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# The named volume mounted here takes this owner when it is first created.
RUN useradd --uid 10001 --no-create-home app \
    && mkdir -p /data/documents \
    && chown app /data/documents
USER app

EXPOSE 8000
# exec makes uvicorn PID 1, so it receives SIGTERM and shuts down cleanly.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
