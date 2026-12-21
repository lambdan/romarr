# romArr

ROM manager inspired by Sonarr, Radarr, et al.

Github: github.com/lambdan/romarr
MIT License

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
    - Answer: Redump publishes DATs at fixed URLs (automatic updates possible). No-Intro is a manual download from DAT-o-MATIC, so the user uploads those (single DATs or the daily pack zip).

# Resources to take inspiration/help from

- pupdate (Analogue Pocket organization) - https://github.com/mattpannella/pupdate
- 1g1r organizers https://github.com/topics/1g1r
- igir - https://github.com/emmercm/igir (very close to what we do: DAT matching, 1G1R, headers, TorrentZip, patches, Pocket layout). GPL-3.0: learn from its behavior, never copy its code into this MIT project.
- Retool (1G1R, clone lists, incl. for Redump) - https://github.com/unexpectedpanda/retool
- RomVault, clrmamepro, SabreTools (DAT tooling / ROM managers)
- libretro-database (DATs, `System.dat` for BIOS) and libretro-thumbnails (box art named by No-Intro names)

# Decisions

## Scope

- romArr manages files and metadata only. Out of scope: downloading ROMs (no indexers or download clients), emulators, save files, MAME/FBNeo arcade sets (merged/split/non-merged sets are a project of their own).
- The Docker image never contains ROMs or DATs.

## Stack & deployment

- Python (FastAPI) backend + background worker (jobs queued in Postgres), Vue 3 + Bootstrap 5 frontend, served from one app container. Postgres in docker compose. DB migrations run automatically on start.
- The image ships the external tools: `chdman` (mame-tools), 7-Zip (`7zz`, also reads rar), `xdelta3` (patches), and `dolphin-tool` (RVZ, see Files on disk). Aim for amd64 + arm64 (Raspberry Pi, ARM NAS, Apple Silicon); if a tool only exists for amd64, that feature may be amd64-only.
- `PUID`/`PGID` (linuxserver.io style) so files on disk aren't owned by root.
- `/config` volume for logs, automatic backups, raw DAT files and cover art cache.
- REST API with an API key (like the Arr apps). Password optional (defaults to none).
    - Implemented in M6: the API key is generated on first start and always accepted (`X-Api-Key` header or `apikey` query). With no password everything is open; with one, `/api` needs a login cookie (signed, 30 days) or the key. `/api/auth/*` and `/api/system/status` stay open. Changing the password logs out other browsers. Forgot it: `romarr reset-password` in the container. Password hash (scrypt) and key live in the settings table, so backups carry them.

## Data model

- **System** (eg "Game Boy Advance") sits above romsets. It groups related DATs (No-Intro has several per console, eg GBA, GBA (e-Reader), GBA (Multiboot)) and maps to export identifiers (Analogue Pocket platform id, RetroArch folder name, BIOS files). The system is stored per game, with the romset's system as the default, so a custom romset can span systems.
- **Romset** = one DAT, or a custom user-maintained DAT (hacks, translations, homebrew). One library per romset (like Sonarr: a series lives in one root folder).
- **Game** = one DAT entry, made of one or more files (eg cue + bins). A game is owned only when all its files are present; partially owned games are shown as such. One checksum may match several games (they share the file via hardlinks). DAT `baddump` entries are matchable but flagged; `nodump` entries (no checksum) can never be owned and don't count toward progress.
- **Wanted** (the Arr apps call it "monitored"; we say "wanted"): every game in a romset is wanted by default. The user can un-want games (eg search "FIFA", select all, un-want). Progress bar = owned / wanted.
- **Collection** = a user-defined selection of games from any romsets and systems (eg "every Final Fantasy, NES to PS5", "Pocket favourites"). Owns no files, only references games; nothing on disk changes. Hand-picked or rule-based; 1G1R is a rule (see DATs & 1G1R). Downloads, exports and sync work on romsets or collections.
- File paths are stored relative to their library root, so moving a library or restoring on a new host only changes the root path.
- Old DAT versions are kept in the DB as history (cheap; no duplicate files on disk).

