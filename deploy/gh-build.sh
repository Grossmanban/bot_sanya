#!/usr/bin/env bash
# 18.12 (вторая машина, решение владельца): выкладка образом, который собрал GitHub (.github/workflows/build-image.yml).
# Зачем: выкладка не зависит от включённого ПК, Docker Desktop, Tailscale и VPN. GitHub собирает образ на каждый push
# в рабочую ветку и 14 дней хранит его архив («image-<коммит>»); сервер забирает архив и только запускает образ
# (SKIP_BUILD=1: install.sh сверяет метку bot.commit с HEAD). Сервер по-прежнему ничего не собирает (правило 10.12).
# Запуск с сервера — как раньше запускался pc-build.sh (выкладывает сам агент после полного набора проверок, AGENTS.md):
#   ssh root@150.241.88.183 "cd /root/bot_sanya && git fetch -q origin && git reset -q --hard origin/claude/schedule-bot-miniapp && bash deploy/gh-build.sh"
# Убедиться, что образ готов, не выкладывая, — «bash deploy/gh-build.sh check»: ждёт сборку, забирает архив и сверяет
# метку bot.commit по самому архиву; в Docker боя ничего не загружает, контейнеры не трогает, замок не держит.
# Запасной путь, когда GitHub недоступен или сборка не удалась, — deploy/pc-build.sh (сборка на ПК владельца).
# Серверной сборкой без слова владельца не подменять.
set -euo pipefail
export GIT_TERMINAL_PROMPT=0

REPO="${REPO:-Grossmanban/bot_sanya}"
WAIT_MIN="${WAIT_MIN:-15}"          # сколько ждать сборку GitHub (обычно 2–4 минуты после push)
INSTALL="${INSTALL:-/opt/bot_sanya/deploy/install.sh}"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mОшибка: %s\033[0m\n' "$*" >&2; exit 1; }

# 18.12: одна сборка или приёмка образа за раз — тот же замок держат deploy/pc-build.sh и deploy/pc-check.sh.
# До этого два агента могли запустить конвейер одновременно: обе сборки ладили один тег, и одна из выкладок падала
# на сверке метки. Замок освобождается до install.sh: тот держит свой замок выкладки и не должен ждать сам себя.
# режим: без аргумента — выкладка; «check» — только убедиться, что образ готов и тот (см. шапку)
MODE="${1:-deploy}"
case "$MODE" in
  deploy) [ $# -eq 0 ] || die "аргумент один: check (проверить образ без выкладки) или ничего" ;;
  check) ;;
  *) die "неизвестный аргумент «$MODE»: check или ничего" ;;
esac

if [ "$MODE" = deploy ]; then
  mkdir -p /var/lock
  exec 8>/var/lock/bot_sanya_build.lock
  flock -n 8 || die "другая сборка или приёмка образа уже идёт — дождитесь её конца"
fi

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "запускайте из рабочей копии репозитория"
SHA="$(git -C "$ROOT" rev-parse HEAD)"
[ "$(git -C "$ROOT" rev-parse origin/claude/schedule-bot-miniapp 2>/dev/null)" = "$SHA" ] \
  || die "HEAD (${SHA:0:7}) не равен origin/claude/schedule-bot-miniapp — сначала подтяните ветку (команда из шапки)"
if [ "$MODE" = check ]; then say "Проверяю образ коммита ${SHA:0:7} с GitHub (без выкладки)"; else say "Выкладываю коммит ${SHA:0:7} образом с GitHub"; fi

# Токен GitHub берёт помощник учётных данных git (тот же, что делает fetch и push) — в переменную, без вывода.
GH_TOKEN="$({ printf 'protocol=https\nhost=github.com\n\n' | git credential fill 2>/dev/null || true; } | sed -n 's/^password=//p')"
auth=(); [ -n "$GH_TOKEN" ] && auth=(-H "Authorization: token $GH_TOKEN")
api() { curl -sS -m 30 "${auth[@]}" -H "Accept: application/vnd.github+json" "https://api.github.com/repos/$REPO/$1"; }

# одна строка: <запуск> <статус> <итог> сборки build-image для этого коммита или «нет»
run_of_sha() {
  api "actions/runs?head_sha=$SHA&per_page=20" | python3 -c '
import json, sys
sha, name = sys.argv[1], sys.argv[2]
try:
    runs = json.load(sys.stdin).get("workflow_runs", [])
except Exception:
    sys.exit(3)
runs = [r for r in runs if r.get("name") == name and r.get("head_sha") == sha]
if not runs:
    print("нет")
else:
    r = runs[0]
    print(r["id"], r["status"], r.get("conclusion") or "-")
' "$SHA" build-image
}

