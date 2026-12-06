# Synthetic social API

A small, standard-library Python API for experimenting with baseline and
candidate behavior in Unboxed. It is an independent example, not an Unboxed
integration or production service. Use synthetic data only.

## Run

Python 3.10 or newer is required. From this directory:

```sh
python app.py --db baseline.db --port 8080 --mode baseline
python app.py --db candidate.db --port 8081 --mode candidate
```

Run these in separate terminals. Each database is initialized with the same
deterministic synthetic seed and persists until reset or deleted. Use separate
database files to compare independent state. Stop each process with Ctrl+C.
The default mode is `baseline`, and the default port is 8080.

For example:

```sh
curl http://127.0.0.1:8080/posts
curl -X POST http://127.0.0.1:8080/likes -H "Content-Type: application/json" -d "{\"post_id\":1,\"user_id\":1}"
```

Repeat the POST: baseline returns 409 for a duplicate like; candidate returns
200 and the existing like. The first successful creation returns 201 in both.
This intentionally small difference is useful for comparing a retry scenario;
mode labels do not identify pinned builds or deployed environments.

## API

GET returns a JSON array, and POST creates a record from a JSON object:

| Path | POST fields |
| --- | --- |
| `/users` | `name` |
| `/posts` | `user_id`, `text` |
| `/comments` | `post_id`, `user_id`, `text` |
| `/likes` | `post_id`, `user_id` |

IDs must be positive integers referring to existing records. Text must be
nonempty and at most 1000 characters. POST `/reset` with `{}` restores the
seed, deleting all existing records in that database. Invalid input returns
400, invalid references or duplicate baseline likes return 409, and unknown
paths return 404. POST requires `Content-Type: application/json`.

## Tests

```sh
python -m unittest discover -s tests -v
```

Tests use temporary SQLite files and local loopback sockets; no external
services are needed.

## Safety and limitations

This is a trusted local, single-user example with no authentication or
authorization. It binds to IPv4 loopback and checks the Host header, but these
are not a complete security boundary against local processes or browser
requests. Do not expose it to a network, use real or sensitive data, or rely
on it for production. The API has no pagination, TLS, migrations, or resource
limits beyond request body and field size checks. Reset is destructive.
