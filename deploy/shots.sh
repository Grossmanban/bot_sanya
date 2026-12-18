#!/usr/bin/env bash
# 18.12 (скорость: снимки экранов стенда делались одноразовым контейнером — apt-get, pip install playwright и загрузка chromium
# при каждом запуске, минуты на каждый раз). Теперь образ с Playwright и chromium собирается один раз на версию
# deploy/Dockerfile.check-shots (тег — хеш файла; нет образа — сборка несколько минут, дальше из кэша), а снимки делаются
# за секунды: две вкладки — 22 с, полный обзор владельца и администратора (49 экранов, 9 листов) — 2,5 мин.
#   deploy/shots.sh <тег стенда> overview [параметры]                        обзор: роли × вкладки × разделы админки, метрики,
#                                                                           листы по 6 экранов
#   deploy/shots.sh <тег стенда> script <свой.py> [--out <папка>] [-- <аргументы>]   свой Playwright-скрипт (from standkit import *)
# Параметры обзора: --roles employee,trainer,owner,admin   --only <подписи через запятую> (только эти вкладки и разделы)
#                  --dark | --both (тема; по умолчанию светлая)   --full (обе темы и разделы у всех руководителей)   --out <папка>
# Стенд должен быть поднят: deploy/stand.sh <тег>. Результат — в .shots/<тег>/ рабочей копии: PNG, NN-лист.png, метрики.json.
# Папка результата (своя — через --out) перед съёмкой очищается от *.png и метрик.json — старые кадры не смешиваются с новыми.
# --dark / --both — тёмная тема / обе (по умолчанию светлая); --full — обе темы и разделы админки у всех руководителей (по
# умолчанию разделы снимаются у владельца и, при STAND_ADMIN=1 на стенде, у администратора). Снег анимируется и мешает
# сравнивать кадры — поднимайте стенд с STAND_SNOW=0. Съёмка идёт в отдельном безголовом браузере и не мешает тому, кто
# смотрит на стенд в обычном. Заглушка вместо telegram-web-app.js — в standkit (open_stand): из контейнера страница иначе ждёт его.
set -uo pipefail

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "shots.sh: запускать из рабочей копии репозитория" >&2; exit 2; }
cd "$ROOT" || exit 2

usage() { sed -n '6,10p' "$0" | sed 's/^# \{0,1\}//' >&2; }

# 18.12: на Linux cygpath нет — пути и так понятны Docker; на Windows (Git Bash) переводим в mixed/Windows
if command -v cygpath >/dev/null 2>&1; then
  mpath() { cygpath -m "$1"; }; wpath() { cygpath -w "$1"; }
else
  mpath() { printf '%s' "$1"; }; wpath() { printf '%s' "$1"; }
fi

TAG="${1:-}"; [ $# -gt 0 ] && shift
MODE="overview"
case "${1:-}" in overview|script) MODE="$1"; shift ;; esac
[ -n "$TAG" ] || { usage; exit 2; }
case "$TAG" in *[!A-Za-z0-9_.-]*) usage; exit 2 ;; esac
OPTS=""; OUT=""; SCRIPT=""; PASS=(); ROLES_REQ=""; ONLY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dark|--both|--full) OPTS="$OPTS $1" ;;
    --out) [ $# -ge 2 ] || { usage; exit 2; }; OUT="$2"; shift ;;
    --out=*) OUT="${1#--out=}" ;;
    --roles) [ $# -ge 2 ] || { usage; exit 2; }; ROLES_REQ="$2"; shift ;;
    --roles=*) ROLES_REQ="${1#--roles=}" ;;
    --only) [ $# -ge 2 ] || { usage; exit 2; }; ONLY="$2"; shift ;;
    --only=*) ONLY="${1#--only=}" ;;
    --) shift; PASS=("$@"); break ;;
    *) [ "$MODE" = script ] && [ -z "$SCRIPT" ] || { usage; exit 2; }; SCRIPT="$1" ;;
  esac
  shift
done
if [ "$MODE" = script ]; then
  [ -n "$SCRIPT" ] || { usage; exit 2; }
  [ -f "$SCRIPT" ] || { echo "shots.sh: нет скрипта $SCRIPT" >&2; exit 2; }
fi

# Git Bash превращает аргументы вида /app в пути Windows
export MSYS_NO_PATHCONV=1

now() { date +%s; }
spent() { printf '%d мин %02d с' "$((($1 - $2) / 60))" "$((($1 - $2) % 60))"; }
hash12() { for f in "$@"; do tr -d '\r' < "$f"; done | sha256sum | cut -c1-12; }   # без CR: CRLF/LF меняет Git на Windows
SHOTS_IMAGE="bot_sanya-check-shots:dev-$(hash12 deploy/Dockerfile.check-shots)"
LOCK_NAME="bot_sanya-check-lock"
LOCK_ID=""
NAME="stand-$TAG"

docker version >/dev/null 2>&1 || { echo "shots.sh: Docker не отвечает — Docker Desktop запущен?" >&2; exit 5; }
docker ps --format '{{.Names}}' | grep -qx "$NAME" || { echo "shots.sh: стенд $NAME не запущен — поднимите его: deploy/stand.sh $TAG" >&2; exit 2; }

