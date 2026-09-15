import re

from qdrant_client import QdrantClient, models
from sentence_transformers import SentenceTransformer


_model = None


def _node_name(node_type):
    name = node_type.rsplit(".", 1)[-1]
    name = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()


def workflow_payload(workflow, raw_ref):
    node_names = [_node_name(node["type"]) for node in workflow.get("nodes") or [] if node.get("type")]
    trigger = next((name for name in node_names if name.endswith("_trigger")), "")
    integrations = sorted({name.removesuffix("_trigger") for name in node_names})

    return {
        "name": workflow.get("name") or "",
        "description": workflow.get("description") or "",
        "trigger": trigger,
        "integrations": integrations,
        "node_count": len(workflow.get("nodes") or []),
        "raw_ref": raw_ref,
    }


def retrieval_text(payload):
    return "passage: " + " ".join(
        [
            payload["name"],
            payload["description"],
            payload["trigger"],
            *payload["integrations"],
        ]
    )


def search(query, integrations, limit):
    global _model
    if _model is None:
        _model = SentenceTransformer("intfloat/multilingual-e5-small")

    query_filter = None
    if integrations:
        query_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="integrations", match=models.MatchAny(any=integrations)
                )
            ]
        )

    response = QdrantClient(url="http://localhost:6333").query_points(
        collection_name="workflows",
        query=_model.encode("query: " + query, normalize_embeddings=True).tolist(),
        query_filter=query_filter,
        limit=limit,
        with_payload=True,
    )
    return [{"score": point.score, **point.payload} for point in response.points]
