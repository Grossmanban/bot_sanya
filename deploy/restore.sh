#!/usr/bin/env bash
# Emergency restore of the bot from a daily backup archive — the one the owners get in Telegram at 04:00
# (backend/app/backup.py; the manual «Как восстановить.txt» travels inside the archive).
#
#   bash restore.sh latest                              # the newest archive kept on the server
#   bash restore.sh /root/backup-20261209-040002.tar.gz # an archive downloaded from Telegram
#   bash /root/restore/restore.sh                       # the archive is already unpacked next to the script
#     --code-only   return the program only (after a bad update): the database is not touched
#     --db-only     return the data only: the program is not touched
#     --yes         no confirmation question
#
# Works both from the unpacked archive (/root/restore/restore.sh) and from the installation
# (/opt/bot_sanya/deploy/restore.sh). Verifies the checksums first, saves the current state to
# data/restore-points/ and only then changes anything. .env, data/media and the containers of other
# projects are never touched. A failed deploy's bad version stays on GitHub: the next install.sh
# brings it back unless it is fixed or reverted there (the manual says so too).
set -euo pipefail

DIR="${BOT_DIR:-/opt/bot_sanya}"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mОшибка: %s\033[0m\n' "$*" >&2; exit 1; }

MODE=both
YES=0
SRC=""
while [ $# -gt 0 ]; do
  case "$1" in
    --code-only) MODE=code ;;
    --db-only) MODE=db ;;
    --yes|-y) YES=1 ;;
    -h|--help) sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "неизвестный ключ: $1 (доступны --code-only, --db-only, --yes)" ;;
    *) if [ -n "$SRC" ]; then die "непонятный аргумент: $1"; fi; SRC="$1" ;;
  esac
  shift
done

[ "$(id -u)" -eq 0 ] || die "запустите от root"
[ -f "$DIR/docker-compose.yml" ] || die "нет $DIR/docker-compose.yml. На новом сервере сначала установите бота: bash deploy/install.sh"
command -v docker >/dev/null 2>&1 || die "не найден docker"
command -v python3 >/dev/null 2>&1 || die "не найден python3"

# No argument, started from the unpacked archive (bash /root/restore/restore.sh): restore from that very folder
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "$SRC" = "latest" ]; then
  SRC="$(find "$DIR/data/backups" -maxdepth 1 -name 'backup-*.tar.gz' 2>/dev/null | sort | tail -n 1 || true)"
  [ -n "$SRC" ] || die "в $DIR/data/backups нет архивов — возьмите архив из Telegram и укажите путь к нему"
elif [ -z "$SRC" ]; then
  [ -f "$HERE/MANIFEST.json" ] || die "рядом со скриптом нет MANIFEST.json: укажите путь к архиву или latest"
  SRC="$HERE"
fi
[ -f "$SRC" ] || [ "$SRC" = "$HERE" ] || die "архив не найден: $SRC"

WORK="$(mktemp -d /tmp/bot-restore.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
if [ "$SRC" = "$HERE" ]; then cp -r "$HERE/." "$WORK/"; else tar xzf "$SRC" -C "$WORK"; fi

# The manifest and the checksums: a damaged archive is refused before anything is touched
if ! python3 - "$WORK" > "$WORK/.verify" <<'PY'
import hashlib, json, pathlib, shlex, sys
w = pathlib.Path(sys.argv[1])
m = json.loads((w / "MANIFEST.json").read_text(encoding="utf-8"))
def ok(name):
    p = w / name
    return int(bool(name) and p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == m["sha256"].get(name))
print(f"DB_OK={ok(m.get('db'))}; CODE_OK={ok(m.get('code'))}; "
      f"CREATED={shlex.quote(str(m.get('created_at', '-')))}; COMMIT={shlex.quote(str(m.get('commit') or ''))}")
PY
then
  die "не удалось проверить архив: манифеста нет или он повреждён ($SRC)"
fi
. "$WORK/.verify"
[ "$DB_OK" = 1 ] || die "файл базы в архиве повреждён (контрольная сумма не сошлась). Возьмите другой архив"
[ "$MODE" = db ] || [ "$CODE_OK" = 1 ] || die "кода бота в архиве нет или он повреждён. Возьмите другой архив"

say "Восстановление бота"
echo "  Архив:  $SRC"
echo "  Создан: $CREATED"
echo "  Версия: ${COMMIT:-не указана}"
case "$MODE" in
  code) echo "  Программа вернётся к версии из архива. База не трогается." ;;
  db) echo "  База вернётся к состоянию на момент архива. Программа не трогается." ;;
  both) echo "  Программа и база вернутся к состоянию на момент архива." ;;
