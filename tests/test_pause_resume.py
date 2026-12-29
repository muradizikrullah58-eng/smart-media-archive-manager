"""Test real pause/resume checkpointing stored in SQLite."""

import json
import threading
import time


def test_scanner_pause_and_resume_checkpoint(temp_env):
    scanner = temp_env["scanner"]
    drive_d = temp_env["drive_d"]
    did = temp_env["drive_d_id"]

    # Create a paused session manually with saved queue of two real subfolders
    sub1 = str(drive_d / "Donghua")
    sub2 = str(drive_d / "Anime")
    with temp_env["db"].connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO scan_sessions
                (drive_id, scan_type, status, started_at, updated_at, dirs_queue_json, processed_dirs, processed_files)
            VALUES (?, 'full', 'paused', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00', ?, 1, 0)
            """,
            (did, json.dumps([sub1, sub2], ensure_ascii=False)),
        )
        sid = int(cur.lastrowid)

    # Resume session asynchronously and wait until finished
    resumed_id = scanner.resume_session_async(sid)
    assert resumed_id == sid
    deadline = time.time() + 10.0
    while scanner.is_running() and time.time() < deadline:
        time.sleep(0.1)

    with temp_env["db"].connect() as conn:
        row = conn.execute("SELECT * FROM scan_sessions WHERE id = ?", (sid,)).fetchone()
    assert row["status"] == "completed"
    assert row["processed_files"] >= 4
    assert row["processed_dirs"] >= 3  # 1 prior + Donghua + Anime + subfolders
