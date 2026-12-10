FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PANEL_HOST=0.0.0.0 \
    PANEL_DATA_DIR=/data

WORKDIR /app

# Install dependencies first so Docker layer caching works.
COPY src/requirements.txt /app/src/requirements.txt
RUN pip install --no-cache-dir -r /app/src/requirements.txt

COPY . /app

RUN chmod +x /app/start.sh

EXPOSE 8080

# Railway provides PORT; start.sh uses it (PANEL_PORT falls back to PORT).
CMD ["sh", "/app/start.sh"]
