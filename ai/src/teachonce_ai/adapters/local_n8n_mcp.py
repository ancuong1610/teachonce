import json
import os
import sys
from contextlib import ExitStack, asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import anyio
from anyio.from_thread import start_blocking_portal
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from teachonce_ai.contracts.n8n_mcp import NodeCatalog, NodeDefinition
from teachonce_ai.n8n_versions import mcp_metadata_version
from teachonce_ai.ports import (
    ExpressionCheckResult,
    NodeValidationResult,
    WorkflowValidationResult,
)


class LocalN8nMcpClient:
    def __init__(
        self,
        server: StdioServerParameters | None = None,
        *,
        container: str | None = None,
    ) -> None:
        if server is not None:
            self._server = server
        else:
            env = None
            if container is not None:
                cleaned = container.strip() if isinstance(container, str) else ""
                if not cleaned:
                    raise ValueError("n8n container name is required")
                env = {**os.environ, "TEACHONCE_N8N_CONTAINER": cleaned}
            self._server = StdioServerParameters(
                command=sys.executable,
                args=["-m", "teachonce_ai.local_n8n_mcp_server"],
                cwd=Path(__file__).parents[3],
                env=env,
            )
        self._stack = None

    def __enter__(self):
        if self._stack is not None:
            raise RuntimeError("MCP context already open")
        self._stack = ExitStack()
        try:
            self._portal = self._stack.enter_context(start_blocking_portal())
            self._session = self._stack.enter_context(
                self._portal.wrap_async_context_manager(self._connection())
            )
            self._catalog = NodeCatalog.model_validate(self._call("get_catalog", {}))
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise
        return self

    def __exit__(self, *exc):
        stack, self._stack = self._stack, None
        return stack.__exit__(*exc) if stack is not None else False

    @asynccontextmanager
    async def _connection(self):
        async with (
            stdio_client(self._server) as (reader, writer),
            ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=60)) as session,
        ):
            with anyio.fail_after(60):
                await session.initialize()
            yield session

    @property
    def metadata_version(self) -> str:
        return mcp_metadata_version(self.catalog.runtime_version, "0.2.0")

    @property
    def catalog(self) -> NodeCatalog:
        if self._stack is None:
            raise RuntimeError("Use the MCP client within a context")
        return self._catalog.model_copy(deep=True)

    def search_nodes(self, query: str) -> list[NodeDefinition]:
        payload = self._call("search_nodes", {"query": query})
        nodes = payload if isinstance(payload, list) else [payload]
        return [NodeDefinition.model_validate(node) for node in nodes]

    def get_node_definition(self, node_type: str) -> NodeDefinition:
        return NodeDefinition.model_validate(
            self._call("get_node_definition", {"node_type": node_type})
        )

    def validate_node(self, node_json: str) -> NodeValidationResult:
        return NodeValidationResult.model_validate(
            self._call("validate_node", {"node": json.loads(node_json)})
        )

    def validate_workflow(self, workflow_json: str) -> WorkflowValidationResult:
        return WorkflowValidationResult.model_validate(
            self._call("validate_workflow", {"workflow": json.loads(workflow_json)})
        )

    def check_expressions(self, candidate_json: str) -> ExpressionCheckResult:
        return ExpressionCheckResult.model_validate(
            self._call("check_expressions", {"candidate": json.loads(candidate_json)})
        )

    def _call(self, name: str, arguments: dict[str, Any]) -> Any:
        if self._stack is None:
            raise RuntimeError("Use the MCP client within a context")
        return self._portal.call(self._call_async, name, arguments)

    async def _call_async(self, name: str, arguments: dict[str, Any]) -> Any:
        with anyio.fail_after(60):
            result = await self._session.call_tool(name, arguments)
        if result.isError:
            raise RuntimeError("Local MCP tool call failed")
        if not all(hasattr(item, "text") for item in result.content):
            raise RuntimeError("Local MCP tool call failed")
        if not result.content:
            return []
        payloads = [json.loads(item.text) for item in result.content]
        return payloads[0] if len(payloads) == 1 else payloads
