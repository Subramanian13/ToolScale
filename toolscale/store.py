"""PostgreSQL registry and durable tenant-scoped execution state."""
import os
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .registry import Tool

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS tool_versions (
    id text NOT NULL, version text NOT NULL, spec jsonb NOT NULL,
    PRIMARY KEY(id, version)
);
CREATE TABLE IF NOT EXISTS catalogue (
    namespace text NOT NULL, id text NOT NULL, version text NOT NULL,
    PRIMARY KEY(namespace, id),
    FOREIGN KEY(id, version) REFERENCES tool_versions(id, version)
);
CREATE TABLE IF NOT EXISTS embeddings (
    id text NOT NULL, version text NOT NULL, model text NOT NULL, embedding vector NOT NULL,
    PRIMARY KEY(id, version, model), FOREIGN KEY(id, version) REFERENCES tool_versions(id, version)
);
CREATE TABLE IF NOT EXISTS runs (
    tenant text NOT NULL, id text NOT NULL, actor text NOT NULL, namespace text NOT NULL,
    status text NOT NULL, state jsonb NOT NULL, updated timestamptz DEFAULT now(),
    PRIMARY KEY(tenant,id)
);
CREATE INDEX IF NOT EXISTS runs_actor ON runs(tenant,actor,updated DESC);
CREATE TABLE IF NOT EXISTS steps (
    tenant text NOT NULL, run_id text NOT NULL, id text NOT NULL, status text NOT NULL,
    data jsonb NOT NULL, PRIMARY KEY(tenant,run_id,id),
    FOREIGN KEY(tenant,run_id) REFERENCES runs(tenant,id)
);
CREATE TABLE IF NOT EXISTS events (
    seq bigserial PRIMARY KEY, tenant text NOT NULL, run_id text NOT NULL,
    data jsonb NOT NULL, created timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(tenant,run_id) REFERENCES runs(tenant,id)
);
CREATE INDEX IF NOT EXISTS events_run ON events(tenant,run_id,seq);
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    tenant text NOT NULL, id text NOT NULL, model text NOT NULL, source text NOT NULL,
    section text NOT NULL, content text NOT NULL, embedding vector NOT NULL,
    PRIMARY KEY(tenant,id,model)
);
"""


class Store:
    def __init__(self, dsn=None):
        self.dsn = dsn or os.environ.get("DATABASE_URL", "postgresql://toolscale:toolscale@localhost:55432/toolscale")
        self._catalogues = {}

    def connection(self):
        return psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=5)

    def initialize(self):
        with self.connection() as db:
            db.execute(SCHEMA)

    def publish(self, namespace, tools, *, replace=False):
        with self.connection() as db, db.cursor() as cur:
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (namespace,))
            cur.executemany("INSERT INTO tool_versions VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(t.id, t.version, Jsonb(t.model_dump())) for t in tools])
            if replace:
                db.execute("DELETE FROM catalogue WHERE namespace=%s", (namespace,))
            cur.executemany("""INSERT INTO catalogue VALUES (%s,%s,%s)
                ON CONFLICT(namespace,id) DO UPDATE SET version=excluded.version""",
                            [(namespace, t.id, t.version) for t in tools])

    def tools(self, namespace):
        with self.connection() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            signature = db.execute("""SELECT md5(coalesce(string_agg(id || ':' || version, ',' ORDER BY id),'')) AS value
                                      FROM catalogue WHERE namespace=%s""", (namespace,)).fetchone()["value"]
            cached = self._catalogues.get(namespace)
            if cached and cached[0] == signature:
                return list(cached[1])
            rows = db.execute("""SELECT v.spec FROM catalogue c JOIN tool_versions v USING(id,version)
                                 WHERE c.namespace=%s ORDER BY c.id""", (namespace,)).fetchall()
        tools = tuple(Tool.model_validate(row["spec"]) for row in rows)
        self._catalogues[namespace] = (signature, tools)
        return list(tools)

    def missing_embeddings(self, tools, model):
        if not tools:
            return []
        ids = [t.id for t in tools]
        with self.connection() as db:
            existing = db.execute("SELECT id,version FROM embeddings WHERE model=%s AND id=ANY(%s)",
                                  (model, ids)).fetchall()
        known = {(r["id"], r["version"]) for r in existing}
        return [t for t in tools if (t.id, t.version) not in known]

    def save_embeddings(self, tools, model, vectors):
        with self.connection() as db, db.cursor() as cur:
            cur.executemany("INSERT INTO embeddings VALUES (%s,%s,%s,%s::vector) ON CONFLICT DO NOTHING",
                            [(t.id, t.version, model, str(list(map(float, vector))))
                             for t, vector in zip(tools, vectors, strict=True)])

    def nearest(self, tools, model, vector, count):
        pairs = [f"{t.id}:{t.version}" for t in tools]
        with self.connection() as db:
            return db.execute("""SELECT id, 1-(embedding <=> %s::vector) AS score FROM embeddings
                WHERE model=%s AND (id || ':' || version)=ANY(%s) ORDER BY score DESC,id LIMIT %s""",
                (str(list(map(float, vector))), model, pairs, count)).fetchall()

    def create(self, access, run_id, namespace, state):
        with self.connection() as db:
            return db.execute("""INSERT INTO runs(tenant,id,actor,namespace,status,state)
                VALUES(%s,%s,%s,%s,'running',%s) ON CONFLICT DO NOTHING RETURNING id""",
                (access.tenant, run_id, access.actor, namespace, Jsonb(state))).fetchone() is not None

    def run(self, access, run_id):
        with self.connection() as db:
            return db.execute("SELECT * FROM runs WHERE tenant=%s AND actor=%s AND id=%s",
                              (access.tenant, access.actor, run_id)).fetchone()

    @contextmanager
    def lock_run(self, access, run_id):
        with self.connection() as db:
            acquired = db.execute("SELECT pg_try_advisory_lock(hashtext(%s),hashtext(%s)) AS ok",
                                  (access.tenant, run_id)).fetchone()["ok"]
            db.commit()
            yield acquired

    def save(self, access, run_id, status, state):
        with self.connection() as db:
            db.execute("""UPDATE runs SET status=%s,state=%s,updated=now()
                WHERE tenant=%s AND actor=%s AND id=%s""",
                (status, Jsonb(state), access.tenant, access.actor, run_id))

    def step(self, access, run_id, step_id):
        with self.connection() as db:
            return db.execute("SELECT status,data FROM steps WHERE tenant=%s AND run_id=%s AND id=%s",
                              (access.tenant, run_id, step_id)).fetchone()

    def save_step(self, access, run_id, step_id, status, data):
        with self.connection() as db:
            db.execute("""INSERT INTO steps VALUES(%s,%s,%s,%s,%s)
                ON CONFLICT(tenant,run_id,id) DO UPDATE SET status=excluded.status,data=excluded.data""",
                (access.tenant, run_id, step_id, status, Jsonb(data)))

    def event(self, access, run_id, data):
        with self.connection() as db:
            db.execute("INSERT INTO events(tenant,run_id,data) VALUES(%s,%s,%s)",
                       (access.tenant, run_id, Jsonb(data)))

    def events(self, access, run_id, after=0):
        with self.connection() as db:
            return db.execute("""SELECT e.seq,e.data,e.created FROM events e JOIN runs r
                ON r.tenant=e.tenant AND r.id=e.run_id
                WHERE e.tenant=%s AND r.actor=%s AND e.run_id=%s AND e.seq>%s
                ORDER BY seq LIMIT 250""", (access.tenant, access.actor, run_id, after)).fetchall()

    def history(self, access, run_id=None):
        with self.connection() as db:
            return db.execute("""SELECT id,status,updated FROM runs
                WHERE tenant=%s AND actor=%s AND (%s::text IS NULL OR id=%s)
                ORDER BY updated DESC LIMIT 10""",
                (access.tenant, access.actor, run_id, run_id)).fetchall()

    def add_chunks(self, tenant, chunks, model, vectors):
        with self.connection() as db, db.cursor() as cur:
            cur.executemany("""INSERT INTO knowledge_chunks VALUES(%s,%s,%s,%s,%s,%s,%s::vector)
                ON CONFLICT(tenant,id,model) DO NOTHING""",
                [(tenant, chunk["id"], model, chunk["source"], chunk["section"], chunk["content"],
                  str(list(map(float, vector)))) for chunk, vector in zip(chunks, vectors, strict=True)])

    def knowledge(self, tenant, model, vector, limit):
        with self.connection() as db:
            return db.execute("""SELECT source,section,content FROM knowledge_chunks
                WHERE tenant IN ('public', %s) AND model=%s
                ORDER BY embedding <=> %s::vector,id LIMIT %s""",
                (tenant, model, str(list(map(float, vector))), limit)).fetchall()
