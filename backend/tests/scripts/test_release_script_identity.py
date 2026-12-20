"""release.sh 必须保留流水线注入的镜像短 SHA。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest


def _bash_executable() -> str:
    if os.name != "nt":
        bash = shutil.which("bash")
        if bash:
            return bash
    candidates = [
        Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        / "Git/bin/bash.exe",
        Path("D:/Program Files/Git/bin/bash.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    pytest.skip("需要 Bash 执行 release.sh 行为测试")


def _git_executable() -> str:
    git = shutil.which("git")
    if not git:
        pytest.skip("需要 Git 创建隔离的临时提交")
    return git


def _bash_path(path: str) -> str:
    """把 Windows 可执行文件路径转换为 Git Bash 能读取的路径。"""
    if os.name != "nt":
        return path
    drive, tail = os.path.splitdrive(path)
    if not drive:
        return path.replace("\\", "/")
    return f"/{drive[0].lower()}{tail.replace(chr(92), '/') }"


def _prepare_release_repo(tmp_path: Path) -> tuple[Path, str, str, dict[str, str]]:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "backend/scripts").mkdir(parents=True)
    source_root = Path(__file__).resolve().parents[3]
    shutil.copy2(source_root / "scripts/release.sh", root / "scripts/release.sh")
    (root / "backend/__init__.py").write_text("", encoding="utf-8")
    (root / "backend/scripts/__init__.py").write_text("", encoding="utf-8")
    (root / "backend/scripts/gen_tool_contract_lock.py").write_text(
        "raise SystemExit(23)\n", encoding="utf-8"
    )

    git = _git_executable()
    subprocess.run([git, "init", "--quiet", str(root)], check=True)
    subprocess.run(
        [git, "-C", str(root), "config", "user.email", "release-test@example.invalid"],
        check=True,
    )
    subprocess.run(
        [git, "-C", str(root), "config", "user.name", "Release Script Test"],
        check=True,
    )
    subprocess.run([git, "-C", str(root), "add", "."], check=True)
    subprocess.run(
        [git, "-C", str(root), "commit", "--quiet", "-m", "fixture"],
        check=True,
    )
    full_sha = subprocess.check_output(
        [git, "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_git = fake_bin / "git"
    fake_git.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "$1" == "rev-parse" && "$2" == "--short" && "$3" == "HEAD" ]]; then\n'
        '  printf "%s\\n" "$FAKE_SHORT_SHA"\n'
        "else\n"
        '  "$REAL_GIT" "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    if os.name != "nt":
        fake_git.chmod(0o755)
    env = os.environ.copy()
    env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
    env["REAL_GIT"] = _bash_path(git)
    env["FAKE_SHORT_SHA"] = full_sha[:8]
    env["PYTHONPATH"] = str(root)
    return root, full_sha, _bash_executable(), env


def _run_release(root: Path, bash: str, env: dict[str, str], injected_sha: str):
    env = {**env, "GIT_COMMIT": injected_sha}
    return subprocess.run(
        [bash, str(root / "scripts/release.sh"), "--skip-build"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )


def test_release_script_preserves_injected_commit_prefix(tmp_path: Path):
    root, full_sha, bash, env = _prepare_release_repo(tmp_path)

    result = _run_release(root, bash, env, full_sha[:7])

    assert result.returncode != 0
    assert f"commit={full_sha[:7]} " in result.stdout
    assert "commit=" + env["FAKE_SHORT_SHA"] + " " not in result.stdout
    assert "== 3. 滚动 up" not in result.stdout


def test_release_script_rejects_injected_commit_from_another_head(tmp_path: Path):
    root, full_sha, bash, env = _prepare_release_repo(tmp_path)
    other_sha = "0" * 7 if not full_sha.startswith("0") else "1" * 7

    result = _run_release(root, bash, env, other_sha)

    assert result.returncode != 0
    assert "注入的 GIT_COMMIT 与当前工作树 HEAD 不一致" in result.stdout
    assert "[release] commit=" not in result.stdout


def _prepare_release_behavior_repo(
    tmp_path: Path,
    *,
    health_status: str,
    fail_up: bool = False,
    missing_service: str = "",
    gate_exit_code: int = 0,
    running_mcp_services_after_stop: str = (
        "mcp-data\nmcp-knowledge\nmcp-results"
    ),
) -> tuple[Path, str, str, dict[str, str]]:
    root, _, bash, env = _prepare_release_repo(tmp_path)
    source_root = Path(__file__).resolve().parents[3]
    shutil.copy2(
        source_root / "scripts/select_compose_release_services.py",
        root / "scripts/select_compose_release_services.py",
    )
    (root / "backend/scripts/gen_tool_contract_lock.py").write_text(
        "raise SystemExit(0)\n", encoding="utf-8",
    )
    (root / "backend/scripts/verify_migration_state.py").write_text(
        "raise SystemExit(0)\n", encoding="utf-8",
    )
    (root / "backend/scripts/verify_release_gate.py").write_text(
        "import os\n"
        "import sys\n"
        "with open(os.environ['DOCKER_CALLS'], 'a', encoding='utf-8') as stream:\n"
        "    stream.write('gate ' + ' '.join(sys.argv[1:]) + '\\n')\n"
        "raise SystemExit(int(os.getenv('FAKE_GATE_EXIT_CODE', '0')))\n",
        encoding="utf-8",
    )

    git = _git_executable()
    subprocess.run([git, "-C", str(root), "add", "."], check=True)
    subprocess.run(
        [git, "-C", str(root), "commit", "--quiet", "--amend", "--no-edit"],
        check=True,
    )
    full_sha = subprocess.check_output(
        [git, "-C", str(root), "rev-parse", "HEAD"], text=True,
    ).strip()
    env["FAKE_SHORT_SHA"] = full_sha[:8]

    fake_bin = tmp_path / "fake-bin"
    docker_script = """#!/usr/bin/env bash
