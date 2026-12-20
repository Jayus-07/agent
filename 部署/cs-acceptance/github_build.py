"""客服验收镜像构建输入校验及不可变 digest 清单生成。"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

IMAGE_NAMES = ("backend", "frontend", "admin", "cs")
RUN_ID_RE = re.compile(r"^cs-e2e-[a-z0-9-]{4,48}$")
ACCEPTANCE_REF_RE = re.compile(r"^refs/heads/cs-acceptance-build/(?P<run_id>cs-e2e-[a-z0-9-]{4,48})$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
REPOSITORY_RE = re.compile(r"^ghcr\.io/[a-z0-9._-]+(?:/[a-z0-9._-]+)*$")
INFRA_IMAGE_PREFIXES = {
    "apisix": "apache/apisix@sha256:",
    "postgres": "pgvector/pgvector@sha256:",
    "redis": "redis@sha256:",
    "pgbouncer": "edoburu/pgbouncer@sha256:",
}
BUILD_CONFIG_FIELDS = frozenset(
    {
        "run_id",
        "customer_origin",
        "admin_origin",
        "agent_origin",
        "gateway_ws_origin",
        "apisix_image",
        "postgres_image",
        "redis_image",
        "pgbouncer_image",
    }
)
PRODUCTION_HOST_SUFFIX = "anyanyan.me"


def _origin(value: Any, field: str, scheme: str) -> tuple[str, str]:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(field)
    try:
        parsed = urlsplit(value)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        valid = (
            parsed.scheme.lower() == scheme
            and hostname
            and "." in hostname
            and not parsed.username
            and not parsed.password
            and parsed.port in (None, 443)
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError as exc:
        raise ValueError(field) from exc
    if not valid:
        raise ValueError(field)
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        raise ValueError(field)
    return f"{scheme}://{hostname}", hostname


def _production_hosts(values: Mapping[str, str]) -> set[str]:
    defaults = {
        "production_admin_origin": "https://admin.anyanyan.me",
        "production_agent_origin": "https://cs.anyanyan.me",
        "production_ws_origin": "wss://cs.anyanyan.me",
    }
    hosts = {PRODUCTION_HOST_SUFFIX}
    for key, default in defaults.items():
        raw = values.get(key) or default
        if not isinstance(raw, str):
            raise ValueError(key)
        try:
            parsed = urlsplit(raw)
            hostname = (parsed.hostname or "").lower().rstrip(".")
            if (
                parsed.scheme.lower() not in {"https", "wss"}
                or not hostname
                or parsed.username
                or parsed.password
                or parsed.port not in (None, 443)
                or parsed.path not in ("", "/")
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError(key)
        except ValueError as exc:
            raise ValueError(key) from exc
        hosts.add(hostname)
    return hosts


def _infra_images(values: Mapping[str, str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for name, prefix in INFRA_IMAGE_PREFIXES.items():
        value = values.get(f"{name}_image", values.get(name, ""))
        if (
            not isinstance(value, str)
            or not value.startswith(prefix)
            or not re.fullmatch(r"[0-9a-f]{64}", value[len(prefix) :])
        ):
            raise ValueError(f"{name}_image")
        result[name] = value
    return result


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("buildConfig.duplicateKey")
        result[key] = value
    return result


def resolve_trigger_inputs(environment: Mapping[str, str]) -> dict[str, str]:
    """只接受专用验收分支；push 从受校验的非秘密配置读取，手动运行读表单。"""
    event_name = environment.get("GITHUB_EVENT_NAME", "")
    branch_match = ACCEPTANCE_REF_RE.fullmatch(environment.get("GITHUB_REF", ""))
    if event_name not in {"push", "workflow_dispatch"} or not branch_match:
        raise ValueError("github.ref")

    if event_name == "push":
        raw_config = environment.get("CS_ACCEPTANCE_BUILD_CONFIG_JSON", "")
        if not raw_config or len(raw_config) > 16_384:
            raise ValueError("buildConfig.missingOrTooLarge")
        try:
            config = json.loads(raw_config, object_pairs_hook=_unique_json_object)
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError("buildConfig.json") from exc
        if not isinstance(config, dict) or set(config) != BUILD_CONFIG_FIELDS:
            raise ValueError("buildConfig.fields")
        if any(not isinstance(value, str) for value in config.values()):
            raise ValueError("buildConfig.values")
    else:
        config = {name: environment.get(name.upper(), "") for name in BUILD_CONFIG_FIELDS}

    if config.get("run_id") != branch_match.group("run_id"):
        raise ValueError("buildConfig.branchRunIdMismatch")

    return {
        **config,
        "production_admin_origin": environment.get("PRODUCTION_ADMIN_ORIGIN", ""),
        "production_agent_origin": environment.get("PRODUCTION_AGENT_ORIGIN", ""),
        "production_ws_origin": environment.get("PRODUCTION_WS_ORIGIN", ""),
    }


def validate_build_inputs(values: Mapping[str, str]) -> dict[str, Any]:
    """检查验收批次与四个公开测试入口；错误只返回字段名，不回显输入值。"""
    run_id = values.get("run_id", "")
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("run_id")

    origins: dict[str, str] = {}
    hostnames: dict[str, str] = {}
    for key, scheme in (
        ("customer_origin", "https"),
        ("admin_origin", "https"),
        ("agent_origin", "https"),
        ("gateway_ws_origin", "wss"),
    ):
        normalized, hostname = _origin(values.get(key), key, scheme)
        origins[key] = normalized
        hostnames[key] = hostname
    if len(set(hostnames.values())) != len(hostnames):
        raise ValueError("origins.uniqueHosts")

    blocked_hosts = _production_hosts(values)
    for hostname in hostnames.values():
        if any(
            hostname == blocked or hostname.endswith(f".{blocked}") or blocked.endswith(f".{hostname}")
            for blocked in blocked_hosts
        ):
            raise ValueError("origins.productionHost")

    build_origins = {
        "customerOrigin": origins["customer_origin"],
        "customerAdminUrl": origins["admin_origin"],
        "customerCsUrl": origins["agent_origin"],
        "agentWsOrigin": origins["gateway_ws_origin"],
    }
    return {
        "run_id": run_id,
        "build_origins": build_origins,
        "production_hostnames": sorted(blocked_hosts),
        "infrastructure_images": _infra_images(values),
    }


def _valid_source_sha(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA_RE.fullmatch(value))


def _acceptance_tag_is_valid(
    tag: Any,
    repository: str,
    run_id: str,
    source_sha: str,
    component: str,
) -> bool:
    if not isinstance(tag, str) or ":" not in tag:
        return False
    tag_repository, tag_name = tag.rsplit(":", maxsplit=1)
    expected = re.compile(
        rf"^cs-acceptance-{re.escape(run_id)}-\d+-\d+-"
        rf"{re.escape(component)}-{re.escape(source_sha[:7])}$"
    )
    return tag_repository == repository and bool(expected.fullmatch(tag_name))


def compressed_image_size(manifest: Any) -> int:
    """计算单平台 OCI/Docker manifest 中配置与压缩层的总字节数。"""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("layers"), list):
        raise ValueError("registryManifest.singlePlatformRequired")
    config = manifest.get("config")
    if not isinstance(config, dict) or type(config.get("size")) is not int or config["size"] < 0:
        raise ValueError("registryManifest.configSize")
    layer_sizes = [layer.get("size") for layer in manifest["layers"] if isinstance(layer, dict)]
    if len(layer_sizes) != len(manifest["layers"]) or any(type(size) is not int or size < 0 for size in layer_sizes):
        raise ValueError("registryManifest.layerSize")
    return config["size"] + sum(layer_sizes)


def create_image_record(
    *,
    component: str,
    repository: str,
    tag: str,
    digest: str,
    source_sha: str,
    run_id: str,
    build_origins: Any,
    registry_manifest: Any,
) -> dict[str, Any]:
    if component not in IMAGE_NAMES:
        raise ValueError("component")
    if not REPOSITORY_RE.fullmatch(repository):
        raise ValueError("repository")
    if not DIGEST_RE.fullmatch(digest):
        raise ValueError("digest")
    if not _valid_source_sha(source_sha):
        raise ValueError("sourceSha")
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("runId")
    if not _acceptance_tag_is_valid(tag, repository, run_id, source_sha, component):
        raise ValueError("tag")
    if not isinstance(build_origins, dict):
        raise ValueError("buildOrigins")
    size_bytes = compressed_image_size(registry_manifest)
    return {
        "component": component,
        "repository": repository,
        "tag": tag,
        "digest": digest,
        "ref": f"{repository}@{digest}",
        "sourceSha": source_sha,
        "compressedSizeBytes": size_bytes,
        "buildOrigins": build_origins,
    }


def create_manifest(
    *,
    records: Mapping[str, Any],
    run_id: str,
    source_sha: str,
    build_origins: Any,
    infrastructure_images: Any,
    production_hostnames: Any,
) -> dict[str, Any]:
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("runId")
    if not _valid_source_sha(source_sha):
        raise ValueError("sourceSha")
    if set(records) != set(IMAGE_NAMES):
        raise ValueError("images.completeSetRequired")
    if (
        not isinstance(build_origins, dict)
        or set(build_origins) != {"customerOrigin", "customerAdminUrl", "customerCsUrl", "agentWsOrigin"}
        or any(not isinstance(value, str) or not value for value in build_origins.values())
        or not isinstance(production_hostnames, list)
        or any(not isinstance(value, str) or not value for value in production_hostnames)
    ):
        raise ValueError("buildOrigins")
    infra = _infra_images(infrastructure_images)

    repositories: set[str] = set()
    refs: dict[str, str] = {}
    tags: dict[str, str] = {}
    sizes: dict[str, int] = {}
    sources: dict[str, str] = {}
    for name in IMAGE_NAMES:
        record = records[name]
        if not isinstance(record, dict) or record.get("sourceSha") != source_sha:
            raise ValueError(f"imageSources.{name}")
        repository = record.get("repository")
        digest = record.get("digest")
        tag = record.get("tag")
        size = record.get("compressedSizeBytes")
        if not isinstance(repository, str) or not REPOSITORY_RE.fullmatch(repository):
            raise ValueError(f"images.{name}.repository")
        if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
            raise ValueError(f"images.{name}.digest")
        if not _acceptance_tag_is_valid(tag, repository, run_id, source_sha, name):
            raise ValueError(f"tags.{name}")
        if type(size) is not int or size <= 0:
            raise ValueError(f"imageSizesBytes.{name}")
        if record.get("buildOrigins") != build_origins:
            raise ValueError(f"buildOrigins.{name}")
        repositories.add(repository)
        refs[name] = f"{repository}@{digest}"
        tags[name] = tag
        sizes[name] = size
        sources[name] = source_sha
    if len(repositories) != 1:
        raise ValueError("images.commonRepository")
    if len(set(tags.values())) != len(IMAGE_NAMES):
        raise ValueError("tags.unique")

    return {
        "acceptanceRunId": run_id,
        "commit": source_sha,
        "gatewayConfigSha": source_sha,
        "images": refs,
        "imageSources": sources,
        "imageSizesBytes": sizes,
        "tags": tags,
        "infrastructureImages": infra,
        "buildOrigins": build_origins,
        "productionHostnames": sorted(set(production_hostnames)),
    }


def _write_json(path: str, document: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _json_env(name: str) -> Any:
    try:
        return json.loads(os.environ[name])
    except (KeyError, json.JSONDecodeError) as exc:
        raise ValueError(name) from exc


def _write_github_output(path: str, values: Mapping[str, str]) -> None:
    lines = []
    for key, value in values.items():
        if "\n" in value or "\r" in value:
            raise ValueError("githubOutput")
        lines.append(f"{key}={value}")
    with Path(path).open("a", encoding="utf-8", newline="") as output:
        output.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="构建客服验收镜像的离线安全校验与清单工具")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("validate", help="校验专用验收事件输入并写入 GitHub step outputs")
    image_parser = subparsers.add_parser("record-image", help="记录单张已构建镜像的不可变 digest")
    image_parser.add_argument("--component", required=True)
    image_parser.add_argument("--repository", required=True)
    image_parser.add_argument("--tag", required=True)
    image_parser.add_argument("--digest", required=True)
    image_parser.add_argument("--source-sha", required=True)
    image_parser.add_argument("--run-id", required=True)
    image_parser.add_argument("--registry-manifest", required=True)
    image_parser.add_argument("--output", required=True)
    manifest_parser = subparsers.add_parser("manifest", help="合并四张镜像记录为验收清单")
    manifest_parser.add_argument("--metadata-dir", required=True)
    manifest_parser.add_argument("--run-id", required=True)
    manifest_parser.add_argument("--source-sha", required=True)
    manifest_parser.add_argument("--output", required=True)
    args = parser.parse_args()

    try:
        if args.command == "validate":
            validated = validate_build_inputs(resolve_trigger_inputs(os.environ))
            outputs = os.environ.get("GITHUB_OUTPUT")
            if not outputs:
                raise ValueError("GITHUB_OUTPUT")
            build_origins_json = json.dumps(validated["build_origins"], separators=(",", ":"))
            infra_json = json.dumps(validated["infrastructure_images"], separators=(",", ":"))
            production_hosts_json = json.dumps(validated["production_hostnames"], separators=(",", ":"))
            _write_github_output(
                outputs,
                {
                    "run_id": validated["run_id"],
                    "customer_origin": validated["build_origins"]["customerOrigin"],
                    "admin_origin": validated["build_origins"]["customerAdminUrl"],
                    "agent_origin": validated["build_origins"]["customerCsUrl"],
                    "gateway_ws_origin": validated["build_origins"]["agentWsOrigin"],
                    "build_origins_json": build_origins_json,
                    "infrastructure_images_json": infra_json,
                    "production_hostnames_json": production_hosts_json,
                },
            )
            print("PASS：验收批次、测试域名和基础设施 digest 校验通过。")
        elif args.command == "record-image":
            manifest = json.loads(Path(args.registry_manifest).read_text(encoding="utf-8"))
            record = create_image_record(
                component=args.component,
                repository=args.repository,
                tag=args.tag,
                digest=args.digest,
                source_sha=args.source_sha,
                run_id=args.run_id,
                build_origins=_json_env("BUILD_ORIGINS_JSON"),
                registry_manifest=manifest,
            )
            _write_json(args.output, record)
            print("PASS：单镜像 digest 和压缩大小已记录。")
        else:
            metadata_dir = Path(args.metadata_dir)
            records = {
                name: json.loads((metadata_dir / f"{name}.json").read_text(encoding="utf-8")) for name in IMAGE_NAMES
            }
            result = create_manifest(
                records=records,
                run_id=args.run_id,
                source_sha=args.source_sha,
                build_origins=_json_env("BUILD_ORIGINS_JSON"),
                infrastructure_images=_json_env("INFRASTRUCTURE_IMAGES_JSON"),
                production_hostnames=_json_env("PRODUCTION_HOSTNAMES_JSON"),
            )
            _write_json(args.output, result)
            print("PASS：四镜像同 SHA 验收清单已生成。")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        detail = str(exc) if isinstance(exc, ValueError) else "fileOrJson"
        print(f"BLOCKED：验收镜像构建输入或产物无效（{detail}）。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
