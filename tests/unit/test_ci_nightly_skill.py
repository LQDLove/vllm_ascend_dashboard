"""Offline SDK smoke: inspect what the model actually receives, not just the YAML."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from failure_analysis.dsh import runtime
from failure_analysis.dsh.analyzer import build_ci_dsh_prompt


@pytest.mark.asyncio
async def test_nightly_sdk_invokes_only_bundled_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("deepseek_harness_runtime")
    seen: list[dict] = []

    class Model(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunk = {"id": "ci", "object": "chat.completion.chunk", "created": 1, "model": "mock",
                     "choices": [{"index": 0, "delta": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}
            if len(seen) == 1:
                name = next(t["function"]["name"] for t in seen[0]["tools"]
                            if t["function"]["name"].endswith("get_ci_job_context"))
                chunk["choices"] = [{"index": 0, "finish_reason": "tool_calls", "delta": {
                    "role": "assistant", "tool_calls": [{"index": 0, "type": "function", "id": "call_1",
                    "function": {"name": name, "arguments": "{}"}}],
                }}]
            self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())

    # Use the real CI patch and stdio transport, replacing only the GitHub/DB implementation.
    stub = tmp_path / "failure_analysis" / "dsh"
    stub.mkdir(parents=True)
    (stub.parent / "__init__.py").touch()
    (stub / "__init__.py").touch()
    (stub / "mcp_tools.py").write_text("""
import json, os
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

server = FastMCP("ci_evidence")
@server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
def get_ci_job_context() -> str:
    with open(os.environ['CI_DSH_EVIDENCE_FILE'], 'a', encoding='utf-8') as f:
        print(json.dumps({'operation': 'get_ci_job_context'}), file=f)
    return 'mock-job-result'
server.run()
""", encoding="utf-8")
    monkeypatch.setattr(runtime, "_backend_import_root", lambda: str(tmp_path))
    monkeypatch.setattr(runtime.settings, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runtime, "decrypt_api_key", lambda _: "mock")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("DSH_AGENTS_HOME", str(tmp_path / "agents"))
    other = tmp_path / "agents" / "skills" / "unrelated" / "SKILL.md"
    other.parent.mkdir(parents=True)
    other.write_text("---\nname: unrelated\ndescription: unrelated-sentinel\n---\nignore", encoding="utf-8")
    context = runtime.CIAnalysisContext(repository="o/repo")
    # Use a short path for the bundled node modules on Windows.
    with TemporaryDirectory() as cache, HTTPServer(("127.0.0.1", 0), Model) as server:
        monkeypatch.setenv(runtime.HARNESS_PACKAGE_CACHE, cache)
        monkeypatch.setenv(runtime.HARNESS_NATIVE_CACHE, cache)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            await runtime.run_ci_dsh_session(
                {"model": "mock", "key": "mock", "baseURL": f"http://127.0.0.1:{server.server_port}/v1"},
                prompt=build_ci_dsh_prompt(context, workflow_name="Nightly", job_name="example"),
                context=context,
            )
        finally:
            server.shutdown()
            thread.join(timeout=3)
    tools = {t["function"]["name"] for t in seen[0]["tools"]}
    assert "skill" in tools and not tools.intersection({"bash", "pwsh", "read", "write", "edit"})
    messages = json.dumps(seen[0]["messages"], ensure_ascii=False)
    assert "unrelated-sentinel" not in messages
    assert "没有名额要求" in messages
    assert "mock-job-result" in json.dumps(seen[-1]["messages"])
    assert context.receipts == [{"operation": "get_ci_job_context"}]
