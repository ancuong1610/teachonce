# GitLab CI

The GitLab pipeline is defined in `.gitlab-ci.yml` at the repository root.

## Pipeline Stages

### Test

The `test` job runs for every branch and merge request. It:

1. Uses Python 3.12.
2. Installs Poetry 2.4.3.
3. Installs dependencies from `backend/poetry.lock`, including development dependencies.
4. Runs the test suite with `pytest`.
5. Compiles the application with `compileall`.

The dependency cache is keyed by `backend/poetry.lock`. Changing the lock file creates a new cache entry.

### Docker Build

The `docker-build` job runs only when:

- A commit is pushed to the default branch.
- A Git tag is pushed.

The job builds `backend/Dockerfile` and pushes the image to the GitLab Container Registry with the commit short SHA as the tag:

```text
<registry-image>:<commit-short-sha>
```

For tagged commits, it also pushes an image with the Git tag:

```text
<registry-image>:<git-tag>
```

The job uses Docker-in-Docker and therefore requires a GitLab Runner that supports privileged Docker jobs.

## GitLab Requirements

The following values are provided automatically by GitLab Container Registry:

- `CI_REGISTRY`
- `CI_REGISTRY_USER`
- `CI_REGISTRY_PASSWORD`
- `CI_REGISTRY_IMAGE`

No registry credentials should be committed to the repository.

The runner must support:

- Docker executor.
- Docker-in-Docker services.
- Privileged mode for the Docker build job.

## Local Verification

Run the same checks as the CI test job from the `backend` directory:

```bash
poetry install --with dev --no-root
poetry run pytest -v
poetry run python -m compileall app
```

Build the backend image locally from the repository root:

```bash
docker build --tag teachonce-backend:local --file backend/Dockerfile backend
```

## Troubleshooting

### Docker job cannot connect to Docker

Check that the GitLab Runner uses a Docker executor with privileged mode enabled. The pipeline uses the Docker daemon exposed by the `docker:27-dind` service.

### Registry login fails

Check that Container Registry is enabled for the project and that the job has access to the predefined GitLab registry variables.

### Tests fail during dependency installation

Regenerate and commit `backend/poetry.lock` after changing `backend/pyproject.toml`:

```bash
cd backend
poetry lock
```
