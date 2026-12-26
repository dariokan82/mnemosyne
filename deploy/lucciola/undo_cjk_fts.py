"""Make a database opened by upstream >= 4.2.5 writable by an older image again.

4.2.5 (upstream #1402) replaces the six FTS triggers with ones that call
cjk_bigram(), a Python function only the newer code registers. An older image
can still read such a file, but every write fails with "no such function:
cjk_bigram". This puts the 4.2.0 triggers back, rebuilds both FTS indexes from
the stored text and drops the version marker, so a later upgrade migrates
again. No memory row is touched. The extra consolidated_facts column 4.2.5
adds is nullable and harmless to old code, and stays.

BOTH containers must be stopped first. Run in any mnemosyne image:

  docker run --rm --user 1000:1000 --entrypoint python \
    -v /srv/mnemosyne/data:/data \
    -v ~/src/mnemosyne/deploy/lucciola/undo_cjk_fts.py:/undo.py:ro \
    mnemosyne-mcp:4.2.x-rollback /undo.py
"""
import pathlib
import sqlite3
import sys

TRIGGERS = {
    "em_ai": """CREATE TRIGGER em_ai AFTER INSERT ON episodic_memory BEGIN
            INSERT INTO fts_episodes(rowid, content) VALUES (new.rowid, new.content);
        END""",
    "em_ad": """CREATE TRIGGER em_ad AFTER DELETE ON episodic_memory BEGIN
            INSERT INTO fts_episodes(fts_episodes, rowid, content) VALUES ('delete', old.rowid, old.content);
        END""",
    "em_au": """CREATE TRIGGER em_au AFTER UPDATE ON episodic_memory BEGIN
            INSERT INTO fts_episodes(fts_episodes, rowid, content) VALUES ('delete', old.rowid, old.content);
            INSERT INTO fts_episodes(rowid, content) VALUES (new.rowid, new.content);
        END""",
    "wm_ai": """CREATE TRIGGER wm_ai AFTER INSERT ON working_memory BEGIN
            INSERT INTO fts_working(id, content) VALUES (new.id, new.content);
        END""",
    "wm_ad": """CREATE TRIGGER wm_ad AFTER DELETE ON working_memory BEGIN
            DELETE FROM fts_working WHERE id = old.id;
        END""",
    "wm_au": """CREATE TRIGGER wm_au AFTER UPDATE OF content ON working_memory BEGIN
            DELETE FROM fts_working WHERE id = old.id;
            INSERT INTO fts_working(id, content) VALUES (new.id, new.content);
        END""",
}

data = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/data")
if not (data / "mnemosyne.db").is_file():
    sys.exit(f"no {data}/mnemosyne.db")
for db in [data / "mnemosyne.db"] + sorted(data.glob("banks/*/mnemosyne.db")):
    conn = sqlite3.connect(db, isolation_level=None, timeout=10)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'cjk_fts_schema'").fetchone():
        print(f"{db}: not migrated, nothing to undo")
        conn.close()
        continue
    conn.execute("BEGIN IMMEDIATE")
    try:
        for name, sql in TRIGGERS.items():
            conn.execute(f"DROP TRIGGER IF EXISTS {name}")
            conn.execute(sql)
        conn.execute("INSERT INTO fts_episodes(fts_episodes) VALUES ('rebuild')")
        conn.execute("DELETE FROM fts_working")
        conn.execute("INSERT INTO fts_working(id, content) SELECT id, content FROM working_memory")
        conn.execute("DROP TABLE cjk_fts_schema")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
    print(f"{db}: old triggers back, indexes rebuilt, integrity {ok}")
    conn.close()
    if ok != "ok":
        sys.exit(1)
