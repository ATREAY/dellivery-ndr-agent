FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=7860
# Hugging Face Spaces runs containers as uid 1000
RUN useradd -m -u 1000 app
WORKDIR /home/app/srv
RUN chown app:app /home/app/srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=app:app app ./app
COPY --chown=app:app config ./config
COPY --chown=app:app data ./data
COPY --chown=app:app scripts ./scripts
USER app

EXPOSE 7860
# One worker on purpose: per-conversation locks live in process memory (see docs/decisions.md §9)
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
