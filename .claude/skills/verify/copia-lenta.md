# A slow-disk copy of the demo database

For a check that depends on a cold cache or a slow disk: the web's boot, a page near the pages
role's 30 s, anything a `db.t4g.micro` may do differently from this Mac. Evicting 5434's cache does
not stand in for this. This Mac's disk reads `concesion` within the chat role's 10 s even cold, so
code that fails on a slow disk passes there.

The copy is a throwaway. 5434 keeps serving while it is made, and 5433 is not involved. What each
speed stands for, and the figures to compare with:
[`hechos-medidos.md`](../../../docs/superpowers/specs/hechos-medidos.md), *The web's boot reads on a
cold cache*.

## 1. Make the copy

About 2 minutes and 2.2 GB. It needs `boe-demo-db-1` up.

```bash
docker volume create boe_frio_pgdata
```

```bash
docker exec boe-demo-db-1 pg_basebackup -U boe -D - -Ft -X fetch --checkpoint=fast | docker run -i --rm -v boe_frio_pgdata:/var/lib/postgresql/data pgvector/pgvector:pg16 tar xf - -C /var/lib/postgresql/data
```

## 2. Start it at one speed

```bash
docker run -d --rm --name boe-frio --memory=1g --memory-swap=1g --cpus=2 --device-read-bps /dev/vda:125mb -v boe_frio_pgdata:/var/lib/postgresql/data -p 127.0.0.1:55434:5432 pgvector/pgvector:pg16
```

`125mb` is the gp3 volume's published speed and `11mb` stands for a `t4g.micro` that has spent its
burst. Done when this prints `0` and then an `rbps` of the speed in bytes:

```bash
docker exec boe-frio cat /sys/fs/cgroup/memory.swap.max /sys/fs/cgroup/io.max
```

`--memory=1g` alone leaves 1 GiB of swap. For another speed, `docker stop boe-frio` and run it again:
`--rm` removes the container and the volume stays.

## 3. Make the cache cold, before every run

```bash
docker restart boe-frio
```

Wait for `docker exec boe-frio pg_isready -q -U boe`, then:

```bash
docker exec boe-frio sh -c 'sync; cd "$PGDATA" && for f in base/*/*; do dd if="$f" iflag=nocache count=0 2>/dev/null; done; fincore -b -n -o RES base/*/* | awk "{s+=\$1} END {print s, \"bytes resident\"}"'
```

The restart clears the server's shared buffers and `dd` drops each file from the Docker VM's page
cache. Done when it prints `0 bytes resident`.

## 4. Run and time

The DSNs are 5434's with port 55434. For the web, add an entry to `launch.json` as the skill's *From
a worktree* says, with both DSNs on 55434. It takes port 8000, so check `lsof -nP -iTCP:8000
-sTCP:LISTEN` first, because other sessions use it too.

- Boot: `comando.inicio` to `web.listo` in `preview_logs`.
- Waiting for the port: `preview_start` can return before the web binds it, and a `curl` then gets
  `000`. Loop on `curl -s -o /dev/null --max-time 2 -I http://127.0.0.1:8000/`: `-I` answers 405
  without touching the database.
- Pages: `curl -s -o /dev/null -w '%{http_code} %{time_total}\n'`, one at a time, or `ms` in the
  `web.peticion` lines. The preview tab loads `/` by itself, so the first request overlaps it.

Note beside each figure how many runs it took and the `uptime` load during them. At 125 MiB/s the
same read moved with what else the machine was doing; at 11 MiB/s the disk decides and it barely
moved.

## 5. Clean up

Stop the preview with `preview_stop`, take the entry out of `launch.json`, then:

```bash
docker stop boe-frio
```

```bash
docker volume rm boe_frio_pgdata
```
