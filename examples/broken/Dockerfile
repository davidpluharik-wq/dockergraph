# Deliberately broken Dockerfile: duplicate, forward and numeric stage references.
FROM python:3.12-slim AS builder
RUN pip install --no-cache-dir flask

FROM builder AS builder
WORKDIR /app
COPY --from=late /app /app
COPY --from=5 /app /app
COPY only-one-argument
RUN --network=none echo ok

FROM builder AS late
COPY --from=late /app /app
USER 10001
FROBNICATE something
