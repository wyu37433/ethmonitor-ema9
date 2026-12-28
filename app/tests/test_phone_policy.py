"""No handset/network calls: period routing, bounded native PBX retry, receipts."""
import copy,json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from ethmonitor.config import load,validate
from ethmonitor.engine import Engine
from ethmonitor.phone_policy import phone_event_allowed,call_settings,retry_policy,call_receipt_timeout
from ethmonitor.phone_message import _call_status
from ethmonitor.store import Store
from ethmonitor.voip import VoIP,render_call
from test_core import candles
ROOT=Path(__file__).resolve().parents[1]


def boss_config():
    c=load(ROOT/'config.example.json')
    c['notifications'].update(feishu_enabled=True,voip_enabled=True)
    c['alert_routes']['signal']='both'
    c['voip'].update(signal_periods=['30m'],max_retries=1,retry_seconds=60,enforce_limits=False,queue_on_limit=True)
    return c


class PolicyValidationTests(unittest.TestCase):
    def test_boss_settings_accepted(self):self.assertEqual(validate(boss_config())['voip']['signal_periods'],['30m'])
    def test_old_config_does_not_get_new_behavior(self):
        c=load(ROOT/'config.example.json');self.assertNotIn('signal_periods',c['voip']);self.assertEqual(retry_policy(c['voip']),(0,60))
    def test_invalid_periods_rejected(self):
        for value in ([],['1m'],['30m','30m'],[True],['30m',None],'30m',None):
            with self.subTest(value=value):
                c=boss_config();c['voip']['signal_periods']=value
                with self.assertRaises(ValueError):validate(c)
    def test_retry_count_rejected_unless_zero_or_one(self):
        for value in (-1,2,True,False,1.0,'1',None):
            with self.subTest(value=value):
                c=boss_config();c['voip']['max_retries']=value
                with self.assertRaises(ValueError):validate(c)
    def test_retry_interval_bounded(self):
        for value in (0,29,601,True,60.0,'60',None):
            with self.subTest(value=value):
                c=boss_config();c['voip']['retry_seconds']=value
                with self.assertRaises(ValueError):validate(c)
    def test_render_rejects_bad_retry_without_config_validator(self):
        s=boss_config()['voip'];s['max_retries']=2
        with self.assertRaises(ValueError):render_call('a'*32,s)
    def test_render_contains_exactly_one_native_retry(self):
        text=render_call('a'*32,boss_config()['voip'])
        self.assertEqual(text.count('MaxRetries:'),1);self.assertIn('MaxRetries: 1\nRetryTime: 60\n',text)
    def test_manual_test_does_not_auto_redial(self):
        s=call_settings({'kind':'manual_test','period':'manual'},boss_config())
        self.assertEqual(retry_policy(s),(0,60));self.assertIn('MaxRetries: 0\n',render_call('a'*32,s))
    def test_settings_copy_does_not_mutate_config(self):
        c=boss_config();call_settings({'kind':'manual_test'},c);self.assertEqual(c['voip']['max_retries'],1)
    def test_fault_route_independent(self):
        self.assertTrue(phone_event_allowed({'kind':'fault','period':'health'},boss_config()))
    def test_all_five_minute_market_types_filtered(self):
        for kind in ('ema9','range_seed','range_breakout','pattern:bullish_engulfing','point:target'):
            with self.subTest(kind=kind):self.assertFalse(phone_event_allowed({'kind':kind,'period':'5m'},boss_config()))
    def test_manual_allowed_separately(self):self.assertTrue(phone_event_allowed({'kind':'manual_test','period':'manual'},boss_config()))
    def test_phone_footer_explains_no_five_minute_call(self):
        self.assertIn('该周期仅发消息，不电话提醒（5m）',_call_status(None,{'status':'suppressed'},{'kind':'ema9','period':'5m'},boss_config()))
    def test_actual_receipt_wins_over_later_period_change(self):
        self.assertIn('播报完成',_call_status({'status':'completed'},None,{'period':'5m'},boss_config()))


class PhoneRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.path=self.root/'state.sqlite3';self.s=Store(self.path);self.addCleanup(lambda:self.s.close())
        self.c=boss_config();self.e=Engine(self.s)
        for name in ('out','tmp','done','receipts'):(self.root/name).mkdir()
        self.v=VoIP(self.s,*[self.root/n for n in ('out','tmp','done','receipts')])
    def event(self,key='signal',period='30m',now=100,kind='ema9',muted=False):
        return self.s.record_event(dict(id=key,symbol='ETHUSDT',period=period,candle_open=0,kind=kind,direction='BELOW',text='fixture',muted=muted),self.c,now)
    def submitted(self,period='30m',kind='ema9'):
        self.event(period=period,kind=kind);row=self.s.claim('voip',100);cid=self.v.submit(row,self.c,now=100);return row,cid
    def receipt(self,cid,**fields):(self.root/'receipts'/f'{cid}.json').write_text(json.dumps(dict(call_id=cid,**fields)))
    def test_four_markets_text_unchanged_only_two_phone_tasks(self):
        for symbol in self.c['symbols']:
            for period in self.c['periods']:self.e.process(symbol,period,candles(period=period),self.c,100)
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE channel='feishu' AND status='pending'").fetchone()[0],20)
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE channel='voip' AND status='pending'").fetchone()[0],2)
        rows=self.s.db.execute("SELECT e.period,d.status,d.last_error FROM deliveries d JOIN events e ON d.event_id=e.id WHERE d.channel='voip'").fetchall()
        self.assertTrue(all(x['status']=='suppressed' and x['last_error']=='phone_period_filtered' for x in rows if x['period']=='5m'))
    def test_five_minute_has_no_call_file(self):
        self.event(period='5m');self.assertIsNone(self.s.claim('voip',100));self.assertEqual(list((self.root/'out').iterdir()),[])
    def test_thirty_minute_generates_one_delivery_one_call_file(self):
        row,cid=self.submitted();self.assertTrue(cid);self.assertEqual(len(list((self.root/'out').iterdir())),1)
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE channel='voip'").fetchone()[0],1)
        self.assertIn('MaxRetries: 1\n',(self.root/'out'/f'ethmonitor-{cid}.call').read_text())
    def test_stale_five_minute_pending_rechecked_before_publish(self):
        old=copy.deepcopy(self.c);old['voip'].pop('signal_periods');self.s.record_event(dict(id='old5',symbol='ETHUSDT',period='5m',candle_open=0,kind='ema9',direction='BELOW',text='fixture'),old,100)
        row=self.s.claim('voip',100)
        with patch('ethmonitor.voip.publish') as pub:self.assertIsNone(self.v.submit(row,self.c,now=100));pub.assert_not_called()
        saved=self.s.db.execute('SELECT status,last_error FROM deliveries WHERE id=?',(row['id'],)).fetchone()
        self.assertEqual(tuple(saved),('suppressed','phone_period_filtered'));self.assertEqual(self.s.db.execute('SELECT count(*) FROM calls').fetchone()[0],0)
    def test_repeated_event_no_duplicate_phone(self):
        self.assertTrue(self.event());self.assertFalse(self.event());self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE channel='voip'").fetchone()[0],1)
    def test_restart_candle_dedup(self):
        self.e.process('ETHUSDT','30m',candles(period='30m'),self.c,100);self.s.close();self.s=Store(self.path);self.e=Engine(self.s)
        self.assertEqual(self.e.process('ETHUSDT','30m',candles(period='30m'),self.c,110),[])
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE channel='voip'").fetchone()[0],1)
    def test_restart_does_not_publish_same_call_again(self):
        row,cid=self.submitted();self.s.close();self.s=Store(self.path);v=VoIP(self.s,*[self.root/n for n in ('out','tmp','done','receipts')])
        with patch('ethmonitor.voip.publish') as pub:self.assertIsNone(v.submit(row,self.c,now=105));pub.assert_not_called()
    def test_muted_thirty_minute_no_call(self):self.event(muted=True);self.assertIsNone(self.s.claim('voip',100))
    def test_phone_switch_off_overrides_period(self):self.c['notifications']['voip_enabled']=False;self.event();self.assertIsNone(self.s.claim('voip',100))
    def test_feishu_repeat_count_independent_of_phone_retries(self):
        self.c['notifications']['repeat']=7;self.event()
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE channel='feishu'").fetchone()[0],7)
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM deliveries WHERE channel='voip'").fetchone()[0],1)
    def test_manual_dial_still_exactly_once(self):
        _,cid=self.submitted(period='manual',kind='manual_test')
        self.assertIn('MaxRetries: 0\n',(self.root/'out'/f'ethmonitor-{cid}.call').read_text())
    def test_immutable_call_policy_persisted(self):
        _,cid=self.submitted();p=dict(self.s.db.execute('SELECT * FROM call_policies WHERE call_id=?',(cid,)).fetchone())
        self.assertEqual(p['max_retries'],1);self.assertEqual(p['retry_seconds'],60)
    def test_retry_window_does_not_time_out_after_first_attempt(self):
        _,cid=self.submitted();self.v.reconcile(self.c,now=260)
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'submitted')
    def test_retry_budget_has_final_deadline(self):
        _,cid=self.submitted();self.v.reconcile(self.c,now=351)
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'unknown')
    def test_ongoing_policy_not_shortened_by_config_edit(self):
        _,cid=self.submitted();self.c['voip'].update(max_retries=0,wait_seconds=5,max_call_seconds=5)
        self.v.reconcile(self.c,now=260);self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'submitted')
    def test_pre_upgrade_call_uses_no_retry_timeout(self):
        _,cid=self.submitted();self.s.db.execute('DELETE FROM call_policies WHERE call_id=?',(cid,));self.v.reconcile(self.c,now=260)
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'unknown')
    def test_answered_call_never_republishes(self):
        _,cid=self.submitted();self.receipt(cid,answered=True)
        with patch('ethmonitor.voip.publish') as pub:self.v.reconcile(self.c,now=120);pub.assert_not_called()
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'answered')
    def test_completed_call_no_second_call(self):
        row,cid=self.submitted();self.receipt(cid,answered=True,ended=True,playback_complete=True)
        with patch('ethmonitor.voip.publish') as pub:self.v.reconcile(self.c,now=120);self.v.reconcile(self.c,now=200);pub.assert_not_called()
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'completed');self.assertIsNone(self.s.claim('voip',201))
        self.assertEqual(len(list((self.root/'out').iterdir())),1)
    def test_answered_but_hung_up_no_redial(self):
        _,cid=self.submitted();self.receipt(cid,answered=True,ended=True,playback_complete=False)
        with patch('ethmonitor.voip.publish') as pub:self.v.reconcile(self.c,now=120);pub.assert_not_called()
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'failed_playback');self.assertIsNone(self.s.claim('voip',121))
    def test_two_missed_attempts_terminal_archive_no_third(self):
        row,cid=self.submitted();(self.root/'done'/f'ethmonitor-{cid}.call').write_text('StartRetry: 1 1 (101)\nEndRetry: 1 1 (136)\nStartRetry: 1 2 (196)\nStatus: Expired\n')
        with patch('ethmonitor.voip.publish') as pub:self.v.reconcile(self.c,now=231);self.v.reconcile(self.c,now=400);pub.assert_not_called()
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'failed_no_answer_or_error');self.assertIsNone(self.s.claim('voip',401))
    def test_first_missed_intermediate_spool_not_terminal(self):
        row,cid=self.submitted();f=self.root/'out'/f'ethmonitor-{cid}.call';f.write_text(f.read_text()+'StartRetry: 1 1 (100)\nEndRetry: 1 1 (135)\n')
        with patch('ethmonitor.voip.publish') as pub:self.v.reconcile(self.c,now=170);pub.assert_not_called()
        self.assertEqual(self.s.db.execute('SELECT status FROM calls').fetchone()[0],'submitted')
    def test_old_schema_migration_additive(self):
        self.s.db.execute("INSERT INTO audit_log(stamp,actor,action,summary) VALUES(100,'fixture','old','keep')")
        self.s.close();self.s=Store(self.path)
        self.assertEqual(self.s.db.execute('SELECT summary FROM audit_log').fetchone()[0],'keep')
        self.assertEqual(self.s.db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
    def test_timeout_formula_covers_both_rings_and_wait(self):
        self.assertEqual(call_receipt_timeout(dict(max_retries=1,retry_seconds=60,wait_seconds=35,max_call_seconds=60)),250)

if __name__=='__main__':unittest.main(verbosity=2)
