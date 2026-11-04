"""Run a bounded, text-only Codex job with the host's existing authentication."""

import json
import os
import signal
import subprocess
import time
from pathlib import Path


class GenerationFailure(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def stop_process_group(process):
    # Same process-group boundary as the host's codex-task runner.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        process.wait()
        return
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=5)


def command_line(binary: str, run_dir: Path, model: str, effort: str):
    command = [
        binary,
        "exec",
        "--json",
        "--ephemeral",
        "--color",
        "never",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--ignore-user-config",
        "--ignore-rules",
        "--model",
        model,
        "-c",
        f'model_reasoning_effort="{effort}"',
        "-c",
        'approval_policy="never"',
        "-c",
        'web_search="disabled"',
        "-c",
        "project_doc_max_bytes=0",
    ]
    # Article input is already in the prompt; no tools or external sources are needed.
    for feature in (
        "shell_tool",
        "unified_exec",
        "apps",
        "multi_agent",
        "multi_agent_v2",
        "browser_use",
        "computer_use",
        "in_app_browser",
        "code_mode",
        "code_mode_host",
        "skill_search",
    ):
        command.extend(["-c", f"features.{feature}=false"])
    command.extend(["-c", "features.skip_host_skill_discovery=true"])
    return command + [
        "--cd",
        str(run_dir / "workspace"),
        "--output-schema",
        str(run_dir / "schema.json"),
        "--output-last-message",
        str(run_dir / "response.json"),
        "-",
    ]


def inspect_events(path: Path):
    completed, failed, usage = False, False, None
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "turn.completed":
                completed = True
                usage = event.get("usage")
            if event.get("type") in {"turn.failed", "error"}:
                failed = True
            if event.get("item", {}).get("type") in {
                "command_execution",
                "mcp_tool_call",
                "web_search",
                "file_change",
                "collab_tool_call",
            }:
                raise GenerationFailure("unexpected_tool", "生成过程中出现未允许的工具调用，结果未保存为文章")
    return completed, failed, usage


def run_codex(binary: str, run_dir: Path, model: str, effort: str, timeout: int):
    command = command_line(binary, run_dir, model, effort)
    (run_dir / "command.json").write_text(json.dumps(command, ensure_ascii=False, indent=2))
    # Do not forward application secrets or the parent desktop task's session identity.
    allowed = {
        "HOME",
        "PATH",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "CODEX_HOME",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    }
    environment = {key: value for key, value in os.environ.items() if key in allowed}
    process, usage = None, None
    started = time.monotonic()
    try:
        with (run_dir / "events.jsonl").open("w") as output, (run_dir / "stderr.log").open("w") as error:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=error,
                text=True,
                encoding="utf-8",
                cwd=run_dir / "workspace",
                env=environment,
                start_new_session=True,
            )
            try:
                process.communicate((run_dir / "prompt.txt").read_text(), timeout=timeout)
            except subprocess.TimeoutExpired:
                raise GenerationFailure("timeout", f"生成超过 {timeout} 秒，已终止本次任务") from None
        completed, failed, usage = inspect_events(run_dir / "events.jsonl")
        if process.returncode != 0 or not completed or failed:
            raise GenerationFailure("codex_failed", "Codex 未正常完成，请检查该任务日志；未自动重试")
        response = run_dir / "response.json"
        if not response.is_file() or response.stat().st_size > 1_000_000:
            raise GenerationFailure("missing_response", "Codex 未返回有效文章结果")
        try:
            result = json.loads(response.read_text())
        except (ValueError, UnicodeError):
            raise GenerationFailure("invalid_json", "Codex 返回结果不是有效 JSON") from None
        return result, usage
    finally:
        if process is not None:
            stop_process_group(process)
        (run_dir / "execution.json").write_text(
            json.dumps(
                {
                    "model": model,
                    "reasoning_effort": effort,
                    "usage": usage,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "exit_code": process.returncode if process else None,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
