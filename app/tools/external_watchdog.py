#!/usr/bin/env python3
"""Run on a different host. Exit code supports an existing external alert system.
No orders, messages or calls are sent by this probe. Token is read from environment.
"""
import argparse,json,os,urllib.request,urllib.error
p=argparse.ArgumentParser();p.add_argument('--url',required=True);p.add_argument('--token-env',default='EM_PROBE_TOKEN');a=p.parse_args()
if not a.url.startswith('https://') and not a.url.startswith('http://127.0.0.1:'):raise SystemExit('HTTPS required outside loopback')
token=os.getenv(a.token_env,'')
if len(token)<32:raise SystemExit('Probe credential missing')
try:
 r=urllib.request.urlopen(urllib.request.Request(a.url.rstrip('/')+'/api/health',headers={'Authorization':'Bearer '+token}),timeout=12);d=json.load(r);print(json.dumps({'ok':bool(d.get('ok')),'checked_components':len(d.get('components',[]))}));raise SystemExit(0 if d.get('ok') else 1)
except (urllib.error.URLError,TimeoutError,ValueError):print('{"ok":false,"reason":"unreachable_or_invalid"}');raise SystemExit(1)
