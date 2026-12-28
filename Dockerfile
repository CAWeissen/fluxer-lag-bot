# LAG bot — Python 3.11 slim image.
FROM python:3.11-slim

# Don't write .pyc files; flush logs to stdout so `docker logs` works.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first to leverage Docker layer caching.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy the application code.
COPY app ./app

# The SQLite DB lives at /app/data (mounted as a volume in compose).
RUN mkdir -p /app/data

# Run from the project root so the `app` package is importable.
CMD ["python", "-m", "app.main"]