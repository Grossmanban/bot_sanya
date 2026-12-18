#!/usr/bin/env bash
# 18.12 (скорость итераций: каждый агент собирал образ стенда заново — минуты на каждую правку и гигабайты образов):
# стенд поднимается из готовых образов проверок за секунды, когда фронтенд не менялся, и за время одной сборки
# фронтенда — когда менялся. docker build здесь нет вообще: зависимости — в образах bot_sanya-check-py:<hash> и
# bot_sanya-check-node:<hash> (теги считаются так же, как в check.sh; если образа нет — он собирается той же командой).
#   deploy/stand.sh <тег> [--port N]       поднять/перезапустить стенд (контейнер stand-<тег>); без --port берётся
#                                          свободный порт; порт доступен только с этого ПК (127.0.0.1), адреса — в конце
#   deploy/stand.sh stop <тег> [--purge]   убрать контейнер; с --purge — и том с собранным фронтендом
# Как устроено:
#   1) фронтенд собирается только когда изменились исходники frontend/ рабочего дерева: в томе
#      bot_sanya-stand-www-<тег> рядом с out/ лежит файл с хешем (список файлов + содержимое, sha256);
#      хеш совпал — сборка пропускается, стенд поднимается за секунды; собранный out/ переживает перезапуски;
#   2) исходники рабочего дерева (backend и frontend) уходят в контейнер тем же потоком tar по stdin, что и в
#      check.sh. Нюанс: docker run -d -i не доставляет EOF в stdin отсоединённого контейнера (tar виснет), поэтому
#      контейнер стартует в режиме «жду файл-метку», и tar заходит следом через docker exec -i;
#   3) на время сборки фронтенда берётся тот же замок очереди, что у check.sh (контейнер bot_sanya-check-lock);
#      замок отпускается ДО старта стенда — работающий стенд очередь проверок не держит;
#   4) внутри контейнера стенда — те же ENV, что у боевого образа (Dockerfile: PYTHONUNBUFFERED=1,
#      PYTHONDONTWRITEBYTECODE=1, DB_PATH=/data/bot.db, MEDIA_DIR=/data/media, FRONTEND_DIST=/app/frontend/out,
#      PORT=8000), каталог /data создан, команда — python scripts/stand.py из /app/backend. Поведение стенда — как
#      у прежнего образа bot_sanya-stand. STAND_PORT / STAND_ADMIN / STAND_SNOW пробрасываются из окружения
#      (маппинг порта учитывает STAND_PORT внутри контейнера).
# Переменные стенда: STAND_ADMIN=1 — четвёртый экран ?as=admin; STAND_SNOW=0 — без снега; STAND_PORT — порт
# внутри контейнера (по умолчанию 8090).
set -uo pipefail

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "stand.sh: запускать из рабочей копии репозитория" >&2; exit 2; }
cd "$ROOT" || exit 2

usage() { sed -n '6,8p' "$0" | sed 's/^# \{0,1\}//' >&2; }

MODE="${1:-}"
[ $# -gt 0 ] && shift
TAG=""; PORT=""; PURGE=0
if [ "$MODE" = "stop" ]; then
  while [ $# -gt 0 ]; do
    case "$1" in
      --purge) PURGE=1 ;;
      -*) usage; exit 2 ;;
      *) [ -n "$TAG" ] && { usage; exit 2; }; TAG="$1" ;;
    esac
    shift
  done
else
  TAG="$MODE"
  while [ $# -gt 0 ]; do
    case "$1" in
      --port) [ $# -lt 2 ] && { usage; exit 2; }; PORT="$2"; shift ;;
      --port=*) PORT="${1#--port=}" ;;
      *) usage; exit 2 ;;
    esac
    shift
  done
fi
[ -n "$TAG" ] || { usage; exit 2; }
case "$TAG" in *[!A-Za-z0-9_.-]*) usage; exit 2 ;; esac
[ -z "$PORT" ] || { case "$PORT" in *[!0-9]*) usage; exit 2 ;; esac; }

# Git Bash превращает аргументы вида /app в пути Windows
export MSYS_NO_PATHCONV=1

now() { date +%s; }
spent() { printf '%d мин %02d с' "$((($1 - $2) / 60))" "$((($1 - $2) % 60))"; }
hash12() { for f in "$@"; do tr -d '\r' < "$f"; done | sha256sum | cut -c1-12; }   # без CR: CRLF/LF меняет Git на Windows, зависимости те же
PY_IMAGE="bot_sanya-check-py:dev-$(hash12 backend/requirements.txt backend/requirements-dev.txt)"
NODE_IMAGE="bot_sanya-check-node:dev-$(hash12 frontend/package.json frontend/package-lock.json)"
LOCK_NAME="bot_sanya-check-lock"
LOCK_ID=""
NAME="stand-$TAG"
WWW_VOL="bot_sanya-stand-www-$TAG"
INNER_PORT="${STAND_PORT:-8090}"

docker version >/dev/null 2>&1 || { echo "stand.sh: Docker не отвечает — Docker Desktop запущен?" >&2; exit 5; }

