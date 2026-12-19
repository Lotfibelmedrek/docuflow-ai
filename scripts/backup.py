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
run inside the running compose PostgreSQL container by default (auto-detected
from the compose service label `db`, or set with `--pg-container` /
`PG_CONTAINER`); pass `--pg-container ""` to use local
pg_dump/pg_restore/psql binaries (with PGPASSWORD from the environment).
Object mirroring uses boto3 (available in apps/api/.venv).

Examples:
  python scripts/backup.py backup --keep 14
  python scripts/backup.py --env-file .env.production backup --keep 14
  python scripts/backup.py restore-drill --backup backups/docuflow-backup-...
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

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
        # Production compose splits owner/runtime credentials
        # (POSTGRES_OWNER_USER/PASSWORD) from the local POSTGRES_USER/PASSWORD.
        self.user = env.get("POSTGRES_OWNER_USER") or env.get(
            "POSTGRES_USER", "docuflow"
        )
        self.database = database or env.get("POSTGRES_DB", "docuflow")

    def _command(self, args: list[str]) -> list[str]:
        if self.container:
            return ["docker", "exec", "-i", self.container, *args]
        return args

    def _subprocess_env(self) -> dict[str, str]:
        child_env = os.environ.copy()
        if not self.container:
            password = self.env.get("POSTGRES_OWNER_PASSWORD") or self.env.get(
                "POSTGRES_PASSWORD"
            )
            if password:
                child_env.setdefault("PGPASSWORD", password)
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


