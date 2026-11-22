FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

# Install packages first so rebuilds are fast
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Then copy your code
COPY . .

# Default command: the API (0.0.0.0 lets visitors in from outside the container)
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