say "Жду сборку GitHub (до $WAIT_MIN минут)"
deadline=$(( $(date +%s) + WAIT_MIN * 60 ))
while :; do
  line="$(run_of_sha)" || { sleep 5; line="$(run_of_sha)" || die "GitHub API не отвечает. Запасной путь: bash deploy/pc-build.sh"; }
  read -r run_id status conclusion <<<"$line"
  if [ "$run_id" = "нет" ]; then
    [ "$(date +%s)" -lt "$deadline" ] || die "GitHub не начал сборку коммита ${SHA:0:7} за $WAIT_MIN минут. Запасной путь: bash deploy/pc-build.sh"
  elif [ "$status" = "completed" ]; then
    case "$conclusion" in
      success) break ;;
      *) die "сборка GitHub для ${SHA:0:7} закончилась «$conclusion» — https://github.com/$REPO/actions/runs/$run_id. Запасной путь: bash deploy/pc-build.sh" ;;
    esac
  elif [ "$(date +%s)" -ge "$deadline" ]; then
    die "сборка GitHub для ${SHA:0:7} не закончилась за $WAIT_MIN минут ($status). Запасной путь: bash deploy/pc-build.sh"
  fi
  sleep 15
done
echo "Сборка GitHub: выполнена (запуск $run_id)"

say "Забираю образ"
WORK="$(mktemp -d /tmp/gh-image.XXXXXX)"; trap 'rm -rf "$WORK"' EXIT
artifact_id="$(api "actions/runs/$run_id/artifacts" | python3 -c '
import json, sys
name = sys.argv[1]
try:
    arts = json.load(sys.stdin).get("artifacts", [])
except Exception:
    sys.exit(3)
ok = [a for a in arts if a.get("name") == name and not a.get("expired")]
if not ok:
    sys.exit(4)
print(ok[0]["id"])
' "image-$SHA")" || die "у сборки $run_id нет образа image-$SHA (архив хранится 14 дней). Запасной путь: bash deploy/pc-build.sh"
curl -sSL -m 900 "${auth[@]}" -o "$WORK/image.zip" \
  "https://api.github.com/repos/$REPO/actions/artifacts/$artifact_id/zip" \
  || die "не получилось скачать образ (архив $artifact_id). Запасной путь: bash deploy/pc-build.sh"

if [ "$MODE" = check ]; then
  # Метка читается из самого архива: конфигурация образа — небольшой JSON с config.Labels (в архиве docker save
  # она лежит и как <id>.json>, и как blobs/sha256/<digest>), поэтому перебираются небольшие файлы потоком.
  label="$(python3 - "$WORK/image.zip" <<'PY'
import gzip, json, sys, tarfile, zipfile
found = None
with zipfile.ZipFile(sys.argv[1]) as z, z.open("image.tar.gz") as src:
    with gzip.GzipFile(fileobj=src) as gz, tarfile.open(fileobj=gz, mode="r|") as tar:
        for m in tar:
            if not m.isfile() or not 512 <= m.size <= 2000000:
                continue
            try:
                obj = json.load(tar.extractfile(m))
            except Exception:
                continue
            labels = obj.get("config", {}).get("Labels") if isinstance(obj, dict) else None
            if isinstance(labels, dict) and "bot.commit" in labels:
                found = labels["bot.commit"]
                break
if found is None:
    sys.exit(5)
print(found)
PY
  )" || die "в архиве нет метки bot.commit — образ не тот. Запасной путь: bash deploy/pc-build.sh"
  [ "$label" = "$SHA" ] || die "метка образа «$label» ≠ коммиту $SHA — образ не тот. Запасной путь: bash deploy/pc-build.sh"
  say "Образ коммита ${SHA:0:7} готов: сборка GitHub выполнена (запуск $run_id), архив $(( $(stat -c %s "$WORK/image.zip") / 1048576 )) МБ, метка bot.commit == HEAD"
  echo "Без выкладки (check): в Docker сервера ничего не загружено, контейнеры не тронуты."
  echo "Выкладка — bash deploy/gh-build.sh: агент запускает сам после полного набора проверок"
  exit 0
fi

python3 - "$WORK/image.zip" <<'PY' | docker load || die "не получилось загрузить образ из архива. Запасной путь: bash deploy/pc-build.sh"
import shutil, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z, z.open("image.tar.gz") as src:
    shutil.copyfileobj(src, sys.stdout.buffer)
PY

label="$(docker image inspect "bot_sanya-app:$SHA" --format '{{index .Config.Labels "bot.commit"}}' 2>/dev/null || true)"
[ "$label" = "$SHA" ] || die "у полученного образа метка «${label:-нет}» ≠ коммиту — образ не тот. Запасной путь: bash deploy/pc-build.sh"
docker tag "bot_sanya-app:$SHA" bot_sanya-app:latest
# прежний образ теряет тег latest и висит мёртвым грузом — снимаем до проверки диска в install.sh
docker image prune -f >/dev/null 2>&1 || true
# образы прошлых коммитов с тегом-хэшем: остаётся текущий (он же latest), прочие снимаются — слои общие, но хвост рос бы с каждой выкладкой
for tag in $(docker images bot_sanya-app --format '{{.Tag}}' | grep -E '^[0-9a-f]{40}$'); do
  [ "$tag" = "$SHA" ] || docker rmi "bot_sanya-app:$tag" >/dev/null 2>&1 || true
done

say "Запускаю загруженный образ (без сборки на сервере)"
exec 8>&-
SKIP_BUILD=1 bash "$INSTALL"
