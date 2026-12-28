"""Only read-only public Binance USD-M market endpoints. No API key or order API."""
import json,logging,time
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from email.utils import parsedate_to_datetime
from .engine import checked_rows

BASE='https://fapi.binance.com'
_COOLDOWN_UNTIL=0.0
_COOLDOWN_STORE=None

def configure_cooldown(path):
    global _COOLDOWN_STORE
    from .market_cooldown import Cooldown
    _COOLDOWN_STORE=Cooldown(path) if path and str(path)!=':memory:' else None

class MarketRateLimited(ValueError):
    code='market_rate_limited'

def _retry_delay(value,now):
    try:
        delay=float(value)
    except (ValueError,TypeError):
        try:delay=parsedate_to_datetime(value).timestamp()-now
        except (ValueError,TypeError,OverflowError):delay=60
    import math
    return max(60,delay) if math.isfinite(delay) else 60

def get(path,params=None):
    global _COOLDOWN_UNTIL
    if time.monotonic()<_COOLDOWN_UNTIL:raise MarketRateLimited('Public API cooling down')
    if _COOLDOWN_STORE is not None:
        remaining=_COOLDOWN_STORE.remaining(time.time())
        if remaining>0:
            _COOLDOWN_UNTIL=max(_COOLDOWN_UNTIL,time.monotonic()+remaining)
            raise MarketRateLimited('Public API cooling down')
    url=BASE+path+('?' + urlencode(params) if params else '')
    req=Request(url,headers={'User-Agent':'ETHMonitor/3.0-staging','Accept':'application/json'})
    try:
        with urlopen(req,timeout=12) as response:
            raw=response.read(2000001)
            if len(raw)>2000000:raise ValueError('Market response too large')
            return json.loads(raw)
    except HTTPError as exc:
        if exc.code in (418,429):
            now=time.time();delay=_retry_delay(exc.headers.get('Retry-After') if exc.headers else None,now)
            _COOLDOWN_UNTIL=time.monotonic()+delay
            exc.close()
            if _COOLDOWN_STORE is not None:_COOLDOWN_STORE.extend(now,delay)
            raise MarketRateLimited('Public API cooling down') from None
        raise

class MarketValidationError(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)

VALIDATION_CODES={'Invalid current candle':'candle_boundary_mismatch','Candle not closed':'unclosed_candle','Insufficient candles':'insufficient_candles','Too many candles':'oversized_candles','Malformed candle':'malformed_candle','Invalid OHLC':'invalid_ohlc','Candle gap or interval mismatch':'candle_gap','Stale market':'stale_market'}
def fetch(symbol,period,policy=None):
    policy=policy or {'attempts':2,'delay_seconds':0.25}
    started=time.monotonic()
    for attempt in range(policy['attempts']):
        server=get('/fapi/v1/time')['serverTime']
        rows=get('/fapi/v1/klines',{'symbol':symbol,'interval':period,'limit':500})
        try:
            result=checked_rows(rows,int(server),period)
            if attempt:logging.warning('market_check reason=boundary_retry_recovered attempts=%d elapsed_ms=%.1f',attempt+1,(time.monotonic()-started)*1000)
            return result
        except ValueError as exc:
            code=VALIDATION_CODES.get(str(exc),'invalid_market_data');near=False
            if code=='candle_boundary_mismatch':
                try:
                    low,high=int(rows[-1][0]),int(rows[-1][6]);stamp=int(server)
                    near=(0<low-stamp<=2000 or 0<stamp-high<=2000)
                except (ValueError,TypeError,IndexError):pass
            logging.warning('market_check reason=%s attempt=%d elapsed_ms=%.1f',code,attempt+1,(time.monotonic()-started)*1000)
            if not near or attempt+1>=policy['attempts']:raise MarketValidationError(code) from None
            time.sleep(policy['delay_seconds'])
    raise MarketValidationError('invalid_market_data')


def price(symbol):
    import math
    value=float(get('/fapi/v1/ticker/price',{'symbol':symbol})['price'])
    if not math.isfinite(value) or value<=0:raise ValueError('Invalid ticker')
    return value
