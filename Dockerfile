FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY submitiq ./submitiq
COPY evals ./evals
COPY rules ./rules
COPY data ./data
COPY fixtures ./fixtures
COPY scripts ./scripts
RUN useradd --system --uid 10001 app && mkdir -p /app/.cache && chown -R app /app/.cache /app/fixtures
USER app
ENV PYTHONUNBUFFERED=1 SUBMITIQ_CACHE=/app/.cache
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "submitiq.agent.server:app", "--host", "0.0.0.0", "--port", "8000"]
