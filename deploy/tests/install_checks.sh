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
for fn in report_stopped die_if_disk_full skip_build_check clean_disk pre_deploy_backup ensure_system_packages; do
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

echo "5. Копия базы перед обновлением (pre_deploy_backup)"
rm -rf "$WORK/inst"; mkdir -p "$WORK/inst/data"
DIR="$WORK/inst"
docker() { [ "$1" = inspect ] || return 1; echo "58c318f440acdc3868810f01be5b86cb2ba8d3e1"; }
SQL="$WORK/sqlite3.log"; : > "$SQL"
sqlite3() {  # sqlite3 <база> <аргумент>…: remembers the calls; «.backup 'файл'» makes the copy, the checks answer FAKE_*
  local a t
  shift
  for a in "$@"; do
    printf '%s\n' "$a" >> "$SQL"
    case "$a" in
      ".backup "*) [ -z "${FAKE_BACKUP_FAIL:-}" ] || return 1
        t="${a#".backup "}"; t="${t#\'}"; t="${t%\'}"; : > "$t";;
      "PRAGMA quick_check;") printf '%s\n' "${FAKE_CHECK:-ok}";;
      "PRAGMA user_version;") printf '%s\n' "${FAKE_SCHEMA:-76}";;
    esac
  done
}
copies() { ls -1 "$DIR/data/backups/pre-deploy" 2>/dev/null | wc -l | tr -d ' '; }
backup() {  # backup «что» [ПЕРЕМЕННАЯ=значение…] ожидание — переменные действуют только на этот вызов
  local out name="$1" want="${!#}" v
  shift
  local set=("$@")
  [ "${#set[@]}" -gt 0 ] && unset 'set[${#set[@]}-1]'
  for v in "${set[@]}"; do export "$v"; done
  out="$(pre_deploy_backup 2>&1 || true)"
  for v in "${set[@]}"; do unset "${v%%=*}"; done
  expect "$name" "$out" "$want"
}
expect "базы ещё нет — копировать нечего" "$(pre_deploy_backup)" "копировать нечего"
[ ! -e "$DIR/data/backups" ] || fail "без базы появилась папка копий"
: > "$DIR/data/bot.db"
backup "копия создана" "Копия базы перед обновлением: $DIR/data/backups/pre-deploy/pre-deploy-"
case "$(ls -1 "$DIR"/data/backups/pre-deploy/)" in
  pre-deploy-*-58c318f-s76.db) echo "  ок — в имени копии версия, что писала базу, и номер схемы";;
  *) fail "имя копии не такое: $(ls -1 "$DIR"/data/backups/pre-deploy/)";;
esac
grep -qxF ".timeout 10000" "$SQL" || fail "sqlite3 вызван без ожидания занятой базы"
before="$(copies)"
backup "sqlite3 не смог прочитать базу — предупреждение, копии нет" FAKE_BACKUP_FAIL=1 \
  "Внимание: копия базы перед обновлением не создана (sqlite3"
[ "$(copies)" = "$before" ] || fail "после отказа sqlite3 остался файл копии"
backup "копия не прошла проверку — предупреждение, файл убран" FAKE_CHECK="*** in database main ***" "проверка копии"
[ "$(copies)" = "$before" ] || fail "непроверенная копия осталась лежать"
rm -f "$DIR"/data/backups/pre-deploy/*.db
for d in 01 02 03 04 05; do : > "$DIR/data/backups/pre-deploy/pre-deploy-202601$d-000000-old.db"; done
backup "копия поверх пяти старых" "Копия базы перед обновлением"
[ "$(copies)" = 5 ] || fail "копий должно быть пять, их $(copies)"
[ ! -e "$DIR/data/backups/pre-deploy/pre-deploy-20260101-000000-old.db" ] || fail "самая старая копия не снята"
[ -e "$DIR/data/backups/pre-deploy/pre-deploy-20260105-000000-old.db" ] || fail "снята не самая старая копия"
# bash does not look up a function named `command`, so «no sqlite3» is played out honestly: no stub, no binaries in PATH
expect "нет sqlite3 — предупреждение, выкладка не останавливается" \
  "$( (unset -f sqlite3; PATH=/nonexistent pre_deploy_backup) 2>&1 || true)" "Внимание: нет sqlite3"
echo "6. Пакеты ставятся, только когда чего-то не хватает (ensure_system_packages)"
# git, curl и sqlite3 — заглушки: command -v находит функции, на машине проверки настоящих может не быть
git() { :; }; curl() { :; }; sqlite3() { :; }
SQL="$WORK/apt.log"; : > "$SQL"
apt-get() { printf '%s\n' "$*" >> "$SQL"; }
docker() { case "${1:-}" in compose|buildx) return 0;; *) return 1;; esac; }
: > "$SQL"
expect "всё на месте — пакеты не трогаются" "$(ensure_system_packages 2>&1 || true)" "пакеты не трогаю"
[ ! -s "$SQL" ] || fail "при полном комплекте apt вызван зря: $(tr '\n' ' ' < "$SQL")"
echo "  ок — apt не вызывался"
docker() { case "${1:-}" in compose) return 0;; buildx) [ -z "${FAKE_NO_BUILDX:-}" ];; *) return 1;; esac; }
: > "$SQL"
FAKE_NO_BUILDX=1 ensure_system_packages >/dev/null 2>&1 || true
case "$(head -n 1 "$SQL" 2>/dev/null)" in update*) ;; *)fail "без buildx списки пакетов не обновились: $(tr '\n' ' ' < "$SQL")";; esac
grep -q -- "-qq docker-buildx" "$SQL" || fail "без buildx плагин не ставится: $(tr '\n' ' ' < "$SQL")"
echo "  ок — нет buildx: списки обновлены, плагин ставится"
docker() { case "${1:-}" in compose|buildx) return 0;; *) return 1;; esac; }
: > "$SQL"
apt_fake_install() {  # apt-get с заглушкой: Docker появляется, когда «поставлен» docker.io
  case "$1" in
    update) printf '%s\n' "$*" >> "$SQL"; return 0;;
    install)
      printf '%s\n' "$*" >> "$SQL"
      case "$*" in *docker.io*) docker() { case "${1:-}" in compose|buildx) return 0;; *) return 1;; esac; } ;; esac
      return 0;;
    *) return 100;;
  esac
}
expect "нет Docker — ставится, предупреждений нет" \
  "$( (unset -f docker; PATH=/nonexistent; apt-get() { apt_fake_install "$@"; }; ensure_system_packages) 2>&1 || true)" ""
grep -q -- "docker.io" "$SQL" || fail "без Docker скрипт не поставил docker.io: $(tr '\n' ' ' < "$SQL")"
echo "  ок — нет Docker: docker.io ставится"
: > "$SQL"
docker() { case "${1:-}" in buildx) return 0;; *) return 1;; esac; }
expect "нет docker compose — оба пакета недоступны: остановка" "$( (apt-get() { case "$1" in update) return 0;; esac; return 100; }; ensure_system_packages) 2>&1 || true)" "не удалось поставить docker compose"
echo "  ок — без docker compose выкладка останавливается"
echo "проверки install.sh без Docker: всё прошло"
