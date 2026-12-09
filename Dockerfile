FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install the package first so this layer is cached when only config or data change.
COPY pyproject.toml ./
COPY src ./src
RUN pip install .

COPY config ./config
COPY data/raw ./data/raw
COPY data/converted ./data/converted

# Build data/processed/pages.jsonl inside the image from the committed source documents.
RUN python -m compliance_planner.ingest

ENV HOST=0.0.0.0 \
    PORT=8000
EXPOSE 8000

CMD ["python", "-m", "compliance_planner.api"]