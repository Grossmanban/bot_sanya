#!/usr/bin/env bash
# 18.12 (вторая машина, решение владельца): тяжёлые проверки — на ПК владельца, после его «да».
# Зачем: на бою 2 ядра и живой бот рядом, полный набор тестов там идёт по одному 7–10 минут; на ПК (12 потоков,
# deploy/check.sh) — около 2. Состояние рабочей копии уезжает на ПК снимком через git bundle: ни индекс, ни файлы на
# сервере не меняются, в ветку ничего не пишется.
# Порядок для агента на сервере (AGENTS.md, «Тяжёлые проверки — где выполнять»):
#   bash deploy/pc-check.sh          1) проверяет, доступен ли ПК; если да — говорит, что спросить у владельца
#   (спросить владельца; только после «да»:)
#   bash deploy/pc-check.sh --yes    2) отдаёт снимок копии на ПК и гоняет там проверки, вывод возвращается сюда
# Нет ответа или «нет» — проверки на сервере, как раньше. С самой второй машины (ПК) скрипт не нужен.
# В снимке есть deploy/check.sh — на ПК запускается он (готовые образы, очередь); нет (старая ветка) — машинная
# команда bot-check последним снимком скрипта. Одноразовые контейнеры с установкой зависимостей запрещены (18.12).
set -uo pipefail

PC="${PC:-billionare@100.93.220.59}"
PC_KEY="${PC_KEY:-$HOME/.ssh/pc_build}"
PC_REPO="${PC_REPO:-C:/Users/billionare/bot_sanya-build}"
SSH=(ssh -i "$PC_KEY" -o BatchMode=yes -o ConnectTimeout=20 "$PC")
SCP=(scp -q -i "$PC_KEY" -o BatchMode=yes -o ConnectTimeout=20)
REF="refs/pc-check/snap"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mОшибка: %s\033[0m\n' "$*" >&2; exit 1; }
pc_up() { "${SSH[@]}" -o ConnectTimeout=5 "echo ok" 2>/dev/null | tr -d '\r' | grep -q '^ok$'; }

if [ "${1:-}" != "--yes" ]; then
  if pc_up; then
    say "ПК доступен ($PC). Спросите владельца: «ПК включён — прогнать проверки на нём? Тесты ≈2 минуты вместо 7–10 на сервере»."
    echo "После «да»: bash deploy/pc-check.sh --yes.      Нет ответа или «нет» — проверки на сервере, по одному."
    exit 0
  fi
  say "ПК недоступен — проверки на сервере, по одному (рядом живой бот)."
  exit 0
fi

[ "$(id -u)" -eq 0 ] || die "запускайте от root на сервере"
ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "запускайте из рабочей копии репозитория"
[ -f "$PC_KEY" ] || die "нет ключа $PC_KEY — ПК владельца недоступен этому серверу"
pc_up || die "ПК недоступен — проверки на сервере, по одному"

# тот же замок, что у deploy/pc-build.sh и deploy/gh-build.sh: сборочный клон на ПК занят только одним процессом
mkdir -p /var/lock
exec 8>/var/lock/bot_sanya_build.lock
flock -n 8 || die "сейчас идёт сборка или чужие проверки на ПК — дождитесь и повторите"

WORK="$(mktemp -d /tmp/pc-check.XXXXXX)"
cleanup() { git -C "$ROOT" update-ref -d "$REF" 2>/dev/null || true; rm -rf "$WORK"; }
trap cleanup EXIT

say "Снимок рабочего дерева (в индекс и ветку не пишу)"
IDX="$WORK/index"
GIT_INDEX_FILE="$IDX" git -C "$ROOT" add -A .
tree="$(GIT_INDEX_FILE="$IDX" git -C "$ROOT" write-tree)"
snap="$(git -C "$ROOT" commit-tree "$tree" -p "$(git -C "$ROOT" rev-parse HEAD)" -m "pc-check: снимок рабочего дерева")"
git -C "$ROOT" update-ref "$REF" "$snap"

say "Передаю снимок на ПК"
pc_head="$("${SSH[@]}" "git -C $PC_REPO rev-parse HEAD" 2>/dev/null | tr -d '\r')"
if [ -n "$pc_head" ] && git -C "$ROOT" cat-file -e "$pc_head^{commit}" 2>/dev/null; then
  git -C "$ROOT" bundle create -q "$WORK/snap.bundle" "$REF" --not "$pc_head"
else
  git -C "$ROOT" bundle create -q "$WORK/snap.bundle" "$REF" --not --remotes 2>/dev/null \
    || git -C "$ROOT" bundle create -q "$WORK/snap.bundle" "$REF"
fi
"${SCP[@]}" "$WORK/snap.bundle" "$PC:$PC_REPO/pc-check.bundle" || die "не получилось передать снимок на ПК"
# пути для cmd.exe — с обратными наклонными: «del /q C:/Users/…» принимает /Users за ключ команды и падает.
# Бандл удаляется до переключения: не переключился клон — файл всё равно не остаётся. chcp 65001 — ответы cmd по-русски в UTF-8.
pc_win="${PC_REPO//\//\\}"
"${SSH[@]}" "chcp 65001 >nul && git -C $PC_REPO fetch -q pc-check.bundle $REF && del /q ${pc_win}\\pc-check.bundle && git -C $PC_REPO checkout -q --detach FETCH_HEAD" \
  || die "ПК не смог переключиться на снимок (сборочный клон занят или в нём есть незакоммиченные правки)"

say "Проверки на ПК"
pc_unix="$(printf '%s' "$PC_REPO" | sed -E 's#^([A-Za-z]):/#\1/#' | tr 'A-Z' 'a-z')"
if git -C "$ROOT" cat-file -e "$snap:deploy/check.sh" 2>/dev/null; then
  remote="\"C:\Program Files\Git\bin\bash.exe\" -lc \"cd /$pc_unix && deploy/check.sh all\""
else
  # старая ветка без своего check.sh: машинная команда ПК (deploy/bot-check) гоняет последним снимком скрипта.
  # Нет и её — с ПК приходит код 3, расшифровка после запуска
  remote="\"C:\Program Files\Git\bin\bash.exe\" -lc \"cd /$pc_unix && if [ -f ~/.local/bin/bot-check ]; then bash ~/.local/bin/bot-check all; else echo NO_BOT_CHECK; exit 3; fi\""
  need_bot_check=1
fi
"${SSH[@]}" "chcp 65001 >nul && cd /d $PC_REPO && $remote"
rc=$?
[ "$rc" -ne 3 ] || [ "${need_bot_check:-}" != 1 ] || die "в снимке нет deploy/check.sh, а на ПК не установлена команда bot-check. Один раз на ПК: mkdir -p ~/.local/bin && cp deploy/bot-check deploy/bot-check.cmd ~/.local/bin/"
say "Проверки на ПК: $([ "$rc" -eq 0 ] && echo пройдены || echo "НЕ пройдены (код $rc)")"
exit "$rc"
