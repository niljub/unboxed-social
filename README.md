# Synthetic social API

A small Python and PostgreSQL API for experimenting with baseline and
candidate behavior in Unboxed. Use synthetic data only.

## Run

Python 3.10 or newer and a PostgreSQL database are required. Unboxed provides
the schema and synthetic data when creating a copy. To run locally against an
already prepared database:

```sh
python -m pip install --only-binary=:all: -r requirements.txt
DATABASE_URL=postgresql://postgres@127.0.0.1/app python app.py --mode baseline
```

Use separate databases and ports to compare independent state. Stop each process
with Ctrl+C. The default mode is `baseline`, and the default port is 8080.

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

GET returns the first 100 records in ID order, and POST creates a record from a JSON object:

| Path | POST fields |
| --- | --- |
| `/users` | `name` |
| `/posts` | `user_id`, `text` |
| `/comments` | `post_id`, `user_id`, `text` |
| `/likes` | `post_id`, `user_id` |

IDs must be positive integers referring to existing records. Text must be
nonempty and at most 1000 characters. Invalid input returns 400, invalid
references or duplicate baseline likes return 409, and unknown paths return
404. POST requires `Content-Type: application/json`. Use Unboxed to reset a copy.

## Tests

```sh
DATABASE_URL=postgresql://postgres@127.0.0.1/app python -m unittest discover -s tests -v
```

Tests create and delete their own PostgreSQL schemas. Use a disposable database
and a role that can create schemas.

## Safety and limitations

This is a trusted local, single-user example with no authentication or
authorization. It binds to IPv4 loopback and checks the Host header, but these
are not a complete security boundary against local processes or browser
requests. Do not expose it to a network, use real or sensitive data, or rely
on it for production. The API has no pagination, TLS, migrations, or resource
limits beyond request body and field size checks.
