#!/usr/bin/env bash
# One-shot installer for a fresh Ubuntu 22.04–26.04 VPS (run as root).
#
#   bash install.sh
#
# Asks for the bot token, admin IDs and (for the private repo) a GitHub token,
# then installs Docker, clones the project to /opt/bot_sanya and starts it.
# Without a domain it uses <ip>.sslip.io — a free name that resolves to the server IP,
# so Caddy can still get a real HTTPS certificate. Re-running the script updates the app.
set -euo pipefail
export GIT_TERMINAL_PROMPT=0  # never hang on a git password prompt

REPO="Grossmanban/bot_sanya"
BRANCH="${BRANCH:-claude/schedule-bot-miniapp}"
DIR="/opt/bot_sanya"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mОшибка: %s\033[0m\n' "$*" >&2; exit 1; }

# 09.12: one deploy at a time. Two agents (the server session and the Windows machine) launch this script over SSH;
# started together, they both recreated bot_sanya-app-1 and one died on a container name conflict. A second launch
# waits for the first for up to 30 minutes and then makes its own run.
mkdir -p /var/lock
exec 9>/var/lock/bot_sanya_deploy.lock
flock -w 1800 9 || die "другая выкладка идёт дольше 30 минут — попробуйте позже"

# 09.12: containers running before the deploy, to name the ones that are not running after it. That day dockerd
# crashed with SIGSEGV while an agent ran `docker buildx history` by hand on the server: all seven containers of the
# box stopped. The bot came back with the next deploy, the neighbour project's (Wakeup) stayed down for hours —
# nobody looked. The script never starts or stops foreign containers; it only reports them.
RUNNING_BEFORE="$(docker ps --format '{{.Names}}' 2>/dev/null | sort || true)"
report_stopped() {
  local stopped
  stopped="$(comm -23 <(printf '%s\n' "$RUNNING_BEFORE") <(docker ps --format '{{.Names}}' 2>/dev/null | sort) \
    | tr '\n' ' ' || true)"
  [ -z "${stopped// /}" ] || say "Внимание: контейнеры, которые работали до выкладки, сейчас остановлены: ${stopped}— скрипт их не трогает, сообщите владельцу"
}

# 10.12 (переезд на новый сервер, слово владельца «настрой все защиты»): чистка диска ДО проверки места и до сборки.
# Раньше она шла только после успешной выкладки — на почти полном диске защита останавливала выкладку, а чистка,
# которая могла бы освободить место, не запускалась (дедлок 09.12). Каждая строка переживает сбой; чужие образы
# (Wakeup) и работающие контейнеры не трогаются. Та же функция вызывается после успешной выкладки.
clean_disk() {
  docker image prune -f >/dev/null 2>&1 || true                 # images that lost their tag at a rebuild
  # Build cache: buildx prunes what it can (max-used-space since buildx 0.30). On Docker 29 with the containerd
  # image store every cache record is SHARED and prune returns 0 B (diagnosed 10.12) — the line stays for the
  # stores where it works; the real growth stopper is building on the owner's PC (deploy/pc-build.sh, SKIP_BUILD).
  if docker buildx version >/dev/null 2>&1; then
    docker buildx prune -f --max-used-space 1500MB >/dev/null 2>&1 || true
  fi
  docker builder prune -f >/dev/null 2>&1 || true
  # Safety images of this bot: the three newest stay whatever their age, older than 14 days go — a rollback to a
  # five-week-old program with today's database makes no sense (restore.sh and the daily archive replace them).
  cutoff="$(date -d '14 days ago' +%F 2>/dev/null || echo 0000-00-00)"
  docker images bot_sanya-app --format '{{.CreatedAt}}|{{.Tag}}' 2>/dev/null | awk -F'|' '$2 ~ /^rollback-/ {print $1"|"$2}' \
    | sort -r | awk -F'|' -v cut="$cutoff" 'NR > 3 || substr($1, 1, 10) < cut {print $2}' \
    | while read -r tag; do docker rmi "bot_sanya-app:$tag" >/dev/null 2>&1 || true; done || true
  journalctl --vacuum-time=14d --vacuum-size=300M >/dev/null 2>&1 || true
  apt-get clean >/dev/null 2>&1 || true
}
if command -v docker >/dev/null 2>&1; then
  clean_disk
fi

# 09.12: a deploy writes to disk (≈160 MB of build cache, up to ≈1 GB after a cold build) and the database lives on the
# same disk. Below 1.5 GB free the script stops before changing anything: a database on a full disk is worse than a
# deploy that did not happen. MIN_FREE_MB=0 turns the check off — only by the owner's word.
die_if_disk_full() {  # argument: free MB on /
  local min="${MIN_FREE_MB:-1500}"
  case "$1" in ''|*[!0-9]*) return 0;; esac
  [ "$1" -ge "$min" ] || die "на диске свободно $1 МБ — это меньше $min МБ. Выкладка остановлена, ничего не изменено: сообщите заказчику (решение по диску — страница 21 документации)"
}
die_if_disk_full "$(df -Pm / 2>/dev/null | awk 'NR == 2 {print $4}' || true)"

