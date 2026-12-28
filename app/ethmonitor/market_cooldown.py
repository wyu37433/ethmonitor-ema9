"""Shared persistent cooldown for public-market workers; errors fail closed."""
import sqlite3
from pathlib import Path

class Cooldown:
    def __init__(self,path):
        self.uri=Path(path).resolve().as_uri()+'?mode=rw'
        db=self.connect()
        try:
            db.execute('CREATE TABLE IF NOT EXISTS market_cooldown(id INTEGER PRIMARY KEY CHECK(id=1),until_wall REAL NOT NULL,observed_wall REAL NOT NULL)')
            db.commit()
        finally:db.close()
    def connect(self):return sqlite3.connect(self.uri,uri=True,timeout=5)
    def remaining(self,now):
        db=self.connect()
        try:
            row=db.execute('SELECT until_wall,observed_wall FROM market_cooldown WHERE id=1').fetchone()
            if row is None:return 0
            # Backward clock changes cannot shorten the saved cooldown.
            return max(0,row[0]-now)
        finally:db.close()
    def extend(self,now,delay):
        db=self.connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT INTO market_cooldown VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET until_wall=MAX(until_wall,excluded.until_wall),observed_wall=MAX(observed_wall,excluded.observed_wall)',(now+delay,now))
            db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()