esac
echo "  Прежнее состояние будет сохранено в $DIR/data/restore-points/"
if [ "$YES" != 1 ]; then
  read -rp "Продолжить? [д/Н] " answer || answer=""      # a closed input is an answer too: «no»
  case "$answer" in
    д|Д|yes|YES|да|Да|y|Y) ;;
    *) echo "Отменено: ничего не изменено."; exit 0 ;;
  esac
fi

POINT="$DIR/data/restore-points/$(date +%Y%m%d-%H%M%S)"
say "Сохраняю прежнее состояние → $POINT"
mkdir -p "$POINT"
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" rev-parse HEAD > "$POINT/commit.txt" 2>/dev/null || true
  git -C "$DIR" status --short > "$POINT/git-status.txt" 2>/dev/null || true
fi
# the five newest points are enough
find "$DIR/data/restore-points" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | sort | head -n -5 \
  | while read -r old; do rm -rf -- "$old"; done || true

if [ "$MODE" != db ]; then
  say "Возвращаю программу"
  if [ -n "$COMMIT" ] && git -C "$DIR" cat-file -e "${COMMIT}^{commit}" 2>/dev/null; then
    # The commit is in the local history: the tree becomes exactly that version; whatever is not tracked
    # (.env, data/, the neighbouring project's compose override) stays where it is
    git -C "$DIR" read-tree -u --reset "$COMMIT"
  else
    echo "Коммит ${COMMIT:-из архива} нет в локальной истории — раскладываю файлы из архива."
    if [ -d "$DIR/.git" ]; then
      # the tracked files go, untracked ones never do (.env* and data/ are guarded on purpose)
      git -C "$DIR" ls-files -z | grep -zv -e '^\.env' -e '^data/' | (cd "$DIR" && xargs -0 -r rm -f --) || true
    fi
    tar xzf "$WORK/code.tar.gz" -C "$DIR"
  fi
fi

if [ "$MODE" != code ]; then
  say "Останавливаю бота и возвращаю базу"
  (cd "$DIR" && docker compose stop app) >/dev/null 2>&1 || true
  for name in bot.db bot.db-wal bot.db-shm; do
    if [ -e "$DIR/data/$name" ]; then mv "$DIR/data/$name" "$POINT/$name"; fi
  done
  mkdir -p "$DIR/data"
  cp "$WORK/bot.db" "$DIR/data/bot.db"
  if command -v sqlite3 >/dev/null 2>&1; then
    check="$(sqlite3 "$DIR/data/bot.db" 'PRAGMA quick_check;' 2>&1 | head -n 1 || true)"
    if [ "$check" != "ok" ]; then
      die "восстановленная база не прошла проверку ($check). Верните прежнюю: mv $POINT/bot.db* $DIR/data/ && cd $DIR && docker compose up -d"
    fi
  fi
fi

say "Собираю и запускаю (несколько минут)"
if ! (cd "$DIR" && docker compose up -d --build); then
  die "сборка не удалась. Прежнее состояние — в $POINT. Логи: cd $DIR && docker compose logs --tail=50"
fi

DOMAIN="$(grep -s '^DOMAIN=' "$DIR/.env" | cut -d= -f2- | tr -d '"\r' || true)"
UP="не проверялось: в .env нет DOMAIN"
if [ -n "$DOMAIN" ]; then
  say "Жду запуска"
  for _ in $(seq 1 45); do
    if curl -s -m 5 -o /dev/null "https://$DOMAIN/healthz" 2>/dev/null; then UP="работает, https://$DOMAIN отвечает"; break; fi
    sleep 4
  done
  [ "$UP" != "не проверялось: в .env нет DOMAIN" ] || UP="запущено, но https://$DOMAIN пока не отвечает — проверьте через минуту"
fi

say "Готово"
echo "  Приложение: $UP"
echo "  Программа: $([ "$MODE" != db ] && echo "версия $COMMIT" || echo "не менялась")"
echo "  База:       $([ "$MODE" != code ] && echo "из архива от $CREATED" || echo "не менялась")"
echo "  Прежнее состояние сохранено: $POINT"
echo
echo "Следующая выкладка (deploy/install.sh) снова возьмёт свежую версию с GitHub: если бот сломался"
echo "из-за обновления, исправьте его или откатите на GitHub, иначе плохая версия вернётся."
