# Use an official Python runtime as a parent image
FROM python:3.12-slim

ARG APP_TIMEZONE

ENV TZ=${APP_TIMEZONE}

# Prevent Python from writing pyc files and buffer logs
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MARKET_PULSE_WARM_EMBEDDINGS=true

WORKDIR /app/market_pulse

# Install system dependencies (wheels cover most, but keep build tools minimal)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# The entrypoint installs into the mounted environment and checks yfinance at every start.
COPY requirements.txt .

# Copy the application code
COPY . .
RUN chmod +x /app/market_pulse/docker-entrypoint.sh

# Declare resources as a volume so data/logs can be persisted or mounted
VOLUME ["/app/market_pulse/resources", "/app/market_pulse/.venv_docker"]

EXPOSE 8000

# Run the FastAPI app with uvicorn
ENTRYPOINT ["/app/market_pulse/docker-entrypoint.sh"]
CMD ["uvicorn", "main.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
