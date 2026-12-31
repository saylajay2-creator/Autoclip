"""Compares title AIs: titles.py llama-server name=model.gguf ..."""
import json, os, subprocess, sys, time, urllib.request
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "../../app/src/main/python"))
import clipper
texts = json.load(open(os.path.join(here, "titles.json")))
dull = ["So after that we painted the walls. We used a light gray color. Then we ordered some shelves, and the shelves arrived in three boxes. We put the boxes near the door. Later we moved them to the back.",
        "Hello everyone and welcome back to the channel. If you're new here, hit subscribe. This video is sponsored by a company. Use my code in the link below for ten percent off your first order."]
class J: pass
def show(name, model):
    j = J(); j.work = "/tmp/c-" + name; os.makedirs(j.work, exist_ok=True); j.threads = 4; j.cancelled = False; j.proc = None
    j.llama = sys.argv[1]; j.ai = lambda p: p; j.model = lambda n: model; j.progress = lambda *a: None
    t = time.time(); ai = clipper.LocalAI(j); print("\n#####", name, "starts in %.1fs" % (time.time() - t), flush=True)
    if not ai.proc: print(open(j.work + "/ai.log").read()[-1500:]); return
    c = [{"text": x, "score": 0} for x in texts + dull]
    t = time.time(); clipper.rate(j, c, ai); print("ratings %.1fs:" % (time.time() - t), [x["ai"] for x in sorted(c, key=lambda x: (texts + dull).index(x["text"]))])
    t = time.time()
    for x in texts:
        a = clipper.write_copy(j, {"text": x}, ai); print("-", a["title"], "|", a["caption"], "|", " ".join(map(str, a["hashtags"])), flush=True)
    print("titles %.1fs" % (time.time() - t))
    print("memory MB", int([l.split()[1] for l in open("/proc/%d/status" % ai.proc.pid) if l.startswith("VmHWM")][0]) // 1024)
    ai.close()
for a in sys.argv[2:]: show(*a.split("=", 1))
