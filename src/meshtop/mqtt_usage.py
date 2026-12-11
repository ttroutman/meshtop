"""Local MQTT handoffs recorded by openHop in the ten completed UTC minutes."""

import sqlite3
import time
from contextlib import closing
from pathlib import Path


def read_usage(path: Path) -> dict[str, int]:
    """Count accepted messages (including status) by configured broker name.

    The last active bucket is its UTC start in Unix seconds. Neither metric
    proves delivery or a current connection. Coverage counts recorded collector
    minutes, independent of MQTT activity. Omitted keys mean unavailable.
    """
    end = int(time.time() // 60) * 60
    window = (end - 600, end)
    result = {}
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            # Keep reads in one short snapshot. Cap work even if an old
            # installation lacks the upstream index on network_usage.bucket.
            deadline = time.monotonic() + 0.2
            db.set_progress_handler(lambda: time.monotonic() > deadline, 1000)
            db.execute("BEGIN")
            if db.execute("""SELECT 1 FROM sqlite_master WHERE type='table'
                             AND name='network_usage_coverage'""").fetchone():
                count, = db.execute("""
                    SELECT count(DISTINCT bucket) FROM network_usage_coverage
                    WHERE bucket >= ? AND bucket < ?
                      AND typeof(bucket)='integer' AND bucket % 60 = 0
                """, window).fetchone()
                result["mqtt_coverage_minutes"] = count

            rows = db.execute("""
                SELECT lower(n.name), sum(u.messages),
                       max(CASE WHEN u.messages > 0 THEN u.bucket END)
                FROM network_usage AS u
                JOIN network_usage_names AS n ON n.kind=u.kind AND n.source=u.source
                WHERE u.kind='mqtt' AND u.bucket >= ? AND u.bucket < ?
                  AND lower(n.name) IN ('meshtexas','comchan')
                GROUP BY lower(n.name)
                HAVING min(typeof(u.messages)='integer' AND u.messages >= 0
                           AND typeof(u.bucket)='integer' AND u.bucket % 60=0)
            """, window)
            for broker, messages, last in rows:
                result[f"mqtt_{broker}_messages_10m"] = messages
                if last is not None:
                    result[f"mqtt_{broker}_last_bucket"] = last
    except (sqlite3.Error, OSError):
        return {}
    return result
