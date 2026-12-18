#!/usr/bin/env bash
# 18.12 (просьба владельца — ускорить проверки до предела без потери качества): проверки перед коммитом — только
# этой командой. Из любого места рабочего дерева (в том числе из любого worktree), на ПК с Docker Desktop (Git Bash)
# или на Linux с Docker:
#   deploy/check.sh backend                       все тесты бэкенда, параллельно (pytest-xdist, по числу процессоров)
#   deploy/check.sh backend -- <аргументы pytest>  поднабор на время правки; перед коммитом — всё равно полный набор
#   deploy/check.sh frontend                      eslint + next build
#   deploy/check.sh all                           оба набора
# Код — тот же: образы-основы прежние (python:3.13-slim, node:22-alpine), команды те же, набор тестов тот же.
# Замеры ПК владельца (Ryzen 5 1600, 6 ядер / 12 потоков, 16 ГБ), 18.12, 864 теста:
#   было — одноразовый контейнер поверх папки Windows, зависимости из сети при каждом запуске:
#     бэкенд 4 мин 31 с (pip install 34 с + тесты 3 мин 57 с), фронт 13 мин 04 с (npm ci 4:44, lint 2:25, сборка 5:55);
#   стало — бэкенд около 1 мин 45 с, фронт около 2 мин 20 с.
# Почему быстро:
#   1) зависимости уже внутри образов bot_sanya-check-py:<hash> и bot_sanya-check-node:<hash>: образ собирается один
#      раз и пересобирается сам, когда меняются backend/requirements*.txt или frontend/package*.json;
#   2) в контейнер уходят файлы рабочего дерева (git ls-files: tracked и новые не игнорируемые) потоком tar по stdin —
#      bind-mount папки Windows в разы медленнее, и каждый записанный файл сканирует Defender;
#   3) тяжёлые проверки идут по очереди: пока идёт чужая, скрипт ждёт (на 6 ядрах две сразу тормозят обе).
# На серверах и в Linux-сессии разработки скрипт не нужен: там venv и Node стоят нативно (AGENTS.md, страница 23 дока).
# В копии, где этого скрипта ещё нет (старая ветка, отдельный клон), — та же команда bot-check (deploy/bot-check).
set -uo pipefail

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "check.sh: запускать из рабочей копии репозитория" >&2; exit 2; }
cd "$ROOT" || exit 2

MODE="${1:-all}"
[ $# -gt 0 ] && shift
[ "${1:-}" = "--" ] && shift
case "$MODE" in
  backend) ;;
  frontend|all) [ $# -gt 0 ] && { echo "check.sh: у «$MODE» аргументов нет" >&2; exit 2; } ;;
  *) sed -n '5,8p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac

# Git Bash превращает аргументы вида /app в пути Windows
export MSYS_NO_PATHCONV=1

now() { date +%s; }
spent() { printf '%d мин %02d с' "$((($1 - $2) / 60))" "$((($1 - $2) % 60))"; }
hash12() { for f in "$@"; do tr -d '\r' < "$f"; done | sha256sum | cut -c1-12; }   # без CR: CRLF/LF меняет Git на Windows, зависимости те же
PY_IMAGE="bot_sanya-check-py:dev-$(hash12 backend/requirements.txt backend/requirements-dev.txt)"
NODE_IMAGE="bot_sanya-check-node:dev-$(hash12 frontend/package.json frontend/package-lock.json)"
LOCK_NAME="bot_sanya-check-lock"
LOCK_ID=""

