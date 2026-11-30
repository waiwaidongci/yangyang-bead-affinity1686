"""Persistence for physical color-card beads, claims and damage reports."""
from uuid import uuid4


def ensure_pool(conn, run_id, rows):
    """Idempotently materialize the run's bead pool. Returns True if created."""
    existing = conn.execute(
        "SELECT 1 FROM card_beads WHERE run_id=%s LIMIT 1", (run_id,),
    ).fetchone()
    if existing is not None:
        return False
    conn.executemany(
        """INSERT INTO card_beads
        (run_id, bead_id, group_id, swatch_distance, is_training, eligible)
        VALUES (%s,%s,%s,%s,%s,%s)""",
        [(run_id, row["bead_id"], row["group_id"], row["swatch_distance"],
          row["is_training"], row["eligible"]) for row in rows],
    )
    return True


def list_beads(conn, run_id):
    return conn.execute(
        "SELECT bead_id, group_id, swatch_distance, is_training, eligible, status "
        "FROM card_beads WHERE run_id=%s", (run_id,),
    ).fetchall()


def get_claim(conn, run_id, station, lock=False):
    clause = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT * FROM card_claims WHERE run_id=%s AND station=%s{clause}",
        (run_id, station),
    ).fetchone()


def list_claims(conn, run_id, lock=False):
    clause = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT * FROM card_claims WHERE run_id=%s ORDER BY confirmation_seq{clause}", (run_id,),
    ).fetchall()


def create_claim(conn, run_id, station, actor_id, request_key):
    return conn.execute(
        """INSERT INTO card_claims(id,run_id,station,request_key,created_by)
        VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT(created_by,request_key) DO NOTHING
        RETURNING *""",
        (uuid4(), run_id, station, request_key, actor_id),
    ).fetchone()


def get_claim_by_key(conn, actor_id, request_key):
    if request_key is None:
        return None
    return conn.execute(
        "SELECT * FROM card_claims WHERE created_by=%s AND request_key=%s",
        (actor_id, request_key),
    ).fetchone()


def list_lines(conn, claim_id):
    return conn.execute(
        "SELECT group_id, bead_id, swatch_distance, state "
        "FROM card_claim_lines WHERE claim_id=%s ORDER BY group_id", (claim_id,),
    ).fetchall()


def replace_lines(conn, claim_id, run_id, lines):
    conn.execute("DELETE FROM card_claim_lines WHERE claim_id=%s", (claim_id,))
    conn.executemany(
        """INSERT INTO card_claim_lines
        (claim_id, run_id, group_id, bead_id, swatch_distance, state)
        VALUES (%s,%s,%s,%s,%s,%s)""",
        [(claim_id, run_id, line["group_id"], line["bead_id"],
          line["swatch_distance"], line["state"]) for line in lines],
    )


def update_claim_status(conn, claim_id, status):
    conn.execute(
        "UPDATE card_claims SET status=%s, updated_at=now() WHERE id=%s", (status, claim_id),
    )


def sync_bead_statuses(conn, run_id):
    """Mark used eligible beads issued and healthy eligible beads available."""
    conn.execute(
        """UPDATE card_beads b SET status='issued'
        WHERE b.run_id=%s AND b.eligible AND EXISTS (
            SELECT 1 FROM card_claim_lines l
            WHERE l.run_id=b.run_id AND l.bead_id=b.bead_id
        )""", (run_id,),
    )
    conn.execute(
        """UPDATE card_beads b SET status='available'
        WHERE b.run_id=%s AND b.eligible AND b.status <> 'damaged' AND NOT EXISTS (
            SELECT 1 FROM card_claim_lines l
            WHERE l.run_id=b.run_id AND l.bead_id=b.bead_id
        )""", (run_id,),
    )


def get_bead(conn, run_id, bead_id, lock=False):
    clause = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT * FROM card_beads WHERE run_id=%s AND bead_id=%s{clause}",
        (run_id, bead_id),
    ).fetchone()


def mark_damaged(conn, run_id, bead_id):
    conn.execute(
        "UPDATE card_beads SET status='damaged' WHERE run_id=%s AND bead_id=%s",
        (run_id, bead_id),
    )


def record_damage(conn, run_id, bead_id, actor_id, note):
    return conn.execute(
        """INSERT INTO card_damage_reports(run_id, bead_id, reporter_id, note)
        VALUES (%s,%s,%s,%s)
        ON CONFLICT(run_id, bead_id) DO NOTHING RETURNING id""",
        (run_id, bead_id, actor_id, note),
    ).fetchone()


def list_damage(conn, run_id):
    return conn.execute(
        """SELECT d.id, d.bead_id, d.note, d.created_at, u.username AS reporter
        FROM card_damage_reports d LEFT JOIN users u ON u.id=d.reporter_id
        WHERE d.run_id=%s ORDER BY d.id""", (run_id,),
    ).fetchall()
