<p align="center"><img src="docs/logo.png" width="96" alt="plextube"></p>

# plextube

Follow YouTube channels and playlists from Plex. plextube downloads the new videos of the channels you
pick into a folder laid out as a Plex **TV Shows** library (one show per channel, `Season <year>`,
episodes numbered in publication order), tells Plex to scan, and pushes the real title, description,
publication date and thumbnail through the Plex API. A small login-protected web UI manages channels,
quality, retention and notifications.

[![pipeline](https://gitlab.sw-servers.net/swenske/plextube/badges/main/pipeline.svg)](https://gitlab.sw-servers.net/swenske/plextube/-/pipelines)
[![release](https://gitlab.sw-servers.net/swenske/plextube/-/badges/release.svg)](https://gitlab.sw-servers.net/swenske/plextube/-/releases)

![Dashboard](docs/screenshots/dashboard.jpg)

**Features**: incremental checks, Shorts ignored (opt-in per channel), live replays optional, title
filters (regular expressions, per channel), backfill of the last N videos / since a date / everything,
H.264 + AAC MP4 preferred for direct play (or best VP9/AV1 up to 4K, per channel), SponsorBlock
chapters, subtitles, retention (keep the last N episodes and/or delete N days after they were watched
in Plex), play button opening the episode in Plex, ntfy notifications, Prometheus metrics, several
Plex servers, bgutil PO-token provider sidecar, optional cookies, update detection, amd64 and arm64.

## Quick start

Requirements: Docker with Compose, a Plex Media Server that can read the media folder, and enough
disk (a 1080p video is 100 MB to 1 GB).

```sh
mkdir plextube && cd plextube
curl -fsSLO https://gitlab.sw-servers.net/swenske/plextube/-/raw/main/docker-compose.yml
curl -fsSL -o .env https://gitlab.sw-servers.net/swenske/plextube/-/raw/main/.env.example
# edit .env: PLEXTUBE_SECRET_KEY (openssl rand -hex 32), PLEXTUBE_ADMIN_PASSWORD, TZ
docker compose up -d
```

Open http://localhost:8080 and sign in as `admin` (if you left the password empty, it is printed once
in `docker compose logs plextube`). Then:

1. **Plex library**: in Plex, add a library of type *TV Shows*, agent *Personal Media Shows*, pointing
   at the folder you mounted as `/media` (here `./media`, so Plex must see that path too). With this
   agent Plex names shows after the folders and reads the sidecar images; plextube then sets titles,
   descriptions and dates through the API and locks them.
2. **Settings > Plex servers**: URL of your server (`http://plex:32400` or its LAN address), its
   token ([finding your X-Plex-Token](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/)),
   the library name and the media path *as the Plex server sees it*. Test it.
3. **Channels > Add**: paste a channel URL, `@handle` or playlist, choose the backfill (last 5
   videos by default) and the quality, done. Or import a list of URLs.

The first episodes appear in Plex a minute after each download.

![Channels](docs/screenshots/channels.jpg)

## Configuration

Everything day-to-day (check interval, quality and codec, subtitles, SponsorBlock, retention, ntfy,
Plex servers, cookies) lives in **Settings** and in each channel's **Edit** page. Environment variables
only set what the container needs at start:

| Variable | Default | Purpose |
|---|---|---|
| `PLEXTUBE_SECRET_KEY` | generated in `/data/secret.key` | signs the session cookies, encrypts the stored Plex tokens. Set it so it survives a volume reset. |
| `PLEXTUBE_ADMIN_USER` / `PLEXTUBE_ADMIN_PASSWORD` | `admin` / generated (see logs) | first-start admin account; change the password in Settings afterwards |
| `PLEXTUBE_DATA_DIR` | `/data` | SQLite database, secret, cookies.txt, caches |
| `PLEXTUBE_MEDIA_DIR` | `/media` | library root |
| `PLEXTUBE_INCOMING_DIR` | `/media/.incoming` | where videos are downloaded and post-processed; a local path when `/media` is a network share (see below) |
| `PLEXTUBE_BGUTIL_URL` | unset | `http://bgutil:4416` to use the PO token provider sidecar (recommended) |
| `PLEXTUBE_BASE_URL` | empty | public URL of the UI, used as the link in notifications |
| `PLEXTUBE_UPDATE_CHECK` | `1` | compare the running image with the registry every 6 h (see below); `0` disables |
| `PLEXTUBE_IMAGE` | `registry.sw-servers.net/swenske/plextube:latest` | image and tag watched by the update check |
| `PLEXTUBE_REGISTRY_USER` / `PLEXTUBE_REGISTRY_PASSWORD` | unset | only for a private registry |
| `PLEXTUBE_HOST` / `PLEXTUBE_PORT` | `0.0.0.0` / `8080` | listen address |
| `PLEXTUBE_LOG_JSON` / `PLEXTUBE_LOG_LEVEL` | `1` in the image / `INFO` | JSON (ECS-like) or plain logs |
| `PLEXTUBE_DB_URL` | `sqlite:////data/plextube.db` | SQLAlchemy URL; SQLite is the tested one |
| `TZ` | `UTC` | timezone of the scheduler and of the dates shown |

`/healthz` and `/metrics` (Prometheus) are not authenticated; everything else requires a login.

### Volumes and permissions

The application runs as `PUID:PGID` (default 1000:1000, set them in `.env` to your own user); at
start the container makes `/data` and the top of `/media` owned by that user, so a freshly created
`./data` or `./media` folder just works. `/media` must be writable by it: on a CIFS/NFS mount of a
NAS, mount with `uid=1000,gid=1000` (or your PUID). If you prefer, add `user: "1000:1000"` to the
service: the container then never runs as root and skips the ownership fix.

Videos are downloaded and post-processed (merge, SponsorBlock, metadata, thumbnail) in
`PLEXTUBE_INCOMING_DIR/<id>/`, by default `/media/.incoming`, then moved into place once complete,
so Plex never scans partial files. When `/media` is a network share (SMB/NFS on a NAS), that
default makes each video cross the network 6 to 7 times in each direction: point
`PLEXTUBE_INCOMING_DIR` at a local folder instead (uncomment `PLEXTUBE_INCOMING_DIR: /incoming` and
the `./incoming:/incoming` volume in `docker-compose.yml`). Each finished file is then copied once
to the share under a hidden temporary name and renamed. That folder needs room for about three
times the largest video (a download is refused early when it lacks it), and what a crash leaves
there is removed at the next start. Keep the default when `/media` is a local disk: a separate
mount turns the free rename into a copy.

### Quality

Default: best H.264 video up to 1080p + AAC audio, remuxed to MP4, which every Plex client plays
directly. YouTube has no H.264 above 1080p: for 1440p or 4K choose the *best available (VP9/AV1)*
codec, globally or per channel, and check that your players handle it.

### Title filters

Each channel's **Edit** page takes regular expressions on the video title, one per line: *Download
only titles matching* (a video must match one of them) and *Skip titles matching* (it must match
none). They are Python regular expressions, case-insensitive, searched anywhere in the title: anchor
them with `^` and `$`. On a news channel, `^\[Podcast\]` skips "[Podcast] · La chute de CoreWeave en
Bourse…" and keeps the rest.

A check applies them to the title of the channel's listing, before reading a video's metadata, so a
video set aside costs no YouTube request. It is listed as *ignored* with the pattern in its note, and
*Download* fetches it anyway. Changing the filters also applies to the videos already listed: the
waiting ones a filter now catches are ignored (downloaded episodes are kept), the ones a filter no
longer catches come back (queued again, or looked at by the next check like a new video).

### Play in Plex

**Settings > Play in Plex** puts a play button on the episodes a chosen Plex server has (an icon on
the dashboard's and the episode page's thumbnails, a *Play* button on the channel and episode pages).
It opens the episode in Plex Web (`app.plex.tv`, signed in with an account that sees the server), or,
on iPhone and iPad (unless you turn it off), in the Plex app by its `plex://` link, the one Overseerr
uses. The Plex apps for computers and Android accept `plex://` and `intent://` links but open on their
home screen whatever they point to, so they get Plex Web.

### cookies.txt

YouTube sometimes answers "Sign in to confirm you're not a bot". The bgutil sidecar (PO tokens) avoids
most of it. If it is not enough, export a `cookies.txt` (Netscape format) from a browser logged into a
**throwaway** YouTube account, in a private window you then close, and upload it in Settings. Never use
your main account: YouTube can suspend accounts used for downloading. See yt-dlp's
[wiki page on cookies](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp).

### YouTube rate limits

YouTube limits what one address may fetch: about 300 videos, or 1000 page/player requests, an hour
without an account, about 2000 videos (4000 requests) with the cookies of one, according to
[yt-dlp's wiki](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#this-content-isnt-available-try-again-later).
Past that, YouTube refuses the address for a while: checks and downloads fail with "This content isn't
available, try again later", "Sign in to confirm you're not a bot" or HTTP 429. What costs requests:
listing a channel tab (one or two per tab and per check), the metadata of each new video (a few) and
each download (a few more, the media itself does not count).

The thresholds, in **Settings > Downloads**:

| Setting | Default | What it does |
|---|---|---|
| Pause between YouTube requests | 3 s | before every page, player or listing request: the main brake. At 3 s a job running without stop (a big backfill) stays around 1000 requests an hour |
| Pause before a download, min / max | 10 / 20 s | random wait before each video |
| Pause before each subtitle | 5 s | before each subtitle file |
| Parallel downloads | 1 | each extra download adds its own requests |
| Check interval | 60 min | every channel is listed at each round |
| Entries inspected per check | 30 | one page of a channel tab; more means more pages per check |
| Attempts before giving up / retry failed videos after | 3 / 24 h | a failing video is retried 3 times, then once per period |

The pauses are those of yt-dlp's `-t sleep` preset, with a longer pause between requests since nobody
waits for a background download. An upgrade moves the values still at the old defaults (1 s, 2 to
6 s) to these; values you changed are kept. Advice:

- Prefer a backfill of the last N videos or since a date: *everything* on a channel with a thousand
  videos is several thousand requests, hours of work at these pauses. Add big channels a few at a time.
- A round of checks costs about one request per channel and per tab (Videos, plus Streams and Shorts if
  enabled): above about a hundred channels, check every 2 or 3 hours.
- If YouTube blocks you anyway, do not lower the pauses: wait for it to pass (failed videos are retried
  on their own) and raise *Pause between YouTube requests*. The bgutil sidecar (PO tokens) avoids
  most bot checks; cookies raise the limit but put that account at risk (see above).

### YouTube refuses one of your addresses

A different symptom: channel checks work, the video's metadata is fetched, but every download fails
with `unable to download video data: HTTP Error 403: Forbidden`. YouTube's media servers refuse the
public address plextube uses (a shared IPv4 behind a home router is often flagged for a while),
although the other family is clean. Try the download by hand from the container:

```sh
docker compose exec plextube python -m yt_dlp --test -6 https://www.youtube.com/watch?v=<id>   # IPv6
docker compose exec plextube python -m yt_dlp --test -4 https://www.youtube.com/watch?v=<id>   # IPv4
```

If one family works, set **Settings > YouTube connections** to it. Note that a Docker network with an
IPv6 ULA range (`fd00::/8`, the default of `enable_ipv6`) makes the libc prefer IPv4 for every
connection, even when the host reaches YouTube over IPv6: *auto* then means IPv4.

### Reverse proxy

See [docs/reverse-proxy.md](docs/reverse-proxy.md) (Traefik, Caddy, nginx).

## Updating

```sh
docker compose pull && docker compose up -d
```

plextube never updates itself: a container cannot replace its own image, and giving the application
the Docker socket would hand it root on your host. If you want unattended updates, do it from the
host (a cron entry, here nightly at 05:00):

```
0 5 * * * cd /opt/plextube && docker compose pull -q && docker compose up -d --quiet-pull
```

or run [Watchtower](https://containrrr.dev/watchtower/) next to it, restricted to this project
(`--scope plextube` plus the label `com.centurylinklabs.watchtower.scope=plextube` on the service).
The built-in check below tells you when an update is waiting, so manual updates stay easy.

Images: `registry.sw-servers.net/swenske/plextube` with tags `latest`, `X`, `X.Y` and `X.Y.Z`
(amd64 and arm64). Every release gets a tag; every week the latest release is rebuilt with the current
yt-dlp (YouTube changes often, old yt-dlp versions stop working), which refreshes `latest`, `X.Y` and
`X` but never an `X.Y.Z` tag.

The Dashboard shows the running version and yt-dlp, and the update check (every 6 h, or the *Check*
button) tells you when a new release or a rebuilt image is available; ntfy can notify you. The check
only reads two public URLs (`registry.sw-servers.net` and `gitlab.sw-servers.net`); set
`PLEXTUBE_UPDATE_CHECK=0` to turn it off.

## How it works

- **Check** (per channel, every N minutes and on demand): list the channel's `/videos` tab (never
  contains Shorts), optionally `/streams` and `/shorts`; titles the channel's filters exclude are
  recorded as *ignored* without further request; fetch metadata of unknown ids; videos older
  than the backfill watermark are recorded as *skipped* (downloadable on request), Shorts as
  *ignored*; the rest gets a season (upload year) and the next episode number, then a download job.
- **Download**: yt-dlp with the H.264 + AAC format chain (or best), MP4 remux, thumbnail converted to
  JPEG, SRT subtitles, SponsorBlock chapters embedded, sidecar files moved first, then the video.
- **Plex sync** (debounced per channel): refresh of the library on each server, wait for the scan,
  match episodes by file path, set title / summary / date (locked), make Plex read the thumbnail,
  remember rating keys and view state.
- **Retention** (daily): keep the last N and/or delete N days after the last view; deleted episodes are
  remembered and never downloaded again unless asked.

Layout on disk:

```
/media/
  Techmoan/
    poster.jpg                                           <- channel avatar
    Season 2026/
      Techmoan - S2026E012 - Some title [dQw4w9WgXcQ].mp4
      Techmoan - S2026E012 - Some title [dQw4w9WgXcQ].jpg <- episode thumbnail
      Techmoan - S2026E012 - Some title [dQw4w9WgXcQ].fr.srt
```

## Contributing

Bug reports and merge requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) (conventional
commits, local development) and [SECURITY.md](SECURITY.md).

## License

plextube is released under the [MIT license](LICENSE). The image also ships
[ffmpeg](https://ffmpeg.org/legal.html) (LGPL/GPL), [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense)
and [Deno](https://github.com/denoland/deno) (MIT).
