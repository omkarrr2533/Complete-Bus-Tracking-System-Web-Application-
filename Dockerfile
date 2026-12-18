FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CITYBUS_ENV=production
WORKDIR /srv/citybus
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check \
    && useradd --system --no-create-home --uid 10001 citybus
COPY alembic.ini .
COPY migrations migrations
COPY citybus citybus
COPY static static
USER citybus
EXPOSE 8081
CMD ["python", "-m", "uvicorn", "citybus.main:app", "--host", "0.0.0.0", "--port", "8081", "--workers", "1", "--ws", "websockets-sansio", "--ws-max-size", "4096", "--no-access-log", "--no-server-header"]
