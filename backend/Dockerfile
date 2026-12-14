FROM python:3.12-slim
WORKDIR /srv
# Headless LibreOffice converts the proposal DOCX to PDF (Req 11.5). Not built or run in this repo's tests.
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv
COPY pyproject.toml .python-version ./
COPY app ./app
COPY migrations ./migrations
RUN uv pip install --system ".[gcp]"
ENV PORT=8080
# SERVICE_MODULE selects the API (app.main:app) or the worker app; the worker arrives in task 1.7.
CMD ["sh", "-c", "uvicorn ${SERVICE_MODULE:-app.main:app} --host 0.0.0.0 --port ${PORT}"]
