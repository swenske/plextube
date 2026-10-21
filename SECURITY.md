# Security

plextube is a small self-hosted application meant for a private network. Keep it behind your own
reverse proxy or VPN; `/healthz` and `/metrics` are the only unauthenticated endpoints.

To report a vulnerability, open a **confidential** issue on
https://gitlab.sw-servers.net/swenske/plextube/-/issues (tick "This issue is confidential"). Please do not
post exploits in public issues. Reports get an answer within a week.

Secrets handled by the app: the Plex tokens you enter are stored encrypted (key from
`PLEXTUBE_SECRET_KEY` or `/data/secret.key`); `cookies.txt`, if you upload one, is stored as is in `/data`.
