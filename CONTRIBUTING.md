# Contributing

Thanks for helping! Issues and merge requests are welcome on
https://gitlab.sw-servers.net/swenske/plextube.

## Commit messages

Releases, the changelog and the version number are produced automatically by semantic-release from
the commit messages, which therefore follow [Conventional Commits](https://www.conventionalcommits.org/):

| Prefix | Release | Example |
|---|---|---|
| `fix:` | patch (1.2.3 → 1.2.4) | `fix: skip videos Plex has not scanned yet` |
| `feat:` | minor (1.2.3 → 1.3.0) | `feat: per-channel subtitle languages` |
| `feat!:` or a `BREAKING CHANGE:` footer | major | `feat!: drop the legacy layout` |
| `docs:`, `chore:`, `ci:`, `refactor:`, `test:`, `build:` | none | `docs: explain cookies.txt` |

A merge request is squashed with its title as the commit message, so give it a conventional title.
`commitlint` checks it in the pipeline.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
PLEXTUBE_DATA_DIR=./data PLEXTUBE_MEDIA_DIR=./media PLEXTUBE_ADMIN_PASSWORD=dev plextube
ruff format . && ruff check . && pytest
```

`ffmpeg` and `deno` must be on the PATH to download for real; the unit tests do not need them.

Schema changes: edit `plextube/db/models.py`, then
`cd plextube/db && alembic -c alembic.ini revision --autogenerate -m "..."`; migrations run at start-up.

Dependencies are kept current by Renovate; `yt-dlp` is intentionally unpinned and refreshed by a weekly
image rebuild.

## Releases

Every push to `main` runs lint and tests, then semantic-release decides from the commits whether a
release is due. A release means a `vX.Y.Z` tag, a GitLab release with notes, an updated `CHANGELOG.md`
and `pyproject.toml`, and a tag pipeline that builds and pushes the image
`registry.sw-servers.net/swenske/plextube` as `X.Y.Z`, `X.Y`, `X` and `latest` (amd64 and arm64).
