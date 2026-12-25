FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
# [postgres] = the PostgreSQL driver data-agent uses (SQL Server would also need `.[sqlserver]` and the Microsoft ODBC driver).
RUN pip install --no-cache-dir ".[postgres]"

COPY prompts ./prompts

RUN useradd -m agent && mkdir -p /app/data && chown agent /app/data
USER agent

EXPOSE 8000
CMD ["inbox-agent", "serve", "--host", "0.0.0.0", "--port", "8000"]
