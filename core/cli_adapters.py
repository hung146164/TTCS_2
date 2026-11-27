"""Standardized CLI Adapter Layer (Phase 2) for Managed CLI Workers and future local/ACP runtimes."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


def normalize_usage_dict(raw: dict[str, Any] | None) -> dict[str, int]:
    """Normalize token usage payloads across CLI tools and LLM APIs."""
    if not isinstance(raw, dict):
        return {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0}
    in_tok = int(raw.get("input_tokens") or raw.get("prompt_tokens") or raw.get("promptTokenCount") or 0)
    out_tok = int(raw.get("output_tokens") or raw.get("completion_tokens") or raw.get("candidatesTokenCount") or 0)
    think_tok = int(raw.get("thinking_tokens") or raw.get("thoughtsTokenCount") or 0)
    cache_tok = int(raw.get("cache_read_tokens") or raw.get("cached_input_tokens") or 0)
    tot_tok = int(raw.get("total_tokens") or raw.get("totalTokenCount") or (in_tok + out_tok + think_tok))
    return {
        "input_tokens": max(0, in_tok),
        "output_tokens": max(0, out_tok),
        "thinking_tokens": max(0, think_tok),
        "cache_read_tokens": max(0, cache_tok),
        "total_tokens": max(0, tot_tok),
    }


def sanitize_cli_diagnostic(value: str) -> str:
    value = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", value or "")
    value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
    value = re.sub(r"https?://\S+", "[URL đăng nhập: mở bằng nút Đăng nhập]", value)
    value = re.sub(r"[A-Za-z0-9_.%/+=:-]{40,}", "[đã ẩn]", value)
    return value[-1800:]


@dataclass(frozen=True)
class CLIAdapterResult:
    ok: bool
    text: str
    usage: dict[str, int] = field(default_factory=lambda: normalize_usage_dict(None))
    error: str = ""
    raw_meta: dict[str, Any] = field(default_factory=dict)


class BaseCLIAdapter:
    """Plugin interface for any CLI runtime managed by AI Orchestrator."""

    provider: str = ""
    display_name: str = ""
    binary: str = ""
    cwd: str = "/workspace"
    supports_usage: bool = False
    supports_json_output: bool = False
    installed_worker_image: str = ""
    status: str = "ready"  # ready | experimental

    def build_run_args(
        self,
        *,
        prompt: str,
        model: str = "",
        timeout_seconds: int = 150,
        output_file: str | None = None,
    ) -> list[str]:
        raise NotImplementedError

    def parse_run_output(
        self,
        *,
        returncode: int,
        stdout: bytes,
        stderr: bytes,
        captured_output_file: str = "",
    ) -> CLIAdapterResult:
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "display_name": self.display_name,
            "binary": self.binary,
            "supports_usage": self.supports_usage,
            "supports_json_output": self.supports_json_output,
            "worker_image": self.installed_worker_image,
            "status": self.status,
        }


class AntigravityCLIAdapter(BaseCLIAdapter):
    provider = "antigravity"
    display_name = "Antigravity CLI (agy)"
    binary = "agy"
    cwd = "/opt"
    supports_usage = True
    supports_json_output = True
    installed_worker_image = "ai-orchestrator-antigravity:latest"
    status = "ready"

    def build_run_args(
        self,
        *,
        prompt: str,
        model: str = "",
        timeout_seconds: int = 150,
        output_file: str | None = None,
    ) -> list[str]:
        args = [
            "agy",
            "--output-format",
            "json",
            "--mode",
            "plan",
            "--print-timeout",
            f"{max(15, int(timeout_seconds) - 10)}s",
        ]
        if model:
            args.extend(["--model", model])
        args.extend(["-p", prompt])
        return args

    def parse_run_output(
        self,
        *,
        returncode: int,
        stdout: bytes,
        stderr: bytes,
        captured_output_file: str = "",
    ) -> CLIAdapterResult:
        raw = stdout.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            err = sanitize_cli_diagnostic((stderr + stdout).decode("utf-8", errors="replace"))
            return CLIAdapterResult(ok=False, text="", error=f"Antigravity không trả JSON hợp lệ: {err}")
        if returncode != 0 or not isinstance(parsed, dict) or parsed.get("status") != "SUCCESS":
            err_raw = (
                str(parsed.get("error") or parsed.get("response") or stderr.decode("utf-8", errors="replace"))
                if isinstance(parsed, dict)
                else raw
            )
            return CLIAdapterResult(ok=False, text="", error=f"Antigravity lỗi thực thi: {sanitize_cli_diagnostic(err_raw)}")
        usage = normalize_usage_dict(parsed.get("usage") if isinstance(parsed.get("usage"), dict) else None)
        return CLIAdapterResult(
            ok=True,
            text=str(parsed.get("response") or ""),
            usage=usage,
            raw_meta={"conversation_id": parsed.get("conversation_id"), "num_turns": parsed.get("num_turns")},
        )


class CodexCLIAdapter(BaseCLIAdapter):
    provider = "codex"
    display_name = "OpenAI Codex CLI"
    binary = "codex"
    cwd = "/workspace"
    supports_usage = False
    supports_json_output = False
    installed_worker_image = "ai-orchestrator-codex:latest"
    status = "ready"

    def build_run_args(
        self,
        *,
        prompt: str,
        model: str = "",
        timeout_seconds: int = 150,
        output_file: str | None = None,
    ) -> list[str]:
        args = [
            "codex",
            "exec",
            "--ignore-user-config",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
        ]
        if output_file:
            args.extend(["-o", output_file])
        if model:
            args.extend(["--model", model])
        args.append(prompt)
        return args

    def parse_run_output(
        self,
        *,
        returncode: int,
        stdout: bytes,
        stderr: bytes,
        captured_output_file: str = "",
    ) -> CLIAdapterResult:
        text = (captured_output_file or "").strip() or stdout.decode("utf-8", errors="replace").strip()
        if returncode != 0 or not text:
            err = sanitize_cli_diagnostic((stderr or stdout).decode("utf-8", errors="replace"))
            return CLIAdapterResult(ok=False, text="", error=f"Codex lỗi thực thi: {err}")
        return CLIAdapterResult(ok=True, text=text, usage=normalize_usage_dict(None))


class ClaudeCodeCLIAdapter(BaseCLIAdapter):
    """Plugin adapter ready for Anthropic Claude Code CLI workers."""

    provider = "claude_code"
    display_name = "Claude Code CLI (claude)"
    binary = "claude"
    cwd = "/workspace"
    supports_usage = True
    supports_json_output = True
    installed_worker_image = "ai-orchestrator-claude:latest"
    status = "experimental"

    def build_run_args(
        self,
        *,
        prompt: str,
        model: str = "",
        timeout_seconds: int = 150,
        output_file: str | None = None,
    ) -> list[str]:
        args = ["claude", "-p", prompt, "--output-format", "json"]
        if model:
            args.extend(["--model", model])
        return args

    def parse_run_output(
        self,
        *,
        returncode: int,
        stdout: bytes,
        stderr: bytes,
        captured_output_file: str = "",
    ) -> CLIAdapterResult:
        raw = stdout.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            err = sanitize_cli_diagnostic((stderr + stdout).decode("utf-8", errors="replace"))
            return CLIAdapterResult(ok=False, text="", error=f"Claude Code không trả JSON hợp lệ: {err}")
        if returncode != 0 or not isinstance(parsed, dict) or parsed.get("is_error"):
            err = sanitize_cli_diagnostic(str(parsed.get("result") or stderr.decode("utf-8", errors="replace")))
            return CLIAdapterResult(ok=False, text="", error=f"Claude Code lỗi thực thi: {err}")
        usage = normalize_usage_dict(parsed.get("usage") if isinstance(parsed.get("usage"), dict) else None)
        return CLIAdapterResult(ok=True, text=str(parsed.get("result") or ""), usage=usage)


class OllamaCLIAdapter(BaseCLIAdapter):
    """Plugin adapter ready for local Ollama CLI / OpenAI-compatible runtime."""

    provider = "ollama"
    display_name = "Ollama Local Runtime"
    binary = "ollama"
    cwd = "/workspace"
    supports_usage = False
    supports_json_output = False
    installed_worker_image = ""
    status = "experimental"

    def build_run_args(
        self,
        *,
        prompt: str,
        model: str = "",
        timeout_seconds: int = 150,
        output_file: str | None = None,
    ) -> list[str]:
        return ["ollama", "run", model or "qwen2.5-coder:14b", prompt]

    def parse_run_output(
        self,
        *,
        returncode: int,
        stdout: bytes,
        stderr: bytes,
        captured_output_file: str = "",
    ) -> CLIAdapterResult:
        text = stdout.decode("utf-8", errors="replace").strip()
        if returncode != 0 or not text:
            err = sanitize_cli_diagnostic((stderr or stdout).decode("utf-8", errors="replace"))
            return CLIAdapterResult(ok=False, text="", error=f"Ollama lỗi thực thi: {err}")
        return CLIAdapterResult(ok=True, text=text, usage=normalize_usage_dict(None))


CLI_ADAPTERS: dict[str, BaseCLIAdapter] = {
    "antigravity": AntigravityCLIAdapter(),
    "codex": CodexCLIAdapter(),
    "claude_code": ClaudeCodeCLIAdapter(),
    "ollama": OllamaCLIAdapter(),
}


def get_cli_adapter(provider: str) -> BaseCLIAdapter:
    key = (provider or "").strip().lower()
    adapter = CLI_ADAPTERS.get(key)
    if not adapter:
        raise ValueError(f"CLI provider không hỗ trợ: {provider!r} (hỗ trợ: {', '.join(sorted(CLI_ADAPTERS))})")
    return adapter


def list_cli_adapters() -> list[dict[str, Any]]:
    return [adapter.describe() for adapter in CLI_ADAPTERS.values()]
