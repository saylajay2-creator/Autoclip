"""Runs the engine on a computer: run_local.py video home ffmpeg ffprobe whisper llama [fd]"""
import json, os, shutil, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../app/src/main/python"))
import clipper
video, home, *tools = sys.argv[1:7]
class Listener:
    def onProgress(self, step, frac, text): print("%d %3d%% %s" % (step, frac * 100, text), flush=True)
    def onClip(self, info):
        f = json.loads(info)["file"]; os.makedirs(home + "/out", exist_ok=True)
        return shutil.move(f, home + "/out/" + os.path.basename(f))
fd = os.open(video, os.O_RDONLY) if "fd" in sys.argv else -1
t = time.time()
r = json.loads(clipper.main(json.dumps(dict(zip(["ffmpeg", "ffprobe", "whisper", "llama"], tools), home=home,
    path=video, fd=fd, name=os.path.basename(video), size=os.path.getsize(video), clips=3, shortest=15, longest=30,
    minutes=0, style=os.environ.get("STYLE", "blur"), small="small" in sys.argv, title=os.environ.get("TITLE", "start"), hype="HYPE" in os.environ, fast=os.environ.get("MODE", "best") == "fast", place="high", lang=os.environ.get("SPEAK", "en"), look=os.environ.get("LOOK", "marker"), letters="medium", threads=os.cpu_count())), Listener()))
print(json.dumps(r, indent=1), "\n%.0f seconds" % (time.time() - t))
sys.exit(0 if r.get("clips") else 1)
