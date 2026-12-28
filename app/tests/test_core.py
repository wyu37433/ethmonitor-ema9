import ast
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

from ethmonitor.config import load,validate,save,private_address
from ethmonitor.engine import Engine,checked_rows,is_muted,pattern
from ethmonitor.legacy_v1 import signal,verified_closed_rows
from ethmonitor.runtime import channel_live,fault,run
from ethmonitor.store import Store
from ethmonitor.voip import VoIP,render_call,publish

ROOT=Path(__file__).resolve().parents[1]

def candles(price=90,period='5m',offset=0):
    step=300000 if period=='5m' else 1800000
    out=[[offset+i*step,100,101,99,100,0,offset+(i+1)*step-1] for i in range(499)]
    out.append([offset+499*step,price,price,price,price,0,offset+500*step-1])
    return out

def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.path=self.root/'state.sqlite3';self.s=Store(self.path);self.c=load(ROOT/'config.example.json');self.e=Engine(self.s)
    def tearDown(self):self.s.close();self.tmp.cleanup()
    def live(self):self.c['notifications'].update(feishu_enabled=True,voip_enabled=True)
    def event(self,now=100,price=90,symbol='ETHUSDT',period='5m',offset=0):
        return self.e.process(symbol,period,candles(price,period,offset),self.c,now)
    def test_v1_strict_touch(self):self.assertIsNone(signal([[i,100,100,100,100,0,i+1] for i in range(500)])[0])
    def test_v1_directions(self):self.assertEqual(signal(candles(90))[0],'BELOW');self.assertEqual(signal(candles(110))[0],'ABOVE')
    def test_v1_warmup(self):
        with self.assertRaises(ValueError):signal(candles()[:199])
    def test_v1_function_hashes(self):
        expected=json.loads((ROOT/'evidence/v1-function-hashes.json').read_text())
        src=(ROOT/'ethmonitor/legacy_v1.py').read_text();tree=ast.parse(src)
        for n in tree.body:
            if isinstance(n,ast.FunctionDef):self.assertEqual(hashlib.sha256(ast.get_source_segment(src,n).encode()).hexdigest(),expected[n.name])
    def test_open_candle_excluded(self):
        rows=candles();self.assertEqual(len(checked_rows(rows,rows[-1][0]+10,'5m')),499)
    def test_future_candle_rejected(self):
        r=candles()
        with self.assertRaises(ValueError):checked_rows(r,r[-1][0]-1,'5m')
    def test_gap_rejected(self):
        r=candles();r[1][0]+=1
        with self.assertRaises(ValueError):checked_rows(r,r[-1][0]+10,'5m')
    def test_nan_rejected(self):
        r=candles();r[1][4]=float('nan')
        with self.assertRaises(ValueError):checked_rows(r,r[-1][0]+10,'5m')
    def test_bad_ohlc_rejected(self):
        r=candles();r[1][3]=200
        with self.assertRaises(ValueError):checked_rows(r,r[-1][0]+10,'5m')
    def test_wrong_timeframe_rejected(self):
        r=candles()
        with self.assertRaises(ValueError):checked_rows(r,r[-1][0]+10,'30m')
    def test_symbol_namespacing(self):
        self.event(symbol='ETHUSDT');self.event(symbol='BTCUSDT');self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM markets').fetchone()[0],2)
    def test_period_namespacing(self):
        self.event(period='5m');self.event(period='30m');self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM events').fetchone()[0],2)
    def test_same_candle_dedup(self):self.assertEqual(len(self.event()),1);self.assertEqual(self.event(),[])
    def test_old_candle_not_reprocessed(self):
        self.event(offset=300000);self.assertEqual(self.event(),[])
    def test_same_direction_not_realerted(self):
        self.event();self.assertEqual(self.event(offset=300000),[])
    def test_neutral_does_not_reset_alternation(self):
        self.event();self.event(price=100,offset=300000);self.assertEqual(self.event(offset=600000),[]);self.assertEqual(len(self.event(price=110,offset=900000)),1)
    def test_neutral_snapshot_distinct_from_last_alert(self):
        self.event();self.event(price=100,offset=300000);r=self.s.db.execute('SELECT direction,last_signal FROM markets').fetchone();self.assertEqual(r['direction'],'BELOW');self.assertIsNone(r['last_signal'])
    def test_restart_dedup(self):
        self.event();self.s.close();self.s=Store(self.path);self.e=Engine(self.s);self.assertEqual(self.event(),[])
    def test_independent_channel_counts(self):
        self.live();self.event();r=self.s.db.execute('SELECT channel,COUNT(*) n FROM deliveries GROUP BY channel').fetchall();self.assertEqual({x['channel']:x['n'] for x in r},{'feishu':5,'voip':1})
    def test_disabled_default_suppresses(self):
        self.event();self.assertIsNone(self.s.claim('feishu',100));self.assertIsNone(self.s.claim('voip',100))
    def test_repeat_two_second_schedule(self):
        self.live();self.event();r=self.s.db.execute("SELECT due FROM deliveries WHERE channel='feishu' ORDER BY ordinal").fetchall();self.assertEqual([x[0] for x in r],[100,102,104,106,108])
    def test_spacing_uses_actual_delivery_time(self):
        self.live();self.event();r=self.s.claim('feishu',105);self.s.finish(r,'sent',now=110,interval=2);self.assertIsNone(self.s.claim('feishu',111));self.assertIsNotNone(self.s.claim('feishu',112))
    def test_text_failure_does_not_block_phone(self):
        self.live();self.event();r=self.s.claim('feishu',100);self.s.finish(r,'pending','timeout',now=100);self.assertIsNotNone(self.s.claim('voip',100))
    def test_lease_prevents_double_claim(self):
        self.live();self.event();self.assertIsNotNone(self.s.claim('feishu',100));other=Store(self.path)
        try:self.assertIsNone(other.claim('feishu',100))
        finally:other.close()
    def test_old_worker_cannot_commit_new_lease(self):
        self.live();self.event();old=self.s.claim('feishu',100);new=self.s.claim('feishu',281);self.assertIsNotNone(new);self.assertFalse(self.s.finish(old,'sent',now=282))
    def test_expired_not_delivered(self):
        self.live();self.event();self.assertIsNone(self.s.claim('feishu',1000))
    def test_restart_preserves_stable_text_id(self):
        self.live();self.event();r=self.s.claim('feishu',100);new=self.s.claim('feishu',281);self.assertEqual(r['id'],new['id'])
    def test_voip_lost_claim_becomes_unknown(self):
        self.live();self.event();r=self.s.claim('voip',100);self.assertIsNone(self.s.claim('voip',281));self.assertEqual(self.s.db.execute('SELECT status FROM deliveries WHERE id=?',(r['id'],)).fetchone()[0],'unknown')
    def test_atomic_event_rollback(self):
        self.live()
        with patch.object(self.s,'record_event',side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):self.event()
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM markets').fetchone()[0],0)
    def test_mute_range_inclusive_overlap(self):
        self.c['mute_ranges']=[dict(id='m',symbol='ETHUSDT',period='5m',enabled=True,lower=90,upper=91)];self.live();self.event();self.assertEqual(self.s.db.execute('SELECT muted FROM events').fetchone()[0],1);self.assertIsNone(self.s.claim('voip',100))
    def test_point_crossing(self):
        self.c['points']=[dict(id='p',symbol='ETHUSDT',period='5m',enabled=True,price=95,direction='down')];self.event();self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM events WHERE kind='point:p'").fetchone()[0],1)
    def test_no_undefined_customer_patterns(self):
        self.assertEqual(self.c['patterns'],[]);self.c['patterns']=[dict(id='p',symbol='ETHUSDT',period='5m',enabled=True,type='customer_unknown')]
        with self.assertRaises(ValueError):validate(self.c)
    def test_engulfing_optional(self):
        self.assertTrue(pattern('bullish_engulfing',[0,100,101,89,90],[1,89,102,88,101]));self.assertFalse(pattern('bearish_engulfing',[0,100,101,89,90],[1,89,102,88,101]))
    def test_trading_rejected(self):
        self.c['trading_enabled']=True
        with self.assertRaises(ValueError):validate(self.c)
    def test_voip_command_injection_rejected(self):
        self.c['voip']['endpoint']='9001\nApplication: System'
        with self.assertRaises(ValueError):validate(self.c)
    def test_nonfinite_config_rejected(self):
        self.c['poll_seconds']=float('nan')
        with self.assertRaises(ValueError):validate(self.c)
    def test_string_repeat_rejected(self):
        self.c['notifications']['repeat']='5'
        with self.assertRaises(ValueError):validate(self.c)
    def test_boolean_integer_rejected(self):
        self.c['notifications']['repeat']=True
        with self.assertRaises(ValueError):validate(self.c)
    def test_immutable_unknown_fields_rejected(self):
        self.c['unknown']=1
        with self.assertRaises(ValueError):validate(self.c)
    def test_atomic_config_save(self):
        p=self.root/'config.json';save(p,self.c);self.assertEqual(load(p),self.c);self.assertEqual(p.stat().st_mode&0o777,0o640)
    def test_master_gate(self):
        self.live()
        with patch.dict(os.environ,{},clear=True):self.assertFalse(channel_live(self.c,'voip'))
        with patch.dict(os.environ,{'EM_LIVE_NOTIFICATIONS':'YES'}):self.assertTrue(channel_live(self.c,'voip'))
    def test_fault_only_transition_and_recovery(self):
        self.c['fault_policy']={'failure_seconds':0,'recovery_seconds':0}  # explicit immediate-policy compatibility
        self.live();self.c['alert_routes']['fault']='feishu';fault(self.s,'test',False,self.c,now=100);fault(self.s,'test',False,self.c,now=101);fault(self.s,'test',True,self.c,now=102)
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM events').fetchone()[0],2);self.assertIsNone(self.s.claim('voip',102))
    def test_private_sip_binding(self):
        self.assertEqual(private_address('10.77.0.1'),'10.77.0.1')
        for ip in ['0.0.0.0','1.1.1.1','224.0.0.1']:
            with self.assertRaises(ValueError):private_address(ip)
    def test_call_file_bounded_no_retry(self):
        text=render_call('a'*32,self.c['voip']);self.assertIn('MaxRetries: 0\n',text);self.assertIn('PJSIP/9001',text);self.assertNotIn('System',text)
    def test_call_id_injection_rejected(self):
        with self.assertRaises(ValueError):render_call('a\nContext: invalid',self.c['voip'])
    def test_atomic_spool_no_overwrite(self):
        sp=self.root/'out';st=self.root/'tmp';sp.mkdir();st.mkdir();publish('a'*32,self.c['voip'],sp,st)
        with self.assertRaises(FileExistsError):publish('a'*32,self.c['voip'],sp,st)
        self.assertEqual(len(list(sp.iterdir())),1);self.assertEqual(list(st.iterdir()),[])
    def setup_call(self):
        self.live();self.event();r=self.s.claim('voip',100)
        for n in ('out','tmp','done','receipts'):(self.root/n).mkdir()
        v=VoIP(self.s,self.root/'out',self.root/'tmp',self.root/'done',self.root/'receipts');v.submit(r,self.c,now=100)
        cid=self.s.db.execute('SELECT id FROM calls').fetchone()[0];return v,r,cid
    def test_submission_is_not_success(self):
        _,r,_=self.setup_call();self.assertEqual(self.s.db.execute('SELECT status FROM deliveries WHERE id=?',(r['id'],)).fetchone()[0],'submitted')
    def test_playback_receipt_completion(self):
        v,r,cid=self.setup_call();(self.root/'receipts'/f'{cid}.json').write_text(json.dumps(dict(call_id=cid,answered=True,playback_complete=True,ended=True)));v.reconcile(self.c,now=120)
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'completed');self.assertEqual(self.s.db.execute('SELECT status FROM deliveries WHERE id=?',(r['id'],)).fetchone()[0],'sent')
    def test_archive_completed_not_audio_proof(self):
        v,r,cid=self.setup_call();(self.root/'done'/f'ethmonitor-{cid}.call').write_text('Status: Completed\n');v.reconcile(self.c,now=120)
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'submitted')
    def test_no_answer_terminal(self):
        v,r,cid=self.setup_call();(self.root/'done'/f'ethmonitor-{cid}.call').write_text('Status: Failed\n');v.reconcile(self.c,now=120);self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'failed_no_answer_or_error')
    def test_ambiguous_call_not_redialled(self):
        v,r,cid=self.setup_call();v.reconcile(self.c,now=300);self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'unknown');self.assertIsNone(self.s.claim('voip',301))
    def test_daily_call_budget(self):
        self.live();self.c['voip']['daily_limit']=0;self.event();r=self.s.claim('voip',100);self.assertIsNone(self.s.reserve_call(r,self.c,100));self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM calls').fetchone()[0],0)
    def test_cooldown(self):
        v,r,cid=self.setup_call();self.event(price=110,offset=300000,now=120);r2=self.s.claim('voip',120);self.assertIsNone(self.s.reserve_call(r2,self.c,120))
    def test_agi_receipt_accumulates(self):
        m=module('agi',ROOT/'deploy/agi_status.py');m.record(self.root,'b'*32,'answered');m.record(self.root,'b'*32,'playback_complete');m.record(self.root,'b'*32,'ended','16');r=json.loads((self.root/('b'*32+'.json')).read_text());self.assertTrue(r['playback_complete']);self.assertTrue(r['ended']);self.assertEqual(r['hangup_cause'],16)
    def test_recording_pcm(self):
        with wave.open(str(ROOT/'recordings/ethmonitor.wav')) as w:self.assertEqual((w.getnchannels(),w.getframerate(),w.getsampwidth(),w.getcomptype()),(1,8000,2,'NONE'));self.assertGreater(w.getnframes(),8000)
    def test_isolated_asterisk_renderer(self):
        m=module('renderer',ROOT/'deploy/render_asterisk.py');dest=self.root/'asterisk';m.render(dest,'10.77.0.1');text=(dest/'pjsip.conf').read_text();self.assertIn('bind=10.77.0.1:5068',text);self.assertIn('bind_rtp_to_media_address=yes',text);self.assertEqual((self.root/'sip-account.private.txt').stat().st_mode&0o777,0o600)
    def test_no_legacy_phone_or_trade_endpoint(self):
        text='\n'.join(p.read_text() for p in (ROOT/'ethmonitor').glob('*.py'))
        self.assertNotIn('/urgent_'+'phone',text);self.assertNotIn('/fapi/v1/'+'order',text)

if __name__=='__main__':unittest.main()
