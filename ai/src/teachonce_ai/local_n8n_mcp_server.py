import json

from mcp.server.fastmcp import FastMCP

from .adapters.local_n8n_catalog import LocalN8nCatalog

catalog = LocalN8nCatalog()
mcp = FastMCP("teachonce-local-n8n", log_level="ERROR")


@mcp.tool()
def get_catalog() -> dict:
    return catalog.catalog.model_dump(by_alias=True)


@mcp.tool()
def search_nodes(query: str) -> list[dict]:
    return [node.model_dump(by_alias=True) for node in catalog.search_nodes(query)]


@mcp.tool()
def get_node_definition(node_type: str) -> dict:
    return catalog.get_node_definition(node_type).model_dump(by_alias=True)


@mcp.tool()
def validate_node(node: dict) -> dict:
    return catalog.validate_node(json.dumps(node, sort_keys=True)).model_dump(by_alias=True)


@mcp.tool()
def validate_workflow(workflow: dict) -> dict:
    return catalog.validate_workflow(json.dumps(workflow, sort_keys=True)).model_dump(by_alias=True)


@mcp.tool()
def check_expressions(candidate: dict) -> dict:
    return catalog.check_expressions(json.dumps(candidate)).model_dump(by_alias=True)


if __name__ == "__main__":
    mcp.run(transport="stdio")
