# Server hardening (Docker hosts)

How a server running this stack stays closed to the internet, and what to check on every deploy.

## Why

Docker publishes a port on every interface when `docker-compose.yml` says `"8080:8080"`, and it writes its own
iptables rules ahead of the host firewall, so ufw does not filter that port. A project generated from this template
ran that way and lost its site for more than a day: one remote host opened ~2000 TCP connections to the published
web port and left them idle. The server never times out a connection that sends nothing, so the workers hit the
default limit of 1024 open files, `accept()` failed and the proxy in front got empty replies, while `docker ps`
still showed every container as `Up`. Postgres was published the same way and was being password-brute-forced.

## Three layers

1. **Compose publishes ports on loopback only.** Postgres and Redis use `127.0.0.1:PORT:PORT`; web uses
   `${WEB_BIND_ADDRESS:-127.0.0.1}:8080:8080` and has a `nofile` ulimit of 65536. A reverse proxy on the host
   reaches web on `127.0.0.1:8080`; a tunnel or proxy container reaches it over the compose network.
2. **Host firewall.** `make harden-host` (`scripts/harden-host.sh`) installs ufw if needed, allows SSH, denies all
   other incoming traffic and enables the firewall. Open the proxy's ports with `ALLOW_PORTS="80 443"`. A tunnel
   such as Cloudflare Tunnel only makes outbound connections and needs no open port. The script is idempotent.
3. **Health checks.** web is probed on `http://localhost:8080/readyz`: a 503 (a critical check of the health app
   fails: database, schema, cache, task broker) or no answer is unhealthy, any other answer healthy. The Celery
   workers are probed by their process. Docker does not restart unhealthy containers, so the probes never interrupt
   requests; they make `docker ps` show a hung or broken server as `unhealthy` instead of `Up`. `make health` says
   which check fails and the next step.

`make harden-host` also warns when one of `PRIVATE_PORTS` (default `5432 6379 8080`) listens on a public interface,
prints container health and, with `PUBLIC_URL=https://...`, checks the site end to end.

## Deploy checklist (per server)

```sh
git pull --ff-only
make security-scan                                  # fresh CVE scan first; stop on a fixable CRITICAL/HIGH
make start-docker                                   # build, migrate, collectstatic, start
make harden-host PUBLIC_URL=https://<your-domain>   # add ALLOW_PORTS="80 443" for a reverse proxy on the host
docker ps                                           # every container (healthy)
```

Other variables: `SSH_PORT` (default 22) when SSH listens elsewhere; `PRIVATE_PORTS` when the project publishes
more container ports.

## Diagnosing file-descriptor exhaustion

```sh
docker top <project>-web-1 -o pid,cmd                      # find the server worker pids
ls /proc/<worker pid>/fd | wc -l                            # equal to the soft limit -> exhausted
nsenter -t <worker pid> -n ss -tan state established | wc -l
```

Save `docker logs <container>` before restarting a container; a restart discards its log.
