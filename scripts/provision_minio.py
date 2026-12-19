#!/usr/bin/env python3
"""Provision the MinIO bucket and least-privilege API user for DocuFlow AI.

Subcommands: none. Running the script:
  1. creates the documents bucket if missing (`S3_BUCKET_NAME`),
  2. creates/updates an IAM policy limited to that bucket,
  3. creates/updates the API access key (`S3_ACCESS_KEY`/`S3_SECRET_KEY`),
  4. attaches the bucket policy to that user.

The operations are idempotent, so the script can be re-run after rotating the
API credentials or changing the bucket name. Root credentials
(`MINIO_ROOT_USER`/`MINIO_ROOT_PASSWORD`) are only used to administer MinIO
through `mc` inside the running MinIO container; the API never receives them.

For a managed/cloud S3 provider, create the bucket and scoped IAM user with the
provider's own tooling and only use this script with the self-hosted MinIO
container from compose.yaml / compose.prod.yaml.

Environment values are read from the repository `.env` unless --env-file is
given; non-empty process environment variables take precedence.

Examples:
  python scripts/provision_minio.py
  python scripts/provision_minio.py --env-file .env.production
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUCKET_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")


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


def policy_name_for(bucket: str) -> str:
    safe_bucket = re.sub(r"[^A-Za-z0-9_-]", "-", bucket)
    return f"docuflow-{safe_bucket}"[:120]


def build_policy(bucket: str) -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": [
                    "s3:ListBucket",
                    "s3:GetBucketLocation",
                    "s3:ListBucketMultipartUploads",
                ],
                "Resource": [f"arn:aws:s3:::{bucket}"],
            },
            {
                "Effect": "Allow",
                "Action": [
                    "s3:GetObject",
                    "s3:PutObject",
                    "s3:DeleteObject",
                    "s3:AbortMultipartUpload",
                    "s3:ListMultipartUploadParts",
                ],
                "Resource": [f"arn:aws:s3:::{bucket}/*"],
            },
        ],
    }


def validate_settings(
    *,
    bucket: str,
    access_key: str,
    secret_key: str,
    root_user: str,
    root_password: str,
) -> None:
    if not BUCKET_PATTERN.fullmatch(bucket) or ".." in bucket:
        raise ValueError(
            f"Invalid S3_BUCKET_NAME {bucket!r}: use 3-63 lowercase letters, "
            "digits, dots or hyphens"
        )
    if len(access_key) < 3:
        raise ValueError("S3_ACCESS_KEY must be at least 3 characters")
    if len(secret_key) < 8:
        raise ValueError("S3_SECRET_KEY must be at least 8 characters")
    if access_key == root_user or secret_key == root_password:
        raise ValueError(
            "S3_ACCESS_KEY/S3_SECRET_KEY must not reuse the MinIO root credentials"
        )
    if not root_user or not root_password:
        raise ValueError("MINIO_ROOT_USER and MINIO_ROOT_PASSWORD are required")


def resolve_container(explicit: str | None, env: Env) -> str:
    if explicit is not None:
        if not explicit.strip():
            raise ValueError("--minio-container must not be empty")
        return explicit.strip()
    configured = env.get("MINIO_CONTAINER").strip()
    if configured:
        return configured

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
        raise RuntimeError(
            "Unable to list Docker containers: " + result.stderr.strip()
        )
    candidates = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise RuntimeError(
            "No running MinIO compose container found; start the stack or "
            "pass --minio-container / MINIO_CONTAINER"
        )
    raise RuntimeError(
        "Multiple MinIO containers are running ("
        + ", ".join(candidates)
        + "); pass --minio-container or MINIO_CONTAINER"
    )


def build_remote_script(
    *,
    endpoint: str,
    root_user: str,
    root_password: str,
    bucket: str,
    access_key: str,
    secret_key: str,
    policy_name: str,
    policy_json: str,
) -> str:
    quote = shlex.quote
    lines = [
        "set -eu",
        "export MC_CONFIG_DIR=/tmp/docuflow-provision-mc",
        "POLICY_FILE=/tmp/docuflow-provision-policy.json",
        'trap \'rm -rf "$MC_CONFIG_DIR" "$POLICY_FILE"\' EXIT',
        'mkdir -p "$MC_CONFIG_DIR"',
        (
            "mc alias set docuflow "
            f"{quote(endpoint)} {quote(root_user)} {quote(root_password)} >/dev/null"
        ),
        f"mc mb --ignore-existing {quote(f'docuflow/{bucket}')} >/dev/null",
        "cat > \"$POLICY_FILE\" <<'DOCUFLOW_POLICY'",
        policy_json,
        "DOCUFLOW_POLICY",
        (
            f"mc admin policy create docuflow {quote(policy_name)} "
            '"$POLICY_FILE" >/dev/null'
        ),
        (
            f"mc admin user add docuflow {quote(access_key)} "
            f"{quote(secret_key)} >/dev/null"
        ),
        (
            "mc admin policy attach docuflow "
            f"{quote(policy_name)} --user {quote(access_key)} >/dev/null"
        ),
    ]
    return "\n".join(lines) + "\n"


def provision(env_file: Path, container: str | None) -> int:
    env = Env(load_env(env_file))
    bucket = env.get("S3_BUCKET_NAME", "docuflow-documents")
    access_key = env.get("S3_ACCESS_KEY")
    secret_key = env.get("S3_SECRET_KEY")
    root_user = env.get("MINIO_ROOT_USER")
    root_password = env.get("MINIO_ROOT_PASSWORD")
    endpoint = env.get("MINIO_PROVISION_ENDPOINT", "http://127.0.0.1:9000")

    try:
        validate_settings(
            bucket=bucket,
            access_key=access_key,
            secret_key=secret_key,
            root_user=root_user,
            root_password=root_password,
        )
        target = resolve_container(container, env)
    except (ValueError, RuntimeError) as exc:
        print(f"MinIO provisioning failed: {exc}", file=sys.stderr)
        return 1

    policy_name = policy_name_for(bucket)
    policy_json = json.dumps(build_policy(bucket), indent=2)
    script = build_remote_script(
        endpoint=endpoint,
        root_user=root_user,
        root_password=root_password,
        bucket=bucket,
        access_key=access_key,
        secret_key=secret_key,
        policy_name=policy_name,
        policy_json=policy_json,
    )

    try:
        result = subprocess.run(
            ["docker", "exec", "-i", target, "sh", "-s"],
            input=script.encode("utf-8"),
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        print("MinIO provisioning failed: docker CLI not found", file=sys.stderr)
        return 1

    if result.returncode != 0:
        error = (
            result.stderr.decode("utf-8", errors="replace").strip()
            or result.stdout.decode("utf-8", errors="replace").strip()
        )
        print(f"MinIO provisioning failed: {error}", file=sys.stderr)
        return 1

    print("MinIO provisioning complete:")
    print(f"  container: {target}")
    print(f"  endpoint:  {endpoint}")
    print(f"  bucket:    {bucket}")
    print(f"  user:      {access_key}")
    print(f"  policy:    {policy_name} (limited to {bucket})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env-file",
        default=str(REPO_ROOT / ".env"),
        help="Environment file (default: repository .env)",
    )
    parser.add_argument(
        "--minio-container",
        default=None,
        help=(
            "Running MinIO container to administer (default: MINIO_CONTAINER "
            "or the single compose service 'minio')"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return provision(Path(args.env_file), args.minio_container)


if __name__ == "__main__":
    raise SystemExit(main())
