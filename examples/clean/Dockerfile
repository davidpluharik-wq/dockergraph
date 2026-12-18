# syntax=docker/dockerfile:1
# Two-stage Python image with no findings.
FROM python:3.12-slim AS builder
WORKDIR /src
COPY requirements.txt .
RUN pip install --no-cache-dir --target /install -r requirements.txt
COPY app.py .
RUN python -m compileall -q /install app.py

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=builder /install /usr/local/lib/python3.12/site-packages
COPY --from=builder /src/app.py app.py
USER 10001
EXPOSE 8080
HEALTHCHECK --interval=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health')"
ENTRYPOINT ["python", "app.py"]
