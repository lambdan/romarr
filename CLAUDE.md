# romArr

ROM manager inspired by Sonarr, Radarr, et al.

Github: github.com/lambdan/romarr
MIT License
Private repo to start. Maybe public later.

- Selfhosted and fully offline (no telemetry). No concern for http/security/yada yada. Meant to run locally in a Docker container. Maybe user accesses it through Tailscale.
- Maybe option for cover art (IGDB?), but its optional
- No user accounts. Password optional (defaults to none).
- Simple modern vue web UI using plain bootstrap as much as possible (or whatever framework is "the shit" nowadays)
- Supports hardlinks (eg if user want the same ROM in two different folders), like Arr
- Support for any game console that has a No-intro/Redump/whatever database (DAT files?)
    - Meaning we need to support ROMs that are 5 KB and ISO files that are several GB
- Does not endorse piracy. It is assumed user dumps the roms/discs themselves.
- Store data (not roms themselves) in postgres (docker compose)
    - Option to download backup, to make migration easy (just bring backup and point at new storage folder)
- Roms stored in folder on file system (support for multiple docker volume mounts, user sets where romset is stored (just like Sonarr lets you pick which library a TV show goes into to separate anime etc))
- Support for custom romsets (eg hacks)
- On disk roms should probably be stored compressed to save space, so we probably need a file table in the database
    - For disc games it would be useful to use CHD if possible
- Bitrot detection. Option to every n days go through files and check checksums still match.


# Web UI ramblings 

- Search is neccessary. Lots of files.
- Add romset (eg import a DAT or whatever format they're in)
- Overview screen. See consoles (romsets), if they're complete or not (progress bars?)
- Import screen. Drag rom(s) in, and it checks if it exists (checksum lookup in db), imports it if matches any existing romset (its "wanted"), or asks if it doesnt match anything (perhaps its a hack or translation etc). Roms can be compressed.
- Bulk import folder on file system
    - Useful if someone has a folder with years worth of roms and garbage, they can just volume mount it into the container and we go through it, and import it to our folder
    - Recursively scans the folder, going through archives, finding dupes
    - Imports any new "wanted" roms
    - Summary at the end with numbers. Option to delete dupes, delete everything (that was imported).
- Storage screen. See how many files, GB/TB, etc.
- Download button. Entire romset or single file, or multiple (checkboxes). 
    - When downloading a romset, have option to decide structure (eg all in one folder, zipped or not, 7z or not, alphabetically, alphabetically and zipped, 1game1rom (1g1r), max 250 files in one folder, Analogue Pocket openFPGA structure, etc.)
        - (Would be really useful for phones etc where you might have limited storage, or if you're using an older Everdrive (file count limit in folder))
    - Option to choose file naming convention: No-Intro (eg `Super Mario Bros. (World).nes`) or GoodSet/GoodTools (eg `Super Mario Bros. (W) [!].nes`)

# Considerations

- Unsure if we can programatically get Nointro/redump DATs, or if user has to supply them

# Resources to take inspiration/help from

- pupdate (Analogue Pocket organization) - https://github.com/mattpannella/pupdate
- 1g1r organizers https://github.com/topics/1g1r

# Decisions

- Stack: Python (FastAPI) backend + background worker (jobs queued in Postgres), Vue 3 + Bootstrap 5 frontend, served from one app container. Postgres in docker compose.
- Files on disk must be human-accessible even when romArr is not running: readable folder/file names (eg `<library>/<romset>/<Game Name>.zip`), no opaque hash-named blobs.
- Compression is optional, configurable per romset (eg zip for carts, CHD for discs, or raw/uncompressed).
- One library per romset (like Sonarr: a series lives in one root folder).
- The same ROM can appear in multiple romsets. The romset folders are the source of truth; shared files are hardlinked between romset folders when they are on the same volume, otherwise copied (same as Sonarr). The DB file table tracks each placement and which physical file (inode) it shares.
    - A hardlink requires identical bytes, so a ROM stored zipped in one romset and raw in another is two separate files.
- DAT updates: match old -> new entries by checksum, rename files on disk to new names (show a preview first, like Sonarr's rename preview). Games removed from the DAT are kept and flagged "no longer in DAT". Old DAT versions are kept in the DB as history (cheap; no duplicate files on disk).
- Headers (NES, FDS, Atari 7800, Lynx…): files are stored on disk as dumped, header included, so they stay usable without romArr. Store both checksums (with and without header) and match on either. Header detection follows clrmamepro's header skipper rules.
- Discs: one stored item per DAT game. Redump lists each disc of a multi-disc game as its own game, so each disc is its own file (eg `Final Fantasy VII (USA) (Disc 1).chd`), flat in the romset folder. Discs are grouped by title for 1G1R and export, where an `.m3u` playlist is generated.
    - PBP (PS1 eboots) can't be matched against Redump (repacked/compressed, often not reproducible), so they go to Unmatched. Conversion maybe later.
- MAME/arcade is out of scope for v1 (merged/split/non-merged sets are a project of their own).
- Zips are TorrentZip-style (fixed timestamps, file order and compression) so the same ROM always gives byte-identical zips: needed for dedupe and hardlinks.
- CHD: record Redump track checksums at import; bitrot check uses the stored file hash + `chdman verify`.
- Container supports `PUID`/`PGID` (linuxserver.io style) so files on disk aren't owned by root.
- Library scan adopts files placed in romset folders by hand (identify by checksum, rename, track), like Sonarr's library import.
- Import folder: a mounted `/import` volume that is processed automatically (wait until a file's size is stable before touching it). Option per import folder for what happens to imported files afterwards: delete, move to a processed folder, or leave.
- Unmatched files (no checksum match in any romset) go to an Unmatched queue in the UI. User can assign to a custom romset (a custom romset is effectively a user-maintained DAT), ignore, or delete. Suggest likely matches by name (eg "looks like a patched Mother 3 (Japan)").
- Browser uploads are fine without chunking (runs locally), but the UI points to the import folder / bulk scan for big files.
- File names are always sanitized (safe on exFAT/Windows, length limits). Mostly a no-op for No-Intro/Redump names, but custom sets need it.
- BIOS: tracked as "system files", separate from games (excluded from 1G1R, can always be included in exports). Sources: BIOS entries in No-Intro/Redump DATs, Redump BIOS DATs, and libretro's `System.dat` (libretro-database), which also gives the file names RetroArch expects -> export preset "RetroArch system folder".
- REST API with an API key (like the Arr apps).
- Tests use made-up files and made-up DATs. Never commit real ROMs.
