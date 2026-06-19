# ── Build stage ──
FROM python:3.11-slim AS builder

WORKDIR /build

# Install build dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc && \
    rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ── Production stage ──
FROM python:3.11-slim AS production

# Prevent Python from writing .pyc files and enable unbuffered output
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UVLOOP_NO_WARNINGS=1

WORKDIR /app

# Install runtime dependencies from builder
COPY --from=builder /install /usr/local

# Copy application code
COPY . .

# Create data directories for session persistence
RUN mkdir -p /app/data/sessions

# Create non-root user and fix permissions
RUN adduser --disabled-password --gecos "" xoul && \
    chown -R xoul:xoul /app

# Switch to non-root user
USER xoul

# Expose port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/api/health')" || exit 1

# Run with uvicorn and uvloop for performance
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
