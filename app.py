"""Local synthetic-only social API. No authentication; do not use real data.

Run: python app.py --db PATH [--port 8080] [--mode baseline|candidate]
GET /users, /posts, /comments, /likes lists records. POST to those paths
creates records; POST /reset restores the deterministic seed. POST bodies are
JSON objects containing respectively name, user_id/text, post_id/user_id/text,
and post_id/user_id. A database is seeded only when first initialized.
"""
import argparse
from contextlib import closing
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS posts (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id), user_id INTEGER NOT NULL REFERENCES users(id), text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS likes (id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id), user_id INTEGER NOT NULL REFERENCES users(id), UNIQUE(post_id, user_id));
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY);
"""
FIELDS = {
    "users": ("name",),
    "posts": ("user_id", "text"),
    "comments": ("post_id", "user_id", "text"),
    "likes": ("post_id", "user_id"),
}
BODY_TIMEOUT = 2


def read_body(handler, length):
    """Bound inactivity while reading a request body and reject premature EOF."""
    previous_timeout = handler.connection.gettimeout()
    handler.connection.settimeout(BODY_TIMEOUT)
    try:
        body = handler.rfile.read(length)
    finally:
        handler.connection.settimeout(previous_timeout)
    if len(body) != length:
        raise ValueError("incomplete request body")
    return body


class Store:
    def __init__(self, path):
        self.path = str(path)
        with closing(self.connect()) as db, db:
            db.executescript(SCHEMA)
            if not db.execute("SELECT 1 FROM metadata WHERE key='seeded'").fetchone():
                self._reset(db)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _reset(db):
        for table in ("likes", "comments", "posts", "users"):
            db.execute("DELETE FROM " + table)
        db.execute("INSERT INTO users VALUES (1, 'Synthetic Alice'), (2, 'Synthetic Bob')")
        db.execute("INSERT INTO posts VALUES (1, 1, 'Hello from synthetic Alice')")
        db.execute("INSERT INTO comments VALUES (1, 1, 2, 'Synthetic comment')")
        db.execute("INSERT INTO likes VALUES (1, 1, 2)")
        db.execute("INSERT OR IGNORE INTO metadata VALUES ('seeded')")

    def reset(self):
        with closing(self.connect()) as db, db:
            self._reset(db)

    def list(self, table):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM " + table + " ORDER BY id")]

    def create(self, table, data):
        fields = FIELDS[table]
        if not isinstance(data, dict) or set(data) != set(fields):
            raise ValueError("expected fields: " + ", ".join(fields))
        for field in fields:
            value = data[field]
            if field.endswith("_id"):
                if type(value) is not int or value < 1:
                    raise ValueError(field + " must be a positive integer")
            elif not isinstance(value, str) or not value.strip() or len(value) > 1000:
                raise ValueError(field + " must be a nonempty string of at most 1000 characters")
        with closing(self.connect()) as db, db:
            cursor = db.execute(
                "INSERT INTO " + table + " (" + ",".join(fields) + ") VALUES (" +
                ",".join("?" for _ in fields) + ")", tuple(data[f] for f in fields))
            return dict(db.execute("SELECT * FROM " + table + " WHERE id=?", (cursor.lastrowid,)).fetchone())


def handler_for(store, mode="baseline"):
    if mode not in ("baseline", "candidate"):
        raise ValueError("mode must be baseline or candidate")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def send_json(self, status, data):
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def route(self, method):
            if self.headers.get("Host") not in {
                "127.0.0.1:" + str(self.server.server_port),
                "localhost:" + str(self.server.server_port),
            }:
                return self.send_json(400, {"error": "loopback host required"})
            table = self.path.removeprefix("/")
            if method == "GET" and table in FIELDS:
                return self.send_json(200, store.list(table))
            if method == "POST" and (table in FIELDS or self.path == "/reset"):
                if self.headers.get("Transfer-Encoding"):
                    return self.send_json(400, {"error": "transfer encoding not supported"})
                if self.headers.get_content_type() != "application/json":
                    return self.send_json(415, {"error": "JSON required"})
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 16384:
                        raise ValueError("invalid content length")
                    data = json.loads(read_body(self, length))
                    if self.path == "/reset":
                        if data != {}:
                            raise ValueError("reset requires an empty object")
                        store.reset()
                        return self.send_json(200, {"reset": True})
                    try:
                        created = store.create(table, data)
                    except sqlite3.IntegrityError as exc:
                        if (mode != "candidate" or table != "likes" or
                                getattr(exc, "sqlite_errorname", None) != "SQLITE_CONSTRAINT_UNIQUE"):
                            raise
                        with closing(store.connect()) as db:
                            existing = db.execute(
                                "SELECT * FROM likes WHERE post_id=? AND user_id=?",
                                (data["post_id"], data["user_id"]),
                            ).fetchone()
                        if existing is None:
                            raise
                        return self.send_json(200, dict(existing))
                    return self.send_json(201, created)
                except TimeoutError:
                    self.close_connection = True
                    return self.send_json(408, {"error": "request body timeout"})
                except (ValueError, UnicodeDecodeError, RecursionError) as exc:
                    return self.send_json(400, {"error": str(exc)})
                except sqlite3.IntegrityError:
                    return self.send_json(409, {"error": "invalid reference or duplicate like"})
            return self.send_json(404, {"error": "not found"})

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

    return Handler


def make_server(store, port, mode="baseline"):
    return ThreadingHTTPServer(("127.0.0.1", port), handler_for(store, mode))


def main():
    parser = argparse.ArgumentParser(description="Local synthetic-only social API; do not use real data")
    parser.add_argument("--db", required=True, help="SQLite database path")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--mode", choices=("baseline", "candidate"), default="baseline")
    args = parser.parse_args()
    server = make_server(Store(args.db), args.port, args.mode)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
