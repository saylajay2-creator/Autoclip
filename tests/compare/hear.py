import json, os, re, subprocess, sys, time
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
    for size in (19, 25):
        for margin in (None, 250, 100):
            t, text, late = 0.0, "", []
            for at in range(0, 134, size):
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-t", str(size), "-i", w, "p.wav"], check=True)
                x = [] if margin is None else ["-ac", str(min(1500, size * 50 + margin))]
                t0 = time.time()
                subprocess.run([exe, "-m", "small.en-q5_1.bin", "-f", "p.wav", "-t", "4", "-of", "o", "-np", "-ojf"] + x, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                t += time.time() - t0
                text += " " + " ".join(s["text"] for s in json.load(open("o.json", errors="replace"))["transcription"])
            print("%s %ds margin %s: %.1fs, %.1f%% wrong" % (w, size, margin, t, wrong(truth, bare(text))), flush=True)
