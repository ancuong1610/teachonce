# Backend Setup

This guide covers local development for the TeachOnce backend.

## Prerequisites

Install the following tools:

- Python 3.12.
- Poetry 2.4.3 or a compatible Poetry 2.x release.
- Docker Desktop or Docker Engine with the Compose plugin.
- Git.

Verify the installations:

```bash
python --version
poetry --version
docker --version
docker compose version
```

## Get the Source Code

Clone the repository and enter the backend directory:

```bash
git clone <repository-url>
cd teachonce/backend
```

## Environment Configuration

Create a local environment file if one does not exist:

```bash
cp .env.example .env
```

On Windows PowerShell, use:

```powershell
Copy-Item .env.example .env
```

The environment file must not be committed. Local development values should point to services running on the host:

```dotenv
MONGODB_URI=mongodb://admin:password@localhost:27017/?authSource=admin
MINIO_ENDPOINT=localhost:9000
```

When the backend runs inside Docker Compose, the Compose file overrides these endpoints with the service names `mongodb` and `minio`.

Never use local development credentials in staging or production.

## Option 1: Run with Poetry

Install application and development dependencies from the lock file:

```bash
poetry install --with dev --no-root
```

Start MongoDB and MinIO first:

```bash
cd ..
docker compose up -d mongodb minio
cd backend
```

Start the FastAPI development server:

```bash
poetry run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

The backend is available at `http://localhost:8000`.

Run the test suite:

```bash
poetry run pytest -v
```

Compile the application to detect syntax errors:

```bash
poetry run python -m compileall app
```

## Option 2: Run with Docker Compose

Run these commands from the repository root:

```bash
docker compose up -d --build
```

Check the service status:

```bash
docker compose ps
```

View backend logs:

```bash
docker compose logs -f backend
```

The local endpoints are:

| Service | URL |
| --- | --- |
| Backend | `http://localhost:8000` |
| MongoDB | `mongodb://localhost:27017` |
| MinIO API | `http://localhost:9000` |
| MinIO Console | `http://localhost:9001` |

Stop the stack while preserving local data:

```bash
docker compose down
```

Stop the stack and delete local MongoDB and MinIO data:

```bash
docker compose down -v
```

## Verify the Setup

Check the root endpoint:

```bash
curl http://localhost:8000/
```

The current response is:

```json
{"message":"Hello World"}
```

Check MongoDB:

```bash
docker compose exec mongodb mongosh --username admin --password password --authenticationDatabase admin --eval "db.runCommand({ ping: 1 })"
```

Open the MinIO Console at `http://localhost:9001`:

```text
Username: minioadmin
Password: minioadmin
```

## Dependency Changes

Add or update dependencies in `backend/pyproject.toml`, then regenerate the lock file:

```bash
poetry lock
poetry install --with dev --no-root
```

Commit both `pyproject.toml` and `poetry.lock`.

## Troubleshooting

### Python or Poetry version mismatch

The project requires Python 3.12. Check the active interpreter:

```bash
poetry env info
```

### Port already in use

Check whether ports `8000`, `9000`, `9001`, or `27017` are already occupied. Stop the conflicting service or update the host-side port mapping in `docker-compose.yaml`.

### Backend cannot connect to storage

Use `localhost` when the backend runs directly on the host. Use `mongodb` and `minio` when the backend runs inside Docker Compose.

Confirm that the storage services are running:

```bash
docker compose ps mongodb minio
```

### Changes are not visible in Docker

Rebuild and recreate the backend container:

```bash
docker compose up -d --build --force-recreate backend
```
