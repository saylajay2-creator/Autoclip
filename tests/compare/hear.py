import json, os, re, subprocess, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../app/src/main/python"))
import clipper
exe, vad, said, *wavs = sys.argv[1:]
def bare(t): return re.findall(r"[a-z0-9']+", t.lower())
def wrong(a, b):
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        p, d[0] = d[0], i
        for j, y in enumerate(b, 1): p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (x != y))
    return 100.0 * d[-1] / len(a)
truth = bare(open(said).read())
for w in wavs:
    for m, extra in (("tiny.en-q5_1", []), ("base.en-q5_1", []), ("small.en-q5_1", [])):
        t = time.time()
        subprocess.run([exe, "-m", m + ".bin", "-f", w, "-t", "4", "-of", "o", "-np", "-oj", "-mc", "0", "-bs", "1", "-bo", "1", "--vad", "-vm", vad], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t = time.time() - t
        segs = [[s["offsets"]["from"] / 1000, s["offsets"]["to"] / 1000, s["text"].strip()] for s in json.load(open("o.json", errors="replace"))["transcription"]]
        got = clipper.candidates(clipper.to_sentences(segs), [0.0] * 400, 15, 40, 3)
        print("%s %s: %.1fs, %.1f%% wrong; picks %s" % (w, m, t, wrong(truth, bare(" ".join(s[2] for s in segs))), ["%.0f-%.0f" % (c["a"], c["b"]) for c in got]), flush=True)
