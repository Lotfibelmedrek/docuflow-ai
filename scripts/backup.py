#!/usr/bin/env python3
"""Backup and restore-drill helper for DocuFlow AI.

Subcommands:
  backup           Dump PostgreSQL (custom format) and mirror the document
                   bucket to a timestamped directory with a manifest.
  restore-drill    Verify a backup set: checksums, restore the dump into a
                   throw-away database, compare row counts, then drop it.
  restore-objects  Upload the mirrored objects back to the configured bucket
                   (or --target-bucket).

Environment values are read from the repository `.env` (unless --env-file is
given); real process environment variables take precedence. Database commands
run inside the compose container by default (`--pg-container docuflow-postgres`);
pass `--pg-container ""` to use local pg_dump/pg_restore/psql binaries (with
PGPASSWORD from the environment). Object mirroring uses boto3 (available in
apps/api/.venv).

Examples:
  python scripts/backup.py backup --keep 14
  python scripts/backup.py restore-drill --backup backups/docuflow-backup-...
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKUP_PREFIX = "docuflow-backup-"
TABLE_NAMES = (
    "users",
    "organizations",
    "memberships",
    "auth_sessions",
    "documents",
    "document_chunks",
    "audit_events",
    "processing_jobs",
    "review_events",
    "idempotency_keys",
    "rate_limit_counters",
)


def load_env(env_file: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key] = value
    return values


class Env:
    def __init__(self, file_values: dict[str, str]) -> None:
        self._file_values = file_values

    def get(self, key: str, default: str = "") -> str:
        if key in os.environ and os.environ[key] != "":
            return os.environ[key]
        return self._file_values.get(key, default)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Database:
    def __init__(
        self,
        env: Env,
        *,
        container: str,
        database: str | None = None,
    ) -> None:
        self.env = env
        self.container = container
        self.user = env.get("POSTGRES_USER", "docuflow")
        self.database = database or env.get("POSTGRES_DB", "docuflow")

    def _command(self, args: list[str]) -> list[str]:
        if self.container:
            return ["docker", "exec", "-i", self.container, *args]
        return args

    def _subprocess_env(self) -> dict[str, str]:
        child_env = os.environ.copy()
        if not self.container:
            child_env.setdefault(
                "PGPASSWORD", self.env.get("POSTGRES_PASSWORD")
            )
        return child_env

    def run(
        self,
        args: list[str],
        *,
        stdin=None,
        stdout=None,
    ) -> None:
        command = self._command(args)
        result = subprocess.run(
            command,
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            env=self._subprocess_env(),
            check=False,
        )
        if result.returncode != 0:
            error = result.stderr.decode("utf-8", errors="replace")
            raise RuntimeError(
                f"{' '.join(command[:4])} failed: {error.strip()}"
            )

    def psql(
        self,
        sql: str,
        *,
        database: str | None = None,
        check: bool = True,
    ) -> str:
        target_db = database or self.database
        result = subprocess.run(
            self._command(
                ["psql", "-U", self.user, "-d", target_db, "-t", "-A", "-c", sql]
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self._subprocess_env(),
            check=False,
        )
        if result.returncode != 0:
            error = result.stderr.decode("utf-8", errors="replace").strip()
            if check:
                raise RuntimeError(f"psql failed: {error}")
            return ""
        return result.stdout.decode("utf-8", errors="replace").strip()

    def dump_to(self, path: Path) -> None:
        with path.open("wb") as handle:
            self.run(
                ["pg_dump", "-U", self.user, "-d", self.database, "-Fc"],
                stdout=handle,
            )

    def restore_from(self, path: Path, database: str) -> None:
        with path.open("rb") as handle:
            self.run(
                [
                    "pg_restore",
                    "-U",
                    self.user,
                    "-d",
                    database,
                    "--no-owner",
                    "--no-privileges",
                ],
                stdin=handle,
            )

    def table_counts(self, database: str | None = None) -> dict[str, int]:
        counts: dict[str, int] = {}
        for table in TABLE_NAMES:
            value = self.psql(
                f"SELECT count(*) FROM {table}",
                database=database,
            )
            counts[table] = int(value or "0")
        return counts

    def alembic_revision(self, database: str | None = None) -> str:
        return self.psql(
            "SELECT version_num FROM alembic_version LIMIT 1",
            database=database,
        )

    def create_database(self, name: str) -> None:
        self.psql(f'CREATE DATABASE "{name}"', database="postgres")

    def drop_database(self, name: str) -> None:
        self.psql(
            f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)',
            database="postgres",
            check=False,
        )


def make_s3_client(env: Env):
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise SystemExit(
            "boto3 is required; run with apps/api/.venv/Scripts/python.exe"
        ) from exc

    return boto3.client(
        "s3",
        endpoint_url=env.get("S3_ENDPOINT_URL", "http://127.0.0.1:9000"),
        aws_access_key_id=env.get("S3_ACCESS_KEY"),
        aws_secret_access_key=env.get("S3_SECRET_KEY"),
        region_name=env.get("S3_REGION", "us-east-1"),
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
        ),
    )


def mirror_objects(env: Env, backup_dir: Path) -> tuple[int, int, list[dict]]:
    client = make_s3_client(env)
    bucket = env.get("S3_BUCKET_NAME", "docuflow-documents")
    objects_dir = (backup_dir / "objects").resolve()
    objects_dir.mkdir(parents=True, exist_ok=True)

    entries: list[dict] = []
    total_bytes = 0
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            key = item["Key"]
            relative = Path(*key.split("/"))
            if relative.is_absolute() or ".." in relative.parts:
                raise RuntimeError(f"Refusing unsafe object key: {key!r}")
            target = (objects_dir / relative).resolve()
            if objects_dir not in target.parents and target != objects_dir:
                raise RuntimeError(f"Refusing object outside backup: {key!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            client.download_file(bucket, key, str(target))
            size = target.stat().st_size
            total_bytes += size
            entries.append(
                {
                    "key": key,
                    "size": size,
                    "etag": item.get("ETag"),
                    "sha256": sha256_file(target),
                }
            )
    return len(entries), total_bytes, entries


def prune_old_backups(output: Path, keep: int) -> list[str]:
    if keep <= 0:
        return []
    candidates = sorted(
        (
            path
            for path in output.glob(f"{BACKUP_PREFIX}*")
            if path.is_dir() and (path / "manifest.json").exists()
        ),
        key=lambda path: path.name,
        reverse=True,
    )
    removed: list[str] = []
    for path in candidates[keep:]:
        shutil.rmtree(path)
        removed.append(path.name)
    return removed


def command_backup(args: argparse.Namespace) -> int:
    env = Env(load_env(Path(args.env_file)))
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = output / f"{BACKUP_PREFIX}{stamp}-{uuid.uuid4().hex[:6]}"
    backup_dir.mkdir(parents=True, exist_ok=False)

    database = Database(env, container=args.pg_container)
    database_name = database.database
    db_dump = backup_dir / "db.dump"
    print(f"Dumping database {database_name} ...")
    database.dump_to(db_dump)
    tables = database.table_counts()
    revision = database.alembic_revision()

    object_count = 0
    object_bytes = 0
    objects: list[dict] = []
    bucket = env.get("S3_BUCKET_NAME", "docuflow-documents")
    if args.skip_objects:
        print("Skipping object storage mirror (--skip-objects)")
    else:
        print(f"Mirroring bucket {bucket} ...")
        object_count, object_bytes, objects = mirror_objects(env, backup_dir)

    manifest = {
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "database": database_name,
        "alembic_revision": revision,
        "db_dump": db_dump.name,
        "db_dump_bytes": db_dump.stat().st_size,
        "db_dump_sha256": sha256_file(db_dump),
        "tables": tables,
        "bucket": bucket,
        "object_count": object_count,
        "object_bytes": object_bytes,
        "objects": objects,
    }
    (backup_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )

    removed = prune_old_backups(output, args.keep)
    print(f"Backup written to {backup_dir}")
    print(
        "Tables: "
        + ", ".join(f"{name}={count}" for name, count in tables.items())
    )
    print(
        f"Alembic revision: {revision or 'unknown'}; "
        f"objects: {object_count} ({object_bytes} bytes)"
    )
    if removed:
        print("Pruned old backups: " + ", ".join(removed))
    return 0


def command_restore_drill(args: argparse.Namespace) -> int:
    env = Env(load_env(Path(args.env_file)))
    backup_dir = Path(args.backup)
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.exists():
        print(f"Manifest not found: {manifest_path}", file=sys.stderr)
        return 1
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    db_dump = backup_dir / manifest["db_dump"]
    if not db_dump.exists():
        print(f"Database dump missing: {db_dump}", file=sys.stderr)
        return 1
    actual_sha = sha256_file(db_dump)
    if actual_sha != manifest["db_dump_sha256"]:
        print("Database dump checksum mismatch", file=sys.stderr)
        return 1
    print(f"Database dump checksum OK ({db_dump.stat().st_size} bytes)")

    objects_dir = backup_dir / "objects"
    verified_objects = 0
    for entry in manifest.get("objects", []):
        relative = Path(*entry["key"].split("/"))
        if relative.is_absolute() or ".." in relative.parts:
            print(f"Unsafe object key in manifest: {entry['key']!r}", file=sys.stderr)
            return 1
        local = objects_dir / relative
        if not local.exists():
            print(f"Mirrored object missing: {entry['key']}", file=sys.stderr)
            return 1
        if (
            local.stat().st_size != entry["size"]
            or sha256_file(local) != entry["sha256"]
        ):
            print(f"Mirrored object mismatch: {entry['key']}", file=sys.stderr)
            return 1
        verified_objects += 1
    print(f"Mirrored objects verified: {verified_objects}")

    drill_db = f"docuflow_restore_drill_{uuid.uuid4().hex[:12]}"
    if not re.fullmatch(r"[a-z0-9_]+", drill_db):
        raise RuntimeError("Invalid drill database name")
    database = Database(env, container=args.pg_container, database=drill_db)
    print(f"Restoring dump into throw-away database {drill_db} ...")
    database.create_database(drill_db)
    try:
        database.restore_from(db_dump, drill_db)
        restored_tables = database.table_counts(database=drill_db)
        restored_revision = database.alembic_revision(database=drill_db)
    finally:
        database.drop_database(drill_db)

    print(
        "Restored tables: "
        + ", ".join(
            f"{name}={count}" for name, count in restored_tables.items()
        )
    )
    failures: list[str] = []
    for name, expected in manifest["tables"].items():
        actual = restored_tables.get(name)
        if actual != expected:
            failures.append(f"{name}: expected {expected}, got {actual}")
    if restored_revision != manifest.get("alembic_revision"):
        failures.append(
            "alembic revision: expected "
            f"{manifest.get('alembic_revision')}, got {restored_revision}"
        )
    if failures:
        print("Restore drill FAILED: " + "; ".join(failures), file=sys.stderr)
        return 1
    print(
        f"Restore drill PASSED (revision {restored_revision}, "
        f"{sum(restored_tables.values())} rows)"
    )
    return 0


def command_restore_objects(args: argparse.Namespace) -> int:
    env = Env(load_env(Path(args.env_file)))
    backup_dir = Path(args.backup)
    manifest = json.loads(
        (backup_dir / "manifest.json").read_text(encoding="utf-8")
    )
    bucket = args.target_bucket or env.get("S3_BUCKET_NAME", "docuflow-documents")
    client = make_s3_client(env)
    objects_dir = backup_dir / "objects"
    uploaded = 0
    for entry in manifest.get("objects", []):
        relative = Path(*entry["key"].split("/"))
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError(f"Unsafe object key: {entry['key']!r}")
        local = objects_dir / relative
        if not local.exists():
            raise RuntimeError(f"Mirrored object missing: {entry['key']}")
        client.upload_file(str(local), bucket, entry["key"])
        uploaded += 1
    print(f"Restored {uploaded} objects into bucket {bucket}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env-file",
        default=str(REPO_ROOT / ".env"),
        help="Environment file (default: repository .env)",
    )
    parser.add_argument(
        "--pg-container",
        default=os.environ.get("PG_CONTAINER", "docuflow-postgres"),
        help='Compose PostgreSQL container; pass "" for local pg binaries',
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    backup = subparsers.add_parser("backup", help="Dump DB and mirror objects")
    backup.add_argument("--output", default=str(REPO_ROOT / "backups"))
    backup.add_argument(
        "--keep",
        type=int,
        default=int(os.environ.get("BACKUP_RETENTION_COUNT", "14")),
    )
    backup.add_argument("--skip-objects", action="store_true")
    backup.set_defaults(func=command_backup)

    drill = subparsers.add_parser(
        "restore-drill",
        help="Restore dump into a throw-away DB and verify counts",
    )
    drill.add_argument("--backup", required=True)
    drill.set_defaults(func=command_restore_drill)

    restore = subparsers.add_parser(
        "restore-objects",
        help="Upload mirrored objects back to a bucket",
    )
    restore.add_argument("--backup", required=True)
    restore.add_argument("--target-bucket", default=None)
    restore.set_defaults(func=command_restore_objects)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
