# Movies: apply CPU and memory limits (Board card "Movies: add CPU and memory limits to compose.yaml")

compose.yaml now has `cpus: 1.0` and `mem_limit: 512m` (2026-12-10, Autopilot). Not live until the container is
recreated; the Autopilot L2 guard would not let the run queue this command, so run it from core7x Commands or a shell:

    cd /docker/movies && docker compose up -d movies && sleep 60 && docker inspect movies --format 'cpus={{.HostConfig.NanoCpus}} mem={{.HostConfig.Memory}} health={{.State.Health.Status}}' && docker stats --no-stream movies

What to see: `cpus=1000000000 mem=536870912 health=healthy`, and MEM USAGE well under 512MiB. After the next weekly
IMDb refresh, `docker inspect movies --format '{{.State.OOMKilled}}'` should still be `false`.

Undo: delete the `cpus:`/`mem_limit:` lines (and the 2 comment lines above them) from compose.yaml, then
`cd /docker/movies && docker compose up -d movies`. Delete this file once applied.
