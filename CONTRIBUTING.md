# Contributing to RTWMM for Mac

Thanks for helping make Rome II modding work on macOS. This guide is written for Apple Silicon and Intel Macs.

## Quick start (macOS)

1. Install **Python 3.11+** (Homebrew: `brew install python@3.11`).
2. Clone the repo:

```bash
git clone https://github.com/jegueson/RTWMM_for_mac.git
cd RTWMM_for_mac
```

3. Create a virtualenv and install test tools:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

4. Run the app (any Rome II PFH4 pack; the WOTG pack is only the default path):

```bash
PYTHONPATH=src python3.11 -m rome_pack.server \
  --pack "$HOME/Library/Application Support/Steam/steamapps/common/Total War Rome II/TotalWarRome2Data/data/_wotgpatch20.pack"
```

5. Open [http://127.0.0.1:8765](http://127.0.0.1:8765).

6. Run tests before you open a PR:

```bash
PYTHONPATH=src python3.11 -m pytest -q
```

Integration tests that need the real game pack skip automatically when that file is missing.

## What you can change today

| Kind | Examples | How |
| --- | --- | --- |
| DB tables | unit stats, building costs, experience bonuses | Open a `db\...` file, edit cells, Save |
| Loc / text | UI strings, `.lua`, `.xml`, `.txt` | Edit in the panel, Apply, Save |
| Startpos ESF | faction treasury, army sizes, region values, coordinates | Open `campaigns\...\startpos.esf`, edit numbers/bools/coords, Save |
| Extract | any packed file | Use the **Extract to** field (no browser `prompt`) |

Edits never rewrite the base pack. Save writes an override pack next to it (default `wotg_mac_edit.pack`) and puts that pack on the **first** line of `user.script.txt` so Rome II loads it with highest priority.

### CLI knobs

```bash
PYTHONPATH=src python3.11 -m rome_pack.server \
  --pack /path/to/mod.pack \
  --override-name my_mac_edit.pack \
  --user-script "$HOME/Library/Application Support/Feral Interactive/Total War ROME II/VFS/User/AppData/Roaming/The Creative Assembly/Rome2/scripts/user.script.txt" \
  --port 8765
```

## Project layout

```text
src/rome_pack/
  packfile.py   # PFH4 streaming read/write
  schema.py     # Minimal RON loader for schema_rom2.ron
  db.py         # DB table decode/encode
  loc.py        # Loc + plain text
  esf.py        # CAAB startpos reader, patcher, LZMA
  session.py    # Base + override + unsaved edits
  server.py     # Localhost API + static UI
  static/       # Browser UI
vendor/schemas/schema_rom2.ron
tests/
```

## How to add or extend an editor

1. **Prefer the existing layer.** New game formats belong next to `db.py` / `loc.py` / `esf.py`, not inside `server.py`.
2. **Keep round-trips honest.** If you encode DB/loc data, require a byte-identical re-encode before marking a file editable (see `db.py` / `loc.py`).
3. **Session owns save.** Decode and mutate in memory; `Session.save()` writes the override pack and updates `user.script.txt`.
4. **API then UI.** Add a route in `server.py`, then a panel in `static/app.js` + `app.css`.
5. **Tests first for parsers.** Put synthetic fixtures in `tests/`. Skip real-pack tests with `@pytest.mark.skipif` when the file is absent.
6. **Do not commit** `.venv/`, `*.pack`, personal `user.script.txt`, or game data.

### Known gaps (good first issues)

- ESF **string** values (ASCII/UTF-16) are indices into string tables; editing text needs a string-table rewrite.
- ESF **arrays** are read-only.
- A few DB tables lack a matching schema version and open as binary.
- No Windows/Linux packaging; the Feral `user.script.txt` path is Mac-specific.

## Pull request checklist

- [ ] `PYTHONPATH=src python3.11 -m pytest -q` passes
- [ ] New behaviour has a focused unit test
- [ ] README / CONTRIBUTING updated if the CLI or editable kinds change
- [ ] No secrets, packs, or personal paths committed
- [ ] Override pack still loads **above** the base mod in `user.script.txt`

## Commit style

Short, imperative messages that say why:

```text
fix: put override pack first in user.script.txt
```

## Safety notes

- Bind only to `127.0.0.1`.
- Never rewrite the original multi-gigabyte mod pack.
- Startpos edits apply to **new** campaigns only, not existing saves.
