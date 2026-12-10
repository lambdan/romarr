# romArr

A self-hosted ROM manager in the spirit of Sonarr and Radarr: import your own dumps, match
them against No-Intro/Redump DATs, store them compressed and verified, and export them in
whatever layout your device wants. Runs fully offline in Docker.

romArr does not download ROMs. It assumes you dump your own cartridges and discs.

**Status:** early development. The app skeleton (settings, libraries, background jobs) works;
DAT import and ROM matching are next. See `CLAUDE.md` for the design and milestones.

## Running it

```sh
mkdir -p data/config data/roms data/import   # create these yourself, or Docker makes them owned by root
docker compose up -d
```

Then open http://localhost:6464 and add `/roms` as a library under Settings.

| Variable | Default | |
|---|---|---|
| `PUID` / `PGID` | `1000` | User and group that own the files romArr writes |
| `UMASK` | `022` | |
| `ROMARR_DATABASE_URL` | | Postgres connection (set in `compose.yaml`) |

Mount as many library folders as you like (eg `/roms`, `/mnt/nas/discs`). Hardlinks only work
between folders on the same volume; romArr tests each library and copies where they don't.

## Development

```sh
docker compose -f compose.dev.yaml up -d          # Postgres on localhost:5432

cd backend
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
ROMARR_CONFIG_DIR=../data/dev-config .venv/bin/romarr run   # API + worker on :6464
.venv/bin/pytest                                   # uses a romarr_test database
.venv/bin/ruff check . && .venv/bin/ruff format .

cd frontend
npm install
npm run dev                                        # http://localhost:5173, proxies /api to :6464
```

New database migration: `cd backend && .venv/bin/alembic revision --autogenerate -m "…"`, then
review the generated file in `romarr/migrations/versions/`.

## License

MIT
