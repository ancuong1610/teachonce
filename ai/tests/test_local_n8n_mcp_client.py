import json
import os
import sys

import pytest
from mcp import StdioServerParameters

from teachonce_ai.adapters.local_n8n_mcp import LocalN8nMcpClient


@pytest.fixture
def server(tmp_path):
    script = tmp_path / "server.py"
    starts = tmp_path / "starts.txt"
    # A real stdio subprocess, but no Docker or external services in the unit suite.
    script.write_text('''
import os
from pathlib import Path
from mcp.server.fastmcp import FastMCP
Path(__file__).with_name("starts.txt").open("a").write(str(os.getpid()) + "\\n")
mcp = FastMCP("fixture")
@mcp.tool()
def get_catalog() -> dict:
    return {"runtimeVersion":"2.38.7", "catalogHash":str(os.getpid()), "nodeCount":1}
@mcp.tool()
def search_nodes(query: str) -> list[dict]:
    if query == "error":
        raise ValueError("sensitive upstream detail")
    if query == "none":
        return []
    return [{"nodeType":"n8n-nodes-base.noOp", "versions":[1],
             "displayName":str(os.getpid()), "group":[], "properties":[]}] * int(query)
@mcp.tool()
def check_expressions(candidate: dict) -> dict:
    return {"valid":True, "expressionCount":0, "issues":[], "expressions":[], "summary":"none"}
mcp.run(transport="stdio")
''')
    return StdioServerParameters(command=sys.executable, args=[str(script)]), starts


def test_one_process_and_snapshot_for_multiple_calls_then_cleanup(server):
    parameters, starts = server
    with LocalN8nMcpClient(parameters) as client:
        snapshot = client.catalog
        assert client.search_nodes("none") == []
        assert len(client.search_nodes("2")) == 2
        assert client.search_nodes("1")[0].display_name == snapshot.catalog_hash
        assert client.check_expressions(json.dumps({})).valid
        assert starts.read_text().splitlines() == [snapshot.catalog_hash]
    with pytest.raises(RuntimeError, match="context"):
        client.search_nodes("1")
    with pytest.raises(ProcessLookupError):
        os.kill(int(snapshot.catalog_hash), 0)


def test_tool_errors_are_sanitized_and_context_still_closes(server):
    with LocalN8nMcpClient(server[0]) as client:
        with pytest.raises(RuntimeError, match="Local MCP tool call failed") as error:
            client.search_nodes("error")
        assert "sensitive" not in str(error.value)
        assert len(client.search_nodes("1")) == 1
