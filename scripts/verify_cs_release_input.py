"""本地校验客服候选输入清单；只读本地文件和 Git 元数据，不访问服务。"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any


BASE_BRANCH = "codex/cs-unified-acceptance-20261207"
BASE_COMMIT = "8b8903dcc5952ab503a72231f31bb87ccc707802"
MANIFEST_RELATIVE = (
    "docs/tasks/cs-dispatch-timeout-ticket/"
    "RELEASE-INPUT-20261207.sha256.json"
)
EXPECTED_MANIFEST_SHA256 = "5a03875ee1069cf0a52a41d0330284d5ab98bb97a03d321cada46129bcefaff1"
TOOL_RELATIVE = "scripts/verify_cs_release_input.py"
UNTRACKED_TESTS = {
    "backend/tests/api/test_cs_admin_agent_message_trace.py",
    "backend/tests/api/test_cs_agent_message_idempotency.py",
    "backend/tests/customer_service/test_timeout_ticket_maintenance_real_pg.py",
    "frontend-cs/src/cs2/tickets-admin-page.test.tsx",
    "frontend-cs/src/cs2/workspace/api.test.ts",
    "frontend-cs/src/cs2/workspace/reply-recovery.test.ts",
}
UNTRACKED_RUNTIME = {
    "frontend-cs/src/cs2/workspace/reply-recovery.ts",
}
UNTRACKED_PRODUCT_FILES = UNTRACKED_TESTS | UNTRACKED_RUNTIME

# 每个路径必须逐项列入；不扫描目录来扩大候选范围。
PATH_GROUPS = {
    "app": {
        "runtime": [
            "backend/app/api/routes/cs_admin_subroutes/conversations.py",
            "backend/app/api/routes/cs_admin_subroutes/handoff.py",
            "backend/app/api/routes/cs_agent_offers.py",
            "backend/app/api/routes/cs_dispatch.py",
            "backend/config/customer_service.py",
            "backend/customer_service/handoff/dispatch/reaper.py",
            "backend/customer_service/trace.py",
            "backend/observability/trace_store.py",
            "backend/observability/trace_store_pg.py",
            "scripts/ensure_dbs.py",
            "scripts/init_db.py",
        ],
        "tests": [
            "backend/tests/api/test_cs_admin_agent_message_trace.py",
            "backend/tests/api/test_cs_admin_api.py",
            "backend/tests/api/test_cs_admin_claim_regression.py",
            "backend/tests/api/test_cs_agent_message_idempotency.py",
            "backend/tests/api/test_cs_agent_offers_api.py",
            "backend/tests/api/test_cs_dispatch.py",
            "backend/tests/customer_service/test_business_service_mock_flow.py",
            "backend/tests/customer_service/test_dispatch_offers.py",
            "backend/tests/customer_service/test_reporter_facts.py",
            "backend/tests/customer_service/test_timeout_ticket_maintenance_real_pg.py",
            "backend/tests/customer_service/test_timeout_ticket_summary_jobs.py",
            "backend/tests/test_startup_validation.py",
        ],
    },
    "customer_frontend": {
        "runtime": [
            "frontend/src/cs2/ConfirmCard.tsx",
            "frontend/src/cs2/CustomerAnswerMarkdown.tsx",
            "frontend/src/cs2/CustomerServicePage.tsx",
        ],
        "tests": [
            "frontend/src/cs2/customer-service-page.test.tsx",
        ],
    },
    "agent_manager": {
        "runtime": [
            "frontend-cs/src/app/cs/refunds/page.tsx",
            "frontend-cs/src/cs2/ConversationsAdminPage.tsx",
            "frontend-cs/src/cs2/TicketsAdminPage.tsx",
            "frontend-cs/src/cs2/WorkstationShell.tsx",
            "frontend-cs/src/cs2/nav.ts",
            "frontend-cs/src/cs2/workspace/WorkbenchPage.tsx",
            "frontend-cs/src/cs2/workspace/api.ts",
            "frontend-cs/src/cs2/workspace/reply-recovery.ts",
        ],
        "tests": [
            "frontend-cs/src/app/cs/dashboard/page.test.tsx",
            "frontend-cs/src/app/cs/refunds/page.test.tsx",
            "frontend-cs/src/cs2/conversations-admin.test.tsx",
            "frontend-cs/src/cs2/nav.test.ts",
            "frontend-cs/src/cs2/tickets-admin-page.test.tsx",
            "frontend-cs/src/cs2/workspace/use-agent-socket.test.tsx",
            "frontend-cs/src/cs2/workspace/api.test.ts",
            "frontend-cs/src/cs2/workspace/reply-recovery.test.ts",
            "frontend-cs/src/cs2/workspace/workbench-page.test.tsx",
            "frontend-cs/src/cs2/workstation-shell.test.tsx",
        ],
    },
}


def _run_git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    return result.stdout


def _all_paths() -> list[str]:
    return [
        path
        for group in PATH_GROUPS.values()
        for category in ("runtime", "tests")
        for path in group[category]
    ]


def _manifest_document(root: Path) -> dict[str, Any]:
    groups: dict[str, dict[str, list[dict[str, str]]]] = {}
    for group_name, categories in PATH_GROUPS.items():
        groups[group_name] = {}
        for category, paths in categories.items():
            entries: list[dict[str, str]] = []
            for relative in paths:
                file_path = _safe_candidate_file(root, relative)
                entries.append(
                    {
                        "path": relative,
                        "sha256": hashlib.sha256(file_path.read_bytes()).hexdigest(),
                    }
                )
            groups[group_name][category] = entries
    return {
        "format": "customer-service-release-input-sha256-v1",
        "base_branch": BASE_BRANCH,
        "base_commit": BASE_COMMIT,
        "groups": groups,
    }


def _safe_candidate_file(root: Path, relative: str) -> Path:
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or "\\" in relative:
        raise ValueError(f"候选路径格式非法：{relative}")
    lowered = relative.lower()
    if (
        ".env" in lowered
        or "credential" in lowered
        or "secret" in lowered
        or relative.startswith("部署/cs-acceptance/")
    ):
        raise ValueError(f"候选路径触及排除范围：{relative}")

    path = root.joinpath(*pure.parts)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"候选文件缺失或不是普通文件：{relative}")
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError(f"候选路径越出工作树：{relative}")
    return path


def _candidate_test_path(path: str) -> bool:
    in_product_tree = path.startswith(
        ("backend/tests/", "frontend/src/", "frontend-cs/src/")
    )
    name = PurePosixPath(path).name.lower()
    return in_product_tree and (
        (name.startswith("test_") and name.endswith(".py"))
        or ".test." in name
        or ".spec." in name
    )


def _validate_worktree(root: Path) -> list[str]:
    errors: list[str] = []
    branch = _run_git(root, "branch", "--show-current").strip()
    head = _run_git(root, "rev-parse", "HEAD").strip()
    if branch != BASE_BRANCH:
        errors.append(f"分支不匹配：{branch}")
    if head != BASE_COMMIT:
        errors.append(f"基线提交不匹配：{head}")

    staged = _run_git(root, "diff", "--cached", "--name-only").splitlines()
    if staged:
        errors.append("暂存区非空：" + ", ".join(staged))

    actual_modified = set(
        _run_git(
            root,
            "diff",
            "--name-only",
            "HEAD",
            "--",
            "backend",
            "scripts",
            "frontend",
            "frontend-cs",
        ).splitlines()
    )
    expected_modified = set(_all_paths()) - UNTRACKED_PRODUCT_FILES
    if actual_modified != expected_modified:
        unexpected = sorted(actual_modified - expected_modified)
        missing = sorted(expected_modified - actual_modified)
        if unexpected:
            errors.append("候选代码范围外的改动：" + ", ".join(unexpected))
        if missing:
            errors.append("候选代码改动缺失：" + ", ".join(missing))

    raw_untracked = _run_git(
        root, "ls-files", "--others", "--exclude-standard", "-z"
    )
    untracked = {item for item in raw_untracked.split("\0") if item}
    observed_tests = {path for path in untracked if _candidate_test_path(path)}
    if observed_tests != UNTRACKED_TESTS:
        unexpected = sorted(observed_tests - UNTRACKED_TESTS)
        missing = sorted(UNTRACKED_TESTS - observed_tests)
        if unexpected:
            errors.append("发现未列入的新测试：" + ", ".join(unexpected))
        if missing:
            errors.append("预期的未跟踪测试不存在：" + ", ".join(missing))

    product_prefixes = ("backend/", "scripts/", "frontend/", "frontend-cs/")
    observed_untracked_product = {
        path
        for path in untracked
        if path.startswith(product_prefixes)
        and path != TOOL_RELATIVE
    }
    if observed_untracked_product != UNTRACKED_PRODUCT_FILES:
        unexpected_untracked_product = sorted(
            observed_untracked_product - UNTRACKED_PRODUCT_FILES
        )
        missing_untracked_product = sorted(
            UNTRACKED_PRODUCT_FILES - observed_untracked_product
        )
        if unexpected_untracked_product:
            errors.append(
                "候选范围外的未跟踪产品文件："
                + ", ".join(unexpected_untracked_product)
            )
        if missing_untracked_product:
            errors.append(
                "清单预期的未跟踪产品文件不存在："
                + ", ".join(missing_untracked_product)
            )

    expected_tests = {
        path
        for group in PATH_GROUPS.values()
        for path in group["tests"]
    }
    if not UNTRACKED_TESTS <= expected_tests:
        errors.append("允许清单漏掉了未跟踪测试")
    return errors


def _write_manifest(root: Path, manifest_path: Path) -> int:
    errors = _validate_worktree(root)
    if errors:
        for error in errors:
            print(f"拒绝生成：{error}", file=sys.stderr)
        return 1
    if manifest_path.exists():
        print("拒绝覆盖已存在的清单；需人工审阅后再处理。", file=sys.stderr)
        return 1
    document = _manifest_document(root)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    manifest_path.write_text(payload, encoding="utf-8", newline="\n")
    print(f"已生成本地清单：{manifest_path.relative_to(root).as_posix()}")
    print(f"SHA256={hashlib.sha256(payload.encode('utf-8')).hexdigest()}")
    return 0


def _refresh_manifest(root: Path, manifest_path: Path) -> int:
    try:
        current_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    except OSError:
        print("拒绝刷新：现有清单缺失。", file=sys.stderr)
        return 1
    if current_hash != EXPECTED_MANIFEST_SHA256:
        print("拒绝刷新：现有清单不匹配工具固定的旧 SHA256。", file=sys.stderr)
        return 1

    errors = _validate_worktree(root)
    if errors:
        for error in errors:
            print(f"拒绝刷新：{error}", file=sys.stderr)
        return 1
    document = _manifest_document(root)
    payload = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    manifest_path.write_text(payload, encoding="utf-8", newline="\n")
    print(f"已刷新本地清单：{manifest_path.relative_to(root).as_posix()}")
    print(f"SHA256={hashlib.sha256(payload.encode('utf-8')).hexdigest()}")
    return 0


def _check_manifest(root: Path, manifest_path: Path) -> int:
    errors = _validate_worktree(root)
    try:
        payload = manifest_path.read_bytes()
    except OSError:
        print(f"拒绝：清单缺失：{MANIFEST_RELATIVE}", file=sys.stderr)
        return 1

    manifest_hash = hashlib.sha256(payload).hexdigest()
    if EXPECTED_MANIFEST_SHA256 == "PENDING":
        errors.append("校验工具尚未固定清单 SHA256")
    elif manifest_hash != EXPECTED_MANIFEST_SHA256:
        errors.append("清单本身 SHA256 不匹配")

    try:
        document = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        document = None
        errors.append("清单不是有效 UTF-8 JSON")

    if isinstance(document, dict):
        if document.get("format") != "customer-service-release-input-sha256-v1":
            errors.append("清单格式标识不匹配")
        if document.get("base_branch") != BASE_BRANCH:
            errors.append("清单基线分支不匹配")
        if document.get("base_commit") != BASE_COMMIT:
            errors.append("清单基线提交不匹配")

        groups = document.get("groups")
        if not isinstance(groups, dict) or set(groups) != set(PATH_GROUPS):
            errors.append("清单分组与允许分组不一致")
        else:
            for group_name, categories in PATH_GROUPS.items():
                actual_group = groups.get(group_name)
                if not isinstance(actual_group, dict) or set(actual_group) != set(categories):
                    errors.append(f"清单类别不匹配：{group_name}")
                    continue
                for category, expected_paths in categories.items():
                    entries = actual_group.get(category)
                    if not isinstance(entries, list):
                        errors.append(f"清单条目不是列表：{group_name}/{category}")
                        continue
                    paths = [
                        entry.get("path") if isinstance(entry, dict) else None
                        for entry in entries
                    ]
                    if paths != expected_paths:
                        errors.append(f"清单路径不匹配：{group_name}/{category}")
                        continue
                    for entry in entries:
                        relative = entry["path"]
                        expected_hash = entry.get("sha256", "")
                        if (
                            not isinstance(expected_hash, str)
                            or len(expected_hash) != 64
                            or any(c not in "0123456789abcdef" for c in expected_hash)
                        ):
                            errors.append(f"SHA256 格式错误：{relative}")
                            continue
                        try:
                            file_path = _safe_candidate_file(root, relative)
                        except (OSError, ValueError) as exc:
                            errors.append(str(exc))
                            continue
                        actual_hash = hashlib.sha256(file_path.read_bytes()).hexdigest()
                        if actual_hash != expected_hash:
                            errors.append(f"文件 SHA256 不匹配：{relative}")

    if errors:
        for error in errors:
            print(f"拒绝：{error}", file=sys.stderr)
        return 1

    runtime_count = sum(len(group["runtime"]) for group in PATH_GROUPS.values())
    test_count = sum(len(group["tests"]) for group in PATH_GROUPS.values())
    print(
        "PASS: "
        f"groups={len(PATH_GROUPS)} runtime={runtime_count} tests={test_count} "
        f"untracked_tests={len(UNTRACKED_TESTS)} base={BASE_COMMIT[:8]} "
        f"manifest_sha256={manifest_hash}"
    )
    print("本地文件清单通过；这不是镜像构建或发布验收。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="校验客服候选的本地显式 SHA256 清单；不访问网络、数据库或 Docker。"
    )
    parser.add_argument(
        "--write-manifest",
        action="store_true",
        help="仅在清单不存在时按硬编码允许路径生成清单。",
    )
    parser.add_argument(
        "--refresh-manifest",
        action="store_true",
        help="仅当现有清单仍与工具固定的旧 SHA256 一致时安全刷新。",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    manifest_path = root.joinpath(*PurePosixPath(MANIFEST_RELATIVE).parts)
    if args.write_manifest:
        return _write_manifest(root, manifest_path)
    if args.refresh_manifest:
        return _refresh_manifest(root, manifest_path)
    return _check_manifest(root, manifest_path)


if __name__ == "__main__":
    raise SystemExit(main())