# Очередь — сам Docker: контейнер-замок с фиксированным именем создаётся атомарно, второй такой не создать.
# В замке PID владельца: если его процесс уже закончился (сессию остановили), замок снимается по ID.
acquire_lock() {
  local tries=0 misses=0 id pid envs
  while :; do
    LOCK_ID="$(docker create --name "$LOCK_NAME" --label bot_sanya.check=lock -e "CHECK_PID=$$" -e "CHECK_INFO=$1" python:3.13-slim true 2>/dev/null)" && return 0
    id="$(docker ps -a --filter "name=$LOCK_NAME" --format '{{.ID}} {{.Names}}' | awk -v n="$LOCK_NAME" '$2 == n {print $1}')"
    if [ -z "$id" ]; then     # замка нет, но и занять его не вышло — Docker не отвечает или образ недоступен
      misses=$((misses + 1))
      [ "$misses" -ge 3 ] && { echo "check.sh: не получается занять очередь проверок — Docker работает? (docker ps)" >&2; exit 5; }
      sleep 3
      continue
    fi
    misses=0
    envs="$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$id")"
    pid="$(sed -n 's/^CHECK_PID=//p' <<<"$envs")"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      tries=$((tries + 1))
      [ $((tries % 24)) -eq 1 ] && echo "==> Жду: другая проверка ещё идёт ($(sed -n 's/^CHECK_INFO=//p' <<<"$envs")). По очереди на 6 ядрах быстрее, чем вдвоём."
      [ "$tries" -ge 360 ] && { echo "check.sh: не дождался очереди за 30 мин (владелец: $(sed -n 's/^CHECK_INFO=//p' <<<"$envs")); зависший замок снимается так: docker rm -f bot_sanya-check-lock" >&2; exit 4; }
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
  docker build -q -f "$file" -t "$tag" . >/dev/null || { echo "check.sh: образ $tag не собрался" >&2; exit 3; }
  for old in $(docker images --format '{{.Tag}}' "bot_sanya-check-$kind" | grep '^dev-' | grep -vx "${tag#*:}"); do
    docker rmi "bot_sanya-check-$kind:$old" >/dev/null 2>&1 || true
  done
}

tree_tar() {   # файлы рабочего дерева так, как их видит git (tracked и новые не игнорируемые) — потоком tar
  git ls-files -z --cached --others --exclude-standard | tar --null --ignore-failed-read -T - -cf -
}

run_backend() {
  [ $# -eq 0 ] && set -- tests -q -n auto     # без аргументов — полный набор (ворота перед коммитом); с аргументами — как задано
  tree_tar | docker run -i --rm --name "bot_sanya-check-backend-$$" "$PY_IMAGE" bash -c \
    'mkdir -p /app && tar -xf - -C /app && cd /app/backend && exec python -m pytest "$@"' _ "$@"
}

run_frontend() {
  tree_tar | docker run -i --rm --name "bot_sanya-check-frontend-$$" "$NODE_IMAGE" sh -c \
    'mkdir -p /app && tar -xf - -C /app && cd /app/frontend && npm run lint && npm run build'
}

step() {   # step <название> <команда…>: выполняет и печатает результат с временем
  local name="$1" t0 rc; shift
  t0=$(now)
  "$@"; rc=$?
  if [ "$rc" -eq 0 ]; then echo "==> $name: чисто — $(spent "$(now)" "$t0")"
  else echo "==> $name: НЕ ПРОШЛО (код $rc) — $(spent "$(now)" "$t0")"; fi
  return "$rc"
}

RC_BACKEND=0
RC_FRONTEND=0

acquire_lock "$(basename "$PWD"): $MODE"
# Где лежат Dockerfile.check-*: в репозитории; в копии без них bot-check подставляет свой снимок через CHECK_HOME.
DF="deploy"
if [ -n "${CHECK_HOME:-}" ]; then
  DF="$CHECK_HOME"
  command -v cygpath >/dev/null 2>&1 && DF="$(cygpath -m "$DF")"
fi
case "$MODE" in backend|all) image py "$PY_IMAGE" "$DF/Dockerfile.check-py" ;; esac
case "$MODE" in frontend|all) image node "$NODE_IMAGE" "$DF/Dockerfile.check-node" ;; esac

START=$(now)
case "$MODE" in
  backend) step "бэкенд" run_backend "$@"; RC_BACKEND=$? ;;
  frontend) step "фронтенд (lint + сборка)" run_frontend; RC_FRONTEND=$? ;;
  all)   # по очереди: на 6 ядрах два набора сразу делят те же процессоры и вместе идут не быстрее
    step "бэкенд" run_backend; RC_BACKEND=$?
    step "фронтенд (lint + сборка)" run_frontend; RC_FRONTEND=$?
    ;;
esac
echo "==> всего $(spent "$(now)" "$START")"
[ "$RC_BACKEND" -eq 0 ] && [ "$RC_FRONTEND" -eq 0 ]
