# RGB Gallery (Precomputed)

This project pre-renders all RGB tiles to disk, builds a SQLite index, and serves an infinite-scroll gallery.

No on-the-fly RGB generation is used by the viewer.

## 1) Download data folder (required)

The `data/` folder is not included in this repo. Download it from the external file provided for this project, then extract it here so `rgb_gallery/data/` exists.

Example (if the external file is `data.tar.gz`):

```bash
tar -xzf data.tar.gz
```

After extraction, you should have:
- `data/dataset.db`
- `data/images/<mosaic>/<id>.jpg`

## 2) Install dependencies

```bash
uv pip install -r requirements.txt
```

## 3) Serve viewer

```bash
python server.py --data-dir data --port 8020
```

Open: `http://localhost:8020`

## Query Box (filter + sort)

Use the query input in the top bar to filter and sort the loaded dataset.
Click any image card to open a detail panel with a larger image and all columns for that source.

Examples:
- `mosaic = 7A, sort:order_key:ASC`
- `mfmtk_phot_ok >= 1, sort:order_key:ASC`
- `fkron > 0, area > 0, sort:catalog_id:ASC`

Notes:
- Conditions are combined with `AND` and support `=`, `!=`, `<`, `<=`, `>`, `>=`.
- You can filter/sort by any column stored in `images` (base columns + all ingested catalog headers).
- Catalog headers are matched case-insensitively; names with symbols are normalized with `_`.
- Sort format is `sort:<column>:ASC|DESC`.

## Outputs

- DB: `rgb_gallery/data/dataset.db`
- Images: `rgb_gallery/data/images/<mosaic>/<id>.jpg`