def resolve_pg_container(env: Env, explicit: str | None) -> str:
    """Resolve the PostgreSQL container for local or production compose."""
    if explicit is not None:
        return explicit.strip()
    configured = env.get("PG_CONTAINER").strip()
    if configured:
        return configured

    result = subprocess.run(
        [
            "docker",
            "ps",
            "--filter",
            "label=com.docker.compose.service=db",
            "--format",
            "{{.Names}}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Unable to list Docker containers: " + result.stderr.strip()
        )
    candidates = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise RuntimeError(
            "No running PostgreSQL compose container found; start the stack, "
            "pass --pg-container, set PG_CONTAINER, or use --pg-container '' "
            "for local pg binaries"
        )
    raise RuntimeError(
        "Multiple PostgreSQL containers are running ("
        + ", ".join(candidates)
        + "); pass --pg-container or set PG_CONTAINER"
    )


def endpoint_reachable(endpoint: str) -> bool:
    try:
        parsed = urlparse(endpoint)
        if not parsed.hostname:
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((parsed.hostname, port), timeout=1.0):
            return True
    except (OSError, ValueError):
        return False


def resolve_s3_container(env: Env, explicit: str | None) -> str | None:
    """Pick boto3 or MinIO-container mode for object mirroring.

    If the configured S3 endpoint is reachable from this host, boto3 is used.
    Otherwise (production compose does not publish MinIO ports), fall back to
    the single running compose MinIO container and administer it with `mc`.
    """
    if explicit is not None:
        return explicit.strip() or None
    configured = env.get("MINIO_CONTAINER").strip()
    if configured:
        return configured
    endpoint = env.get("S3_ENDPOINT_URL", "http://127.0.0.1:9000")
    if endpoint_reachable(endpoint):
        return None

    result = subprocess.run(
        [
            "docker",
            "ps",
            "--filter",
            "label=com.docker.compose.service=minio",
            "--format",
            "{{.Names}}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    candidates = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        raise RuntimeError(
            "Multiple MinIO containers are running ("
            + ", ".join(candidates)
            + "); pass --minio-container or set MINIO_CONTAINER"
        )
    return None


def run_container_script(container: str, script: str) -> None:
    result = subprocess.run(
        ["docker", "exec", "-i", container, "sh", "-s"],
        input=script.encode("utf-8"),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        error = (
            result.stderr.decode("utf-8", errors="replace").strip()
            or result.stdout.decode("utf-8", errors="replace").strip()
        )
        raise RuntimeError(f"MinIO container command failed: {error}")


def remove_container_paths(container: str, *paths: str) -> None:
    script = "rm -rf " + " ".join(shlex.quote(path) for path in paths)
    subprocess.run(
        ["docker", "exec", container, "sh", "-c", script],
        capture_output=True,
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
        verify=env.get("S3_CA_BUNDLE") or True,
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


def mirror_objects_via_container(
    env: Env, backup_dir: Path, container: str
) -> tuple[int, int, list[dict]]:
    bucket = env.get("S3_BUCKET_NAME", "docuflow-documents")
    endpoint = env.get("MINIO_INTERNAL_ENDPOINT", "http://127.0.0.1:9000")
    suffix = uuid.uuid4().hex
    temp_dir = f"/tmp/docuflow-backup-{suffix}"
    config_dir = f"/tmp/docuflow-backup-mc-{suffix}"
    quote = shlex.quote
    script = "\n".join(
        [
            "set -eu",
            f"export MC_CONFIG_DIR={quote(config_dir)}",
            f'mkdir -p "$MC_CONFIG_DIR" {quote(temp_dir)}',
            'trap \'rm -rf "$MC_CONFIG_DIR"\' EXIT',
            (
                f"mc alias set docuflow {quote(endpoint)} "
                f"{quote(env.get('S3_ACCESS_KEY'))} "
                f"{quote(env.get('S3_SECRET_KEY'))} >/dev/null"
            ),
            (
                f"mc mirror --overwrite --remove=false "
                f"{quote(f'docuflow/{bucket}')} {quote(temp_dir)} >/dev/null"
            ),
        ]
    ) + "\n"

    objects_dir = (backup_dir / "objects").resolve()
    objects_dir.mkdir(parents=True, exist_ok=True)
    try:
        run_container_script(container, script)
        copied = subprocess.run(
            [
                "docker",
                "cp",
                f"{container}:{temp_dir}/.",
                str(objects_dir),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if copied.returncode != 0:
            raise RuntimeError(
                "Unable to copy mirrored objects from MinIO container: "
                + copied.stderr.strip()
            )
    finally:
        remove_container_paths(container, temp_dir, config_dir)

    entries: list[dict] = []
    total_bytes = 0
    for path in sorted(objects_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(objects_dir).as_posix()
        size = path.stat().st_size
        total_bytes += size
        entries.append(
            {
                "key": relative,
                "size": size,
                "etag": None,
                "sha256": sha256_file(path),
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

    try:
        container = resolve_pg_container(env, args.pg_container)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    database = Database(env, container=container)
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
        try:
            s3_container = resolve_s3_container(env, args.minio_container)
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if s3_container:
            print(
                f"Mirroring bucket {bucket} via MinIO container {s3_container} ..."
            )
            object_count, object_bytes, objects = mirror_objects_via_container(
                env, backup_dir, s3_container
            )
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
    try:
        container = resolve_pg_container(env, args.pg_container)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    database = Database(env, container=container, database=drill_db)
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


def restore_objects_via_container(
    env: Env,
    backup_dir: Path,
    manifest: dict,
    bucket: str,
    container: str,
) -> int:
    entries = manifest.get("objects", [])
    objects_dir = backup_dir / "objects"
    for entry in entries:
        relative = Path(*entry["key"].split("/"))
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError(f"Unsafe object key: {entry['key']!r}")
        if not (objects_dir / relative).exists():
            raise RuntimeError(f"Mirrored object missing: {entry['key']}")
    if not entries:
        return 0

    endpoint = env.get("MINIO_INTERNAL_ENDPOINT", "http://127.0.0.1:9000")
    suffix = uuid.uuid4().hex
    parent_dir = f"/tmp/docuflow-restore-{suffix}"
    restore_dir = f"{parent_dir}/objects"
    config_dir = f"/tmp/docuflow-restore-mc-{suffix}"
    quote = shlex.quote
    try:
        run_container_script(container, f"mkdir -p {quote(parent_dir)}\n")
        copied = subprocess.run(
            [
                "docker",
                "cp",
                str(objects_dir.resolve()),
                f"{container}:{parent_dir}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if copied.returncode != 0:
            raise RuntimeError(
                "Unable to copy mirrored objects into MinIO container: "
                + copied.stderr.strip()
            )
        script = "\n".join(
            [
                "set -eu",
                f"export MC_CONFIG_DIR={quote(config_dir)}",
                'trap \'rm -rf "$MC_CONFIG_DIR"\' EXIT',
                'mkdir -p "$MC_CONFIG_DIR"',
                (
                    f"mc alias set docuflow {quote(endpoint)} "
                    f"{quote(env.get('S3_ACCESS_KEY'))} "
                    f"{quote(env.get('S3_SECRET_KEY'))} >/dev/null"
                ),
                (
                    f"mc mirror --overwrite {quote(restore_dir)} "
                    f"{quote(f'docuflow/{bucket}')} >/dev/null"
                ),
            ]
        ) + "\n"
        run_container_script(container, script)
    finally:
        remove_container_paths(container, parent_dir, config_dir)
    return len(entries)


def command_restore_objects(args: argparse.Namespace) -> int:
    env = Env(load_env(Path(args.env_file)))
    backup_dir = Path(args.backup)
    manifest = json.loads(
        (backup_dir / "manifest.json").read_text(encoding="utf-8")
    )
    bucket = args.target_bucket or env.get("S3_BUCKET_NAME", "docuflow-documents")
    try:
        s3_container = resolve_s3_container(env, args.minio_container)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if s3_container:
        uploaded = restore_objects_via_container(
            env, backup_dir, manifest, bucket, s3_container
        )
    else:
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
        default=None,
        help=(
            "Compose PostgreSQL container (default: PG_CONTAINER or the "
            "running compose service 'db'); pass \"\" for local pg binaries"
        ),
    )
    parser.add_argument(
        "--minio-container",
        default=None,
        help=(
            "MinIO container for object mirroring (default: MINIO_CONTAINER, "
            "or auto-detected when S3_ENDPOINT_URL is not reachable); pass "
            "\"\" to force boto3"
        ),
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