printf 'docker %s\\n' "$*" >> "$DOCKER_CALLS"
if [[ "$1" == "inspect" ]]; then
  printf '%s\\n' "$FAKE_HEALTH_STATUS"
  exit 0
fi
[[ "$1" == "compose" ]] || exit 0
shift
if [[ "${1:-}" == "--profile" ]]; then shift 2; fi
case "${1:-}" in
  up)
    [[ "${FAKE_FAIL_UP:-0}" != "1" ]]
    ;;
  config)
    printf '%s\\n' apisix app rag-service mcp-service mcp-knowledge mcp-data mcp-results db-migrate
    ;;
  ps)
    if [[ "${2:-}" == "--services" && "${3:-}" == "--status" && "${4:-}" == "running" ]]; then
      printf '%s\n' "$FAKE_RUNNING_MCP_SERVICES_AFTER_STOP"
      exit 0
    fi
    if [[ "${2:-}" == "-q" ]]; then
      [[ "${3:-}" != "${MISSING_SERVICE:-}" ]] || exit 0
      case "${3:-}" in
        mcp-service) echo legacy-mcp-container ;;
        mcp-knowledge) echo knowledge-mcp-container ;;
        mcp-data) echo data-mcp-container ;;
        mcp-results) echo results-mcp-container ;;
      esac
    fi
    ;;
  stop)
    ;;
