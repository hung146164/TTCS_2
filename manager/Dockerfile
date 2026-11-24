FROM python:3.12-slim
WORKDIR /app
COPY manager/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY manager/app.py manager/index.html ./
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8060"]
