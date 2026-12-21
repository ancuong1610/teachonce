# Docker Development

The backend can run either directly with Python or as part of the Docker Compose stack. The Compose stack includes:

- FastAPI backend.
- MongoDB.
- MinIO.

The Compose file is located at `docker-compose.yaml` in the repository root.

## Prerequisites

Install Docker Desktop or Docker Engine with the Compose plugin.

Verify the installation:

```bash
docker --version
docker compose version
```

## Start the Stack

Run this command from the repository root:

```bash
docker compose up -d --build
```

The `--build` flag rebuilds the backend image after changes to the Dockerfile or backend dependencies.

Check the running containers:

```bash
docker compose ps
```

Expected local endpoints:

| Service | URL |
| --- | --- |
| Backend | `http://localhost:8000` |
| MongoDB | `mongodb://localhost:27017` |
| MinIO API | `http://localhost:9000` |
| MinIO Console | `http://localhost:9001` |

## Backend Image

The backend image is built from `backend/Dockerfile`.

The Dockerfile:

1. Uses Python 3.12 slim.
2. Installs Poetry.
3. Installs locked production dependencies.
4. Copies the backend source code.
5. Starts Uvicorn on port `8000`.

Build the image without starting the stack:

```bash
docker build --tag teachonce-backend:local --file backend/Dockerfile backend
```

Run the image manually only when MongoDB and MinIO are reachable from the container network. For normal local development, use Docker Compose.

## Docker Compose Services

### Backend

The backend is built with the `backend` directory as its build context. Inside the Compose network, it connects to storage services using service names:

```text
MONGODB_URI=mongodb://admin:password@mongodb:27017/?authSource=admin
MINIO_ENDPOINT=minio:9000
```

Do not use `localhost` for these values from inside the backend container. In a container, `localhost` refers to the backend container itself.

### MongoDB

MongoDB uses the `mongo:8.0.29` image and stores data in the `mongodb_data` Docker volume.

Development credentials:

```text
Username: admin
Password: password
```

### MinIO

MinIO uses the `minio/minio:latest` image and stores data in the `minio_data` Docker volume.

Development console credentials:

```text
Username: minioadmin
Password: minioadmin
```

The MinIO API is available on port `9000`; the web console is available on port `9001`.

## Logs and Shell Access

View logs for all services:

```bash
docker compose logs -f
```

View logs for one service:

```bash
docker compose logs -f backend
docker compose logs -f mongodb
docker compose logs -f minio
```

Open a shell in the backend container:

```bash
docker compose exec backend sh
```

Check MongoDB from its container:

```bash
docker compose exec mongodb mongosh --username admin --password password --authenticationDatabase admin --eval "db.runCommand({ ping: 1 })"
```

## Stop and Clean Up

Stop containers while keeping volumes:

```bash
docker compose down
```

Stop containers and delete all local storage data:

```bash
docker compose down -v
```

The `-v` option permanently deletes the `mongodb_data` and `minio_data` volumes.

## Troubleshooting

### Port already in use

Check which process is using the port, or change the host-side port mapping in `docker-compose.yaml`. Keep the container-side port unchanged unless the application configuration is changed as well.

### Backend cannot connect to MongoDB or MinIO

Confirm that all services are running:

```bash
docker compose ps
```

Use `mongodb` and `minio` as hostnames from the backend container. Use `localhost` only for applications running directly on the host.

### Backend changes are not visible

Rebuild the image and recreate the backend container:

```bash
docker compose up -d --build --force-recreate backend
```

### Storage data needs to be reset

Remove the Compose volumes and start again:

```bash
docker compose down -v
docker compose up -d --build
```

Do not use this command if the local data is still needed.

## Security Notes

The credentials in `docker-compose.yaml` are for local development only. Do not reuse them in staging or production.

Production credentials and endpoints must be supplied through deployment secrets or protected CI/CD variables. They must not be committed to the repository.
