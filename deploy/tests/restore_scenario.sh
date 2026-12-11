#!/usr/bin/env bash
# End-to-end check of deploy/restore.sh — without Docker and without the real installation. A throwaway folder
# plays /opt/bot_sanya (a tiny git history of two versions), `docker` is a stub that only logs its calls, the
# archives are built by the real backend/app/backup.py. Needs bash, git, sqlite3 and python3; from the repository root:
#
#   docker run --rm -v "$PWD:/src:ro" python:3.13-slim bash -c \
#     "apt-get update -qq && apt-get install -y -qq git sqlite3 >/dev/null && bash /src/deploy/tests/restore_scenario.sh"
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export BOT_DIR="$(mktemp -d /tmp/bot-sanya.XXXXXX)"
FAKE="$(mktemp -d /tmp/fakebin.XXXXXX)"
WORK="$(mktemp -d /tmp/restore-work.XXXXXX)"
trap 'rm -rf "$BOT_DIR" "$FAKE" "$WORK"' EXIT

fail() { echo "ПРОВАЛ: $*" >&2; exit 1; }
check() {  # check «что» ожидание факт
  [ "$2" = "$3" ] || fail "$1: ожидалось «$2», получилось «$3»"; echo "  ок — $1"; }
db_value() { sqlite3 "$BOT_DIR/data/bot.db" 'select x from t;'; }
restore() { bash "$@" > "$WORK/out.txt" 2>&1; }
out_has() { grep -q -- "$1" "$WORK/out.txt" || { cat "$WORK/out.txt"; fail "в выводе нет «$1»"; }; }
docker_called() { grep -qxF -- "$1" "$DOCKER_LOG" || fail "docker не вызывался: $1"; }
docker_not_called() { ! grep -qxF -- "$1" "$DOCKER_LOG" || fail "лишний вызов docker: $1"; }

# ---- the docker stub: it only remembers the calls
mkdir -p "$FAKE"
cat > "$FAKE/docker" <<'EOF'
#!/usr/bin/env bash
echo "docker $*" >> "${DOCKER_LOG:?}"
EOF
chmod +x "$FAKE/docker"
export PATH="$FAKE:$PATH"
export DOCKER_LOG="$WORK/docker.log"
: > "$DOCKER_LOG"

# ---- the «installation»: version 1 (v1) and version 2 (v2) that added a file; .env and the override are untracked
mkdir -p "$BOT_DIR/deploy" "$BOT_DIR/data"
cp "$SRC/deploy/restore.sh" "$BOT_DIR/deploy/restore.sh"
git -C "$BOT_DIR" init -q
git -C "$BOT_DIR" config user.email t@example.test
git -C "$BOT_DIR" config user.name test
printf 'services:\n  app:\n    build: .\n' > "$BOT_DIR/docker-compose.yml"
printf 'SECRET-TOKEN\n' > "$BOT_DIR/.env"
printf 'override of the neighbour project\n' > "$BOT_DIR/docker-compose.override.yml"
printf 'version = 1\n' > "$BOT_DIR/app.py"
printf 'kept\n' > "$BOT_DIR/keep.txt"
printf 'data/\n.env\n' > "$BOT_DIR/.gitignore"
git -C "$BOT_DIR" add -A && git -C "$BOT_DIR" commit -qm v1
V1="$(git -C "$BOT_DIR" rev-parse HEAD)"
printf 'version = 2\n' > "$BOT_DIR/app.py"
mkdir "$BOT_DIR/extra" && printf 'new\n' > "$BOT_DIR/extra/new.txt"
git -C "$BOT_DIR" add -A && git -C "$BOT_DIR" commit -qm v2
V2="$(git -C "$BOT_DIR" rev-parse HEAD)"

sqlite3 "$BOT_DIR/data/bot.db" "create table t(x); insert into t values ('NEW');"
sqlite3 "$WORK/old.db" "create table t(x); insert into t values ('OLD');"

