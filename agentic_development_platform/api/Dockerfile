FROM python:3.15-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir ".[postgres]" && useradd -m app && mkdir -p /app/data && chown -R app /app/data
USER app
EXPOSE 8100
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8100/health')"
CMD ["uvicorn", "factory_api.main:app", "--host", "0.0.0.0", "--port", "8100"]