# Очередь — сам Docker: контейнер-замок с фиксированным именем создаётся атомарно, второй такой не создать.
# В замке PID владельца: если его процесс уже закончился (сессию остановили), замок снимается по ID.
acquire_lock() {
  local tries=0 misses=0 id pid envs
  while :; do
    LOCK_ID="$(docker create --name "$LOCK_NAME" --label bot_sanya.check=lock -e "CHECK_PID=$$" -e "CHECK_INFO=$1" python:3.13-slim true 2>/dev/null)" && return 0
    id="$(docker ps -a --filter "name=$LOCK_NAME" --format '{{.ID}} {{.Names}}' | awk -v n="$LOCK_NAME" '$2 == n {print $1}')"
    if [ -z "$id" ]; then     # замка нет, но и занять его не вышло — Docker не отвечает или образ недоступен
      misses=$((misses + 1))
      [ "$misses" -ge 3 ] && { echo "stand.sh: не получается занять очередь проверок — Docker работает? (docker ps)" >&2; exit 5; }
      sleep 3
      continue
    fi
    misses=0
    envs="$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$id")"
    pid="$(sed -n 's/^CHECK_PID=//p' <<<"$envs")"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      tries=$((tries + 1))
      [ $((tries % 24)) -eq 1 ] && echo "==> Жду: другая проверка ещё идёт ($(sed -n 's/^CHECK_INFO=//p' <<<"$envs")). По очереди на 6 ядрах быстрее, чем вдвоём."
      [ "$tries" -ge 360 ] && { echo "stand.sh: не дождался очереди за 30 мин (владелец: $(sed -n 's/^CHECK_INFO=//p' <<<"$envs")); зависший замок снимается так: docker rm -f bot_sanya-check-lock" >&2; exit 4; }
      sleep 5
    else
      docker rm -f "$id" >/dev/null 2>&1
    fi
  done
}

release_lock() { [ -n "$LOCK_ID" ] && docker rm -f "$LOCK_ID" >/dev/null 2>&1; }
trap release_lock EXIT

image() {   # image <py|node> <тег> <Dockerfile>: собирает образ, если его нет, и снимает прежние теги этого вида
  local kind="$1" tag="$2" file="$3" old
  docker image inspect "$tag" >/dev/null 2>&1 && return 0
  echo "==> Собираю образ проверок $tag (один раз на эти зависимости)"
  docker build -q -f "$file" -t "$tag" . >/dev/null || { echo "stand.sh: образ $tag не собрался" >&2; exit 3; }
  for old in $(docker images --format '{{.Tag}}' "bot_sanya-check-$kind" | grep '^dev-' | grep -vx "${tag#*:}"); do
    docker rmi "bot_sanya-check-$kind:$old" >/dev/null 2>&1 || true
  done
}

tree_tar() {   # файлы рабочего дерева так, как их видит git (tracked и новые не игнорируемые) — потоком tar
  git ls-files -z --cached --others --exclude-standard | tar --null --ignore-failed-read -T - -cf -
}

frontend_hash() {   # хеш исходников фронтенда: список файлов (как их видит git) + содержимое каждого
  {
    git ls-files -z --cached --others --exclude-standard -- frontend | tr '\0' '\n' | sort | sha256sum
    git ls-files -z --cached --others --exclude-standard -- frontend | xargs -0 sha256sum 2>/dev/null | sha256sum
  } | sha256sum | cut -c1-16
}

volume_hash() {   # хеш прошлой сборки из тома (пусто — собранного фронтенда там ещё нет)
  docker run --rm -v "$WWW_VOL:/www:ro" "$NODE_IMAGE" cat /www/frontend.sha256 2>/dev/null || true
}

if [ "$MODE" = "stop" ]; then
  FOUND=0
  if docker ps -a --format '{{.Names}}' | grep -qx "$NAME"; then
    docker rm -f "$NAME" >/dev/null && { echo "==> Убран контейнер $NAME"; FOUND=1; }
  fi
  if [ "$PURGE" -eq 1 ] && docker volume ls --format '{{.Name}}' | grep -qx "$WWW_VOL"; then
    docker volume rm "$WWW_VOL" >/dev/null && { echo "==> Убран том $WWW_VOL (собранный фронтенд)"; FOUND=1; }
  fi
  [ "$FOUND" -eq 1 ] || { echo "stand.sh: $NAME не найден — убирать нечего" >&2; exit 1; }
  exit 0
fi

START=$(now)
echo "==> Стенд «$TAG»: образ python $PY_IMAGE, node $NODE_IMAGE"

# --- фронтенд: сборка только когда исходники frontend/ изменились; замок — тот же, что у check.sh ---
acquire_lock "stand $TAG: сборка фронтенда"
# Где лежат Dockerfile.check-*: в репозитории; в копии без них — снимок bot-check, как в check.sh.
DF="deploy"
if [ -n "${CHECK_HOME:-}" ]; then
  DF="$CHECK_HOME"
  command -v cygpath >/dev/null 2>&1 && DF="$(cygpath -m "$DF")"
fi
image py "$PY_IMAGE" "$DF/Dockerfile.check-py"
image node "$NODE_IMAGE" "$DF/Dockerfile.check-node"

