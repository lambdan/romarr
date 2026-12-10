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
