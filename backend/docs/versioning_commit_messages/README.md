# Application Versioning and Git Commit Messages

## Git Commit Messages

This project follows the [Angular commit message conventions](https://github.com/angular/angular.js/blob/master/DEVELOPERS.md#-git-commit-guidelines).

Each commit message consists of a **header**, a **body** and a **footer**.  The header has a special
format that includes a **type**, a **scope** and a **subject**:

```
<type>(<scope>): <subject>
<BLANK LINE>
<body>
<BLANK LINE>
<footer>
```

The **header** is mandatory and the **scope** of the header is optional.

Keep every line of the commit message at 100 characters or fewer so it remains readable in GitHub
and common Git tools.

### Revert
If the commit reverts a previous commit, it should begin with `revert: `, followed by the header
of the reverted commit.
In the body it should say: `This reverts commit <hash>.`, where the hash is the SHA of the commit
being reverted.

### Type
Must be one of the following:

* **feat**: A new feature
* **fix**: A bug fix
* **docs**: Documentation only changes
* **style**: Changes that do not affect the meaning of the code (white-space, formatting, missing
  semi-colons, etc)
* **refactor**: A code change that neither fixes a bug nor adds a feature
* **perf**: A code change that improves performance
* **test**: Adding missing or correcting existing tests
* **chore**: Changes to the build process or auxiliary tools and libraries, such as documentation generation

### Scope
The scope could be anything specifying place of the commit change.

You can use `*` when the change affects more than a single scope.

### Subject
The subject contains succinct description of the change:

* use the imperative, present tense: "change" not "changed" nor "changes"
* don't capitalize first letter
* no dot (.) at the end

### Body
Just as in the **subject**, use the imperative, present tense: "change" not "changed" nor "changes".
The body should include the motivation for the change and contrast this with previous behavior.

### Footer
The footer should contain any information about **Breaking Changes** and is also the place to
[reference GitHub issues that this commit closes][closing-issues].

**Breaking Changes** should start with the word `BREAKING CHANGE:` with a space or two newlines.
The rest of the commit message is then used for this.

A detailed explanation can be found in this [document][commit-message-format].



In addition to the Angular conventions, see these resources for guidance on writing good commit messages:
- [A short one](https://github.com/erlang/otp/wiki/writing-good-commit-messages)
- [A longer one](https://chris.beams.io/posts/git-commit/)

## Versioning in This Project

This project follows [Semantic Versioning](https://semver.org/). Given a version number
`MAJOR.MINOR.PATCH`, increment the:
- MAJOR version when you make incompatible API changes,
- MINOR version when you add functionality in a backwards compatible manner, and
- PATCH version when you make backwards compatible bug fixes.
Pre-release and build metadata labels may be added to the version as defined by the specification.

Release impact is determined by the commit message:

| Commit message | Release type |
| --- | --- |
| `fix(pencil): stop graphite breaking under pressure` | Patch |
| `feat(pencil): add graphiteWidth option` | Minor |
| `perf(pencil): remove graphiteWidth option` with a `BREAKING CHANGE` footer | Major |