# 10.12: сборка на ПК владельца (deploy/pc-build.sh) — образ уже загружен на сервер, сборка не нужна.
# Страховка от рассинхрона: образ обязан быть собран из того же коммита, что выкладывается.
skip_build_check() {  # $1 — метка bot.commit образа, $2 — HEAD репозитория
  [ "${SKIP_BUILD:-0}" = "1" ] || return 0
  { [ -n "$1" ] && [ "$1" = "$2" ]; } || die "SKIP_BUILD=1: образ bot_sanya-app собран из другого коммита («${1:-нет метки}» ≠ «$2») — пересоберите образ на ПК: bash deploy/pc-build.sh"
}

# 18.12 (решение владельца): на уже настроенном сервере пакеты не трогаем. Раньше apt-get update и установка git,
# curl, sqlite3 и buildx шли на каждой выкладке — 10–30 секунд и списки пакетов (+160 МБ) всякий раз заново, хотя
# всё давно стоит. Списки обновляются и пакеты ставятся, только когда чего-то не хватает.
ensure_system_packages() {
  if command -v git >/dev/null 2>&1 && command -v curl >/dev/null 2>&1 && command -v sqlite3 >/dev/null 2>&1 \
     && command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1 && docker buildx version >/dev/null 2>&1; then
    say "Docker, git и sqlite3 на месте — пакеты не трогаю"
    return 0
  fi
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq git curl ca-certificates sqlite3 >/dev/null
  if ! command -v docker >/dev/null; then
    apt-get install -y -qq docker.io >/dev/null
  fi
  if ! docker compose version >/dev/null 2>&1; then
    apt-get install -y -qq docker-compose-v2 >/dev/null 2>&1 || apt-get install -y -qq docker-compose-plugin >/dev/null 2>&1 \
      || die "не удалось поставить docker compose"
  fi
  # 09.12: docker.io 29 comes without buildx. With `docker builder prune` alone (every deploy since 30.11) the build
  # cache grew by hundreds of megabytes per deploy and each prune returned 0 B (9 GB on 09.12). The plugin is small,
  # depends on docker.io alone and is needed for `docker buildx prune` below.
  apt-get install -y -qq docker-buildx >/dev/null 2>&1 || apt-get install -y -qq docker-buildx-plugin >/dev/null 2>&1 || true
}

# 11.12 (ТЗ «финансовая система владельца», §2): копия базы перед каждым обновлением. Новая версия меняет базу при
# старте (миграции — список MIGRATIONS в backend/app/db.py), а ежедневная копия делается только в 04:00: сбой
# миграции стоил бы суток данных. Копия — штатным sqlite3 (.backup: целостный снимок работающей базы, журнал WAL
# входит в копию), лежит в data/backups/pre-deploy/, хранятся пять последних. Вернуть базу из копии:
#   bash deploy/restore.sh data/backups/pre-deploy/<файл>.db      (страница 21 документации)
# Не получилось — выкладка всё равно идёт (как раньше, когда копии не было вовсе), но пишет об этом громко.
pre_deploy_backup() {
  local db="$DIR/data/bot.db" dir="$DIR/data/backups/pre-deploy" target version schema check old
  [ -f "$db" ] || { echo "базы ещё нет — копировать нечего"; return 0; }
  if ! command -v sqlite3 >/dev/null 2>&1; then
    echo "Внимание: нет sqlite3 — копия базы перед обновлением не создана"; return 0
  fi
  mkdir -p "$dir"
  # the version that wrote the database is the one still running: the checkout is already the new one
  version="$(docker inspect -f '{{index .Config.Labels "bot.commit"}}' bot_sanya-app-1 2>/dev/null || true)"
  target="$dir/pre-deploy-$(date +%Y%m%d-%H%M%S)${version:+-${version:0:7}}.db"
  if ! sqlite3 "$db" ".timeout 10000" ".backup '$target'" 2>/dev/null; then
    rm -f "$target"
    echo "Внимание: копия базы перед обновлением не создана (sqlite3 не смог прочитать базу)"; return 0
  fi
  check="$(sqlite3 "$target" 'PRAGMA quick_check;' 2>/dev/null | head -n 1 || true)"
  if [ "$check" != "ok" ]; then
    rm -f "$target"
    echo "Внимание: копия базы перед обновлением не создана (проверка копии: ${check:-нет ответа})"; return 0
  fi
  chmod 600 "$target"
  schema="$(sqlite3 "$target" 'PRAGMA user_version;' 2>/dev/null || true)"
  case "$schema" in ''|*[!0-9]*) ;; *) mv "$target" "${target%.db}-s$schema.db"; target="${target%.db}-s$schema.db" ;; esac
  # the five newest are enough
  for old in $(ls -1 "$dir"/pre-deploy-*.db 2>/dev/null | sort | head -n -5); do rm -f -- "$old"; done
  echo "Копия базы перед обновлением: $target"
}

