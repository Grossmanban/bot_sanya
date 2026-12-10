# 1) build the Next.js Mini App into static files
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
# 10.12: node_modules живёт в кэш-маунте BuildKit, а не в слое — слой npm ci (≈968 МБ) пересоздавался
# каждую выкладку и запирался в кэше навсегда (Docker 29/containerd не отдаёт его prune). Маунт один и переиспользуется.
RUN --mount=type=cache,target=/web/node_modules,sharing=locked npm ci --no-audit --no-fund
COPY frontend/ ./
# .next (~0,5 ГБ) не нужен в слое: для финального образа берётся только out/
RUN --mount=type=cache,target=/web/node_modules,sharing=locked npm run build && rm -rf .next

# 2) one Python process: Telegram bot + API + static Mini App
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    DB_PATH=/data/bot.db MEDIA_DIR=/data/media FRONTEND_DIST=/app/frontend/out PORT=8000
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY --from=web /web/out frontend/out
WORKDIR /app/backend
VOLUME /data
EXPOSE 8000
CMD ["python", "-m", "app.main"]
