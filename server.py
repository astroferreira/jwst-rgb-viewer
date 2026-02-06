#!/usr/bin/env python3
"""
Serve precomputed RGB gallery (no on-the-fly image rendering).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


ROOT = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = ROOT / "data"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Serve precomputed RGB gallery.")
    p.add_argument("--port", type=int, default=8020)
    p.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    return p.parse_args()


DATA_DIR: Path
DB_PATH: Path

COL_ALIASES: dict[str, str] = {}
DB_COLS: set[str] = set()

SORT_RE = re.compile(r"^sort\s*:\s*([A-Za-z0-9_]+)\s*:\s*(asc|desc)\s*$", re.I)
COND_RE = re.compile(r"^([A-Za-z0-9_]+)\s*(<=|>=|!=|==|=|<|>)\s*(.+)$", re.I)
NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def quote_ident(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def normalize_lookup_name(name: str) -> str:
    norm = re.sub(r"[^A-Za-z0-9]+", "_", str(name).strip().lower())
    norm = re.sub(r"_+", "_", norm).strip("_")
    return norm


def add_alias(alias_map: dict[str, str], alias: str, db_col: str):
    key = normalize_lookup_name(alias)
    if not key:
        return
    alias_map.setdefault(key, db_col)
    compact = key.replace("_", "")
    if compact and compact != key:
        alias_map.setdefault(compact, db_col)


def table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (table_name,),
    ).fetchone()
    return row is not None


def load_query_columns() -> None:
    global COL_ALIASES, DB_COLS
    with sqlite3.connect(DB_PATH) as conn:
        image_cols = [row[1] for row in conn.execute("PRAGMA table_info(images)").fetchall()]
        DB_COLS = set(image_cols)
        alias_map: dict[str, str] = {}
        for col in image_cols:
            add_alias(alias_map, col, col)

        if table_exists(conn, "catalog_columns"):
            rows = conn.execute("SELECT db_col, source_name FROM catalog_columns").fetchall()
            for db_col, source_name in rows:
                if db_col not in DB_COLS:
                    continue
                add_alias(alias_map, source_name, db_col)
        COL_ALIASES = alias_map


def resolve_column(token: str) -> str:
    key = normalize_lookup_name(token)
    if not key:
        raise ValueError(f"Unsupported column: {token}")
    col = COL_ALIASES.get(key) or COL_ALIASES.get(key.replace("_", ""))
    if not col:
        raise ValueError(f"Unsupported column: {token}")
    return col


def parse_value(raw: str):
    text = raw.strip()
    if not text:
        raise ValueError("Missing value in filter token")
    if (text.startswith("'") and text.endswith("'")) or (text.startswith('"') and text.endswith('"')):
        return text[1:-1]
    low = text.lower()
    if low in ("null", "none"):
        return None
    if NUMBER_RE.match(text):
        return float(text)
    return text


def query_one(sql: str, params: tuple = ()):
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(sql, params).fetchone()
        return row


def query_all(sql: str, params: tuple = ()):
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql, params).fetchall()
        return rows


def parse_query_text(q: str) -> tuple[str, list, str]:
    text = (q or "").strip()
    if not text:
        return "", [], f"{quote_ident('order_key')} ASC"

    where_parts: list[str] = []
    params: list = []
    order_sql = f"{quote_ident('order_key')} ASC"
    parts = [p.strip() for p in re.split(r",|&&", text) if p.strip()]
    for part in parts:
        sm = SORT_RE.match(part)
        if sm:
            raw_col = sm.group(1).strip()
            direction = sm.group(2).upper()
            col = resolve_column(raw_col)
            if col == "order_key":
                order_sql = f"{quote_ident(col)} {direction}"
            else:
                order_sql = f"{quote_ident(col)} {direction}, {quote_ident('order_key')} ASC"
            continue
        cm = COND_RE.match(part)
        if cm:
            raw_col = cm.group(1).strip()
            op = cm.group(2)
            val = parse_value(cm.group(3))
            col = resolve_column(raw_col)
            sql_col = quote_ident(col)
            sql_op = "=" if op in ("=", "==") else op
            if val is None:
                if sql_op == "=":
                    where_parts.append(f"{sql_col} IS NULL")
                elif sql_op == "!=":
                    where_parts.append(f"{sql_col} IS NOT NULL")
                else:
                    raise ValueError(f"NULL only supports '=' or '!=': {part}")
            else:
                where_parts.append(f"{sql_col} {sql_op} ?")
                params.append(val)
            continue
        raise ValueError(f"Cannot parse token: {part}")

    where_sql = " AND ".join(where_parts)
    return where_sql, params, order_sql


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        if path in ("/", "/index.html"):
            self._send_file(ROOT / "index.html", "text/html; charset=utf-8")
            return
        if path == "/viewer.js":
            self._send_file(ROOT / "viewer.js", "application/javascript; charset=utf-8")
            return
        if path == "/styles.css":
            self._send_file(ROOT / "styles.css", "text/css; charset=utf-8")
            return
        if path == "/api/meta":
            self._send_meta()
            return
        if path == "/api/items":
            self._send_items(url.query)
            return
        if path == "/api/item":
            self._send_item(url.query)
            return
        if path.startswith("/files/"):
            rel = unquote(path[len("/files/") :]).lstrip("/")
            self._send_data_file(rel)
            return
        self.send_error(404, "Not found")

    def log_message(self, fmt, *args):
        return

    def _send_meta(self):
        q = parse_qs(urlparse(self.path).query).get("q", [""])[0]
        try:
            where_sql, where_params, _ = parse_query_text(q)
        except ValueError as exc:
            self._send_json_error(400, f"Bad query: {exc}")
            return
        where_clause = f" WHERE {where_sql}" if where_sql else ""
        total_row = query_one(f"SELECT COUNT(*) AS n FROM images{where_clause}", tuple(where_params))
        payload = {
            "query": q,
            "total": int(total_row["n"]) if total_row else 0,
        }
        self._send_json(payload)

    def _send_items(self, query: str):
        params = parse_qs(query)
        q = params.get("q", [""])[0]
        try:
            offset = int(params.get("offset", ["0"])[0])
        except Exception:
            offset = 0
        try:
            limit = int(params.get("limit", ["240"])[0])
        except Exception:
            limit = 240
        offset = max(0, offset)
        limit = max(1, min(2000, limit))

        try:
            where_sql, where_params, order_sql = parse_query_text(q)
        except ValueError as exc:
            self._send_json_error(400, f"Bad query: {exc}")
            return
        where_clause = f" WHERE {where_sql}" if where_sql else ""

        total_row = query_one(f"SELECT COUNT(*) AS n FROM images{where_clause}", tuple(where_params))
        total = int(total_row["n"]) if total_row else 0

        rows = query_all(
            f"""
            SELECT id, mosaic, catalog_id, x, y, snr, rp, r50, kron_radius, half, file_path
            FROM images{where_clause}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            """,
            tuple(where_params) + (limit, offset),
        )
        items = []
        for i, r in enumerate(rows):
            items.append(
                {
                    "index": int(offset + i),
                    "id": r["id"],
                    "mosaic": r["mosaic"],
                    "catalog_id": r["catalog_id"],
                    "x": float(r["x"]) if r["x"] is not None else None,
                    "y": float(r["y"]) if r["y"] is not None else None,
                    "snr": float(r["snr"]) if r["snr"] is not None else None,
                    "rp": float(r["rp"]) if r["rp"] is not None else None,
                    "r50": float(r["r50"]) if r["r50"] is not None else None,
                    "kron_radius": float(r["kron_radius"]) if r["kron_radius"] is not None else None,
                    "half": float(r["half"]) if r["half"] is not None else None,
                    "url": "/files/" + r["file_path"].replace("\\", "/"),
                }
            )
        self._send_json({"offset": offset, "limit": limit, "total": total, "query": q, "items": items})

    def _send_item(self, query: str):
        params = parse_qs(query)
        item_id = params.get("id", [""])[0]
        if not item_id:
            self._send_json_error(400, "Missing id")
            return

        row = query_one("SELECT * FROM images WHERE id = ? LIMIT 1", (item_id,))
        if row is None:
            self._send_json_error(404, f"Item not found: {item_id}")
            return

        item: dict = {}
        for key in row.keys():
            val = row[key]
            if isinstance(val, float) and not math.isfinite(val):
                val = None
            item[key] = val
        rel_path = item.get("file_path")
        if isinstance(rel_path, str) and rel_path:
            item["url"] = "/files/" + rel_path.replace("\\", "/")

        self._send_json({"item": item})

    def _send_data_file(self, rel_path: str):
        target = (DATA_DIR / rel_path).resolve()
        try:
            target.relative_to(DATA_DIR.resolve())
        except Exception:
            self.send_error(403, "Forbidden")
            return
        if not target.exists() or not target.is_file():
            self.send_error(404, "Not found")
            return
        if target.suffix.lower() in (".jpg", ".jpeg"):
            ctype = "image/jpeg"
        elif target.suffix.lower() == ".png":
            ctype = "image/png"
        else:
            ctype = "application/octet-stream"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: Path, content_type: str):
        if not path.exists():
            self.send_error(404, "Not found")
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, payload: dict):
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_json_error(self, status_code: int, message: str):
        data = json.dumps({"error": message}, separators=(",", ":")).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    global DATA_DIR, DB_PATH
    args = parse_args()
    DATA_DIR = Path(args.data_dir).resolve()
    DB_PATH = DATA_DIR / "dataset.db"
    if not DB_PATH.exists():
        raise SystemExit(f"Dataset DB not found: {DB_PATH}")
    load_query_columns()
    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    total = query_one("SELECT COUNT(*) AS n FROM images")
    print(f"Serving RGB gallery on http://localhost:{args.port}")
    print(f"Data dir: {DATA_DIR}")
    print(f"Rows: {int(total['n']) if total else 0}")
    print(f"Queryable columns: {len(DB_COLS)}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
