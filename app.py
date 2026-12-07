"""Local synthetic-only social API. No authentication; do not use real data.

Run with DATABASE_URL set: python app.py [--port 8080] [--mode baseline|candidate]
GET /users, /posts, /comments, /likes lists records. POST to those paths
creates records. POST bodies are
JSON objects containing respectively name, user_id/text, post_id/user_id/text,
and post_id/user_id. The database and its data are provided separately.
"""
import argparse
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg
from psycopg import errors, sql
from psycopg.rows import dict_row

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
    def __init__(self, url):
        self.url = url

    def connect(self):
        return psycopg.connect(self.url, connect_timeout=10, row_factory=dict_row)

    def list(self, table):
        with self.connect() as db:
            return db.execute(
                sql.SQL("SELECT * FROM {} ORDER BY id LIMIT 100").format(sql.Identifier(table))
            ).fetchall()

    def create(self, table, data):
        fields = FIELDS[table]
        if not isinstance(data, dict) or set(data) != set(fields):
            raise ValueError("expected fields: " + ", ".join(fields))
        for field in fields:
            value = data[field]
            if field.endswith("_id"):
                if type(value) is not int or not 1 <= value <= 2147483647:
                    raise ValueError(field + " must be a positive 32-bit integer")
            elif (not isinstance(value, str) or not value.strip() or len(value) > 1000
                  or "\0" in value):
                raise ValueError(field + " must be a nonempty string of at most 1000 characters")
        with self.connect() as db:
            return db.execute(
                sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(
                    sql.Identifier(table),
                    sql.SQL(", ").join(map(sql.Identifier, fields)),
                    sql.SQL(", ").join(sql.Placeholder() for _ in fields),
                ),
                tuple(data[field] for field in fields),
            ).fetchone()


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
            host = self.headers.get("Host", "")
            if host not in {
                "127.0.0.1:" + str(self.server.server_port),
                "localhost:" + str(self.server.server_port),
            } and not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?\.localhost:8080", host):
                return self.send_json(400, {"error": "loopback host required"})
            table = self.path.removeprefix("/")
            if method == "GET" and table in FIELDS:
                return self.send_json(200, store.list(table))
            if method == "POST" and table in FIELDS:
                if self.headers.get("Transfer-Encoding"):
                    return self.send_json(400, {"error": "transfer encoding not supported"})
                if self.headers.get_content_type() != "application/json":
                    return self.send_json(415, {"error": "JSON required"})
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 16384:
                        raise ValueError("invalid content length")
                    data = json.loads(read_body(self, length))
                    try:
                        created = store.create(table, data)
                    except errors.UniqueViolation:
                        if mode != "candidate" or table != "likes":
                            raise
                        with store.connect() as db:
                            existing = db.execute(
                                "SELECT * FROM likes WHERE post_id=%s AND user_id=%s",
                                (data["post_id"], data["user_id"]),
                            ).fetchone()
                        if existing is None:
                            raise
                        return self.send_json(200, existing)
                    return self.send_json(201, created)
                except TimeoutError:
                    self.close_connection = True
                    return self.send_json(408, {"error": "request body timeout"})
                except (ValueError, UnicodeDecodeError, RecursionError) as exc:
                    return self.send_json(400, {"error": str(exc)})
                except (errors.ForeignKeyViolation, errors.UniqueViolation):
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
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--mode", choices=("baseline", "candidate"), default="baseline")
    args = parser.parse_args()
    if not os.environ.get("DATABASE_URL"):
        parser.error("set DATABASE_URL to a PostgreSQL database")
    server = make_server(Store(os.environ["DATABASE_URL"]), args.port, args.mode)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
