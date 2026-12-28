#!/usr/bin/env python3
"""Dependency-free production asset validation and release archive."""
import argparse,hashlib,json,subprocess,tarfile
from pathlib import Path
from html.parser import HTMLParser
ROOT=Path(__file__).resolve().parents[1]
class CheckHTML(HTMLParser):
 def __init__(self):super().__init__();self.ids=set();self.labels=[]
 def handle_starttag(self,tag,attrs):
  a=dict(attrs)
  if 'id' in a:
   if a['id'] in self.ids:raise ValueError('Duplicate HTML id')
   self.ids.add(a['id'])
  if tag=='label' and 'for' in a:self.labels.append(a['for'])
p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args()
for f in ROOT.rglob('*.py'):compile(f.read_text(),str(f),'exec')
h=CheckHTML();h.feed((ROOT/'web/index.html').read_text());assert all(x in h.ids for x in h.labels)
subprocess.run(['node','--check',str(ROOT/'web/app.js')],check=True)
files=sorted(p for p in ROOT.rglob('*') if p.is_file() and '__pycache__' not in p.parts and '.git' not in p.parts and p.suffix!='.pyc')
manifest={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
out=Path(a.output).resolve();out.parent.mkdir(parents=True,exist_ok=True)
with tarfile.open(out,'w:gz') as t:
 for f in files:t.add(f,arcname=str(f.relative_to(ROOT)),recursive=False)
out.with_suffix(out.suffix+'.manifest.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps({'python_syntax':'PASS','javascript_syntax':'PASS','unique_html_ids':len(h.ids),'label_bindings':'PASS','files':len(files),'archive':str(out),'archive_sha256':hashlib.sha256(out.read_bytes()).hexdigest(),'runtime_dependencies_added':0},indent=2))
