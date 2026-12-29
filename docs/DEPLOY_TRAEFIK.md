# Deployment: Docker Compose and Traefik

```bash
make up                  # docker compose up -d --build: dashboard on http://localhost:9877, for this computer only, your SQLite database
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

## Who can reach it
The port is published on `127.0.0.1`, so only this computer reaches the dashboard. `hph web` has the same default. Inside the container the server listens on every address: the published port decides.
```bash
HPH_HOST=0.0.0.0 make up           # open to the network; the same for the dashboard on the host: HPH_HOST=0.0.0.0 hph web
```
`HPH_HOST` is `0.0.0.0` or one IP address of the computer, in the shell or in `.env`. **There is no login**: anyone who can reach the port can read every hypothesis and paper and the tables of dth.
Do it only on a network you trust, or put a reverse proxy with authentication in front. Docker writes its own firewall rules, so a firewall of the computer may not stop a port that is published this way.

## Traefik (`compose.traefik.yaml`)
Joins the external Docker network `${HPH_TRAEFIK_NETWORK:-traefik-network}` (`docker network create traefik-network`) and routes ``Host(`${HPH_TRAEFIK_HOST:-hph.equitysi.local}`)`` on the entrypoint `${HPH_TRAEFIK_ENTRYPOINT:-web}` to the container port `${HPH_PORT:-9877}`.
The health check is `GET /api/healthz` (the dashboard is up and `hph` answers; it reads no data).
The link to the dashboard of dth is `http://dth.equitysi.local` here, the name dth has behind the same Traefik; without this file it is `http://localhost:9876`. `NEXT_PUBLIC_DTH_URL` names another address, for example when dth has another host name.

| variable | default |
|---|---|
| `HPH_TRAEFIK_HOST` | `hph.equitysi.local` (add `127.0.0.1 hph.equitysi.local` to `/etc/hosts` for a local Traefik) |
| `HPH_TRAEFIK_NETWORK` | `traefik-network` |
| `HPH_TRAEFIK_ENTRYPOINT` | `web` |
| `HPH_PORT` | `9877` |

No port of the computer is published here, so `HPH_HOST` changes nothing: whoever reaches Traefik reaches the dashboard.

Verify the rendered labels without starting anything:
```bash
docker compose -f docker-compose.yml -f compose.traefik.yaml config | grep -i traefik
HPH_TRAEFIK_HOST=hph.example.test docker compose -f docker-compose.yml -f compose.traefik.yaml config | grep Host
```
The dashboard has no login: keep it on a trusted network, or add an authentication middleware to the router.
