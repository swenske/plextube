# plextube

Downloads the new videos of a list of YouTube channels or playlists into a folder laid out as a Plex
**TV Shows** library: one show per channel, `Season <year>`, episodes numbered in publication order.
Plex gets a partial scan after each download and the real title, description, publication date and
thumbnail are pushed through its API. A small web UI (login protected) manages channels and settings.

```
/media/
  Techmoan/
    poster.jpg                                       <- channel avatar (Plex Local Media Assets)
    Season 2026/
      Techmoan - S2026E012 - Some title [dQw4w9WgXcQ].mp4
      Techmoan - S2026E012 - Some title [dQw4w9WgXcQ].jpg   <- episode thumbnail
      Techmoan - S2026E012 - Some title [dQw4w9WgXcQ].fr.srt
```

Features: incremental checks (interval configurable), Shorts ignored (per channel opt-in), live replays
optional, backfill of the last N videos / since a date / everything when a channel is added, H.264+AAC
MP4 preferred for direct play (max quality per channel), SponsorBlock chapters, subtitles, retention
(keep the last N episodes and/or delete N days after they were watched in Plex), ntfy notifications,
Prometheus metrics, JSON logs, several Plex servers, bgutil PO-token provider sidecar, optional cookies.

## Run

```sh
cp .env.example .env            # set PLEXTUBE_SECRET_KEY (openssl rand -hex 32) and PLEXTUBE_ADMIN_PASSWORD
docker compose up -d
```

Open the UI, go to **Settings**, add your Plex server(s) (URL + token, the library name and the path of
the media folder *as the Plex server sees it*), then add channels or import a list of URLs.

Plex side, once: create a library of type **TV Shows**, agent **Personal Media Shows**, pointing at the
same folder. With this agent Plex names shows after the folders and reads the sidecar images; plextube
then sets titles/descriptions/dates through the API and locks them.

### Environment

| Variable | Default | Purpose |
|---|---|---|
| `PLEXTUBE_SECRET_KEY` | generated in `/data/secret.key` | cookies signing + encryption of stored Plex tokens |
| `PLEXTUBE_ADMIN_USER` / `PLEXTUBE_ADMIN_PASSWORD` | `admin` / generated (see logs) | first-start admin account |
| `PLEXTUBE_DATA_DIR` | `/data` | SQLite database, cookies.txt, caches |
| `PLEXTUBE_MEDIA_DIR` | `/media` | library root |
| `PLEXTUBE_BGUTIL_URL` | unset | `http://bgutil:4416` to use the PO token provider |
| `PLEXTUBE_LOG_JSON` | `1` in the image | JSON logs (ECS-like) |
| `PLEXTUBE_BASE_URL` | empty | public URL used in notifications |
| `TZ` | | timezone of the scheduler |

Everything else (interval, quality, subtitles, SponsorBlock, retention, ntfy, Plex servers) is set in the
UI and stored in the database. `/healthz` and `/metrics` are not authenticated; the rest is.

### Volumes and permissions

The container runs as uid 1000. `/media` must be writable by it; files are created with the mount's
ownership (on a CIFS mount use `uid=1000,gid=1000`). Downloads land in `/media/.incoming/<id>/` and are
renamed into place once complete, so Plex never scans partial files.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
PLEXTUBE_DATA_DIR=./data PLEXTUBE_MEDIA_DIR=./media PLEXTUBE_ADMIN_PASSWORD=dev plextube
ruff check . && pytest
```

Schema changes: edit `plextube/db/models.py`, then
`cd plextube/db && alembic -c alembic.ini revision --autogenerate -m "..."`; migrations run at start-up.

## How it works

- **Check** (per channel, every N minutes and on demand): list the channel's `/videos` tab (never contains
  Shorts), optionally `/streams` and `/shorts`; fetch metadata of unknown ids; videos older than the
  backfill watermark are recorded as *skipped* (downloadable on request), Shorts as *ignored*; the rest
  gets a season (upload year) and the next episode number, then a download job.
- **Download**: yt-dlp with `bv*[vcodec^=avc1][height<=H]+ba[ext=m4a]` fallback chain, MP4 remux,
  thumbnail converted to JPEG, SRT subtitles, SponsorBlock chapters embedded, then atomic move.
- **Plex sync** (debounced per channel): refresh of the YouTube library on each server (a path-limited
  refresh is ignored by Plex unless automatic scanning is on), wait for the scan, match episodes by file path, `PUT` title/summary/originallyAvailableAt (locked), upload poster
  or thumbnail when Plex has none, remember rating keys and view state.
- **Retention** (daily): keep last N and/or delete N days after last view; deletion triggers a sync with
  `emptyTrash` on the library.

## License

MIT
