"""First observations per candle and provider-acceptance timestamps.

Provider acceptance is not evidence of user display or reading.
"""
def initialize(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS close_timings(
      symbol TEXT, period TEXT, candle_open INTEGER, closed_at REAL,
      fetched_at REAL, computed_at REAL, fetch_ms REAL, compute_ms REAL,
      PRIMARY KEY(symbol,period,candle_open));
    CREATE TABLE IF NOT EXISTS delivery_receipts(
      delivery_id TEXT PRIMARY KEY, accepted_at REAL);
    ''')


def observed(db,symbol,period,row,fetched_at,computed_at,fetch_ms,compute_ms):
    db.execute('INSERT OR IGNORE INTO close_timings VALUES(?,?,?,?,?,?,?,?)',
       (symbol,period,int(row[0]),(int(row[6])+1)/1000,fetched_at,computed_at,fetch_ms,compute_ms))
    db.execute('DELETE FROM close_timings WHERE computed_at<?',(computed_at-7*86400,))
