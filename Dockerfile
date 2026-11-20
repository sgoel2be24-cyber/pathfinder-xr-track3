# Path Finder - Track 03. The estimator needs only the Python standard library.
FROM python:3.11-slim
WORKDIR /app
COPY src/main.py /app/main.py
ENTRYPOINT ["python3", "/app/main.py"]
