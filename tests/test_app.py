import json
import http.client
import os
import socket
from pathlib import Path
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app import Store, make_server


class SocialAppTest(unittest.TestCase):
    def setUp(self):
        self.store = self.new_store()
        self.server = make_server(self.store, 0)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.url = "http://127.0.0.1:%s" % self.server.server_port

    def new_store(self):
        url = os.environ["DATABASE_URL"]
        schema = sql.Identifier("social_test_" + uuid4().hex)

        def drop_schema():
            with psycopg.connect(url) as db:
                db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))

        with psycopg.connect(url) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        self.addCleanup(drop_schema)
        store = Store(make_conninfo(url, options=f"-c search_path={schema.as_string()}"))
        with store.connect() as db:
            db.execute(Path(__file__).with_name("fixture.sql").read_text(encoding="utf-8"))
        return store

    def stop_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(self.url + path, data=body,
                                         headers={"Content-Type": "application/json"})
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def test_create_and_list(self):
        status, user = self.request("/users", {"name": "Synthetic Carol"})
        self.assertEqual(status, 201)
        status, post = self.request("/posts", {"user_id": user["id"], "text": "Test"})
        self.assertEqual(status, 201)
        status, comment = self.request("/comments", {"post_id": post["id"], "user_id": user["id"], "text": "Reply"})
        self.assertEqual(status, 201)
        status, like = self.request("/likes", {"post_id": post["id"], "user_id": user["id"]})
        self.assertEqual(status, 201)
        for path, item in (("/users", user), ("/posts", post), ("/comments", comment), ("/likes", like)):
            self.assertIn(item, self.request(path)[1])
        self.assertEqual(self.request("/likes", {"post_id": post["id"], "user_id": user["id"]})[0], 409)
        self.assertEqual(self.request("/posts", {"user_id": 999, "text": "Missing"})[0], 409)
        self.assertEqual(self.request("/users", {"name": ""})[0], 400)
        self.assertEqual(self.request("/unknown")[0], 404)

    def test_persistence_and_independence(self):
        initial = self.request("/users")[1]
        self.request("/users", {"name": "Synthetic extra"})
        self.assertEqual(len(Store(self.store.url).list("users")), 3)
        self.assertEqual(self.new_store().list("users"), initial)
        self.assertEqual(self.request("/reset", {})[0], 404)

    def test_lists_are_limited_and_the_copy_address_works(self):
        with self.store.connect() as db:
            db.execute("INSERT INTO users (name) SELECT 'Sample' FROM generate_series(1, 150)")
        request = urllib.request.Request(self.url + "/users", headers={"Host": "test-copy.localhost:8080"})
        with urllib.request.urlopen(request) as response:
            self.assertEqual([row["id"] for row in json.load(response)], list(range(1, 101)))

    def test_candidate_like_retry_and_invalid_reference(self):
        candidate = make_server(self.store, 0, "candidate")
        thread = threading.Thread(target=candidate.serve_forever)
        thread.start()
        self.addCleanup(candidate.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(candidate.shutdown)
        self.url = "http://127.0.0.1:%s" % candidate.server_port
        data = {"post_id": 1, "user_id": 1}
        status, first = self.request("/likes", data)
        self.assertEqual(status, 201)
        status, retry = self.request("/likes", data)
        self.assertEqual((status, retry), (200, first))
        self.assertEqual(self.request("/likes", {"post_id": 999, "user_id": 1})[0], 409)
        self.assertEqual(len(self.request("/likes")[1]), 2)

    def test_short_and_stalled_bodies(self):
        for stalled in (False, True):
            with self.subTest(stalled=stalled), patch("app.BODY_TIMEOUT", 0.1):
                with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=3) as sock:
                    sock.sendall(("POST /users HTTP/1.1\r\nHost: localhost:%s\r\n"
                                  "Content-Type: application/json\r\nContent-Length: 4\r\n\r\n{}"
                                  % self.server.server_port).encode())
                    if not stalled:
                        sock.shutdown(socket.SHUT_WR)
                    response = http.client.HTTPResponse(sock)
                    response.begin()
                    self.assertEqual(response.status, 408 if stalled else 400)
                    response.read()
        self.assertEqual(len(self.store.list("users")), 2)


if __name__ == "__main__":
    unittest.main()
