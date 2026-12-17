
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --upgrade pip && python -m pip install -r requirements.txt

COPY . .
COPY answers/ ./answers/

RUN test -s /app/answers/first_secondary_arabic.json \
    && test -s /app/answers/first_secondary_english.json \
    && test -s /app/answers/second_secondary_javascript.json \
    && test -s /app/answers/second_secondary_python.json

RUN chmod +x /app/docker-entrypoint.sh

ENTRYPOINT ["/app/docker-entrypoint.sh"]
