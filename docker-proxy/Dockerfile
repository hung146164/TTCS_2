FROM python:3.12-slim
RUN pip install --no-cache-dir httpx
COPY docker-proxy/proxy.py /proxy.py
CMD ["python", "/proxy.py"]
