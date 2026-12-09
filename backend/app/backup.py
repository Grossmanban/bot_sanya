"""09.12: the daily backup archive the owners get in Telegram.

One file is enough to bring the bot back after a bad update or on a fresh server: the database, the program code
of the deployed version, a plain-language manual and the restore tool. deploy/restore.sh reads the same layout and
verifies the checksums from MANIFEST.json before touching anything.

    backup-20261209-040002.tar.gz
    ├── Как восстановить.txt     the manual for a person
    ├── MANIFEST.json            format, created_at, commit, file names, sha256
    ├── bot.db                   a consistent copy (sqlite3.Connection.backup)
    ├── code.tar.gz              `git archive HEAD` of the deployed commit, left by deploy/install.sh
    └── restore.sh               the restore tool, taken out of code.tar.gz

Nothing secret is here on purpose: .env (the bot token, the admins) and data/media never leave the server.
Only the standard library — deploy/tests/restore_scenario.sh builds test archives with it too.
"""

import hashlib
import io
import json
import tarfile
import time
from datetime import datetime
from pathlib import Path

FORMAT = 1
MANIFEST = "MANIFEST.json"
README = "Как восстановить.txt"
RESTORE = "restore.sh"
DB = "bot.db"
CODE = "code.tar.gz"
CODE_MEMBER = "deploy/restore.sh"
ARCHIVE_GLOB = "backup-*.tar.gz"
KEEP_LOCAL = 7
PLACEHOLDER_HOST = "адрес-сервера"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def host_of(webapp_url: str) -> str:
    """The server's public name (sasanya.duckdns.org) for the manual and the message; a placeholder in a local run."""
    from urllib.parse import urlsplit

    return urlsplit(webapp_url).hostname or PLACEHOLDER_HOST


def load_code(backups_dir: Path) -> tuple[bytes, str] | None:
    """The code of the deployed version as a successful deploy left it (deploy/install.sh): `code-latest.tar.gz`
    and the commit in `code-latest.sha`. None — there is none yet (no deploy through install.sh), then the owners
    get the plain database file, as before 09.12."""
    try:
        code = (backups_dir / "code-latest.tar.gz").read_bytes()
        commit = (backups_dir / "code-latest.sha").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None
    return code, commit


def restore_tool(code: bytes) -> bytes | None:
    """deploy/restore.sh out of the code archive: the archive must be able to restore by itself."""
    with tarfile.open(fileobj=io.BytesIO(code), mode="r:gz") as tf:
        try:
            member = tf.extractfile(CODE_MEMBER)
        except KeyError:
            return None
        return member.read() if member else None


def readme(host: str, commit: str | None, archive_name: str, with_tool: bool = True) -> str:
    """The manual a person reads with the bot down: short, two cases, commands to copy."""
    version = f" (версия {commit[:7]})" if commit else ""
    server = f"root@{host}"
    restore = "bash /root/restore/restore.sh" if with_tool else (
        "mkdir -p /root/code && tar xzf /root/restore/code.tar.gz -C /root/code && bash /root/code/deploy/restore.sh /root/restore")
    return f"""Как восстановить бота «Иди работай!» из этой резервной копии
==========================================================

Что внутри архива {archive_name}
  Как восстановить.txt  — эта инструкция
  MANIFEST.json         — дата, версия кода и контрольные суммы файлов
  bot.db                — база данных (люди, график, отчёты, деньги) на момент создания архива
  code.tar.gz           — код бота той версии, что работала на сервере в этот день{version}
  restore.sh            — инструмент восстановления: проверит файлы, сохранит текущее состояние и всё вернёт

Чего здесь нет — специально:
  файл .env с токеном бота и ID администраторов (это секрет) и папка data/media с фотографиями.
  Они не покидают сервер, а при восстановлении на том же сервере остаются на месте.


СЛУЧАЙ 1. Бот сломался после обновления, сервер работает
--------------------------------------------------------
Самое частое. На сервере лежат копии последних архивов, скачивать из Telegram не нужно.
На компьютере откройте терминал (PowerShell или Git Bash) и выполните две команды:

  ssh {server}
  cd /opt/bot_sanya && bash deploy/restore.sh latest --code-only

Программа вернётся к версии из последнего архива, база не тронется — график и деньги на месте.
Если вернуть нужно и данные (например, их испортила неудачная выгрузка), уберите в команде --code-only.


СЛУЧАЙ 2. Нужен архив конкретного дня или папка бота на сервере пропала
-----------------------------------------------------------------------
1. Скачайте этот архив из Telegram на компьютер.
2. Загрузите на сервер (команда — из папки, куда скачался файл):

     scp {archive_name} {server}:/root/

3. Зайдите на сервер:

     ssh {server}

4. Распакуйте и запустите восстановление:

     mkdir -p /root/restore && tar xzf /root/{archive_name} -C /root/restore && {restore}

5. На вопрос «Продолжить?» введите д и нажмите Enter. Сборка занимает несколько минут,
   в конце будет слово «Готово».

Если сервер новый и папки /opt/bot_sanya ещё нет — сначала поставьте бота как обычно
(bash deploy/install.sh: он спросит токен бота и ID администраторов), затем выполните шаги 1–5.


Важно знать
-----------
- Перед любым изменением restore.sh сохраняет текущее состояние в /opt/bot_sanya/data/restore-points/
  (хранятся последние 5), поэтому ошибочный запуск можно отменить тем же инструментом.
- Восстановление не мешает дальнейшим обновлениям: выкладка (deploy/install.sh), как и раньше, берёт свежую
  версию с GitHub. Если бот сломался из-за неудачного обновления, его нужно исправить или откатить на GitHub —
  иначе следующая выкладка снова привезет плохую версию.
- Если вернули только программу, а база за это время обновилась, — обычно это нормально: обновления базы только
  дописывают новое, старая версия программы читает её без изменений.
- Один и тот же архив можно использовать сколько угодно раз: восстановление ничего в нём не меняет.
"""


