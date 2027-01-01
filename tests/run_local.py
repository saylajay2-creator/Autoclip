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
    def faces(self, folder):                    # the phone uses ML Kit here
        import cv2
        res = []
        for n in sorted(x for x in os.listdir(folder) if x.endswith(".jpg")):
            im = cv2.imread(os.path.join(folder, n)); h, w = im.shape[:2]
            found = cv2.FaceDetectorYN.create(os.environ["YUNET"], "", (w, h), 0.7).detect(im)[1]
            res.append([[float(f[0]) / w, float(f[1]) / h, float(f[2]) / w, float(f[3]) / h] for f in (found if found is not None else [])])
        return json.dumps(res)
    def corners(self, folder):
        return json.dumps(json.loads(self.faces(folder))[::5])
    def average(self, folder):
        import cv2, numpy
        all = [cv2.resize(cv2.imread(os.path.join(folder, n), 0), (320, 180), interpolation=cv2.INTER_AREA).astype(float) for n in os.listdir(folder) if n.endswith(".jpg")]
        return json.dumps(numpy.mean(all, 0).round(1).tolist())
fd = os.open(video, os.O_RDONLY) if "fd" in sys.argv else -1
t = time.time()
r = json.loads(clipper.main(json.dumps(dict(zip(["ffmpeg", "ffprobe", "whisper", "llama"], tools), home=home,
    path=video, fd=fd, name=os.path.basename(video), size=os.path.getsize(video), clips=3, shortest=15, longest=30,
    minutes=0, style=os.environ.get("STYLE", "blur"), small="small" in sys.argv, title=os.environ.get("TITLE", "start"), hype="HYPE" in os.environ, game="GAME" in os.environ, fast=os.environ.get("MODE", "best") == "fast", place="high", lang=os.environ.get("SPEAK", "en"), look=os.environ.get("LOOK", "marker"), letters="medium", threads=os.cpu_count())), Listener()))
print(json.dumps(r, indent=1), "\n%.0f seconds" % (time.time() - t))
sys.exit(0 if r.get("clips") else 1)
