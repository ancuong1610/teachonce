import json
import sys
import uuid
from pathlib import Path

from qdrant_client import QdrantClient, models
from sentence_transformers import SentenceTransformer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rag.service import retrieval_text, workflow_payload


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / "vendor" / "n8n-workflows" / "workflows"
COLLECTION = "workflows"
BATCH_SIZE = 64


def ensure_collection(client):
    if not client.collection_exists(COLLECTION):
        client.create_collection(
            collection_name=COLLECTION,
            vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE),
        )


def main():
    client = QdrantClient(url="http://localhost:6333")
    ensure_collection(client)
    model = SentenceTransformer("intfloat/multilingual-e5-small")
    batch = []
    indexed = skipped = 0

    for path in WORKFLOWS.rglob("*.json"):
        try:
            workflow = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            print(f"skip {path}: {error}")
            skipped += 1
            continue

        raw_ref = path.relative_to(ROOT).as_posix()
        payload = workflow_payload(workflow, raw_ref)
        batch.append((str(uuid.uuid5(uuid.NAMESPACE_URL, raw_ref)), payload))

        if len(batch) == BATCH_SIZE:
            indexed += upsert(client, model, batch)
            batch.clear()

    if batch:
        indexed += upsert(client, model, batch)

    print(f"indexed={indexed} skipped={skipped}")


def upsert(client, model, batch):
    vectors = model.encode(
        [retrieval_text(payload) for _, payload in batch], normalize_embeddings=True
    )
    client.upsert(
        collection_name=COLLECTION,
        points=[
            models.PointStruct(id=point_id, vector=vector.tolist(), payload=payload)
            for (point_id, payload), vector in zip(batch, vectors)
        ],
    )
    return len(batch)


if __name__ == "__main__":
    main()
