# Use Microsoft's official Playwright + Python image — includes Chromium and all system deps
FROM mcr.microsoft.com/playwright/python:v1.44.0-jammy

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Render.com uses PORT env var (default 10000); fall back to 5000 locally
ENV PORT=10000

EXPOSE 10000

# 2 workers, 10-minute timeout (scraping 15 documents takes ~3-5 min)
CMD gunicorn --workers 2 --timeout 600 --bind "0.0.0.0:${PORT}" app:app
