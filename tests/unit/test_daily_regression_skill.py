"""Exercise the real Daily DSH patches, SDK and stdio transport with no credentials or external calls."""

import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from daily_pipeline import harness_config
from daily_pipeline.failure_analysis import AnalysisRequest, DailyFailureAgent, agent
from daily_pipeline.harness_runtime import HARNESS_NATIVE_CACHE, HARNESS_PACKAGE_CACHE


def test_daily_sdk_loads_each_bundled_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = "https://github.com/vllm-project/vllm-ascend/actions/runs/123/job/456"
    classification = {
        "category": "code",
        "job_url": job,
        "summary": "example",
        "evidence": [{"kind": "log", "url": job, "detail": "TypeError"}],
        "missing_information": [],
    }
    localization = {
        "summary": "example",
        "comparisons": [],
        "candidate_prs": [],
        "missing_information": [],
    }
    pytest.importorskip("deepseek_harness_runtime")
    seen: list[dict] = []

    class Model(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunk = {
                "id": "ci",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "mock",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "content": json.dumps(
                                classification if len(seen) <= 2 else localization
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ],
            }
            if len(seen) == 1:
                name = next(
                    t["function"]["name"]
                    for t in seen[0]["tools"]
                    if t["function"]["name"].endswith("get_daily_job_context")
                )
                chunk["choices"] = [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "type": "function",
                                    "id": "call_1",
                                    "function": {"name": name, "arguments": "{}"},
                                }
                            ],
                        },
                    }
                ]
            self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())

    stub = tmp_path / "daily_pipeline" / "failure_analysis"
    stub.mkdir(parents=True)
    for filename in ("harness.patch.yml", "dashboard.patch.yml"):
        shutil.copyfile(agent.TOOL_DIR / filename, stub / filename)
    shutil.copytree(agent.TOOL_DIR / "skills", stub / "skills")
    (stub.parent / "__init__.py").touch()
    (stub / "__init__.py").touch()
    (stub / "dashboard_tools.py").write_text(
        """
import json, os
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

server = FastMCP("daily")
@server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
def get_daily_job_context() -> str:
    with open(os.environ['DAILY_DSH_EVIDENCE_FILE'], 'a', encoding='utf-8') as f:
        print(json.dumps(dict(operation='get_ci_job_context', job_id=456, run_id=123, target='failure',
                              repository='vllm-project/vllm-ascend', conclusion='failure',
                              head_branch='main', run_attempt=2)), file=f)
        print(json.dumps(dict(operation='search_ci_job_log', target='failure', job_id=456, has_lines=True)), file=f)
    return 'mock-job-result'
server.run()
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(agent, "TOOL_DIR", stub)
    monkeypatch.setattr(harness_config.settings, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(harness_config.settings, "DATABASE_URL", "sqlite://")
    monkeypatch.setattr(harness_config.settings, "JWT_SECRET", "dummy")
    monkeypatch.setattr(harness_config.settings, "KUBECONFIG_ENCRYPTION_KEY", "")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("DSH_AGENTS_HOME", str(tmp_path / "agents"))
    other = tmp_path / "agents" / "skills" / "unrelated" / "SKILL.md"
    other.parent.mkdir(parents=True)
    other.write_text(
        "---\nname: unrelated\ndescription: unrelated-sentinel\n---\nignore", encoding="utf-8"
    )
    # Use a short path for the bundled node modules on Windows.
    with TemporaryDirectory() as cache, HTTPServer(("127.0.0.1", 0), Model) as server:
        monkeypatch.setenv(HARNESS_PACKAGE_CACHE, cache)
        monkeypatch.setenv(HARNESS_NATIVE_CACHE, cache)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = {
                "provider": "daily-model",
                "api": "openai-completions",
                "model": "mock",
                "maxTokens": 2048,
                "baseURL": f"http://127.0.0.1:{server.server_port}/v1",
            }
            with harness_config.configured_harness(
                config,
                stub / "dashboard.patch.yml",
                "analysis-harness",
                lambda _: None,
                api_key="mock",
            ) as options:
                result = DailyFailureAgent(options).analyze(
                    AnalysisRequest(failure_url=job, branch="main")
                )
        finally:
            server.shutdown()
            thread.join(timeout=3)
    tools = {t["function"]["name"] for t in seen[0]["tools"]}
    assert "skill" in tools and not tools.intersection({"bash", "pwsh", "read", "write", "edit"})
    messages = json.dumps(seen[0]["messages"], ensure_ascii=False)
    assert "unrelated-sentinel" not in messages
    assert "Classify a Daily failure" in messages
    assert "mock-job-result" in json.dumps(seen[1]["messages"])
    assert "没有凑数要求" in json.dumps(seen[-1]["messages"], ensure_ascii=False)
    assert result.classification.run_attempt == 2
    assert result.localization and result.localization.attribution_checked
