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

    for q in ("q4_0", "q4_k", "q8_0"):
        for size in (30, 60, 140):
            t, text, peak = 0.0, "", 0
            for at in range(0, 134, size):
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-t", str(size), "-i", w, "p.wav"], check=True)
                t0 = time.time()
                r = subprocess.run(["/usr/bin/time", "-f", "MEM %M", os.path.dirname(exe) + "/parakeet-cli", "-m", "parakeet-%s.bin" % q, "-f", "p.wav", "-t", "4", "-ps"], capture_output=True, text=True, errors="replace")
                t += time.time() - t0
                out = r.stdout + r.stderr
                open("last.txt", "w").write(out)
                text += " " + " ".join(re.findall(r'^Segment \d+: \[.*?\] "(.*)"', out, re.M))
                peak = max([peak] + [int(x) // 1024 for x in re.findall(r"MEM (\d+)", out)])
            print("%s parakeet %s in %ds parts: %.1fs, %.1f%% wrong, %d MB" % (w, q, size, t, wrong(truth, bare(text)), peak), flush=True)
print(open("last.txt").read()[:3000]); print(text)
