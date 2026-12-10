# Build from this folder: docker build -t mock-hotel-api mock_hotel_api
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY hotel_api/ hotel_api/

RUN useradd --create-home --uid 10001 hotel
USER hotel

ENV HOST=0.0.0.0 \
    PORT=8003
EXPOSE 8003

HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=2)"

CMD ["python", "-m", "hotel_api"]