HASH="$(frontend_hash)"
OLD="$(volume_hash)"
if [ -n "$OLD" ] && [ "$OLD" = "$HASH" ]; then
  echo "==> Фронтенд не менялся (хеш ${HASH:0:12}) — сборка пропущена"
else
  [ -n "$OLD" ] && echo "==> Фронтенд изменился — пересобираю" || echo "==> Собранного фронтенда в томе ещё нет — собираю"
  T_BUILD=$(now)
  # 18.12: на хосте с малой памятью (боевой сервер 4 ГБ рядом с живым ботом) сборка next без ограничения
  # вызывала глобальный OOM — контейнер ограничивается, куча node — 1 ГБ; на ПК (8+ ГБ) без ограничений
  MEMFLAGS=()
  if [ "$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 99999)" -lt 8000 ]; then
    MEMFLAGS=(--memory=1500m --memory-swap=2500m -e NODE_OPTIONS=--max-old-space-size=1024)
  fi
  tree_tar | docker run -i --rm --name "bot_sanya-stand-front-$$" "${MEMFLAGS[@]}" \
    -e "STAND_WWW_HASH=$HASH" -v "$WWW_VOL:/www" "$NODE_IMAGE" sh -c \
    'mkdir -p /app && tar -xf - -C /app && cd /app/frontend && npm run build && rm -rf /www/out && cp -r /app/frontend/out /www/out && printf "%s\n" "$STAND_WWW_HASH" > /www/frontend.sha256' \
    || { echo "stand.sh: сборка фронтенда не прошла (npm run build)" >&2; exit 3; }
  echo "==> Фронтенд собран и сложен в том $WWW_VOL — $(spent "$(now)" "$T_BUILD")"
fi
release_lock
LOCK_ID=""

# --- сам стенд: python-образ, том с out/ — в /app/frontend/out, ENV как у боевого образа ---
ENVARGS=(-e PYTHONUNBUFFERED=1 -e PYTHONDONTWRITEBYTECODE=1 -e DB_PATH=/data/bot.db -e MEDIA_DIR=/data/media
  -e FRONTEND_DIST=/app/frontend/out -e PORT=8000)
[ -n "${STAND_PORT:-}" ] && ENVARGS+=(-e "STAND_PORT=$STAND_PORT")
[ -n "${STAND_ADMIN:-}" ] && ENVARGS+=(-e "STAND_ADMIN=$STAND_ADMIN")
[ -n "${STAND_SNOW:-}" ] && ENVARGS+=(-e "STAND_SNOW=$STAND_SNOW")

if docker ps -a --format '{{.Names}}' | grep -qx "$NAME"; then
  echo "==> Перезапуск: убираю прежний контейнер $NAME"
  docker rm -f "$NAME" >/dev/null
fi

# docker run -d -i EOF в stdin не доставляет, поэтому контейнер стартует «жду метку», и tar заходит следом.
# В томе out/ лежит рядом с файлом хеша — монтируем в FRONTEND_DIST только подкаталог out (volume-subpath).
docker run -d --name "$NAME" -p "127.0.0.1:$PORT:$INNER_PORT" "${ENVARGS[@]}" \
  --mount "type=volume,src=$WWW_VOL,dst=/app/frontend/out,volume-subpath=out" "$PY_IMAGE" \
  sh -c 'mkdir -p /data && while [ ! -e /app/.stand-loaded ]; do sleep 0.2; done; cd /app/backend && exec python scripts/stand.py' >/dev/null \
  || { echo "stand.sh: контейнер $NAME не стартовал (порт $PORT занят?)" >&2; exit 3; }
if [ -z "$PORT" ]; then     # порт не задан — Docker выдал свободный; узнаём его у контейнера
  PORT="$(docker port "$NAME" "$INNER_PORT/tcp" 2>/dev/null | head -n 1 | sed 's/.*://')"
  [ -n "$PORT" ] || { echo "stand.sh: не узнал порт стенда (docker port $NAME)" >&2; docker rm -f "$NAME" >/dev/null 2>&1; exit 3; }
fi

tree_tar | docker exec -i "$NAME" sh -c 'mkdir -p /app && tar -xf - -C /app && touch /app/.stand-loaded' \
  || { echo "stand.sh: рабочее дерево не зашло в $NAME" >&2; docker rm -f "$NAME" >/dev/null 2>&1; exit 3; }

echo "==> Жду первый ответ стенда (посев демо-базы и старт uvicorn)…"
CODE=""
for _ in $(seq 1 90); do
  CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/healthz" 2>/dev/null)"
  [ "$CODE" = "200" ] && break
  sleep 1
done
[ "$CODE" = "200" ] || { echo "stand.sh: стенд не ответил за 90 с (логи: docker logs $NAME); контейнер оставлен для разбора" >&2; exit 1; }

BASE="http://127.0.0.1:$PORT"
echo "==> Стенд поднят — $(spent "$(now)" "$START")"
echo "    $BASE/?as=employee"
echo "    $BASE/?as=trainer"
echo "    $BASE/?as=owner"
[ "${STAND_ADMIN:-}" = "1" ] && echo "    $BASE/?as=admin"
exit 0
