# Behind a reverse proxy

plextube listens on port 8080 in plain HTTP and trusts `X-Forwarded-*` headers from any proxy
(`proxy_headers=True`, `forwarded_allow_ips="*"` in uvicorn), so run it behind your usual TLS
terminator and do not publish 8080 itself.

## Traefik (Docker labels)

```yaml
services:
  plextube:
    image: registry.sw-servers.net/swenske/plextube:latest
    # no "ports:" - Traefik reaches the container on its network
    networks: [default, proxy]
    labels:
      traefik.enable: "true"
      traefik.docker.network: proxy
      traefik.http.routers.plextube.rule: Host(`plextube.example.net`)
      traefik.http.routers.plextube.entrypoints: websecure
      traefik.http.routers.plextube.tls: "true"
      traefik.http.services.plextube.loadbalancer.server.port: "8080"

networks:
  proxy:
    external: true
```

## Caddy

```
plextube.example.net {
    reverse_proxy plextube:8080
}
```

## nginx

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

Set `PLEXTUBE_BASE_URL=https://plextube.example.net` so ntfy notifications link back to the UI.
