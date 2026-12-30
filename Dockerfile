FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN addgroup --system dockproof && adduser --system --ingroup dockproof dockproof
COPY pyproject.toml README.md ./
COPY dockproof ./dockproof
RUN pip install --no-cache-dir .
RUN mkdir -p /app/.dockproof-artifacts /app/.dockproof-workspaces && chown -R dockproof:dockproof /app

USER dockproof
EXPOSE 8000
CMD ["uvicorn", "dockproof.api:app", "--host", "0.0.0.0", "--port", "8000"]

