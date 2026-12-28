"""Run the original tests against the bundled voice bank without a PBX."""
import hashlib, os, runpy, sys, unittest
from pathlib import Path

app = Path(__file__).resolve().parent / "app"
os.chdir(app)
sys.path.insert(0, str(app))
from ethmonitor import narration

narration.SOUND_ROOT = narration.MANIFEST.parent
clips = narration.catalog()
assert len(clips) == 84
for key, clip in clips.items():
    assert hashlib.sha256(narration.audio_file(key).read_bytes()).hexdigest() == clip["sha256"], key
print("VOICE_BANK_OK", len(clips), flush=True)
suite = unittest.defaultTestLoader.discover("tests")
if suite.countTestCases() < 412 or not unittest.TextTestRunner().run(suite).wasSuccessful():
    sys.exit(1)
runpy.run_path(str(app / "tools/offline_acceptance.py"), run_name="__main__")
