#!/usr/bin/env bash
# 10.12: сборка образа бота на Windows-ПК владельца и выкладка без сборки на сервере.
# Зачем: Docker 29 на сервере запирает кэш сборки навсегда (~1 ГБ за выкладку, prune бессилен);
# на ПК места много, сервер только запускает готовый образ. Связь: Tailscale + OpenSSH, ключ без пароля.
# Рабочая копия владельца на ПК НЕ трогается — сборка идёт в отдельном клоне bot_sanya-build.
# Запуск с сервера: bash deploy/pc-build.sh   (из /opt/bot_sanya или рабочей копии — install.sh берётся боевой)
# Фолбэк: ПК выключен → обычная выкладка bash deploy/install.sh (Dockerfile с кэш-маунтом, рост ~3 МБ).
set -euo pipefail

PC="${PC:-billionare@100.93.220.59}"
PC_KEY="${PC_KEY:-$HOME/.ssh/pc_build}"
PC_REPO="${PC_REPO:-C:/Users/billionare/bot_sanya-build}"
BRANCH="${BRANCH:-claude/schedule-bot-miniapp}"
INSTALL="${INSTALL:-/opt/bot_sanya/deploy/install.sh}"
PC_GZIP="${PC_GZIP:-C:\\Program Files\\Git\\usr\\bin\\gzip.exe}"
SSH=(ssh -i "$PC_KEY" -o BatchMode=yes -o ConnectTimeout=20 "$PC")

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

# 18.12: одна сборка образа за раз — тот же замок держат deploy/gh-build.sh и deploy/pc-check.sh. Два агента могли
# запустить конвейер одновременно: обе сборки ладили один тег, и одна из выкладок падала на сверке метки. Замок
# освобождается до install.sh: тот держит свой замок выкладки и не должен ждать сам себя.
mkdir -p /var/lock
exec 8>/var/lock/bot_sanya_build.lock
flock -n 8 || { echo "Другая сборка или приёмка образа уже идёт — дождитесь её конца."; exit 1; }

say "Проверяю связь с ПК ($PC)"
# 10.12: ПК циклично засыпает и долго грузится — ждём до ~5 минут вместо мгновенного отказа.
# VPN на ПК забирает маршруты Tailscale и ломает связь надолго — ожидание не поможет: владельцу
# не включать VPN на время выкладки (или добавить 100.64.0.0/10 в исключения VPN).
pc_ok=0
for attempt in $(seq 1 6); do
  if "${SSH[@]}" "echo ok" >/dev/null 2>&1; then pc_ok=1; break; fi
  if [ "$attempt" -lt 6 ]; then
    echo "ПК пока недоступен (попытка $attempt/6) — жду 30 с (сон/загрузка; VPN на ПК ломает Tailscale)"
    sleep 30
  fi
done
if [ "$pc_ok" != 1 ]; then
  echo "ПК недоступен (выключен, спит или VPN на нём ломает Tailscale). Сообщите владельцу: разбудить комп и выключить VPN."
  echo "Серверной сборкой не подменять без слова владельца (правило 10.12)."
  exit 1
fi

say "Обновляю сборочный клон на ПК"
"${SSH[@]}" "git -C $PC_REPO fetch origin && git -C $PC_REPO checkout --detach origin/$BRANCH"
SHA="$("${SSH[@]}" "git -C $PC_REPO rev-parse HEAD")"
echo "Коммит сборки: $SHA"

say "Собираю образ на ПК (несколько минут)"
"${SSH[@]}" "cd /d $PC_REPO && docker build --label bot.commit=$SHA -t bot_sanya-app:latest ."

say "Передаю образ на сервер"
"${SSH[@]}" "docker save bot_sanya-app:latest | \"$PC_GZIP\" -1" | gunzip | docker load
# прежний загруженный образ теряет тег и висит мёртвым грузом (~300 МБ) — снимаем до проверки диска в install.sh
docker image prune -f >/dev/null 2>&1 || true

say "Выкладка без сборки на сервере"
exec 8>&-   # замок сборки свободен: дальше install.sh держит свой
SKIP_BUILD=1 bash "$INSTALL"
