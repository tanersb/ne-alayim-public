# Playwright taban imajı: requirements.txt (playwright>=1.52.0) ile uyumlu sürüm
FROM mcr.microsoft.com/playwright/python:v1.52.0-jammy

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Europe/Istanbul \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# Node.js LTS (npx / api-anything desteği için)
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates gnupg && \
    curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && \
    apt-get install -y --no-install-recommends nodejs && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/data && \
    useradd -m -u 10001 botuser && \
    chown -R botuser:botuser /app

USER botuser

CMD ["python", "bot.py"]
