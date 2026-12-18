# romArr

A self-hosted ROM manager in the spirit of Sonarr and Radarr: import your own dumps, match
them against No-Intro/Redump DATs, store them compressed and verified, and export them in
whatever layout your device wants. Runs fully offline in Docker.

romArr does not download ROMs. It assumes you dump your own cartridges and discs.

**Status:** early development. Working: DAT import (No-Intro, Redump, daily packs), importing
ROMs by upload, import folder or bulk scan (TorrentZip, CHD, hardlinks, recycle bin), library
scans, collections, 1G1R and exports (browser zip or folder; Analogue Pocket and RetroArch
layouts), sync profiles for SD cards and devices, patches (IPS/BPS/UPS/xdelta), cover art,
bitrot checks, DAT-update renames, repacks, backups, and an optional password with an API key.
Design notes, decisions and milestones are in [`CLAUDE.md`](CLAUDE.md).

## Disclaimer

- **Back up your files.** romArr moves, renames, compresses and deletes files. It is careful
  (verified copies, a recycle bin), but it is early software provided as is, without warranty.
  The authors are not responsible for lost or damaged files.
- **Get your ROMs legally.** romArr only manages files you already have. How you obtain them is
  your responsibility; the authors do not endorse piracy and are not responsible for how the
  software is used.

## Running it

Two ways:

- **Published image:** copy [`compose.example.yaml`](compose.example.yaml) to an empty folder
  as `compose.yaml` and follow the comments at its top. It uses `ghcr.io/lambdan/romarr:latest`
  (amd64 + arm64), published by CI on every merge to main.
- **From source:** clone this repo and use its `compose.yaml`, which builds the image:

  ```sh
  mkdir -p data/config data/roms data/import data/export   # or Docker makes them owned by root
  docker compose up -d --build
  ```

Then open http://localhost:6464.

### First steps

1. **Add DATs** (Add romset). No-Intro: download DATs from DAT-o-MATIC (single DATs or the daily
   pack zip) and upload them. Redump: download the DAT for each system from redump.org. Each
   DAT becomes a romset; uploading a newer DAT of the same name updates it.
2. **Import ROMs.** Drop files (zips, 7z, rar, CHDs, bin/cue…) in the `import` folder and they
   are matched and imported within a minute. Or upload them on the Import page, or mount an old
   collection and run a bulk scan (it leaves the source alone and can clean up afterwards).
3. **Look around.** The Overview shows how complete each romset is. Files that match nothing
   wait in Unmatched. Activity shows what ran.
4. **Export** a romset or collection: a zip in the browser, or a folder (eg for the Analogue
   Pocket or RetroArch) in `/export`.
5. **Sync** an SD card or device: make a sync profile, then sync from Chrome/Edge or with the
   small `romarr-sync.py` script (Sync page). It only replaces or deletes files it wrote itself
   and that are unchanged, so saves are safe.
6. **Optional, under Settings:** a password (the API key for scripts is under Security), and
   cover art from libretro-thumbnails (needs internet, off by default).

### GameCube and Wii (RVZ)

romArr stores GameCube/Wii discs as RVZ with `dolphin-tool`, which the image includes (Debian
only packages it with the whole Dolphin emulator, so the image is about 650 MB bigger for it).
Discs imported as `.iso` before can be repacked from the romset page.

| Variable | Default | |
|---|---|---|
| `PUID` / `PGID` | `1000` | User and group that own the files romArr writes |
| `UMASK` | `022` | |
| `TZ` | UTC | Time zone for log times |
| `ROMARR_DATABASE_URL` | | Postgres connection (set in the compose file) |

Folders: `/config` (logs, database backups, DATs), `/roms` (added as a library on first
start), `/import` (checked every minute), `/export` (exports to folders). Mount as many library
folders as you like (eg `/roms`, `/discs`) and add them under Settings. Hardlinks only work
within one volume; romArr tests each library and copies where they don't work.

Background work is gentle on disks: the bitrot check reads a small random batch of files every
few minutes, and the database is backed up once a day to `/config/backups`.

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

[MIT](LICENSE)
