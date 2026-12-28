# Deployment: Docker Compose and Traefik

```bash
make up                  # docker compose up -d --build: dashboard on http://localhost:9877, your SQLite database
make down
make up-traefik          # docker compose -f docker-compose.yml -f compose.traefik.yaml up -d --build
make down-traefik
docker compose --profile postgres up -d postgres      # optional PostgreSQL + pgvector (pgvector/pgvector:pg16)
```

## What runs
One image: the `hph` CLI (Python 3.12, locked with `uv.lock`) and the prebuilt Next.js dashboard (Node 22). The dashboard's API routes run `hph api ...` inside the container.
Mounts (`docker-compose.yml`): the database folder (`DATABASE_DIR`, default `~/.lazyquant/db`) and `~/.cache/equitysi-hph` (model cache, and an older database) read-write, the lake of dth read-only, `./researches` and `./templates` read-only.
The two read-write folders have the same places below the home of the container, so it chooses the same database file as `hph` on the host. The container ignores `SQLITE_PATH`: name a folder with `DATABASE_DIR`.
**The lake** is chosen as dth chooses it on the host: the folder `DTH_HOME` names, else `~/.cache/equitysi-dh` when it holds a lake, else `~/.lazyquant/dth`. Compose cannot see whether a folder is there, so `make up` sets `DTH_OLD_LAKE` when the older one is, both are mounted, and the container chooses.
`make up` makes the missing ones of `~/.cache/equitysi-hph`, the database folder and `~/.lazyquant/dth` as you, never as root. Plain `docker compose up` stops with an error when one is missing (`mkdir -p` it), and needs `DTH_OLD_LAKE=<folder>` for a lake in the older place.
The container runs with `HPH_NO_DAEMON=1` (a daemon socket would land in the host's state directory); set it to `0` to keep the warm daemon inside the container.
The Datasets tab needs the `dth` command, so the image installs dth at build time: `DTH_SPEC` defaults to `https://github.com/lazyquant-org/dth/archive/refs/heads/main.tar.gz` (a source archive, no `git` needed). Override it in `.env` or the shell (`DTH_SPEC=<url, wheel or pip requirement> make up`). For an offline image without dth give an empty value (`DTH_SPEC= make up`); the tab then explains that dth is missing and links to its dashboard. Inside the container the lake is `/var/lib/hph/.lazyquant/dth`, or `/var/lib/hph/.cache/equitysi-dh` for one in the older place; the image never holds market data.

## Traefik (`compose.traefik.yaml`)
Joins the external Docker network `${HPH_TRAEFIK_NETWORK:-traefik-network}` (`docker network create traefik-network`) and routes ``Host(`${HPH_TRAEFIK_HOST:-hph.equitysi.local}`)`` on the entrypoint `${HPH_TRAEFIK_ENTRYPOINT:-web}` to the container port `${HPH_PORT:-9877}`.
The health check is `GET /api/healthz` (the dashboard is up and `hph` answers; it reads no data).

| variable | default |
|---|---|
| `HPH_TRAEFIK_HOST` | `hph.equitysi.local` (add `127.0.0.1 hph.equitysi.local` to `/etc/hosts` for a local Traefik) |
| `HPH_TRAEFIK_NETWORK` | `traefik-network` |
| `HPH_TRAEFIK_ENTRYPOINT` | `web` |
| `HPH_PORT` | `9877` |

Verify the rendered labels without starting anything:
```bash
docker compose -f docker-compose.yml -f compose.traefik.yaml config | grep -i traefik
HPH_TRAEFIK_HOST=hph.example.test docker compose -f docker-compose.yml -f compose.traefik.yaml config | grep Host
```
The dashboard has no login: keep it on a trusted network.
