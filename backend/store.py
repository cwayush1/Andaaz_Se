"""A small, durable job queue and private cookbook for a single worker."""

import json
import re
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

from .models import Edit


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.clips = root / "clips"

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.root / "recipes.sqlite3", timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    def start(self):
        self.clips.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS recipes (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL,
                updated REAL NOT NULL, title TEXT NOT NULL, cook TEXT NOT NULL,
                state TEXT NOT NULL, phase TEXT NOT NULL DEFAULT '', revision INTEGER DEFAULT 1,
                request TEXT, result TEXT, error TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS library ON recipes(owner, updated)")
            # Never resubmit a potentially billable inference call after a crash.
            db.execute("""UPDATE recipes SET state='failed', error='Processing was interrupted. Please upload again.',
                       request=NULL WHERE state='running'""")
            live = {
                r[0]
                for r in db.execute("SELECT id FROM recipes WHERE state IN ('queued','ready')")
            }
        for path in self.clips.iterdir():
            if (
                re.fullmatch("[0-9a-f]{32}", path.name)
                and path.is_dir()
                and path.name not in live
            ):
                shutil.rmtree(path, ignore_errors=True)

    def enqueue(self, key, owner, title, cook, options):
        now = time.time()
        with self.connect(True) as db:
            total, active = db.execute(
                """SELECT count(*),count(*) FILTER(WHERE state IN ('queued','running'))
                                             FROM recipes WHERE owner=?""",
                (owner,),
            ).fetchone()
            if active >= 2 or total >= 40:
                raise HTTPException(
                    429,
                    "Wait for a draft to finish or remove an older recipe (40 per cookbook).",
                )
            if (
                db.execute(
                    "SELECT count(*) FROM recipes WHERE state IN ('queued','running')"
                ).fetchone()[0]
                >= 10
            ):
                raise HTTPException(503, "The kitchen is busy. Please try again in a minute.")
            db.execute(
                """INSERT INTO recipes (id,owner,created,updated,title,cook,state,request)
                           VALUES (?,?,?,?,?,?,'queued',?)""",
                (key, owner, now, now, title, cook, json.dumps(options)),
            )

    def claim(self):
        with self.connect(True) as db:
            row = db.execute(
                "SELECT * FROM recipes WHERE state='queued' ORDER BY created LIMIT 1"
            ).fetchone()
            if row:
                db.execute("UPDATE recipes SET state='running' WHERE id=?", (row["id"],))
                return dict(row)

    def phase(self, key, phase):
        with self.connect() as db:
            db.execute("UPDATE recipes SET phase=? WHERE id=?", (phase, key))

    def finish(self, key, result=None, error=None):
        with self.connect() as db:
            db.execute(
                """UPDATE recipes SET state=?,phase='',updated=?,request=NULL,
                       result=?,error=?,title=COALESCE(?,title) WHERE id=?""",
                (
                    "failed" if error else "ready",
                    time.time(),
                    json.dumps(result) if result else None,
                    error,
                    result["title"] if result else None,
                    key,
                ),
            )
        if error:
            shutil.rmtree(self.clips / key, ignore_errors=True)

    def list(self, owner):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    """SELECT id,state,updated,phase,title,cook,error FROM
                          recipes WHERE owner=? ORDER BY updated DESC""",
                    (owner,),
                )
            ]

    @staticmethod
    def _row(db, owner, key):
        row = db.execute(
            """SELECT id,state,phase,title,cook,revision,updated,result,error
                          FROM recipes WHERE owner=? AND id=?""",
            (owner, key),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Recipe not found in this cookbook.")
        return dict(row)

    def get(self, owner, key):
        with self.connect() as db:
            row = self._row(db, owner, key)
        if row["result"]:
            row.update(json.loads(row.pop("result")))
        return row

    def update(self, owner, key, edit: Edit):
        with self.connect(True) as db:
            row = self._row(db, owner, key)
            if row["state"] != "ready" or row["revision"] != edit.revision:
                raise HTTPException(409, "This recipe changed. Reload it before editing again.")
            result = json.loads(row["result"])
            steps = []
            for item in edit.steps:
                if item.moment > result["duration"] or (
                    item.source is not None and item.source >= len(result["sources"])
                ):
                    raise HTTPException(422, "A selected moment is outside the clip.")
                steps.append(item.model_dump())
            result.update(
                title=edit.title,
                steps=steps,
                ingredients=[x.model_dump() for x in edit.ingredients],
            )
            db.execute(
                """UPDATE recipes SET title=?,cook=?,revision=revision+1,updated=?,result=? WHERE id=?""",
                (edit.title, edit.cook, time.time(), json.dumps(result), key),
            )
        return self.get(owner, key)

    def remove(self, owner, key):
        with self.connect(True) as db:
            row = self._row(db, owner, key)
            if row["state"] == "running":
                raise HTTPException(
                    409, "Wait for processing to finish before deleting this clip."
                )
            db.execute("DELETE FROM recipes WHERE id=?", (key,))
        shutil.rmtree(self.clips / key, ignore_errors=True)

    def expire(self, days):
        with self.connect(True) as db:
            expired = db.execute(
                """DELETE FROM recipes WHERE updated<? AND state IN ('ready','failed')
                                   RETURNING id""",
                (time.time() - 86400 * days,),
            ).fetchall()
        for row in expired:
            shutil.rmtree(self.clips / row["id"], ignore_errors=True)
