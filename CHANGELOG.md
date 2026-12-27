# Changelog

## [1.4.6](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.4.5...v1.4.6) (2026-12-27)

### Bug Fixes

* **deps:** update dependency denoland/deno to v2.9.10 ([ed89b2a](https://gitlab.sw-servers.net/swenske/plextube/commit/ed89b2adf084372f8e83ec9955a9ec813d2e901f))

## [1.4.5](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.4.4...v1.4.5) (2026-12-11)

### Bug Fixes

* **deps:** update dependency denoland/deno to v2.9.9 ([194af0a](https://gitlab.sw-servers.net/swenske/plextube/commit/194af0afcc153e53794ba7324abb7fe31b63f595))

## [1.4.4](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.4.3...v1.4.4) (2026-12-06)

### Bug Fixes

* **deps:** update dependency denoland/deno to v2.9.8 ([40185ec](https://gitlab.sw-servers.net/swenske/plextube/commit/40185ecfbaef277a4df94e9f4042e0274ae8efb8))

## [1.4.3](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.4.2...v1.4.3) (2026-12-04)

### Bug Fixes

* **deps:** update python docker tag to v3.15 ([47f27eb](https://gitlab.sw-servers.net/swenske/plextube/commit/47f27ebc91f88fc883a4207caea8b8762713ca15))

## [1.4.2](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.4.1...v1.4.2) (2026-12-03)

### Bug Fixes

* **docker:** upgrade the Debian packages so their security fixes reach the image ([736070d](https://gitlab.sw-servers.net/swenske/plextube/commit/736070d4b7790e4c2de700685ae3e729748cebda))

## [1.4.1](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.4.0...v1.4.1) (2026-11-09)

### Bug Fixes

* **build:** download Deno from dl.deno.land instead of GitHub ([e080953](https://gitlab.sw-servers.net/swenske/plextube/commit/e0809530a71f3453392826c96c2a73e6820e478f))

## [1.4.0](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.3.3...v1.4.0) (2026-11-09)

### Features

* download and post-process in a local folder (PLEXTUBE_INCOMING_DIR) ([11bb2c3](https://gitlab.sw-servers.net/swenske/plextube/commit/11bb2c3ea1834ddfdeb6dd409ac6994c04d907f9)), closes [#2](https://gitlab.sw-servers.net/swenske/plextube/issues/2)

## [1.3.3](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.3.2...v1.3.3) (2026-11-07)

### Bug Fixes

* play button opens Plex Web on Android, the Plex app only on iPhone and iPad ([1704fed](https://gitlab.sw-servers.net/swenske/plextube/commit/1704fed3d695276823c5e50287bb7f14a4ee5c49))

## [1.3.2](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.3.1...v1.3.2) (2026-11-07)

### Bug Fixes

* play button opens Plex Web on computers, the Plex app only on phones and tablets ([19e9ee4](https://gitlab.sw-servers.net/swenske/plextube/commit/19e9ee49d2bddf8aaab45935fd64e6fc07c1ad58))

## [1.3.1](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.3.0...v1.3.1) (2026-11-07)

### Bug Fixes

* **ui:** white play icon on thumbnails, Play button next to Delete on the channel page ([04604b1](https://gitlab.sw-servers.net/swenske/plextube/commit/04604b1f86872b7b71a7c6b6bb88477c99b216e1))

## [1.3.0](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.2.0...v1.3.0) (2026-11-07)

### Features

* per-channel title filters and a play button opening episodes in Plex ([3b3b76f](https://gitlab.sw-servers.net/swenske/plextube/commit/3b3b76f1f837868c4566663d9e487a935eaa94c6))

## [1.2.0](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.1.0...v1.2.0) (2026-10-29)

### Features

* choose the IP family used to reach YouTube (IPv4 flagged, IPv6 clean) ([99bf060](https://gitlab.sw-servers.net/swenske/plextube/commit/99bf060948ab42f2421a9ebb1975892bac4ba820))

## [1.1.0](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.0.2...v1.1.0) (2026-10-22)

### Features

* slower YouTube throttling defaults, documented in the README ([278cd9b](https://gitlab.sw-servers.net/swenske/plextube/commit/278cd9bfcfbeebfb6f00931370d7d815a667fc65))

### Bug Fixes

* **dashboard:** keep the failed jobs list open across refreshes ([96e6bc4](https://gitlab.sw-servers.net/swenske/plextube/commit/96e6bc47232682b21f6101d15036aaeb156ddf8e))

## [1.0.2](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.0.1...v1.0.2) (2026-10-21)

### Bug Fixes

* **docker:** drop pip and setuptools from the image (their vendored copies carried every CVE trivy found) ([284b0e6](https://gitlab.sw-servers.net/swenske/plextube/commit/284b0e62d1f36630f7437dc26a3fb55022819e2c))

## [1.0.1](https://gitlab.sw-servers.net/swenske/plextube/compare/v1.0.0...v1.0.1) (2026-10-21)

### Bug Fixes

* first start on a fresh ./data folder (PUID/PGID entrypoint) ([5c2e7fe](https://gitlab.sw-servers.net/swenske/plextube/commit/5c2e7fe171aab7ae6469870b7793a9f200f52fdf))

## 1.0.0 (2026-10-21)

### Features

* public release ([a90cee4](https://gitlab.sw-servers.net/swenske/plextube/commit/a90cee4287f908c562194ad66c5fab99014db822))