## Files on disk

- Human-accessible even when romArr isn't running: `<library>/<romset>/<Game Name>.<ext>`, flat per romset, named as in the DAT. No hash-named blobs, no hidden shared store.
- File names are always sanitized: safe on exFAT/Windows, length limits, and names that differ only by case are disambiguated (exFAT/SMB are case-insensitive). Mostly a no-op for No-Intro/Redump names, but custom sets need it.
- Storage format is chosen per romset, with defaults per system:
    - Carts: TorrentZip or raw. TorrentZip-style zips (fixed timestamps, file order, compression) make the same ROM always give a byte-identical zip: needed for dedupe and hardlinks.
    - CDs: CHD (`chdman createcd`). PS2 DVDs: CHD (`createdvd`).
        - `createdvd` runs with `-c lzma,zlib,huff`: chdman 0.276's flac codec grows its memory with the input (~2.5x the image; 4.5 GB PS2 ISOs got chdman OOM-killed at 10+ GB). Same CHD size without it. CDs keep the default codecs: `cdfl` grows too but stays under ~700 MB for a full CD and shrinks audio tracks.
    - GameCube/Wii: RVZ (lossless, via `dolphin-tool`).
        - Implemented in M6: RVZ is used only when `dolphin-tool` is found (else GameCube/Wii stay raw, and `.rvz` files go to Unmatched). Since Dec 2026 the image always includes it: Debian trixie packages it (in `/usr/games`) only inside the full `dolphin-emu`, for amd64 and arm64; the user doesn't mind the ~650 MB. Settings: block size 128 KiB, zstd level 5 (Dolphin's suggestion); conversion is deterministic, so hardlink dedupe works. Placement is verified with `dolphin-tool verify -a sha1` (the SHA-1 of the disc, read straight from the RVZ, no temp space). Imported `.rvz` files are kept as they are; `.gcz`/`.wia` are converted. Uncompressed exports convert back to `.iso`. CI's Ubuntu has no `dolphin-tool`, so the RVZ tests skip in the backend job; the image job runs the whole suite inside the amd64 image on pull requests.
    - Very large discs (PS3, Xbox 360, Wii U): raw `.iso`, chosen per system (not by a size threshold). No store-only zip around a single file: it saves nothing, emulators can't read it, and it rules out instant hardlink exports.
    - Games made of several files: TorrentZip and CHD already hold them as one file. With raw storage (eg bin/cue kept as-is), a multi-file game gets its own folder, `<romset>/<Game Name>/`, so it's still one item and still playable. Single-file games stay flat in the romset folder.
    - Changing a romset's format runs a background repack job.
- Headers (NES, FDS, Atari 7800, Lynx…): files are stored as dumped, header included, so they stay usable without romArr. Store checksums both with and without the header and match on either. Header detection follows clrmamepro's header skipper rules.
- Discs: one stored item per DAT game. Redump lists each disc of a multi-disc game as its own game, so each disc is its own file (eg `Final Fantasy VII (USA) (Disc 1).chd`), flat in the romset folder. Discs are grouped by title for 1G1R and export, where an `.m3u` playlist is generated.
    - CHD: record Redump track checksums at import. Store the original `.cue`/`.gdi` text in the DB, because a cue regenerated from a CHD usually differs and Redump checksums the cue too; this lets bin/cue exports match Redump exactly. Check early (M2) that `chdman` can recreate split per-track bins.
    - PBP (PS1 eboots) can't be matched against Redump (repacked/compressed, often not reproducible), so they go to Unmatched. Conversion maybe later.
