<div align="center">

<img src="./src/rome_pack/static/image/Roman_Strategy_Mod_Manager_Banner.png" alt="RTWMM for Mac" width="100%" />

</div>

# RTWMM for Mac

**Rome Total War Mod Manager / editor for macOS** — browse and edit Total War: Rome II `.pack` files without RPFM.

RPFM has no official Mac build, and large packs (for example an 8 GB `_wotgpatch20.pack`) need streaming reads. This tool is a localhost browser UI that does that, then saves your changes into a small **override pack** so the original mod stays untouched.

Repository: [github.com/jegueson/RTWMM_for_mac](https://github.com/jegueson/RTWMM_for_mac)

## Features

- Open Rome II **PFH4** packs without loading the whole file into memory
- Search, browse, and extract any packed file
- Edit **DB tables** (RPFM `schema_rom2.ron`)
- Edit **localisation** (`.loc`) and plain **text / lua / xml**
- Edit campaign **startpos.esf** values (faction treasuries, other numbers, booleans, coordinates)
- Save into an override pack and register it in Feral’s `user.script.txt` with correct load priority

## Requirements

- macOS (Apple Silicon or Intel)
- Python **3.11+**
- Total War: Rome II (Steam / Feral) if you want to test against a real pack

## Install and run

```bash
git clone https://github.com/jegueson/RTWMM_for_mac.git
cd RTWMM_for_mac
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # pytest only; the app itself is stdlib-only

PYTHONPATH=src python3.11 -m rome_pack.server
```

Then open [http://127.0.0.1:8765](http://127.0.0.1:8765).

### Point at your pack

```bash
PYTHONPATH=src python3.11 -m rome_pack.server \
  --pack "/path/to/your_mod.pack" \
  --override-name "my_mac_edit.pack"
```

Default pack path (WOTG-style install):

```text
~/Library/Application Support/Steam/steamapps/common/Total War Rome II/TotalWarRome2Data/data/_wotgpatch20.pack
```

## What you can edit

| Element | Editable? | Notes |
| --- | --- | --- |
| DB table cells | Yes | When the schema version round-trips |
| Loc keys / text / tooltip | Yes | |
| Text / Lua / XML | Yes | |
| Startpos numbers, bools, coords | Yes | Inside `CAMPAIGN_ENV` for compressed startpos |
| Startpos strings / arrays | Read-only | String-table rewrite is a contribution opportunity |
| Models, textures, other binary | Extract only | |

### Startpos tip (faction treasury)

1. Search for `main_rome\startpos.esf` (or another campaign).
2. Edit the treasury in the faction table (first value of `FACTION_ECONOMICS`).
3. Click **Save override pack**.
4. Quit and relaunch Rome II, then start a **new** campaign.

### Load order (important)

Rome II gives the **first** `mod` line the highest priority. After Save, `user.script.txt` looks like:

```text
mod "wotg_mac_edit.pack";
mod "_wotgpatch20.pack";
```

If the Feral launcher rewrites that file, put the override line back on top before launching.

## Tests

```bash
PYTHONPATH=src python3.11 -m pytest -q
```

Real-pack tests skip when the game is not installed.

## Contributing

See **[CONTRIBUTING.md](CONTRIBUTING.md)** for Mac setup, architecture, how to add editors, and the PR checklist. Issues and pull requests are welcome.

## License

MIT — see [LICENSE](LICENSE). Vendored Rome 2 table schemas come from [rpfm-schemas](https://github.com/Frodo45127/rpfm-schemas) (MIT); see [NOTICE](NOTICE).