def caption(archive_name: str, commit: str | None, host: str, day: str) -> str:
    """Under the document in Telegram. The bot sends captions as HTML, so there is not a single angle bracket or
    ampersand here (no «&&»: one command per line is also easier to copy on the phone)."""
    version = f", версия кода {commit[:7]}" if commit else ""
    server = f"root@{host}"
    return (
        f"💾 Резервная копия за {day}: база + код бота{version}, инструкция и инструмент восстановления — одним архивом.\n"
        "Храните его вне сервера.\n\n"
        "Если бот сломался после обновления или просто лёг:\n"
        "1) скачайте архив на компьютер;\n"
        f"2) загрузите на сервер: scp {archive_name} {server}:/root/\n"
        f"3) зайдите на сервер: ssh {server}\n"
        "4) выполните по очереди:\n"
        "   mkdir -p /root/restore\n"
        f"   tar xzf /root/{archive_name} -C /root/restore\n"
        "   bash /root/restore/restore.sh\n"
        "Подробная инструкция — в файле «Как восстановить.txt» внутри архива."
    )


def build(db_bytes: bytes, code: bytes | None, commit: str | None, host: str, created: datetime,
          local_dir: Path | None = None) -> tuple[bytes, str]:
    """Pack `backup-<created>.tar.gz` and return its bytes and name. local_dir — keep a server copy there as well
    (for `deploy/restore.sh latest`): only the newest KEEP_LOCAL archives are kept."""
    name = f"backup-{created:%Y%m%d-%H%M%S}.tar.gz"
    tool = restore_tool(code) if code else None
    files: list[tuple[str, bytes]] = [(DB, db_bytes)]
    if code:
        files.append((CODE, code))
    if tool:
        files.append((RESTORE, tool))
    manifest = {"format": FORMAT, "created_at": created.isoformat(timespec="seconds"), "commit": commit,
                "db": DB, "code": CODE if code else None, "sha256": {n: sha256(b) for n, b in files}}
    ordered = [(README, readme(host, commit, name, with_tool=tool is not None).encode("utf-8")),
               (MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8"))] + files
    mtime = int(time.time())
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for fname, data in ordered:
            info = tarfile.TarInfo(fname)
            info.size = len(data)
            info.mtime = mtime
            info.mode = 0o755 if fname == RESTORE else 0o644
            tf.addfile(info, io.BytesIO(data))
    out = buf.getvalue()
    if local_dir is not None:
        local_dir.mkdir(parents=True, exist_ok=True)
        (local_dir / name).write_bytes(out)
        for old in sorted(local_dir.glob(ARCHIVE_GLOB))[:-KEEP_LOCAL]:
            old.unlink()
    return out, name
