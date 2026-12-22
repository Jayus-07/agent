"""企业助手单槽同版启动输入包只读静态校验脚本。

用途：
- 机器校验 launch-input.enterprise-qa.json 与 docker-compose.enterprise-qa.yml 的完整性、
  端口隔离、命名卷隔离、前后端同版证据（产物存在性、BUILD_ID、源码 SHA-256 与构建时间顺序）、
  SYN-HR-LV-04173 夹具摘要及零硬编码秘密约束。
- 绝不启停 Docker、不访问共享栈、不读取 .env 或秘密、不调用 GLM。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = SCRIPT_DIR.parent
WORKTREE_ROOT = RUNTIME_DIR.parents[3]
DEFAULT_MANIFEST = RUNTIME_DIR / "manifest" / "launch-input.enterprise-qa.json"

# 严禁在启动输入包中出现可疑密钥字面量。
SECRET_LITERAL_RE = re.compile(
    r"(?i)(sk-[a-z0-9]{16,}|Bearer\s+[A-Za-z0-9._-]{20,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|-----BEGIN\s+[A-Z ]*PRIVATE KEY-----)"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_iso(ts: str) -> datetime:
    cleaned = ts.strip().replace("Z", "+00:00")
    # 兼容 docker inspect 纳秒精度（裁剪到微秒）
    cleaned = re.sub(r"(\.\d{6})\d+", r"\1", cleaned)
    dt = datetime.fromisoformat(cleaned)
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def validate_package(*, manifest_path: Path = DEFAULT_MANIFEST, check_docker_image: bool = False) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def rec(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rec("manifest.schema_version", manifest.get("schema_version") == "enterprise-qa-launch-input-v1", str(manifest.get("schema_version")))

    # 1. Compose 文件隔离与关键配置核对
    compose_rel = manifest["single_slot_runtime"]["compose_file"]
    compose_path = WORKTREE_ROOT / compose_rel
    rec("compose.exists", compose_path.is_file(), str(compose_path))
    compose_text = compose_path.read_text(encoding="utf-8") if compose_path.is_file() else ""

    slot_id = manifest["slot_id"]
    be_image = manifest["same_version_evidence"]["backend"]["image_id"]
    rec("compose.project_name", f"name: {slot_id}" in compose_text, f"name={slot_id}")
    rec("compose.pinned_backend_image", be_image in compose_text, be_image)
    rec("compose.no_shared_volumes", not re.search(r"\b(agent_pg_data|agent_redis_data|agent_app_data|acc8b89_)\b", compose_text), "禁止引用共享或评测槽命名卷")
    rec("compose.fail_closed_auth", "ALLOW_UNAUTHENTICATED=false" in compose_text and "GATEWAY_AUTH_MODE=enforce" in compose_text and "GATEWAY_SESSION_CHECK=enforce" in compose_text, "认证/网关门禁 enforce 且不绕过")
    rec("compose.obs_db_pinned", "OBS_DB_PGDATABASE=agent_memory" in compose_text and "TRACE_PG_MIRROR_ENABLED=false" in compose_text, "Trace 主存储显式指向隔离 agent_memory")
    rec("compose.rag_and_worker_present", all(svc in compose_text for svc in ("rag-service:", "rag-index-worker:", "db-migrate:", "apisix:", "app:")), "包含完整企业助手与合成文档索引服务集")
    rec("compose.apisix_worktree_ro_mount", "../../../../../apisix/apisix.yaml:/usr/local/apisix/conf/apisix.yaml:ro" in compose_text, "只读挂载工作树内 APISIX 配置")

    # 检查 compose 中每个 host 端口绑定均为 127.0.0.1 且不与共享/评测端口冲突
    forbidden_ports = set(manifest["single_slot_runtime"]["forbidden_shared_ports"])
    port_bindings = re.findall(r'"([^"]+:\d+:\d+)"', compose_text)
    bad_binds = []
    bound_host_ports: set[int] = set()
    for binding in port_bindings:
        parts = binding.split(":")
        if len(parts) != 3 or parts[0] != "127.0.0.1":
            bad_binds.append(binding)
        else:
            p = int(parts[1])
            bound_host_ports.add(p)
            if p in forbidden_ports:
                bad_binds.append(f"conflict:{binding}")
    manifest_ports = {
        v["port"] for k, v in manifest["single_slot_runtime"]["ports"].items()
        if k != "host_specialized_models"
    }
    rec(
        "ports.isolated_loopback",
        not bad_binds and not (manifest_ports & forbidden_ports) and bound_host_ports.issubset(manifest_ports),
        f"compose_ports={sorted(bound_host_ports)}, manifest_ports={sorted(manifest_ports)}, bad={bad_binds}",
    )

    # 2. 后端候选源码 SHA-256 与构建时间顺序
    be_meta = manifest["same_version_evidence"]["backend"]
    be_created = _parse_iso(be_meta["image_created_utc"])
    be_drift: list[str] = []
    for rel, expected_sha in be_meta["candidate_source_sha256"].items():
        p = WORKTREE_ROOT / rel
        if not p.is_file():
            be_drift.append(f"missing:{rel}")
            continue
        actual_sha = _sha256(p)
        if actual_sha != expected_sha:
            be_drift.append(f"sha_mismatch:{rel}")
        mtime_utc = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
        if mtime_utc > be_created:
            be_drift.append(f"newer_than_image:{rel}")
    rec("same_version.backend_sources", not be_drift, f"checked={len(be_meta['candidate_source_sha256'])}, drift={be_drift}")

    # 3. 前端 standalone 产物与源码 SHA-256 / BUILD_ID
    fe_meta = manifest["same_version_evidence"]["frontend"]
    build_id_path = WORKTREE_ROOT / fe_meta["build_id_file"]
    entry_path = WORKTREE_ROOT / fe_meta["entrypoint"]
    actual_build_id = build_id_path.read_text(encoding="utf-8").strip() if build_id_path.is_file() else ""
    static_missing = [d for d in fe_meta["required_static_dirs"] if not (WORKTREE_ROOT / d).is_dir()]
    rec(
        "same_version.frontend_artifact",
        entry_path.is_file() and actual_build_id == fe_meta["build_id"] and not static_missing,
        f"build_id={actual_build_id!r}, entry={entry_path.is_file()}, missing_dirs={static_missing}",
    )
    fe_created = _parse_iso(fe_meta["build_created_local"])
    fe_drift: list[str] = []
    for rel, expected_sha in fe_meta["candidate_source_sha256"].items():
        p = WORKTREE_ROOT / rel
        if not p.is_file():
            fe_drift.append(f"missing:{rel}")
            continue
        if _sha256(p) != expected_sha:
            fe_drift.append(f"sha_mismatch:{rel}")
        mtime_utc = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
        if mtime_utc > fe_created:
            fe_drift.append(f"newer_than_build:{rel}")
    rec("same_version.frontend_sources", not fe_drift, f"checked={len(fe_meta['candidate_source_sha256'])}, drift={fe_drift}")

    # 4. 合成夹具与既有验收脚本路径核对
    fx = manifest["synthetic_fixture"]
    doc_path = WORKTREE_ROOT / fx["document_path"]
    vec_path = WORKTREE_ROOT / fx["vectors_path"]
    verifier_path = WORKTREE_ROOT / manifest["acceptance_handoff"]["reused_verifier_script"]
    rec(
        "fixtures.integrity",
        doc_path.is_file()
        and _sha256(doc_path) == fx["document_sha256"]
        and vec_path.is_file()
        and _sha256(vec_path) == fx["vectors_sha256"]
        and verifier_path.is_file(),
        "SYN-HR-LV-04173 合成文档、U2/U3 向量与既有验收脚本均在位且未漂移",
    )

    # 5. APISIX 源目录存在性（工作树内只读挂载目标）
    apisix_files = ["apisix/apisix.yaml", "apisix/config.yaml", "apisix/plugins"]
    missing_apisix = [f for f in apisix_files if not (WORKTREE_ROOT / f).exists()]
    rec("apisix.worktree_sources", not missing_apisix, f"missing={missing_apisix}")

    # 6. 零秘密字面量扫描（仅扫本启动输入包）
    secret_hits: list[str] = []
    for fpath in RUNTIME_DIR.rglob("*"):
        if not fpath.is_file() or fpath.suffix in {".pyc"}:
            continue
        if fpath.name == Path(__file__).name:
            continue
        text = fpath.read_text(encoding="utf-8", errors="ignore")
        if SECRET_LITERAL_RE.search(text):
            secret_hits.append(str(fpath.relative_to(WORKTREE_ROOT)))
    rec("security.zero_secret_literals", not secret_hits, f"hits={secret_hits}")

    # 7. 可选只读 Docker 镜像存在性核实（仅 docker image inspect，绝不启停容器）
    if check_docker_image:
        proc = subprocess.run(
            [
                "docker", "image", "inspect", be_image,
                "--format", '{{index .Config.Labels "org.opencontainers.image.revision"}}|{{index .Config.Labels "agent.acceptance.patch"}}',
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        out = (proc.stdout or "").strip()
        expected_out = f"{be_meta['oci_revision_label']}|enterprise-failure-history-20261207"
        rec(
            "docker.candidate_image_present",
            proc.returncode == 0 and out == expected_out,
            f"rc={proc.returncode}, labels={out!r}",
        )

    passed = all(c["passed"] for c in checks)
    return {
        "package_valid": passed,
        "slot_id": slot_id,
        "total_checks": len(checks),
        "failed_checks": [c for c in checks if not c["passed"]],
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读校验企业助手同版单槽启动输入包")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--check-docker-image", action="store_true", help="附加只读 docker image inspect 核实候选后端镜像仍在本地")
    args = parser.parse_args(argv)
    result = validate_package(manifest_path=args.manifest, check_docker_image=args.check_docker_image)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["package_valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
