# Use official Python 3.11 slim image
FROM python:3.10-slim

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements file
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
# COPY main.py .
# COPY whatsapp.py .
# COPY gcs.py .
# COPY mongodb_handler.py .
# COPY cities_endpoint.py .
# COPY flowing.py .
COPY . .

# Create a non-root user
RUN useradd -m appuser
USER appuser

# Expose port 8005
EXPOSE 8017

# Run the application with Uvicorn
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8017"]