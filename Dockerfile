FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git adb && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m -u 1000 app && mkdir -p /app/data/workspaces /home/app/.android && chown -R app:app /app/data /home/app/.android
COPY app.py index.html ./
COPY core ./core
COPY routers ./routers
COPY web ./web
USER app
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8040"]
