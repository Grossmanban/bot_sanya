"""09.12: the daily backup archive (app/backup.py) — the database, the code of the deployed version, the manual and
the restore tool in one file, with the checksums deploy/restore.sh verifies; the job sends it to the owners and
keeps a server copy. .env and data/media are never packed. The restore tool itself is exercised end to end by
deploy/tests/restore_scenario.sh (it needs git, sqlite3 and bash — see docs/obsidian/23)."""

import dataclasses
import gzip
import io
import json
import tarfile
from datetime import datetime

from app import backup, jobs
from app.config import settings

from .test_features import FakeNotifier, run


def code_archive(with_tool=True) -> bytes:
    """A small stand-in for `git archive HEAD`: the tree with deploy/restore.sh (or without it)."""
    buf = io.BytesIO()
    # 18.12: the gzip header carries the wall-clock second. With the default mtime two calls of this helper a
    # second apart gave different bytes, and the test that compares them failed now and then.
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w|") as tf:
        for name, data in [("backend/app/main.py", b"print('app')\n")] + (
                [("deploy/restore.sh", b"#!/usr/bin/env bash\necho restore\n")] if with_tool else []):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def unpack(data: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        return {m.name: tf.extractfile(m).read() for m in tf.getmembers() if m.isfile()}


def test_archive_holds_everything_and_checksums_match(tmp_path):
    local = tmp_path / "backups"
    created = datetime(2026, 12, 9, 4, 0, 2)
    data, name = backup.build(b"SQLITE-bytes", code_archive(), "a1b2c3d4e5f6", "sasanya.duckdns.org", created, local)
    assert name == "backup-20261209-040002.tar.gz"
    files = unpack(data)
    assert set(files) == {"Как восстановить.txt", "MANIFEST.json", "bot.db", "code.tar.gz", "restore.sh"}
    manifest = json.loads(files["MANIFEST.json"])
    assert manifest["format"] == 1 and manifest["commit"] == "a1b2c3d4e5f6"
    assert manifest["created_at"] == "2026-12-09T04:00:02" and manifest["code"] == "code.tar.gz"
    assert files["bot.db"] == b"SQLITE-bytes"
    assert set(manifest["sha256"]) == {"bot.db", "code.tar.gz", "restore.sh"}      # what restore.sh verifies
    for fname, digest in manifest["sha256"].items():
        assert backup.sha256(files[fname]) == digest
    assert files["restore.sh"].startswith(b"#!/usr/bin/env bash")      # the tool travels with the archive
    manual = files["Как восстановить.txt"].decode("utf-8")
    assert "root@sasanya.duckdns.org" in manual and name in manual
    assert "restore.sh latest --code-only" in manual and "/root/restore/restore.sh" in manual
    assert ".env" in manual and "data/media" in manual                  # says plainly what stayed on the server
    assert (local / name).read_bytes() == data                          # a server copy for `restore.sh latest`


def test_manual_points_into_the_code_archive_when_the_tool_is_not_on_top():
    manual = backup.readme("sasanya.duckdns.org", None, "backup-x.tar.gz", with_tool=False)
    assert "/root/code/deploy/restore.sh /root/restore" in manual


def test_server_copies_are_capped(tmp_path):
    local = tmp_path / "backups"
    names = []
    for minute in range(9):
        _, name = backup.build(b"db", code_archive(), "c" * 8, "h", datetime(2026, 12, 1, 4, minute), local)
        names.append(name)
    assert sorted(p.name for p in local.glob("backup-*.tar.gz")) == sorted(names[-backup.KEEP_LOCAL:])


def test_load_code_needs_both_files(tmp_path):
    assert backup.load_code(tmp_path) is None
    (tmp_path / "code-latest.tar.gz").write_bytes(code_archive())
    assert backup.load_code(tmp_path) is None                        # no commit file yet
    (tmp_path / "code-latest.sha").write_text("a1b2c3d\n")
    code, commit = backup.load_code(tmp_path)
    assert code == code_archive() and commit == "a1b2c3d"


def test_caption_is_plain_text_for_html_mode():
    text = backup.caption("backup-x.tar.gz", "a1b2c3d4e5f6", "sasanya.duckdns.org", "09.12.2026")
    assert len(text) <= 1024
    assert not any(ch in text for ch in "<>&")                         # the bot sends captions as HTML
    assert "scp backup-x.tar.gz root@sasanya.duckdns.org:/root/" in text
    assert "версия кода a1b2c3d" in text
    assert f"root@{backup.PLACEHOLDER_HOST}" in backup.caption("b.tar.gz", None, backup.host_of(""), "09.12.2026")
    assert "версия кода" not in backup.caption("b.tar.gz", None, "h", "09.12.2026")   # no commit — no version line


class Docs(FakeNotifier):
    """Remembers the bytes and the caption, not only the name."""

    def __init__(self, conn):
        super().__init__(conn)
        self.files: list[tuple[int, bytes, str, str | None]] = []

    async def send_document(self, chat_id, data, filename, caption=None):
        self.files.append((chat_id, data, filename, caption))
        return True


def settings_at(tmp_path):
    return dataclasses.replace(settings, db_path=str(tmp_path / "bot.db"), admin_ids=frozenset({999, 777}),
                               webapp_url="https://sasanya.duckdns.org")


def test_job_sends_one_archive_to_every_owner(conn, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "settings", settings_at(tmp_path))
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "code-latest.tar.gz").write_bytes(code_archive())
    (tmp_path / "backups" / "code-latest.sha").write_text("a1b2c3d4e5f6\n")
    notifier = Docs(conn)
    run(jobs.backup(conn, notifier))
    assert [chat for chat, _, _, _ in notifier.files] == [777, 999]
    data, name, caption = notifier.files[0][1], notifier.files[0][2], notifier.files[0][3]
    files = unpack(data)
    assert files["bot.db"].startswith(b"SQLite format 3")              # a real consistent copy of the database
    assert files["restore.sh"].startswith(b"#!/usr/bin/env bash")
    assert json.loads(files["MANIFEST.json"])["commit"] == "a1b2c3d4e5f6"
    assert name.startswith("backup-") and name in caption and "root@sasanya.duckdns.org" in caption
    assert not notifier.docs                                               # one document, not the old bare database
    assert (tmp_path / "backups" / name).read_bytes() == data            # the server copy


def test_job_without_deployed_code_sends_the_plain_database(conn, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "settings", settings_at(tmp_path))
    notifier = Docs(conn)
    run(jobs.backup(conn, notifier))
    assert [chat for chat, _, _, _ in notifier.files] == [777, 999]      # every owner gets the same file
    chat, data, name, caption = notifier.files[0]
    assert name.startswith("bot-") and name.endswith(".db")
    assert data.startswith(b"SQLite format 3") and "Резервная копия базы" in caption


def test_job_is_silent_without_admins(conn):
    run(jobs.backup(conn, Docs(conn)))                                   # settings in tests: no admins / memory base
