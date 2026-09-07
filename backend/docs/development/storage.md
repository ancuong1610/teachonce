# MongoDB and MinIO

The local development stack uses:

- MongoDB for application data.
- MinIO for S3-compatible object storage.

Both services are defined in `docker-compose.yaml` at the repository root.

## Start the Services

From the repository root:

```bash
docker compose up -d mongodb minio
```

To start the backend with the storage services:

```bash
docker compose up -d
```

Check service status:

```bash
docker compose ps
```

Stop the services without deleting data:

```bash
docker compose down
```

To remove the containers and local storage volumes:

```bash
docker compose down -v
```

The last command permanently deletes local MongoDB and MinIO data.

## MongoDB

MongoDB is exposed on host port `27017`.

Development credentials:

```text
Username: admin
Password: password
```

From the host, use:

```text
mongodb://admin:password@localhost:27017/?authSource=admin
```

From the backend container, use the Compose service name instead of `localhost`:

```text
mongodb://admin:password@mongodb:27017/?authSource=admin
```

The MongoDB data is stored in the `mongodb_data` Docker volume.

Check the database connection:

```bash
docker compose exec mongodb mongosh --username admin --password password --authenticationDatabase admin --eval "db.runCommand({ ping: 1 })"
```

## MinIO

MinIO exposes two ports:

- `9000`: S3-compatible API.
- `9001`: Web console.

Open the console at `http://localhost:9001` with:

```text
Username: minioadmin
Password: minioadmin
```

From the host, the S3 endpoint is:

```text
localhost:9000
```

From the backend container, the S3 endpoint is:

```text
minio:9000
```

The MinIO data is stored in the `minio_data` Docker volume.

The backend Compose service receives the internal endpoints through:

```text
MONGODB_URI=mongodb://admin:password@mongodb:27017/?authSource=admin
MINIO_ENDPOINT=minio:9000
```

## Configuration Rules

Use `localhost` when the backend runs directly on the host. Use `mongodb` and `minio` when the backend runs through Docker Compose.

Do not use these development credentials outside a local environment. Production credentials must be stored in GitLab CI/CD variables or the deployment secret manager.

The MinIO bucket and access credentials are not provisioned automatically yet. Create them before enabling application uploads, or add a dedicated initialization job when the storage client is implemented.
