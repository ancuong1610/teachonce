# MongoDB

The local development stack uses:

- MongoDB for application data.

The service is defined in `docker-compose.yaml` at the repository root.

## Start the Services

From the repository root:

```bash
docker compose up -d mongodb
```

To start the backend with MongoDB:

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

The MongoDB data is stored in the `mongodb7_data` Docker volume.

Check the database connection:

```bash
docker compose exec mongodb mongosh --username admin --password password --authenticationDatabase admin --eval "db.runCommand({ ping: 1 })"
```

## Configuration Rules

Use `localhost` when the backend runs directly on the host. Use `mongodb` when the backend runs through Docker Compose.

Do not use these development credentials outside a local environment. Production credentials must be stored in GitLab CI/CD variables or the deployment secret manager.