esac
"""
    (fake_bin / "docker").write_text(docker_script, encoding="utf-8")
    (fake_bin / "curl").write_text(
        "#!/usr/bin/env bash\nprintf 200\n", encoding="utf-8",
    )
    if os.name != "nt":
        (fake_bin / "docker").chmod(0o755)
        (fake_bin / "curl").chmod(0o755)

    bash_env = tmp_path / "bash-env"
    bash_env.write_text("sleep() { :; }\n", encoding="utf-8")

    env["DOCKER_CALLS"] = _bash_path(str(tmp_path / "docker-calls.log"))
    env["FAKE_HEALTH_STATUS"] = health_status
    env["FAKE_FAIL_UP"] = "1" if fail_up else "0"
    env["MISSING_SERVICE"] = missing_service
    env["FAKE_GATE_EXIT_CODE"] = str(gate_exit_code)
    env["FAKE_RUNNING_MCP_SERVICES_AFTER_STOP"] = running_mcp_services_after_stop
    env["BASH_ENV"] = _bash_path(str(bash_env))
    env["COMPOSE_PROFILES"] = "mcp-domains"
    env["RELEASE_PASSWORD"] = "release-test-password"
    return root, full_sha, bash, env


def test_release_script_keeps_old_mcp_when_new_domain_is_unhealthy(tmp_path: Path):
    root, full_sha, bash, env = _prepare_release_behavior_repo(
        tmp_path, health_status="unhealthy",
    )

    result = _run_release(root, bash, env, full_sha[:7])
    calls = Path(tmp_path / "docker-calls.log").read_text(encoding="utf-8")

    assert result.returncode != 0
    assert "目标 MCP 服务不健康，保留旧拓扑" in result.stdout
    assert "docker compose up -d --no-build" in calls
    assert "docker inspect --format {{.State.Health.Status}} knowledge-mcp-container" in calls
    assert "docker compose up -d --no-build apisix" not in calls
    assert "docker compose --profile mcp-domains stop mcp-service" not in calls


def test_release_script_keeps_old_mcp_when_new_topology_start_fails(tmp_path: Path):
    root, full_sha, bash, env = _prepare_release_behavior_repo(
        tmp_path, health_status="healthy", fail_up=True,
    )

    result = _run_release(root, bash, env, full_sha[:7])
    calls = Path(tmp_path / "docker-calls.log").read_text(encoding="utf-8")

    assert result.returncode != 0
    assert "docker compose up -d --no-build" in calls
    assert "docker compose --profile mcp-domains stop mcp-service" not in calls


def test_release_script_keeps_old_mcp_when_target_container_is_missing(tmp_path: Path):
    root, full_sha, bash, env = _prepare_release_behavior_repo(
        tmp_path, health_status="healthy", missing_service="mcp-data",
    )

    result = _run_release(root, bash, env, full_sha[:7])
    calls = Path(tmp_path / "docker-calls.log").read_text(encoding="utf-8")

    assert result.returncode != 0
    assert "目标 MCP 服务没有运行容器：mcp-data" in result.stdout
    assert "docker compose --profile mcp-domains stop mcp-service" not in calls


def test_release_script_keeps_old_mcp_when_target_health_times_out(tmp_path: Path):
    root, full_sha, bash, env = _prepare_release_behavior_repo(
        tmp_path, health_status="starting",
    )

    result = _run_release(root, bash, env, full_sha[:7])
    calls = Path(tmp_path / "docker-calls.log").read_text(encoding="utf-8")

    assert result.returncode != 0
    assert "等待目标 MCP 服务健康超时，保留旧拓扑：mcp-knowledge" in result.stdout
    assert "docker compose --profile mcp-domains stop mcp-service" not in calls


def test_release_script_stops_old_mcp_only_after_domains_are_healthy(tmp_path: Path):
    root, full_sha, bash, env = _prepare_release_behavior_repo(
        tmp_path, health_status="healthy",
    )

    result = _run_release(root, bash, env, full_sha[:7])
    calls = Path(tmp_path / "docker-calls.log").read_text(encoding="utf-8")

    assert result.returncode == 0, result.stdout + result.stderr
    up_index = calls.index("docker compose up -d --no-build")
    stop_index = calls.index("docker compose --profile mcp-domains stop mcp-service")
    assert up_index < stop_index
    assert calls.index("docker inspect --format {{.State.Health.Status}} knowledge-mcp-container") < stop_index
    assert calls.index("docker inspect --format {{.State.Health.Status}} data-mcp-container") < stop_index
    assert calls.index("docker inspect --format {{.State.Health.Status}} results-mcp-container") < stop_index
    apisix_index = calls.index("docker compose up -d --no-build apisix")
    assert calls.index("docker inspect --format {{.State.Health.Status}} knowledge-mcp-container") < apisix_index
    assert calls.index("docker inspect --format {{.State.Health.Status}} data-mcp-container") < apisix_index
    assert calls.index("docker inspect --format {{.State.Health.Status}} results-mcp-container") < apisix_index
    assert calls.index("gate") < stop_index
    assert "--allow-legacy-mcp-during-transition" in calls
    assert calls.index("docker compose ps --services --status running") > stop_index


def test_release_script_restores_compat_service_if_final_topology_is_wrong(
    tmp_path: Path,
):
    root, full_sha, bash, env = _prepare_release_behavior_repo(
        tmp_path,
        health_status="healthy",
        running_mcp_services_after_stop="mcp-data\nmcp-knowledge",
    )

    result = _run_release(root, bash, env, full_sha[:7])
    calls = Path(tmp_path / "docker-calls.log").read_text(encoding="utf-8")

    assert result.returncode != 0
    assert "切换后的 MCP 拓扑不符合严格要求" in result.stdout
    assert "docker compose --profile mcp-domains up -d mcp-service" in calls


def test_release_script_keeps_old_mcp_when_release_gate_fails(tmp_path: Path):
    root, full_sha, bash, env = _prepare_release_behavior_repo(
        tmp_path, health_status="healthy", gate_exit_code=13,
    )

    result = _run_release(root, bash, env, full_sha[:7])
    calls = Path(tmp_path / "docker-calls.log").read_text(encoding="utf-8")

    assert result.returncode == 13
    assert "旧 MCP 服务保持运行，供人工回滚使用" in result.stdout
    assert "gate" in calls
    assert "docker compose --profile mcp-domains stop mcp-service" not in calls
