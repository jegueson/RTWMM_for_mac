# Objective

Ship **RTWMM for Mac** — a small, public, Mac-first tool for browsing and editing Total War: Rome II mod packs without RPFM.

## Goal

Open large Rome II PFH4 packs on Apple Silicon and Intel Macs, browse their contents, edit database tables, localisation/text, and startpos ESF values, then save changes into a small override pack that loads **above** the original mod.

## Constraints

- Never rewrite the original multi-gigabyte base pack.
- Read pack indexes only; load file payloads on demand.
- Use Python standard library for runtime; pytest for tests.
- Bind the UI server to `127.0.0.1` only.
- Support Rome II only (PFH4, schema_rom2.ron) unless a contributor adds another game deliberately.
- Keep the project easy to clone, run, and extend on another Mac.

## Success criteria

1. Opening a real pack lists all files without loading every payload into memory.
2. DB tables and `.loc` files round-trip to identical bytes when the schema matches.
3. Numeric / boolean / coordinate startpos edits survive save into the override pack.
4. Edits save to an override pack and update `user.script.txt` with the override on the first line.
5. The browser UI supports search, table edit, text edit, ESF edit, extract, and save.
6. README + CONTRIBUTING let a new contributor run the app and open a PR on macOS.
