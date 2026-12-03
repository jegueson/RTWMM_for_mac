# Tasks

## 1. Project docs

- [x] objective.md
- [x] tasks.md
- [x] README.md with run instructions
- [x] CONTRIBUTING.md for Mac contributors
- [x] LICENSE + NOTICE

## 2. Packfile (PFH4)

- [x] Streaming index reader (28-byte header, size + path entries)
- [x] On-demand file payload reads
- [x] Pack writer for Mod-type override packs
- [x] Unit tests with synthetic packs
- [x] Integration test against real `_wotgpatch20.pack` when present

## 3. Schema + DB

- [x] Vendor `schema_rom2.ron`
- [x] Minimal RON schema loader
- [x] DB header decode/encode (GUID, version, mysterious byte, row count)
- [x] Field codecs for Rome 2 types
- [x] Byte-identical round-trip tests

## 4. Loc + text

- [x] Loc decode/encode
- [x] Plain text/lua/xml editing with binary fallback

## 5. Session + save

- [x] Layer base pack + override pack + unsaved edits
- [x] Write override pack (configurable name)
- [x] Backup and put override first in `user.script.txt`

## 6. UI

- [x] Localhost stdlib HTTP server on 127.0.0.1
- [x] Search, lazy tree, table grid, text editor, extract, save
- [x] Browser verification of the edit flow
- [x] Inline "Extract to" field (browser `prompt()` is blocked in embedded browsers)

## 7. Startpos (ESF)

- [x] Lazy CAAB ESF reader (one record level per request)
- [x] Decompress LZMA `COMPRESSED_DATA` startpos files
- [x] In-place numeric / bool / coord edits with enclosing size-field fix-up
- [x] Recompress on save into the override pack
- [x] UI: faction treasury table, record finder, record browser with inline edits
- [x] Tests: synthetic compressed/uncompressed files, session save, real startpos when present

## 8. Public packaging

- [x] Configurable `--pack`, `--override-name`, `--user-script`
- [x] Contribution docs and GitHub-ready README
- [ ] Community PRs for ESF string/array editing and extra games