# ---- the archives: a good one (v1 + OLD) and a damaged one (the checksum of the base in the manifest is wrong)
python3 - "$SRC" "$WORK" "$V1" "$BOT_DIR" <<'PY'
import datetime, importlib.util, io, json, pathlib, sqlite3, subprocess, sys, tarfile
src, work, v1, bot = sys.argv[1:5]
spec = importlib.util.spec_from_file_location("backup", f"{src}/backend/app/backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)
w = pathlib.Path(work)
code = subprocess.run(["git", "-C", bot, "archive", "--format=tar.gz", v1], check=True, capture_output=True).stdout
db_old = (w / "old.db").read_bytes()
good, _ = backup.build(db_old, code, v1, "example.test", datetime.datetime(2026, 12, 9, 4, 0, 2), None)
(w / "good.tar.gz").write_bytes(good)
with tarfile.open(fileobj=io.BytesIO(good)) as tf:
    files = {m.name: tf.extractfile(m).read() for m in tf.getmembers()}
manifest = json.loads(files["MANIFEST.json"])
manifest["sha256"]["bot.db"] = "0" * 64
files["MANIFEST.json"] = json.dumps(manifest).encode()
with tarfile.open(w / "damaged.tar.gz", "w:gz") as tf:
    for name, data in files.items():
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
PY
mkdir "$BOT_DIR/data/backups"
ARCHIVE=backup-20261209-040002.tar.gz
cp "$WORK/good.tar.gz" "$BOT_DIR/data/backups/$ARCHIVE"

echo "1. Отказ (пустой ответ, закрытый ввод) ничего не меняет"
bash "$BOT_DIR/deploy/restore.sh" latest < /dev/null > "$WORK/out.txt" 2>&1 || { cat "$WORK/out.txt"; fail "отказ завершился ошибкой"; }
out_has "Отменено"
check "программа после отказа" "version = 2" "$(cat "$BOT_DIR/app.py")"

echo "2. latest --code-only: программа возвращается, база и нетронутые файлы на месте"
restore "$BOT_DIR/deploy/restore.sh" latest --code-only --yes || { cat "$WORK/out.txt"; fail "code-only не выполнен"; }
out_has "Готово"
check "программа" "version = 1" "$(cat "$BOT_DIR/app.py")"
check "файл, добавленный во второй версии, убран" "no" "$([ -e "$BOT_DIR/extra/new.txt" ] && echo yes || echo no)"
check "база не тронута" "NEW" "$(db_value)"
check ".env не тронут" "SECRET-TOKEN" "$(cat "$BOT_DIR/.env")"
check "файл соседнего проекта не тронут" "yes" "$([ -f "$BOT_DIR/docker-compose.override.yml" ] && echo yes || echo no)"
docker_not_called "docker compose stop app"
docker_called "docker compose up -d --build"

echo "3. --db-only по пути к архиву: база возвращается, программа остаётся, прежнее состояние сохранено"
git -C "$BOT_DIR" reset -q --hard "$V2"
restore "$BOT_DIR/deploy/restore.sh" "$BOT_DIR/data/backups/$ARCHIVE" --db-only --yes || { cat "$WORK/out.txt"; fail "db-only не выполнен"; }
check "база" "OLD" "$(db_value)"
check "программа" "version = 2" "$(cat "$BOT_DIR/app.py")"
docker_called "docker compose stop app"
POINT="$(ls -1dt "$BOT_DIR"/data/restore-points/*/ | head -n 1)"
check "прежняя база сохранена" "NEW" "$(sqlite3 "$POINT/bot.db" 'select x from t;')"
check "прежний коммит записан" "$V2" "$(cat "$POINT/commit.txt")"

echo "4. Полное восстановление из распакованного архива — как в инструкции"
mkdir -p "$WORK/root/restore" && tar xzf "$WORK/good.tar.gz" -C "$WORK/root/restore"
restore "$WORK/root/restore/restore.sh" --yes || { cat "$WORK/out.txt"; fail "восстановление из архива не выполнено"; }
check "программа" "version = 1" "$(cat "$BOT_DIR/app.py")"
check "база" "OLD" "$(db_value)"
check ".env не тронут" "SECRET-TOKEN" "$(cat "$BOT_DIR/.env")"

echo "5. Битый архив отклоняется до любого изменения"
if restore "$WORK/root/restore/restore.sh" "$WORK/damaged.tar.gz" --yes; then fail "битый архив принят"; fi
out_has "контрольная сумма"
check "программа осталась" "version = 1" "$(cat "$BOT_DIR/app.py")"
check "база осталась" "OLD" "$(db_value)"

echo "6. Ответ «д» на вопросе — восстановление идёт"
restore "$BOT_DIR/deploy/restore.sh" latest --code-only <<< "д" || { cat "$WORK/out.txt"; fail "ответ «д» не принят"; }
out_has "Готово"

echo "7. Коммита нет в локальной истории (папка создана заново) — файлы раскладываются из архива"
rm -rf "$BOT_DIR/.git"
git -C "$BOT_DIR" init -q
git -C "$BOT_DIR" config user.email t@example.test
git -C "$BOT_DIR" config user.name test
printf 'version = 9\n' > "$BOT_DIR/app.py"
git -C "$BOT_DIR" add -A -f .env >/dev/null && git -C "$BOT_DIR" commit -qm other
restore "$WORK/root/restore/restore.sh" --code-only --yes || { cat "$WORK/out.txt"; fail "восстановление без истории не выполнено"; }
out_has "нет в локальной истории"
check "файлы из архива" "version = 1" "$(cat "$BOT_DIR/app.py")"
check ".env выжил, хотя был в списке отслеживаемых" "SECRET-TOKEN" "$(cat "$BOT_DIR/.env")"
check "база не тронута" "OLD" "$(db_value)"

echo "8. latest без архивов на сервере — понятный отказ"
rm "$BOT_DIR/data/backups/$ARCHIVE"
if restore "$WORK/root/restore/restore.sh" latest; then fail "latest без архивов прошёл"; fi
out_has "нет архивов"
check "программа осталась" "version = 1" "$(cat "$BOT_DIR/app.py")"

echo "9. Копия базы перед обновлением (готовый файл .db) — возвращается только база, программа не трогается"
PRE="$BOT_DIR/data/backups/pre-deploy/pre-deploy-20261211-031500-58c318f-s76.db"
mkdir -p "$BOT_DIR/data/backups/pre-deploy"
sqlite3 "$PRE" "create table t(x); insert into t values('BEFORE');"
restore "$BOT_DIR/deploy/restore.sh" "$PRE" --yes || { cat "$WORK/out.txt"; fail "копия перед обновлением не восстановлена"; }
out_has "программа не трогается"
check "база" "BEFORE" "$(db_value)"
check "программа" "version = 1" "$(cat "$BOT_DIR/app.py")"
check "программу не собирали заново" "no" "$([ -e "$BOT_DIR/extra/new.txt" ] && echo yes || echo no)"
docker_called "docker compose stop app"

echo "10. Повреждённый и пустой файлы .db отклоняются до любого изменения"
printf 'this is not a database' > "$WORK/bad.db"
if restore "$BOT_DIR/deploy/restore.sh" "$WORK/bad.db" --yes; then fail "битый файл .db принят"; fi
out_has "копия базы повреждена"
sqlite3 "$WORK/empty.db" 'select 1;' >/dev/null
if restore "$BOT_DIR/deploy/restore.sh" "$WORK/empty.db" --yes; then fail "файл без таблиц принят"; fi
out_has "нет таблиц"
check "база осталась" "BEFORE" "$(db_value)"
check "программа осталась" "version = 1" "$(cat "$BOT_DIR/app.py")"

echo "11. --code <коммит>: откат программы к прежней версии без архива — база не трогается"
# the server now runs the «bad» version; the previous one is in its history, as after a normal update
docker_new_calls() { tail -n +"$((BEFORE_DOCKER + 1))" "$DOCKER_LOG"; }
git -C "$BOT_DIR" add -A >/dev/null && git -C "$BOT_DIR" commit -qm previous
PREV="$(git -C "$BOT_DIR" rev-parse HEAD)"
printf 'version = 3\n' > "$BOT_DIR/app.py" && rm "$BOT_DIR/keep.txt"
git -C "$BOT_DIR" add -A >/dev/null && git -C "$BOT_DIR" commit -qm bad
BAD="$(git -C "$BOT_DIR" rev-parse HEAD)"
BEFORE_DOCKER="$(wc -l < "$DOCKER_LOG")"
restore "$BOT_DIR/deploy/restore.sh" --code "${PREV:0:7}" --yes || { cat "$WORK/out.txt"; fail "откат --code не выполнен"; }
out_has "Программа вернётся к версии ${PREV:0:7}"
out_has "Готово"
check "программа" "version = 1" "$(cat "$BOT_DIR/app.py")"
check "файл, убранный плохой версией, вернулся" "kept" "$(cat "$BOT_DIR/keep.txt")"
check "деревья одинаковы" "same" "$(git -C "$BOT_DIR" diff --quiet "$PREV" && echo same || echo differs)"
check "база не тронута" "BEFORE" "$(db_value)"
check ".env не тронут" "SECRET-TOKEN" "$(cat "$BOT_DIR/.env")"
check "docker: только запуск, без остановки" "docker compose up -d --build" "$(docker_new_calls)"
check "прежний коммит записан" "$BAD" "$(cat "$(ls -1dt "$BOT_DIR"/data/restore-points/*/ | head -n 1)commit.txt")"

echo "12. --code с чужим коммитом, без коммита и вместе с копией — отказ до любого изменения"
BEFORE_DOCKER="$(wc -l < "$DOCKER_LOG")"
if restore "$BOT_DIR/deploy/restore.sh" --code deadbeef --yes; then fail "чужой коммит принят"; fi
out_has "нет в локальной истории"
if restore "$BOT_DIR/deploy/restore.sh" --code; then fail "--code без коммита прошёл"; fi
out_has "укажите коммит"
if restore "$BOT_DIR/deploy/restore.sh" --code "$PREV" "$PRE"; then fail "--code вместе с копией прошёл"; fi
out_has "двумя запусками"
check "программа осталась" "version = 1" "$(cat "$BOT_DIR/app.py")"
check "docker не вызывался" "" "$(docker_new_calls)"

echo "13. Копия перед обновлением называет версию и подсказывает порядок отката"
restore "$BOT_DIR/deploy/restore.sh" "$PRE" --yes || { cat "$WORK/out.txt"; fail "копия перед обновлением не восстановлена"; }
out_has "Версия: 58c318f"
out_has "--code 58c318f — до базы, не после"
check "база" "BEFORE" "$(db_value)"

echo
echo "Все сценарии восстановления пройдены."
