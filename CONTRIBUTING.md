# Contributing

Thanks for working on Explore Burton MI. This guide covers how we work in this repository.

## Workflow

- **Branch, don't push to `main` directly.** Create a feature branch, open a pull request, and
  get one review before merging.
- **One logical change per PR.** Keep PRs focused and reviewable.
- A `CODEOWNERS` file routes review requests automatically; wait for an owner's review.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/):

```text
<type>: <short description>
```

Types: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `ci`.
One line, present tense, lowercase, no trailing period.
Reference an issue with `closes #N` when the PR resolves it.

## Running and testing

Web app (Node.js, from the repository root):

```sh
npm ci
npm run check    # svelte-check + tsc type-check
npm test         # vitest unit tests
npm run build    # production build -> dist/
```

Data pipeline (Python, in its own virtual environment):

```sh
pip install -r pipeline/requirements.txt
pytest pipeline/test tools -q
```

These are the same checks the CI workflow runs on every pull request. Run them before opening a
PR, and note any you could not run and why. See the [README](README.md) for local development
and the data refresh workflow.

## Data and privacy

The site is public and static. Only publish data the City is free to release, and never commit
resident-identifying data, owner names, API keys, or credentials. Source data that carries such
fields stays out of the repository; only derived, public-safe output is committed.

## Security

Do not commit secrets. Report vulnerabilities per [SECURITY.md](SECURITY.md).
