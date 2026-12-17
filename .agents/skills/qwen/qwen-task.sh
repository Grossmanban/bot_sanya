#!/usr/bin/env bash
# 18.12 (решение владельца): запустить Qwen Code на отдельную задачу в своей ветке и собрать отчёт.
#   bash .agents/skills/qwen/qwen-task.sh <имя> <файл-задание> [--base <ревизия>] [--wait]
# <имя> — латиницей, коротко (tests-payouts): так назовутся ветка qwen/<имя> и отдельная копия проекта
# qwen-work-<имя> рядом с текущей. Копия — git worktree от --base (по умолчанию свежая рабочая ветка): Qwen работает
# только в ней, рабочие копии других агентов не трогает. Задание, журнал и отчёт лежат вне копий — в папке
# qwen-tasks/<имя>/ рядом с проектом (на сервере это /root/qwen-tasks/<имя>/).
set -uo pipefail

name="${1:-}" brief="${2:-}"
[ $# -gt 2 ] && shift 2 || shift $#
wait=0 base="origin/claude/schedule-bot-miniapp"
while [ $# -gt 0 ]; do
  case "$1" in
    --base) base="${2:-}"; shift 2 ;;
    --wait) wait=1; shift ;;
    *) echo "неизвестный аргумент: $1" >&2; exit 2 ;;
  esac
done
[ -n "$name" ] && [ -n "$brief" ] || { sed -n '2,7p' "$0"; exit 2; }
case "$name" in ""|*[!a-z0-9-]*) echo "имя — только латиница, цифры и дефис: «$name»" >&2; exit 2 ;; esac
[ -f "$brief" ] || { echo "нет файла-задания: $brief" >&2; exit 2; }
# на сервере qwen стоит в /root/.local/bin и в PATH попадает только из сессии разработки
[ -x /root/.local/bin/qwen ] && export PATH="/root/.local/bin:$PATH"
command -v qwen >/dev/null 2>&1 || { echo "на этой машине нет Qwen Code (команда qwen)" >&2; exit 2; }

root="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "запускайте из рабочей копии проекта" >&2; exit 2; }
parent="$(dirname "$root")"
work="$parent/qwen-work-$name"
tasks="$parent/qwen-tasks/$name"
branch="qwen/$name"
mkdir -p "$tasks"
cp "$brief" "$tasks/ЗАДАНИЕ.md"
report="$tasks/ОТЧЁТ.md" log="$tasks/qwen.log"; : > "$log"; rm -f "$report"

if [ ! -d "$work/.git" ] && [ ! -f "$work/.git" ]; then
  git -C "$root" fetch -q origin 2>/dev/null || true
  git rev-parse --verify -q "$base^{commit}" >/dev/null || base="HEAD"
  if git show-ref --verify --quiet "refs/heads/$branch"; then
    git -C "$root" worktree add -q "$work" "$branch" || { echo "не открыть копию $work" >&2; exit 1; }
  else
    git -C "$root" worktree add -q -b "$branch" "$work" "$base" || { echo "не создать копию $work" >&2; exit 1; }
  fi
fi
# Qwen — программа Windows на ПК: ей нужны пути в виде C:/..., а не /c/...
mpath() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }
wm="$(mpath "$work")" tm="$(mpath "$tasks")"

prompt="Ты — исполнитель в проекте «Иди работай!». Работай только в текущей папке ($wm): это отдельная копия проекта в ветке $branch, другие папки проекта не трогай.
Сначала полностью прочитай AGENTS.md в корне копии (правила, запреты, порядок проверок) и файл-задание $tm/ЗАДАНИЕ.md — целиком, до начала работы.
Правки коммить в ветку $branch небольшими коммитами, сообщения по-русски. Пуш не делать. Запрещено всегда: секреты, переписывание истории git, серверы, docker compose на бою, остановка бота.
Закончив — или упершись в то, что нельзя решить самому (противоречие в задании, решение о деньгах или правах, непроходящий тест без причины), — запиши отчёт файлом $tm/ОТЧЁТ.md: 1) что сделано; 2) коммиты (git log --oneline); 3) как проверял, команды и результат; 4) что не сделано и почему, вопросы ведущему. После отчёта остановись."

run() {
  qwen -w "$wm" --dangerously-skip-permissions -p "$prompt" >>"$log" 2>&1
  echo "exit=$?" >>"$log"
}
if [ "$wait" = 1 ]; then
  run
else
  run &
  echo $! >"$tasks/qwen.pid"
  echo "Qwen запущен в фоне: копия $work, ветка $branch. Журнал: $log. Отчёт будет: $report"
  exit 0
fi

if grep -q -i "weekly credits" "$log"; then
  echo "Qwen: кредиты подписки исчерпаны — задача не начиналась. Скажите владельцу."
elif [ -f "$report" ]; then
  echo "Qwen закончил, отчёт: $report"
else
  echo "Qwen остановился без отчёта — смотрите журнал: $log"
fi
tail -n 15 "$log"
echo "--- ветка $branch:"
git -C "$work" log -3 --format='%h %<(110,trunc)%s'
git -C "$work" status --short | head -10
[ -f "$report" ]
