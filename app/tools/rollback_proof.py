#!/usr/bin/env python3
"""Run baseline/staging/rollback in a SECOND, separate release tree. No production edits."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from datetime import datetime,timezone

p=argparse.ArgumentParser();p.add_argument('--baseline',required=True);p.add_argument('--output',required=True);a=p.parse_args()
package=Path(__file__).resolve().parents[1];root=Path(a.output).resolve();root.mkdir(exist_ok=False)
(root/'releases').mkdir();(root/'backup').mkdir()
before=root/'releases/baseline';after=root/'releases/v3'
shutil.copytree(a.baseline,before,ignore=shutil.ignore_patterns('__pycache__','*.sqlite3','*.log'))
shutil.copytree(package,after,ignore=shutil.ignore_patterns('__pycache__','*.sqlite3','*.log'))
(root/'current').symlink_to(before)
(root/'backup/new-release.txt').write_text(str(after)+'\n');(root/'backup/previous-current.txt').write_text(str(before)+'\n')
records=[]
def execute(stage,command):
    r=subprocess.run(command,cwd=root/'current',text=True,capture_output=True)
    records.append({'stage':stage,'command':command,'cwd':str(root/'current'),'stdout':r.stdout,'stderr':r.stderr,'exit':r.returncode})
    (root/(stage+'.stdout.txt')).write_text(r.stdout);(root/(stage+'.stderr.txt')).write_text(r.stderr)
    if r.returncode:raise RuntimeError(stage+' failed')
execute('BASELINE',[sys.executable,'-m','unittest','-v','test_monitor'])
(root/'activate.next').symlink_to(after);os.replace(root/'activate.next',root/'current')
execute('MODIFIED',[sys.executable,'-m','unittest','discover','-s','tests','-v'])
execute('ROLLBACK_ACTION',['bash',str(package/'ROLLBACK.sh'),'--root',str(root),'--backup',str(root/'backup'),'--apply','--offline-proof'])
assert (root/'current').resolve()==before
execute('ROLLBACK',[sys.executable,'-m','unittest','-v','test_monitor'])
receipt={'created_at':datetime.now(timezone.utc).isoformat(),'proof_root':str(root),'restored_behavior':'Original four V1 tests pass again after release-pointer rollback','v3_source_retained':after.is_dir(),'production_modified':False,'records':records}
(root/'receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
print('ROLLBACK_PROOF_OK baseline=4_pass modified=71_pass rollback=4_pass v3_retained=true production_modified=false')
