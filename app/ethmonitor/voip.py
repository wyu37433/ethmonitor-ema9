"""Asterisk call-file adapter. A submitted file is not proof of a completed call."""
import json
import os
import re
import tempfile
import time
from pathlib import Path
from .narration import plan,ensure_files,validate_audio
from .phone_policy import phone_event_allowed,call_settings,retry_policy,call_receipt_timeout

CALL_ID=re.compile(r'^[0-9a-f]{32}$')

def render_call(cid,settings,audio=None,voice_key='generic_alert'):
    if not CALL_ID.fullmatch(cid) or settings['endpoint'] not in ('9001','1001') or settings['sound']!='custom/ethmonitor':
        raise ValueError('Unsafe call field')
    audio=audio or settings['sound'];validate_audio(audio)
    if not re.fullmatch(r'[a-z0-9_]{1,48}',voice_key):raise ValueError('Unsafe voice tag')
    wait=settings['wait_seconds']
    if type(settings['max_call_seconds']) is not int or not 5<=settings['max_call_seconds']<=120:raise ValueError('Invalid call duration')
    if type(wait) is not int or not 5<=wait<=60:raise ValueError('Invalid ring timeout')
    retries,retry_seconds=retry_policy(settings)
    return (f'Channel: PJSIP/{settings["endpoint"]}\nCallerID: ETHMonitor <9000>\nMaxRetries: {retries}\nRetryTime: {retry_seconds}\nWaitTime: {wait}\n'
            f'Setvar: __EM_MAX_SECONDS={settings["max_call_seconds"]}\nSetvar: __EM_AUDIO={audio}\nSetvar: __EM_VOICE_KEY={voice_key}\nContext: ethmonitor-playback\nExtension: s\nPriority: 1\nSetvar: __EM_CALL_ID={cid}\nArchive: yes\n')


def publish(cid,settings,spool,staging,audio=None,voice_key='generic_alert'):
    spool,staging=Path(spool),Path(staging)
    if spool.is_symlink() or staging.is_symlink() or not spool.is_dir() or not staging.is_dir():
        raise ValueError('Spool directories must exist and not be symlinks')
    if spool.stat().st_dev!=staging.stat().st_dev:raise ValueError('Spool staging must use the same filesystem')
    fd,name=tempfile.mkstemp(prefix='.em-',dir=staging)
    try:
        with os.fdopen(fd,'w') as f:
            os.fchmod(f.fileno(),0o640);f.write(render_call(cid,settings,audio,voice_key));f.flush();os.fsync(f.fileno())
        # Atomic, no partial file and no clobber. Never edit files after Asterisk sees them.
        os.link(name,spool/f'ethmonitor-{cid}.call')
    finally:
        if os.path.exists(name):os.unlink(name)

class VoIP:
    def __init__(self,store,spool='/var/spool/ethmonitor-asterisk/outgoing',staging='/var/spool/ethmonitor-asterisk/ethmonitor-tmp',archive='/var/spool/ethmonitor-asterisk/outgoing_done',results='/var/lib/ethmonitor-v3/call-results'):
        self.store=store;self.spool=Path(spool);self.staging=Path(staging);self.archive=Path(archive);self.results=Path(results)
    def submit(self,row,config,now=None):
        now=time.time() if now is None else now
        event=self.store.db.execute('SELECT symbol,period,kind,direction,text FROM events WHERE id=?',(row['event_id'],)).fetchone()
        event=dict(event) if event else {}
        # Defense in depth: old queued 5m rows must not bypass the new filter.
        if not phone_event_allowed(event,config):
            self.store.finish(row,'suppressed',error='phone_period_filtered',now=now)
            return None
        settings=call_settings(event,config)
        retries,retry_seconds=retry_policy(settings)
        try:
            narration=plan(event,settings);ensure_files(narration)
        except Exception:
            self.store.finish(row,'failed',error='voice_asset_unavailable',now=now)
            raise RuntimeError('voice_asset_unavailable') from None
        cid=self.store.reserve_call(row,config,now)
        if not cid:return
        try:
            self.store.db.execute('INSERT INTO call_narrations VALUES(?,?,?,?,?,?)',(cid,narration['voice_key'],narration['audio'],narration['text'],narration['seconds'],now))
            self.store.db.execute('INSERT INTO call_policies VALUES(?,?,?,?,?)',(cid,retries,retry_seconds,settings['wait_seconds'],settings['max_call_seconds']))
            publish(cid,settings,self.spool,self.staging,narration['audio'],narration['voice_key'])
            self.store.db.execute("UPDATE calls SET status='submitted',updated=? WHERE id=?",(now,cid))
            self.store.finish(row,'submitted',now=now)
            return cid
        except Exception:
            self.store.db.execute("UPDATE calls SET status='unknown',updated=? WHERE id=?",(now,cid))
            self.store.finish(row,'unknown',error='call_submission_uncertain',now=now)
            raise RuntimeError('call_submission_uncertain') from None
    def reconcile(self,config,now=None):
        now=time.time() if now is None else now
        rows=self.store.db.execute("SELECT * FROM calls WHERE status IN ('reserved','submitted','answered')").fetchall()
        for row in rows:
            cid=row['id']
            if not CALL_ID.fullmatch(cid):continue
            result=self.results/(cid+'.json');done=self.archive/f'ethmonitor-{cid}.call';state=None
            if result.exists():
                try:
                    if result.stat().st_size>16384:raise ValueError('oversized_result')
                    r=json.loads(result.read_text())
                    if r.get('call_id')!=cid:raise ValueError('wrong_call_id')
                    if r.get('ended'):state='completed' if r.get('playback_complete') else 'failed_playback'
                    elif r.get('answered'):state='answered'
                except (ValueError,OSError):state='unknown'
            if not state and done.exists():
                text=done.read_text()[:16384]
                statuses=re.findall(r'^Status: (.+)$',text,re.M)
                if statuses and statuses[-1].strip() in ('Failed','Expired'):state='failed_no_answer_or_error'
                # Completed in outgoing_done does NOT guarantee successful audio playback.
            policy=self.store.db.execute('SELECT * FROM call_policies WHERE call_id=?',(cid,)).fetchone()
            # Calls created before this release had no retry, regardless of new config.
            policy=dict(policy) if policy else dict(max_retries=0,retry_seconds=60,wait_seconds=config['voip']['wait_seconds'],max_call_seconds=config['voip']['max_call_seconds'])
            if state in (None,'answered') and now-row['created']>call_receipt_timeout(policy):
                state='unknown'
            if state:
                self.store.begin()
                try:
                    self.store.db.execute('UPDATE calls SET status=?,updated=? WHERE id=?',(state,now,cid))
                    if state!='answered':
                        status='sent' if state=='completed' else 'unknown' if state=='unknown' else 'failed'
                        self.store.db.execute("UPDATE deliveries SET status=?,last_error=? WHERE id=? AND status IN ('submitted','inflight','unknown')",(status,None if status=='sent' else state,row['delivery_id']))
                    self.store.commit()
                except BaseException:self.store.rollback();raise
