#!/usr/bin/env bash
# Check of the stopped-containers report in deploy/install.sh — without Docker. The function report_stopped is taken
# from the script text, `docker ps` is a function with a prepared answer. Needs bash only (Git Bash on Windows too);
# from the repository root:
#
#   bash deploy/tests/install_stopped_report.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/deploy/install.sh"
WORK="$(mktemp -d /tmp/install-report.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
# A Windows checkout has CRLF line ends; bash reads LF only.
tr -d '\r' < "$SRC" > "$WORK/install.sh"

fail() { echo "ПРОВАЛ: $*" >&2; exit 1; }
check() {  # check «что» работали_до работают_сейчас ожидание_в_выводе (пусто — тишина)
  local out
  out="$(RUNNING_BEFORE="$2" FAKE_RUNNING="$3" report_stopped || true)"
  if [ -z "$4" ]; then
    [ -z "$out" ] || { printf 'вывод: «%s»\n' "$out" >&2; fail "$1: ожидалась тишина"; }
  else
    case "$out" in *"$4"*) ;; *) printf 'вывод: «%s»\n' "$out" >&2; fail "$1: в выводе нет «$4»";; esac
  fi
  echo "  ок — $1"
}

bash -n "$WORK/install.sh" || fail "install.sh: синтаксическая ошибка"
say() { printf '==> %s\n' "$*"; }
eval "$(sed -n '/^report_stopped()/,/^}/p' "$WORK/install.sh")"
[ "$(type -t report_stopped)" = function ] || fail "в install.sh нет функции report_stopped"
docker() { [ "$1" = ps ] || return 1; [ -z "${FAKE_RUNNING:-}" ] || printf '%s\n' $FAKE_RUNNING; }

check "свежая установка: до выкладки ничего не работало" "" "" ""
check "ничего не изменилось" "bot_sanya-app-1
bot_sanya-caddy-1" "bot_sanya-app-1 bot_sanya-caddy-1" ""
check "остановился соседний контейнер" "bot_sanya-app-1
bot_sanya-caddy-1
wakeup-db-1" "bot_sanya-app-1 bot_sanya-caddy-1" "wakeup-db-1"
check "Docker не отвечает" "wakeup-bot-1 wakeup-db-1" "" "wakeup-bot-1 wakeup-db-1"
echo "отчёт об остановленных контейнерах: всё прошло"
