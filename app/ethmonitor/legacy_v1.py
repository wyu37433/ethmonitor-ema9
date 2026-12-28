"""V1 functions copied unchanged; provenance: evidence/v1-sha256.json."""

def signal(rows):
    if len(rows)<200: raise ValueError('Insufficient warmup')
    ema=float(rows[0][4])
    for row in rows[1:]: ema=0.2*float(row[4])+0.8*ema
    high, low = float(rows[-1][2]), float(rows[-1][3])
    return ('BELOW' if high<ema else 'ABOVE' if low>ema else None), ema

def verified_closed_rows(rows, server_ms):
    if not isinstance(rows, list) or len(rows) < 201:
        raise ValueError("Insufficient candles")
    current = rows[-1]
    closed = rows[-2]
    if not (int(current[0]) <= server_ms <= int(current[6])):
        raise ValueError("Invalid current candle")
    if server_ms <= int(closed[6]):
        raise ValueError("Candle not closed")
    return rows[:-1]