# Очередь — сам Docker: контейнер-замок с фиксированным именем создаётся атомарно, второй такой не создать.
# В замке PID владельца: если его процесс уже закончился (сессию остановили), замок снимается по ID.
acquire_lock() {
  local tries=0 misses=0 id pid envs
  while :; do
    LOCK_ID="$(docker create --name "$LOCK_NAME" --label bot_sanya.check=lock -e "CHECK_PID=$$" -e "CHECK_INFO=$1" python:3.13-slim true 2>/dev/null)" && return 0
    id="$(docker ps -a --filter "name=$LOCK_NAME" --format '{{.ID}} {{.Names}}' | awk -v n="$LOCK_NAME" '$2 == n {print $1}')"
    if [ -z "$id" ]; then     # замка нет, но и занять его не вышло — Docker не отвечает или образ недоступен
      misses=$((misses + 1))
      [ "$misses" -ge 3 ] && { echo "shots.sh: не получается занять очередь проверок — Docker работает? (docker ps)" >&2; exit 5; }
      sleep 3
      continue
    fi
    misses=0
    envs="$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$id")"
    pid="$(sed -n 's/^CHECK_PID=//p' <<<"$envs")"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      tries=$((tries + 1))
      [ $((tries % 24)) -eq 1 ] && echo "==> Жду: другая проверка ещё идёт ($(sed -n 's/^CHECK_INFO=//p' <<<"$envs")). По очереди на 6 ядрах быстрее, чем вдвоём."
      [ "$tries" -ge 360 ] && { echo "shots.sh: не дождался очереди за 30 мин (владелец: $(sed -n 's/^CHECK_INFO=//p' <<<"$envs")); зависший замок снимается так: docker rm -f bot_sanya-check-lock" >&2; exit 4; }
      sleep 5
    else
      docker rm -f "$id" >/dev/null 2>&1
    fi
  done
}

release_lock() { [ -n "$LOCK_ID" ] && docker rm -f "$LOCK_ID" >/dev/null 2>&1; }
trap release_lock EXIT

image() {   # image <вид> <тег> <Dockerfile>: собирает образ, если его нет, и снимает прежние теги этого вида
  local kind="$1" tag="$2" file="$3" old
  docker image inspect "$tag" >/dev/null 2>&1 && return 0
  echo "==> Собираю образ снимков $tag (один раз на эту версию Dockerfile.check-shots — несколько минут)"
  docker build -q -f "$file" -t "$tag" . >/dev/null || { echo "shots.sh: образ $tag не собрался" >&2; exit 3; }
  for old in $(docker images --format '{{.Tag}}' "bot_sanya-check-$kind" | grep '^dev-' | grep -vx "${tag#*:}"); do
    docker rmi "bot_sanya-check-$kind:$old" >/dev/null 2>&1 || true
  done
}

START=$(now)
echo "==> Снимки стенда «$TAG»: $MODE"
acquire_lock "shots $TAG: образ снимков"     # сборка образа тяжёлая — по очереди с проверками; сама съёмка лёгкая, очередь не держит
image shots "$SHOTS_IMAGE" deploy/Dockerfile.check-shots
release_lock
LOCK_ID=""

PORT_IN="$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" | sed -n 's/^STAND_PORT=//p')"
PORT_IN="${PORT_IN:-8090}"
ROLES="employee,trainer,owner"
docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" | grep -qx 'STAND_ADMIN=1' && ROLES="$ROLES,admin"
ROLES="${ROLES_REQ:-$ROLES}"

case "$OUT" in
  '') OUT=".shots/$TAG" ;;
  /*|[A-Za-z]:*) ;;
  *) OUT="$ROOT/$OUT" ;;
esac
mkdir -p "$OUT"
rm -f "$OUT"/*.png "$OUT"/метрики.json
OUT_W="$(mpath "$OUT")"
WORK_W="$(mpath "$ROOT/deploy/shots")"
PYFILE="/work/overview.py"; MOUNTS=(-v "$WORK_W:/work:ro")   # набор помощников и обзор — только чтение
if [ "$MODE" = script ]; then
  # Свой скрипт лежит рядом с /work (в read-only каталог файл не смонтировать); помощники доступны через PYTHONPATH.
  PYFILE="/script/script.py"
  case "$SCRIPT" in /*|[A-Za-z]:*) S="$SCRIPT" ;; *) S="$ROOT/$SCRIPT" ;; esac
  mkdir -p "$(dirname "$S")" 2>/dev/null
  MOUNTS+=(-v "$(mpath "$S"):/script/script.py:ro")
fi

docker run --rm --name "bot_sanya-shots-$$" --network "container:$NAME" \
  -e "SHOTS_BASE=http://127.0.0.1:$PORT_IN" -e "SHOTS_OUT=/out" -e "SHOTS_ROLES=$ROLES" -e "SHOTS_ONLY=$ONLY" -e "SHOTS_OPTS=$OPTS" \
  -e "PYTHONPATH=/work" -v "$OUT_W:/out" "${MOUNTS[@]}" "$SHOTS_IMAGE" python "$PYFILE" ${PASS[@]+"${PASS[@]}"} \
  || { echo "shots.sh: съёмка не прошла (код $?)" >&2; exit 3; }
echo "==> Готово — $(spent "$(now)" "$START"): $(wpath "$OUT")"
