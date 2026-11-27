"""
Domain: Sprint 2B-1 Benchmark Pilot Harness (C0..C4 Ablations with Strictly Isolated Hidden Oracles).
Public: load_pilot_suite, evaluate_snapshot_with_hidden_oracle, summarize_benchmark_runs
Depends: json, math, pathlib, shutil, subprocess, tempfile
CalledBy: CLI (`python -m benchmarks.run_pilot`) & unit tests
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

PILOT_DIR = Path(__file__).resolve().parent / "pilot_v1"

# Reference USD per 1M tokens (weighted blend) for relative cost_per_success comparison across weak vs strong seats
DEFAULT_COST_PER_1M_TOKENS: dict[str, float] = {
    "weak": 0.30,
    "strong": 4.50,
}


def load_pilot_suite(suite_path: Path | None = None) -> dict[str, Any]:
    path = suite_path or (PILOT_DIR / "tasks.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if len(data.get("tasks") or []) < 10:
        raise ValueError("Benchmark pilot suite must contain at least 10 tasks")
    return data


def evaluate_snapshot_with_hidden_oracle(
    *,
    agent_workspace_dir: Path,
    oracle_file: Path,
    verify_cmd: str,
    timeout_seconds: int = 45,
) -> dict[str, Any]:
    """
    Evaluate an agent's final (or first-attempt) workspace snapshot against a hidden oracle stored
    OUTSIDE the agent's workspace volume.
    Guarantees zero leakage: agent_workspace_dir is copied to a fresh temp directory AFTER the agent stops,
    and the hidden oracle is injected ONLY into that isolated evaluation copy.
    """
    if not oracle_file.is_file():
        return {"ok": False, "exit_code": 2, "logs": f"Hidden oracle missing: {oracle_file}"}
    with tempfile.TemporaryDirectory(prefix="pilot-eval-") as tmp:
        eval_dir = Path(tmp) / "repo"
        shutil.copytree(
            agent_workspace_dir,
            eval_dir,
            ignore=shutil.ignore_patterns(".git", ".worktrees", "__pycache__", ".pytest_cache", "node_modules"),
        )
        if oracle_file.suffix == ".dart":
            (eval_dir / "test").mkdir(parents=True, exist_ok=True)
            dst = eval_dir / "test" / "__oracle_test.dart"
        elif oracle_file.suffix in (".mjs", ".js"):
            dst = eval_dir / "__oracle_test.mjs"
        else:
            dst = eval_dir / "__oracle_test.py"
        shutil.copy2(oracle_file, dst)
        eff_cmd = verify_cmd
        if eff_cmd.startswith("pytest "):
            eff_cmd = f"{sys.executable} -m {eff_cmd}"
        try:
            proc = subprocess.run(
                eff_cmd,
                shell=True,
                cwd=str(eval_dir),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            return {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "logs": ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-4000:],
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "exit_code": 124, "logs": f"Hidden oracle timed out after {timeout_seconds}s"}


def summarize_benchmark_runs(
    runs: list[dict[str, Any]],
    *,
    weak_cost_per_1m: float = DEFAULT_COST_PER_1M_TOKENS["weak"],
    strong_cost_per_1m: float = DEFAULT_COST_PER_1M_TOKENS["strong"],
) -> dict[str, Any]:
    """
    Aggregate C0..C4 benchmark metrics strictly per Sprint 2B-1 spec:
    - `total_tokens_per_success = sum(all run tokens incl. failed) / count(final_hidden_pass)` (None if 0 successes)
    - `cost_per_success = sum(all run USD cost incl. failed) / count(final_hidden_pass)` (None if 0 successes)
    - `first_attempt_pass_rate` (scored on pre-autofix snapshot by hidden oracle)
    - `final_hidden_pass_rate`
    - `p95_latency_s`
    """
    n = len(runs)
    if n == 0:
        return {
            "total_runs": 0,
            "first_attempt_pass_rate": 0.0,
            "final_hidden_pass_rate": 0.0,
            "total_tokens_all_runs": 0,
            "total_tokens_per_success": None,
            "cost_per_success_usd": None,
            "p95_latency_s": 0.0,
        }

    first_pass = sum(1 for r in runs if r.get("first_attempt_hidden_pass"))
    final_pass = sum(1 for r in runs if r.get("final_hidden_pass"))
    total_tokens = 0
    total_cost = 0.0
    latencies: list[float] = []

    for r in runs:
        w_tok = int(r.get("weak_tokens") or 0)
        s_tok = int(r.get("strong_tokens") or 0)
        tot = int(r.get("total_tokens") or (w_tok + s_tok))
        if w_tok == 0 and s_tok == 0:
            w_tok = tot
        total_tokens += tot
        total_cost += (w_tok / 1_000_000.0) * weak_cost_per_1m + (s_tok / 1_000_000.0) * strong_cost_per_1m
        latencies.append(float(r.get("duration_s") or 0.0))

    latencies.sort()
    p95_idx = min(len(latencies) - 1, max(0, math.ceil(0.95 * len(latencies)) - 1))
    return {
        "total_runs": n,
        "first_attempt_pass_rate": round(first_pass / n * 100.0, 1),
        "final_hidden_pass_rate": round(final_pass / n * 100.0, 1),
        "total_tokens_all_runs": total_tokens,
        "total_tokens_per_success": round(total_tokens / final_pass, 1) if final_pass > 0 else None,
        "cost_per_success_usd": round(total_cost / final_pass, 5) if final_pass > 0 else None,
        "p95_latency_s": round(latencies[p95_idx], 2),
    }


if __name__ == "__main__":
    suite = load_pilot_suite()
    print(f"Loaded benchmark suite {suite['suite_id']} v{suite['version']} ({len(suite['tasks'])} tasks, {len(suite['configs'])} configs: {', '.join(suite['configs'].keys())})")
