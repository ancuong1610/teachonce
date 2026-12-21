# Offline n8n lab

From the repository root with Docker Desktop running:

    docker compose -f docker-compose.n8n.yaml up -d --wait

The AI adapter calls `docker exec n8n n8n --version` (2.38.7) and imports
through the CLI. This lab has no network, published ports, or browser UI.
It can coexist with a service on port 5678. Docker names are unique.
If another container is already named `n8n`, use a separate Docker context
for both the lab and the AI process. Do not remove the other container.

Try the included inactive manual trigger and no-op:

    docker cp backend/tests/smoke.json n8n:/tmp/smoke.json
    docker exec n8n n8n import:workflow --input=/tmp/smoke.json
    docker exec n8n n8n list:workflow --active=false
    docker exec -e N8N_RUNNERS_BROKER_PORT=5680 n8n n8n execute --id=TeachOnceSmoke01

Check that TeachOnceSmoke01 is listed and execution finishes with success.
The CLI starts its own broker so it needs a different port.
Use only reviewed, credential-free drafts with active=false and unique IDs.
Import can overwrite an existing ID. Verify inactivity before testing.
External connectors cannot reach production. Use synthetic data and local
nodes. The stock image does not include a Python runner.

Stop with `docker compose -f docker-compose.n8n.yaml down`. The dedicated
volume retains the local database and generated encryption key.
