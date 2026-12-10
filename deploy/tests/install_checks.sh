#!/usr/bin/env bash
# Checks of two guards in deploy/install.sh — without Docker. The functions are taken from the script text, `docker ps`
# is a function with a prepared answer, the free disk space is passed as an argument. Needs bash only (Git Bash on
# Windows too); from the repository root:
#
#   bash deploy/tests/install_checks.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/deploy/install.sh"
WORK="$(mktemp -d /tmp/install-checks.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
# A Windows checkout has CRLF line ends; bash reads LF only.
tr -d '\r' < "$SRC" > "$WORK/install.sh"

fail() { echo "ПРОВАЛ: $*" >&2; exit 1; }
expect() {  # expect «что» вывод ожидание_в_выводе (пусто — тишина)
  local out="$2" want="$3"
  if [ -z "$want" ]; then
    [ -z "$out" ] || { printf 'вывод: «%s»\n' "$out" >&2; fail "$1: ожидалась тишина"; }
  else
    case "$out" in *"$want"*) ;; *) printf 'вывод: «%s»\n' "$out" >&2; fail "$1: в выводе нет «$want»";; esac
  fi
  echo "  ок — $1"
}

bash -n "$WORK/install.sh" || fail "install.sh: синтаксическая ошибка"
say() { printf '==> %s\n' "$*"; }
die() { echo "DIE: $*"; return 1; }
for fn in report_stopped die_if_disk_full skip_build_check clean_disk; do
  eval "$(sed -n "/^$fn()/,/^}/p" "$WORK/install.sh")"
  [ "$(type -t "$fn")" = function ] || fail "в install.sh нет функции $fn"
done

echo "1. Отчёт об остановленных контейнерах"
docker() { [ "$1" = ps ] || return 1; [ -z "${FAKE_RUNNING:-}" ] || printf '%s\n' $FAKE_RUNNING; }
containers() {  # containers «что» работали_до работают_сейчас ожидание (пусто — тишина)
  expect "$1" "$(RUNNING_BEFORE="$2" FAKE_RUNNING="$3" report_stopped || true)" "$4"
}
containers "свежая установка: до выкладки ничего не работало" "" "" ""
containers "ничего не изменилось" "bot_sanya-app-1
bot_sanya-caddy-1" "bot_sanya-app-1 bot_sanya-caddy-1" ""
containers "остановился соседний контейнер" "bot_sanya-app-1
bot_sanya-caddy-1
wakeup-db-1" "bot_sanya-app-1 bot_sanya-caddy-1" "wakeup-db-1"
containers "Docker не отвечает" "wakeup-bot-1 wakeup-db-1" "" "wakeup-bot-1 wakeup-db-1"

echo "2. Остановка выкладки при почти полном диске"
disk() {  # disk «что» свободно_МБ минимум_МБ (пусто — как в скрипте) ожидание (пусто — тишина)
  local out
  if [ -n "$3" ]; then out="$(MIN_FREE_MB="$3" die_if_disk_full "$2" || true)"
  else out="$(die_if_disk_full "$2" || true)"; fi
  expect "$1" "$out" "$4"
}
disk "свободно 4 ГБ — выкладка идёт" 4000 "" ""
disk "свободно ровно минимум — выкладка идёт" 1500 "" ""
disk "свободно 1499 МБ — остановка" 1499 "" "свободно 1499 МБ"
disk "минимум задан" 2500 3000 "меньше 3000 МБ"
disk "MIN_FREE_MB=0 — проверка выключена" 10 0 ""
disk "df не ответил — проверки нет" "" "" ""

echo "3. SKIP_BUILD: образ с ПК должен быть из того же коммита"
skip() {  # skip «что» SKIP_BUILD метка_образа HEAD ожидание (пусто — тишина)
  local out
  if [ -n "$2" ]; then out="$(SKIP_BUILD="$2" skip_build_check "$3" "$4" || true)"
  else out="$(skip_build_check "$3" "$4" || true)"; fi
  expect "$1" "$out" "$5"
}
skip "обычная выкладка — проверка не мешает" "" "" "abc" ""
skip "метка совпадает с HEAD — выкладка идёт" 1 "abc" "abc" ""
skip "метка другого коммита — остановка" 1 "old" "abc" "другого коммита"
skip "у образа нет метки — остановка" 1 "" "abc" "нет метки"

echo "4. Чистка диска (clean_disk) переживает отказ любой команды"
docker() { return 1; }
journalctl() { return 1; }
apt-get() { return 1; }
expect "все команды чистки упали — функция молчит и не роняет выкладку" "$(clean_disk 2>&1 || true)" ""
# the rmi log goes to a file: the `while read` of the pipeline runs in a subshell, a variable would not survive
docker() {
  case "$1" in
    images) printf '2026-12-10 10:00:00 +0000 UTC|rollback-new\n2026-11-01 10:00:00 +0000 UTC|rollback-old\n';;
    rmi) printf '%s\n' "$2" >> "$WORK/rmi.log";;
    *) return 1;;
  esac
}
clean_disk >/dev/null 2>&1 || true
rmi_log="$(cat "$WORK/rmi.log" 2>/dev/null || true)"
case "$rmi_log" in
  *rollback-old*) case "$rmi_log" in *rollback-new*) fail "свежий страховочный образ снят: $rmi_log";; esac;;
  *) fail "старый страховочный образ не снят: $rmi_log";;
esac
echo "  ок — из страховочных образов снят только старый, свежий остался"
echo "проверки install.sh без Docker: всё прошло"