- Same ROM in several romsets: try a hardlink, fall back to a copy if that fails (different volume, or a filesystem like mergerfs/SMB that doesn't support it). Transparent to the user, like Sonarr. The DB tracks each placement and which physical file (inode) it shares. A hardlink requires identical bytes, so a ROM stored zipped in one romset and raw in another is two separate files.
- Safe file operations: write to a temp folder on the same volume, verify the result (including decompressing zip/CHD), then rename into place atomically. Never delete a source before its copy is verified. File operations are journaled in the DB, so an interrupted operation is resumed or rolled back on start.
- Deletes go to a recycle bin (per volume, emptied after N days), like Sonarr.
- Check free space before imports, repacks and exports.
- Moving a romset to another library (romset page, like Sonarr's root folder change with "Move files"): `library.move_romset`. With move, each file goes to the same relative path in the new library via `place(link_from=...)`: hardlinked to an identical file already there, else linked (same filesystem) or copied and checked against its SHA-1, then the original is deleted. Holds the import lock. The romset switches library only after every file moved, so a failed move is finished by running it again (files already there are skipped). Without move, rows are repointed and a library scan of the romset checks them. Refused when another romset in the target library uses the same folder name. Library scans only look at a romset's files in its own library, so a half-done move is never forgotten.
- Library scan adopts files placed in romset folders by hand (identify by checksum, rename, track), like Sonarr's library import.

## Import & matching

- Implemented in M2 (details decided while building):
    - Storage format "auto" per romset: CHD for games with a `.cue`/`.gdi` and for PS2 `.iso`; RVZ for GameCube/Wii (raw without `dolphin-tool`); raw for PS3, Xbox 360, Wii U; TorrentZip otherwise. TorrentZip falls back to raw near 4 GiB (no ZIP64 yet). Changing a romset's format applies to new imports; repacking existing games is M5.
    - A partially owned multi-file game is stored raw in `<romset>/<Game>/` until its last file arrives. Then it is packed into the romset's format and the partial files go to the recycle bin.
    - A CHD built from bin/cue keeps the original cue text in the DB. An imported CHD whose tracks match is kept as it is; a CHD counts as having the game's `.cue`/`.gdi`.
    - Imports run one at a time (a per-process lock), so two jobs never place the same game.
    - Unmatched files from uploads and archives move to `/config/unmatched`. Loose files in an import folder stay where they are and are only referenced.
    - Import folders default to `/import`, leaving files in place. A file is skipped once it has a history row with the same path, size and mtime.
    - Scheduled checks that find nothing delete their own job row, so Activity isn't flooded.
- Implemented in M3:
    - Imports go one file at a time (`Importer._run`): read, hash, match, place, record, then the next file, so a restart doesn't redo finished files. A game still missing files waits while files from the same folder are still to come in the batch (cue + bins), then is placed (partly if need be). Repacks (`replace`) wait for the whole batch, since their files (eg the saved cue) come from other folders. Batches (500 files / 8 GB) keep temp space bounded and keep folders together.
    - Per import folder: `after` (imported files: leave/move/delete) and `unmatched` (files in which nothing matches a game, archive members included: leave = listed in Unmatched / move, default `<folder>/unmatched` / delete). Files that failed or couldn't be read always stay. The imported/unmatched move folders are never scanned.
    - Import folders pre-match archive members by CRC32 + size from the listing and only extract matching ones. Headered extensions and nested archives/CHDs are always extracted. Loose files that match nothing go to the Unmatched queue (left in place); archive members that match nothing are not copied out, only remembered (see `seen_files`).
    - Bulk scan was removed (Dec 2026, #42): a big old collection is copied or mounted into an import folder instead. The user found one way to import more explicit. Old `bulk_scan`/`bulk_rematch` history rows and job rows may still exist.
    - Library scan (per romset, per library, and every 12 h) forgets files deleted by hand and adopts untracked files in romset folders. Adoption hardlinks the source into place instead of copying it, and leftovers (duplicates, originals of repacked files) go to the recycle bin. Files changed in the last 60 s are left for the next scan.
    - Stats: lifetime counters live in a `stats` table. Library storage counts hardlinked files once (by device + inode).

- From real use:
    - DAT file names may contain folders (Wii U and other digital sets: `Title [ID]\\content\\app\\x.pem`, often the same name in several folders). Raw multi-file games keep those folders inside `<romset>/<Game>/` (`naming.rom_path`), and exports keep them too; only single-file games use the bare file name.
    - Import folders remember what matched nothing (`seen_files`: path + size/mtime, and SHA-1/MD5/CRC32 per checksum variant; skipped archive members only have CRC32 + size from the listing). After every DAT import, `import.rematch_seen` looks those up against the roms, checks each file is unchanged on disk, and imports just those with their import folder's "after" setting (history source `rematch`; `bulk_rematch` in old rows). Gone or changed files are forgotten; a rescan replaces a file's rows. Not remembered: files that went to the Unmatched queue (it has its own re-check) and filler. Left out of backups.
    - Device and inode numbers are stored wrapped into signed 64-bit (`files.ops.file_id`): a real server (mergerfs/ZFS-style filesystem) reported inodes above 2^63, which Postgres' BIGINT can't hold. They're only compared, so wrapping is safe. Placements that failed on this are journaled and finished by the startup recovery.
    - Files whose import failed are remembered too, so the next re-check (after a DAT import, or "Check import folders' unmatched files again" on the Activity page) tries them again. Failure messages show the database's own error, not SQLAlchemy's full statement.
    - Cues of renamed games (`romarr.importing.cues`): an older dump's cue names the old bin names, so its checksum misses the DAT's even though the bins match (many CD-i games). When a cue doesn't match the game its referenced bins belong to, the DAT's bin names are written into it (and CRLF tried); it's used only if it then matches that game's cue exactly. Cue/gdi archive members are always extracted. "Check import folders' unmatched files again" re-reads sources whose cue matched nothing next to a game still partial. A Redump cue pack fixes the same thing.
    - Cue store (`sheet_store`, `romarr.importing.sheets`): a cue/gdi that arrives without any other file of its game starts no partial game (a Redump cue pack has one per game; PS1 showed 3,659 partial games against 1,490 owned). It's kept by checksum, history result `sheet`, and used when the game's bins are placed. "Get cue sheets" on a Redump romset (`romset.fetch_cues`, user-started, needs internet) downloads `redump.info/cues/<code>` (code from the downloads page by system name, punctuation ignored; the zip's own name must start with `<romset> - Cuesheets`), keeps the sheets in the DAT, and completes partial games that only missed theirs. Library scans move cue-only partial games (from earlier imports) into the store. Included in backups.
    - Tracks shared between regions (an identical audio track, eg Castlevania SotN Track 2 in USA/Europe/Asia) don't start a partial game when every file that matched it also matched a game that more of the batch's files matched. Library scans recycle partial games made only of raw non-cue files that an owned game of the romset also has (left by imports before this rule).
    - Placeholders and blank filler never start a partial game: files under 64 bytes (`.keep`, empty files) and files up to 1 MiB of only 00 or FF bytes matched tiny files of Wii U and Xbox 360 dumps (`ca-bundle.pem`, `DMI.bin`) in real use. Cue/gdi sheets always count, and the filler is still imported once a real file of the game comes along. Library scans recycle partial games made only of such files (left by imports before this rule).

- Hash CRC32, MD5, SHA-1 and SHA-256 in one read pass. Cache checksums by (path, size, mtime) so rescans don't hash everything again.
- Match on SHA-1, then MD5, then CRC32 + size (some DATs only have CRC).
- Archives are read with `7zz` (zip, 7z, rar). Pre-match using the CRC32 + size in archive listings before extracting anything. Limit nesting depth, never follow symlinks out of the scanned folder, reject entries with `..` paths. A source archive is only deleted if every file in it was imported or is already owned.
- Importing a CHD means extracting it to temp to check its track checksums against Redump.
- Import folder: a mounted `/import` volume that is processed automatically (wait until a file's size is stable before touching it). Option per import folder for what happens to imported files afterwards: delete, move to a processed folder, or leave.
- Unmatched files (no checksum match in any romset) go to an Unmatched queue in the UI. User can assign to a custom romset, ignore, or delete. Suggest likely matches by name (eg "looks like a patched Mother 3 (Japan)").
    - From real use (thousands of files from one import): the page filters by search, source, file type and folder (a folder list with counts; a folder includes its subfolders), and bulk actions (ignore, un-ignore, forget = drop from the list and leave the file, delete) work on the selection or on everything the filter matches. Junk (`pipeline.is_junk`: text, images, checksum files, `Thumbs.db`…) is never queued. Library scans don't queue either: their next scan checks loose files again, cheaply through the checksum cache.
- Browser uploads are fine without chunking (runs locally), but the UI points to the import folder for big files.
- Patches: import `.ips`/`.bps`/`.ups`/`.xdelta` and apply them ourselves to the base ROM (BPS records the base CRC, so romArr can say "you're missing the base ROM"). The result goes into a custom romset with the base game and patch recorded; the patch file is kept so it can be re-applied.
    - Implemented in M6: Patches page. IPS, BPS and UPS are applied in Python (written from the format descriptions); xdelta via `xdelta3` (in the image). Patches are stored in `/config/patches/<sha1>/` with their source/target CRC32 (BPS/UPS), which suggests the base game. BPS/UPS refuse a wrong base; if the patch was made for the headerless ROM, it's applied to that and the header is put back. Single-file games only (no disc patching yet). The result becomes a game in a chosen custom romset (default name `<Base> [<patch name>]`) and is imported like any file; the patch row records base and result games.

## DATs & 1G1R

- Formats: Logiqx XML, clrmamepro text, and the No-Intro daily pack (a zip of all DATs). An uploaded DAT is recognized as an update of an existing romset by its header name.
- DAT updates: match old -> new entries by checksum, rename files on disk to the new names (show a preview first, like Sonarr's rename preview). Games removed from the DAT are kept and flagged "no longer in DAT".
- 1G1R: DATs group the same game into a parent + clones (regions, revisions). 1G1R keeps one per group by the user's region/language priority, prefers the latest revision, and skips betas/protos/demos. Group info comes from No-Intro "P/C XML" DATs; Redump DATs have none, so use Retool-style clone lists, falling back to grouping by title with tags stripped. Needs a parser for the No-Intro naming convention (regions, languages, Rev, Beta, Proto, Demo, Unl, …), which filters and GoodSet naming also use.
- BIOS: tracked as "system files", separate from games (excluded from 1G1R, can always be included in exports). Sources: BIOS entries in No-Intro/Redump DATs, Redump BIOS DATs, and libretro's `System.dat` (libretro-database), which also gives the file names RetroArch expects -> export preset "RetroArch system folder".

## Exports & sync

- Implemented in M4:
    - 1G1R groups by parent/clone from the DAT, else by title with tags stripped (Retool clone lists not yet). Rank: owned first (exports), then the region/language priority from Settings, no Alt, latest revision. Betas/protos/demos and BIOS are skipped unless asked; all discs of the chosen version are kept.
    - Collections are hand-picked or rule-based (romsets, systems, name contains, 1G1R, wanted only, owned/missing). Rules are evaluated live, never stored as game lists.
    - GoodSet naming is an approximation from the No-Intro name (region codes, `(V1.1)` for Rev, `[!]` for verified releases); it is not a GoodTools database.
    - Exports: only owned games. Formats: as stored, uncompressed (zips unpacked, CHDs back to the original bin/cue using the stored cue text), zip (TorrentZip) or 7z per game. Layouts: flat, A–Z, max N per folder (discs of one game stay together). A folder per system when the export spans several. Multi-disc games get an `.m3u`.
    - Browser download is a streamed, stored (no compression) ZIP64 with an exact Content-Length; it can't build archives or extract CHDs, so those games are kept as stored there. The spec travels as base64url JSON in the URL so it's a plain link.
    - Export to folder is a job: staged in `<dest>/.romarr-export-tmp`, renamed into place, unchanged files skipped, library files hardlinked when possible. Destinations inside `/config` or a romset folder are refused. Compose mounts `/export`.
    - Presets: Analogue Pocket (`Assets/<platform>/common/`, uncompressed, systems without a core skipped) and RetroArch (`roms/<system>/`, BIOS into `system/` from a romset imported from libretro's `System.dat`, whose game names are system names).

- Browser download: streamed zip with ZIP64. Already-compressed files are stored in it without recompressing, so the size is known up front (progress bar, resumable). 7z exports need temp space.
- Export to folder (a mounted `/export` volume) for big sets. Raw formats can be exported as hardlinks (instant).
- Layout presets and naming conventions: see Web UI ramblings.
- Sync profiles (later): keep an SD card or device folder in sync with a romset/collection + preset. romArr writes a manifest (eg `.romarr/manifest.json`) on the target and only ever touches files listed in it whose checksum still matches what it wrote, so saves and other files are never overwritten or deleted. Two clients:
    - In the browser via the File System Access API (Chrome/Edge; needs localhost or HTTPS, eg `tailscale serve`).
    - A small CLI that talks to the REST API, for other browsers and for running on the device itself (MiSTer, Linux handhelds, Steam Deck).
    - Implemented in M6: a sync profile is a saved export (source + options; formats as stored or uncompressed, since zip/7z built on the fly have no known checksum; CHDs stay CHD). `GET /api/sync/{id}/plan` lists every file with size and SHA-1; `/file?path=` streams one. The manifest records size, SHA-1 and mtime per file; "still as romArr wrote it" = same size and (mtime within 2 s, FAT, or same SHA-1). A file at a planned path that isn't ours is adopted if identical, else skipped and reported. Files leaving the plan are deleted only if untouched; changed ones are dropped from the manifest and kept. A folder belongs to one profile. The CLI is `romarr/sync_client.py` (stdlib only, served at `/api/sync/client/romarr-sync.py`); the browser client (`frontend/src/syncBrowser.ts`) follows the same rules and only hashes files up to 256 MB (Web Crypto can't stream).

## Integrity & backups

- Implemented in M5:
    - Bitrot check: every N minutes (default 5), random files not checked in X days (default 90) are re-read, up to 100 files or 1 GiB per run (at least one file, however big): a steady trickle, not bursts or a daily scan. Healthy checks leave no job row. "Check files" on a romset checks all of it now. Newly placed files count as verified. A damaged file goes to the recycle bin and the game becomes missing (so a good copy can be imported); it shows in the import history as source "verify".
    - Library scans refuse to forget files when a romset folder is missing (unmounted volume, wrong path after a restore).
    - DAT updates never rename files by themselves: the romset page shows a rename preview and a "Rename files" button. Plain renames are hardlink + unlink (or a rename for case-only changes); TorrentZips whose member names changed are rebuilt.
    - Changing a romset's storage format shows "Repack N games". Renames and repacks reuse the import pipeline in a replace mode: the game's own files are the input, the new files are placed and verified, then the old ones go to the recycle bin. CHD -> raw restores the original cue text. Repacks don't appear in the import history.
    - Backups are a zip of JSON lines per table (not pg_dump, so independent of the Postgres version; older backups restore into newer schemas by column name). Jobs, the checksum cache and the file-op journal are left out. Daily, keep the last 7. Restore replaces everything, asks for each library's folder, then queues a library scan of every library.

- Bitrot check: a small random batch of due files every few minutes (see Implemented in M5); each file records when it was last checked. Uses the stored file's hash; CHDs also get `chdman verify`.
- Automatic scheduled DB backups to `/config/backups` (keep last N), plus manual download. Restore remaps library root paths, then runs a verify scan.

## UI

- Activity page: running and queued jobs (cancel), history of what was imported when and from where, downloadable logs. Jobs have concurrency limits and priorities (user-initiated before scheduled) and resume after a restart.
- Stats page: lifetime numbers (files processed, bytes read, duplicates avoided, space saved by compression, hardlinks and cleanups).
- Cover art (optional, needs internet): libretro-thumbnails, whose images are named by No-Intro names, so matches are exact and no API key is needed. Fetch on demand from thumbnails.libretro.com, or import a downloaded system repo for offline use.
    - Implemented in M6: off by default. Fetched on demand from the libretro-thumbnails GitHub repos (`raw.githubusercontent.com/libretro-thumbnails/<System_with_underscores>/master/Named_Boxarts/…`; thumbnails.libretro.com had an empty index when tested), following git symlinks (clones, discs). Lookup order: the game, its parent, the title without "(Disc n)". Cached in `/config/covers`; misses remembered for 30 days. A local copy of the repos (setting: folder) is checked first and needs no internet. Shown on the game page.

- Native `confirm()`/`prompt()` are not used: mobile browsers may suppress them (then the button seems dead). Use `ask()`/`askText()` from `frontend/src/dialog.ts` (rendered by `DialogHost.vue`).
- Desktop first. Nobody manages a ROM library from a phone; don't spend effort on phone layouts. The one phone flow that matters: search a game, open it, Download (single game, `GET /api/games/{id}/download`: one file as the ROM itself, several as a zip). CHD/RVZ discs download as stored. "Download ISO" / "Download BIN/CUE" on the game page runs a `download.prepare` job (unpacking a big disc took ~5 min on the user's server, so the page shows a progress bar from chdman's own "% complete" output, via `chd.progress_hook`) into `/config/downloads/<job id>/`, then offers `GET /api/games/{id}/prepared/{job_id}` (resumable). Prepared files are removed an hour after they're ready. `?uncompressed=1` on the plain download still unpacks inline, for scripts.
- Overview: cards or a sortable list (remembered per browser), filter, multiselect delete in the list. Deleting a romset only forgets it; files stay on disk.
- Optional tools (`tools.OPTIONAL`, eg `dolphin-tool`) are not warned about when missing.

## Testing

- Tests use made-up files and made-up DATs. Never commit real ROMs or DATs.

# Development

Commands are in README.md. Layout:

- `backend/romarr/`: FastAPI app (`main.py`, `api/`), SQLAlchemy models (`models.py`), Alembic migrations (`migrations/versions/`, run automatically on start), background worker (`worker.py`) and job kinds (`jobs/`, register with `@job_kind`). `romarr run` starts the web server and the worker in one process.
- `frontend/`: Vue 3 + Vite + Bootstrap 5 (dark theme in `src/style.css`), views in `src/views/`.
- `Dockerfile`, `compose.yaml` (app + Postgres), `compose.dev.yaml` (Postgres only, for dev and tests), `docker/entrypoint.sh` (PUID/PGID/UMASK).

Notes:

- Tests need Postgres from `compose.dev.yaml`; they recreate a `romarr_test` database each run.
- Jobs report progress with `await ctx.progress(...)`, which is also where cancellation is noticed. Jobs interrupted by a restart are requeued, so job handlers must be safe to run again.
- Debian's `7zip` package installs 7-Zip as `7z` (upstream name `7zz`); `romarr.tools` accepts either.
- The Dockerfile needs BuildKit (`FROM --platform=$BUILDPLATFORM`), the default `docker build` here and in CI. CI builds amd64 + arm64 with buildx; the frontend stage runs natively because `npm ci` hung for hours under QEMU on arm64. The image job has a 60 min timeout. Docker layers are cached in the GitHub Actions cache (`type=gha`), so a code-only change only rebuilds the last layers; an uncached run takes ~8–12 min, mostly arm64 apt installs under QEMU.
- Docker creates missing bind-mount folders as root; create `data/*` folders before starting containers.
- CI runs Python 3.13 with `chdman`, 7-Zip and `xdelta3` installed. A local venv may lack some tools (their tests skip) or run another Python, so CI can fail where local runs pass. To run exactly what ships, run the suite inside the image:
  `docker build -t romarr:latest . && cd backend && docker run --rm --network host -v "$PWD":/src:ro -w /tmp -e PYTHONPATH=/src -e ROMARR_DATABASE_URL=postgresql+asyncpg://romarr:romarr@localhost:5432/romarr_test --entrypoint sh romarr:latest -c "pip install -q pytest pytest-asyncio httpx; cp -r /src/tests /src/pyproject.toml /tmp/ && python -m pytest -q tests/"`
  This also runs the RVZ tests (Ubuntu has no `dolphin-tool`). On macOS, where the dev Postgres listens on loopback only, use `--network container:romarr-dev-db-1` instead of `--network host`. CI does the same on pull requests.
- Logs (`/config/logs/romarr.log`): every external tool run is logged with its command, duration and exit status (`tools.tool_started`/`tool_finished`; use them for new tool calls), each new job step, each imported file's result, and every 5 min while jobs run a memory line (`romarr.memory`: romArr, its child tools, the container cgroup split into programs/file cache).
- External tools can hang on bad input (`chdman createcd` spins forever on a cue without tracks). Imports run one at a time, so validate input before shelling out.
- Frontend formatting: no Prettier config in the repo. If you run Prettier, use `--no-semi --single-quote --print-width 120` (the existing style) and only on files you changed; check the diff for unrelated rewraps.
- The image job in CI occasionally fails on a network error in `npm ci` (ECONNRESET); re-run the failed job.

## Working agreements (for Claude)

- The user is happy for work to continue without check-ins: per feature, branch, commit, push, open a PR, wait for CI, squash-merge when green. Record decisions in this file.
- CI (GitHub Actions, free since the repo is public) publishes `ghcr.io/lambdan/romarr:latest` (amd64 + arm64) on every push to main.
- Background maintenance must be gentle on disks: small random batches every few minutes (eg bitrot: up to 100 files or 1 GiB per run), never daily bursts or full passes.
- External tools run gently (`tools.gentle`: `nice -n 10`, `ionice -c 2 -n 7`) and `chdman create*`/7-Zip use half the cores (`tools.tool_threads`). A big import of PS2/PS3 sets once starved a small server for hours. A job waiting for the import lock (`pipeline.import_lock`) doesn't count toward worker concurrency, so a long import doesn't stop scheduled jobs.
- Never commit real ROMs or DATs; tests use made-up files.

# Milestones

- M0 (done): Skeleton. Compose (app + Postgres), FastAPI, migrations, job worker, Vue shell, settings, `PUID`/`PGID`, `/config`, logs, amd64 + arm64 image.
- M1 (done): Systems, DAT import (Logiqx, clrmamepro, daily pack), romsets, wanted toggles, overview, search, game detail.
- M2 (done): Import pipeline. Hashing + cache, headers, matching, safe file operations, TorrentZip, CHD, hardlinks, recycle bin, browser upload + `/import` folder, Unmatched queue, Activity page.
- M3 (done): Bulk scan (archives, pre-match, dupes, summary, cleanup; later folded into import folders), library scan/adopt, stats.
- M4 (done): Collections, 1G1R, exports (browser zip, export to folder, layout presets, GoodSet naming), BIOS/system files + RetroArch preset.
- M5 (done): Integrity checks, DAT updates with rename preview, backups (scheduled + restore with path remap), storage format change/repack, free space checks.
- M6 (done): Sync profiles, patches, cover art, RVZ, API key + password.
- After M6 (from first real use): bulk scan report (bulk scan since removed), overview list view + multiselect delete, single-game download, fixes (good dump after a DAT update, chdman hang on trackless cues, false "dolphin-tool missing" warning, DAT files in subfolders colliding, placeholder and blank files starting partial games).