[ "$(id -u)" -eq 0 ] || die "запустите от root (sudo -i)"
command -v apt-get >/dev/null || die "нужна Ubuntu/Debian"

say "Проверяю доступ к Telegram API"
if ! curl -s -m 15 -o /dev/null https://api.telegram.org; then
  die "сервер не достаёт до api.telegram.org — бот здесь работать не сможет. Нужен другой сервер или прокси."
fi

say "Swap (сборке фронтенда нужно ~1.5 ГБ памяти)"
if [ "$(swapon --show --noheadings | wc -l)" -eq 0 ] && [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 3000000 ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  echo "swap 2G включён"
else
  echo "swap не нужен или уже есть"
fi

say "Устанавливаю Docker и git"
ensure_system_packages
# Docker Hub is sometimes unreachable from Russian networks: add Google's public mirror as a fallback.
# 10.12 (переезд): container logs are rotated too — without a limit a chatty container grows json-file logs forever.
if [ ! -f /etc/docker/daemon.json ]; then
  mkdir -p /etc/docker
  echo '{ "registry-mirrors": ["https://mirror.gcr.io"], "log-driver": "json-file", "log-opts": { "max-size": "50m", "max-file": "3" } }' > /etc/docker/daemon.json
fi
systemctl enable --now docker >/dev/null
# 09.12: Docker is restarted only when daemon.json has just been written or changed. Since the first installer
# (14.10) the restart ran on every launch — five times on 09.12 alone. A planned restart stops every container of
# the box for some seconds, the neighbour project's (Wakeup) included; they come back by their restart policy.
# The checksum file remembers the content the daemon was last restarted for; its first run here restarts once.
DAEMON_SUM=/etc/docker/daemon.json.sum
daemon_sum() { sha256sum /etc/docker/daemon.json | cut -d' ' -f1; }
if [ "$(daemon_sum)" != "$(cat "$DAEMON_SUM" 2>/dev/null)" ]; then
  daemon_sum > "$DAEMON_SUM"
  systemctl restart docker
fi

say "Скачиваю проект"
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch -q origin "$BRANCH" && git -C "$DIR" checkout -q "$BRANCH" && git -C "$DIR" reset -q --hard "origin/$BRANCH"
else
  if ! git ls-remote "https://github.com/$REPO.git" >/dev/null 2>&1; then
    echo "Репозиторий приватный. Нужен GitHub-токен только на чтение:"
    echo "  github.com → Settings → Developer settings → Fine-grained tokens → Generate,"
    echo "  Repository access: только $REPO, Permissions → Contents: Read-only."
    read -rsp "GitHub токен: " GH_TOKEN; echo
    URL="https://x-access-token:${GH_TOKEN}@github.com/$REPO.git"
  else
    URL="https://github.com/$REPO.git"
  fi
  if [ -d "$DIR" ]; then
    # 10.12 (переезд): папка могла быть создана заранее под перенесённый .env — git clone в непустую папку
    # не идёт; разворачиваем репозиторий в существующей папке, .env остаётся нетронутым
    git -C "$DIR" init -q
    git -C "$DIR" remote add origin "$URL" 2>/dev/null || git -C "$DIR" remote set-url origin "$URL"
    git -C "$DIR" fetch -q origin "$BRANCH" && git -C "$DIR" checkout -q -B "$BRANCH" "origin/$BRANCH" \
      || die "не удалось скачать репозиторий (проверьте токен)"
  else
    git clone -q --branch "$BRANCH" "$URL" "$DIR" || die "не удалось скачать репозиторий (проверьте токен)"
  fi
  # don't keep the token in .git/config; updates will ask again
  git -C "$DIR" remote set-url origin "https://github.com/$REPO.git"
fi
cd "$DIR"

say "Настройки"
if [ ! -f .env ]; then
  read -rsp "Токен бота от @BotFather: " BOT_TOKEN; echo
  read -rp "Telegram ID админов через запятую (свой ID: @userinfobot): " ADMIN_IDS
  IP="$(curl -s -m 10 https://api.ipify.org || curl -s -m 10 https://ifconfig.me)"
  [ -n "$IP" ] || die "не удалось определить внешний IP"
  DEFAULT_DOMAIN="$(echo "$IP" | tr '.' '-').sslip.io"
  read -rp "Домен [Enter = $DEFAULT_DOMAIN]: " DOMAIN
  DOMAIN="${DOMAIN:-$DEFAULT_DOMAIN}"
  cat > .env <<EOF
BOT_TOKEN=$BOT_TOKEN
ADMIN_IDS=$ADMIN_IDS
DOMAIN=$DOMAIN
WEBAPP_URL=https://$DOMAIN
TIMEZONE=Europe/Moscow
EOF
  chmod 600 .env
else
  echo ".env уже есть — оставляю как есть"
fi
DOMAIN="$(grep '^DOMAIN=' .env | cut -d= -f2)"

if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null
fi

mkdir -p data
# 11.12: the database as the running version left it — before the new one starts and migrates it
say "Копия базы перед обновлением"
pre_deploy_backup

if [ "${SKIP_BUILD:-0}" = "1" ]; then
  say "Запускаю загруженный образ (сборка на ПК, SKIP_BUILD=1)"
  skip_build_check "$(docker image inspect bot_sanya-app:latest --format '{{index .Config.Labels "bot.commit"}}' 2>/dev/null || true)" "$(git rev-parse HEAD)"
  docker compose up -d --no-build
else
  say "Собираю и запускаю (первый раз — несколько минут)"
  docker compose up -d --build
fi

say "Ежедневный бэкап базы в 04:00 (храним 14 копий в $DIR/data/backups)"
echo "0 4 * * * root cd $DIR && docker compose exec -T app python scripts/backup.py /data/backups >/dev/null 2>&1" \
  > /etc/cron.d/bot_sanya_backup

# 10.12 (переезд, слово владельца): регулярная гигиена диска между выкладками — воскресенье 05:00.
# Те же штатные команды, что в clean_disk; чужие образы и контейнеры не трогаются.
say "Еженедельная гигиена диска (воскресенье 05:00)"
echo "0 5 * * 0 root docker image prune -f >/dev/null 2>&1; docker buildx prune -f --max-used-space 1500MB >/dev/null 2>&1; docker builder prune -f >/dev/null 2>&1; journalctl --vacuum-time=14d --vacuum-size=300M >/dev/null 2>&1; apt-get clean >/dev/null 2>&1" \
  > /etc/cron.d/bot_sanya_hygiene

say "Жду HTTPS-сертификат"
for _ in $(seq 1 30); do
  if curl -s -m 5 -o /dev/null "https://$DOMAIN/healthz"; then
    # 30.11 + 09.12 + 10.12: disk hygiene after a successful deploy — the same clean_disk that ran before the
    # deploy (every line survives a failure; the images of the neighbour project are not touched).
    say "Чищу диск"
    clean_disk

    # The code of the deployed version — for the daily archive to the owners (app/backup.py reads it at 04:00)
    say "Архив кода для резервной копии"
    mkdir -p data/backups
    if git archive --format=tar.gz -o data/backups/code-latest.tar.gz HEAD && git rev-parse HEAD > data/backups/code-latest.sha; then
      echo "data/backups/code-latest.tar.gz готов"
    else
      echo "Архив кода не создан — резервная копия уйдёт без кода"
    fi
    report_stopped
    printf '\n\033[1;32mГотово!\033[0m Mini App: https://%s\nНапишите боту /start.\n' "$DOMAIN"
    exit 0
  fi
  sleep 4
done
report_stopped
echo "Приложение запущено, но https://$DOMAIN пока не отвечает. Логи: cd $DIR && docker compose logs --tail=50"
