FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORTAL_AUDIT_PORT=8080

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY src/portal_service.py /app/portal_service.py
RUN useradd --system --uid 10001 --no-create-home appuser
USER 10001

EXPOSE 8080
CMD ["python", "/app/portal_service.py"]
