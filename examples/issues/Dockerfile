# Deliberately flawed Dockerfile: triggers every dockergraph warning.
ARG BASE_IMAGE=debian:latest
ARG REGISTRY_TOKEN=not-a-real-token

FROM ubuntu:latest AS unused
RUN echo unused

FROM $BASE_IMAGE AS build
ENV DATABASE_PASSWORD=hunter2
COPY . /src
RUN pip install -r /src/requirements.txt
ARG API_KEY=example-secret-value
RUN python build.py

FROM python:3.12-slim AS runtime
ADD https://example.invalid/app.tar.gz /opt/
COPY --from=build /src/app.py /app/app.py
COPY --from=1 /src/site /app/site
USER root
CMD ["python", "/app/app.py"]
