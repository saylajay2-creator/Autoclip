"""AutoClip engine: long video in, captioned vertical clips out. Everything runs on the phone."""
import hashlib, json, math, os, re, shutil, subprocess, threading, time
import urllib.request

STEP = 0.5            # loudness resolution, seconds
CHUNK = 300           # transcribe 5 minutes at a time, so progress is saved
PORT = 8791


class Stop(Exception):
    """A problem the person can understand and act on."""


class WrongChip(Stop):
    pass


class Cancelled(Exception):
    pass


def chip_is_quick():
    """Newer chips can run the faster build of the AI programs; older ones would crash on it."""
    try:
        with open("/proc/cpuinfo") as f:
            lines = [x.split(":")[1].split() for x in f if x.startswith("Features")]
    except OSError:
        return False
    return bool(lines) and all("asimddp" in x and "asimdhp" in x for x in lines)


class Job:
    """Paths, settings and the running program for one video."""
    cancelled = False
    proc = None

    def __init__(self, cfg, listener):
        self.__dict__.update(cfg)
        self.listener = listener
        self.last = 0.0
        self.quick = chip_is_quick()
        self.info = {"heard": 0.0}       # facts for the report screen

    def model(self, name):
        return os.path.join(self.home, "models", name)

    def ai(self, program):
        """whisper or llama, in the build that suits this chip."""
        return program.replace(".so", "_fast.so") if self.quick else program

    def source(self):
        """ffmpeg arguments that open the video (a file, or a file the phone handed us)."""
        if self.fd >= 0:
            os.lseek(self.fd, 0, os.SEEK_SET)
            return ["-fd", str(self.fd), "-i", "fd:"]
        return ["-i", self.path]

    def progress(self, step, fraction, text="", force=False):
        if self.cancelled:
            raise Cancelled()
        now = time.time()
        if force or now - self.last > 0.5:
            self.last = now
            self.listener.onProgress(int(step), float(max(0.0, min(1.0, fraction))), text)

    def run(self, cmd, cwd=None, on_line=None):
        if self.cancelled:
            raise Cancelled()
        p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, pass_fds=[self.fd] if self.fd >= 0 else [])
        self.proc = p
        out, err = [], []

        def drain(pipe, keep):
            for raw in pipe:
                line = raw.decode("utf-8", "replace")
                keep.append(line)
                if on_line:
                    try:
                        on_line(line)
                    except Cancelled:
                        p.kill()
        threads = [threading.Thread(target=drain, args=x, daemon=True)
                   for x in ((p.stdout, out), (p.stderr, err))]
        for t in threads:
            t.start()
        p.wait()
        for t in threads:
            t.join()
        p.stdout.close()
        p.stderr.close()
        self.proc = None
        if self.cancelled:
            raise Cancelled()
        if p.returncode != 0:
            tail = [x.strip() for x in err if x.strip() and "progress" not in x][-6:]
            name = os.path.basename(cmd[0])
            if p.returncode == -4:
                raise WrongChip("%s can't run on this phone's chip." % name)
            if p.returncode == -9:
                raise Stop("The phone ran out of memory and closed %s. Close other apps and tap Start again; "
                           "it continues where it stopped." % name)
            raise Stop("%s failed (%d): %s" % (name, p.returncode, " / ".join(tail)))
        return "".join(out)


CURRENT = None


def cancel():
    job = CURRENT
    if job:
        job.cancelled = True
        if job.proc:
            job.proc.kill()


def save_json(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def load_json(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return json.load(f)


def eta(began, fraction):
    spent = time.time() - began
    if fraction < 0.02 or spent < 5:
        return ""
    left = spent / fraction * (1 - fraction)
    if left < 60:
        return "less than a minute left in this step"
    if left < 5400:
        return "about %d min left in this step" % math.ceil(left / 60)
    return "about %.1f hours left in this step" % (left / 3600)


# ---------------------------------------------------------------- audio
def probe(job):
    out = job.run([job.ffprobe, "-v", "error", "-print_format", "json",
                   "-show_format", "-show_streams"] + job.source())
    info = json.loads(out)
    streams = info.get("streams", [])
    video = [s for s in streams if s.get("codec_type") == "video"]
    if not video:
        raise Stop("That file has no video in it.")
    if not any(s.get("codec_type") == "audio" for s in streams):
        raise Stop("That video has no sound, so there is nothing to clip by speech.")
    try:
        a, b = video[0].get("avg_frame_rate", "30/1").split("/")
        fps = float(a) / float(b)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    try:
        return float(info["format"]["duration"]), fps
    except (KeyError, ValueError):
        raise Stop("Couldn't read how long that video is. It may be damaged or still downloading.")


def ffmpeg(job, args, step=None, total=1.0, at=0.0, span=1.0, text=""):
    def line(x):
        m = re.match(r"out_time_us=(\d+)", x)
        if m and step:
            job.progress(step, at + span * min(1.0, int(m.group(1)) / 1e6 / total), text)
    return job.run([job.ffmpeg, "-v", "error", "-nostdin", "-y"] +
                   (["-progress", "pipe:1", "-nostats"] if step else []) + args,
                   cwd=job.work, on_line=line if step else None)


def loudness(job, wav):
    cache = os.path.join(job.work, "loudness.json")
    if os.path.exists(cache):
        return load_json(cache)
    out = ffmpeg(job, ["-i", wav, "-af",
                       "asetnsamples=n=%d,astats=metadata=1:reset=1,"
                       "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-" % int(16000 * STEP),
                       "-f", "null", "-"])
    vals = []
    for m in re.finditer(r"RMS_level=(\S+)", out):
        try:
            x = float(m.group(1))
        except ValueError:
            x = -90.0
        vals.append(max(-90.0, x) if math.isfinite(x) else -90.0)
    save_json(cache, vals)
    return vals


def chunk_points(total, loud):
    """Split near every 5 minutes, at the quietest moment nearby."""
    points, t = [0.0], 0.0
    while total - t > CHUNK * 1.25:
        lo, hi = int((t + CHUNK - 20) / STEP), int((t + CHUNK + 20) / STEP)
        part = loud[lo:hi]
        t = (lo + part.index(min(part)) + 0.5) * STEP if part else t + CHUNK
        points.append(t)
    points.append(total)
    return points


def whisper(job, model, wav, extra, on_part=None):
    out = os.path.join(job.work, "heard")

    def line(x):
        m = re.search(r"progress\s*=\s*(\d+)%", x)
        if m and on_part:
            on_part(int(m.group(1)) / 100.0)
    args = ["-m", model, "-f", wav, "-t", str(job.threads), "-of", out, "-np", "-pp"] + extra
    try:
        job.run([job.ai(job.whisper)] + args, on_line=line)
    except WrongChip:
        if not job.quick:
            raise
        job.quick = False
        job.run([job.whisper] + args, on_line=line)
    data = load_json(out + ".json")
    os.remove(out + ".json")
    return data.get("transcription", [])


def rough_transcript(job, wav, total, loud):
    # Long videos get the smaller, twice as fast model. Chosen clips are heard again with the best one anyway.
    tiny = total > 20 * 60 and os.path.exists(job.model("ggml-tiny.en-q5_1.bin"))
    model, name = ("ggml-tiny.en-q5_1.bin", "quick") if tiny else ("ggml-base.en-q5_1.bin", "rough")
    job.info["scan"] = "quick" if tiny else "careful"
    pts = chunk_points(total, loud)
    segs, began, first = [], time.time(), None
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        cache = os.path.join(job.work, "%s-%03d.json" % (name, i))
        if not os.path.exists(cache):
            if first is None:
                first = a

            def part(f):
                at = a + (b - a) * f
                share = (at - first) / max(1.0, total - first)
                job.progress(2, at / total, eta(began, share))
            part(0.0)
            wavpart = os.path.join(job.work, "part.wav")
            ffmpeg(job, ["-ss", "%.3f" % a, "-t", "%.3f" % (b - a), "-i", wav, "-c", "copy", wavpart])
            raw = whisper(job, job.model(model), wavpart,
                          ["-oj", "-mc", "0", "-bs", "1", "-bo", "1",
                           "--vad", "-vm", job.model("silero-vad.bin")], part)
            job.info["heard"] += b - a
            save_json(cache, [[a + s["offsets"]["from"] / 1000.0,
                               a + s["offsets"]["to"] / 1000.0, s["text"].strip()] for s in raw])
            os.remove(wavpart)
        segs += load_json(cache)
        job.progress(2, b / total, "", True)
    return segs


# ---------------------------------------------------------------- choosing moments
NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[♪♫]")
HOOKS = re.compile(
    r"\b(secret|truth|mistake|never|nobody|no one|crazy|insane|unbelievable|shock\w*|"
    r"worst|best|biggest|first time|imagine|the reason|here's (?:why|how|the)|"
    r"what if|why|how to|turns out|suddenly|realized?|changed my life|"
    r"million|billion|thousand|money|love|hate|afraid|scared|died|quit|fired|"
    r"wrong|impossible|honestly|story|problem|lesson|advice)\b", re.I)
REACT = re.compile(r"\b(oh my god|omg|wow|what\?|no way|let's go|haha\w*|holy)\b", re.I)
LAUGH = re.compile(r"laugh|chuckl|applause|cheer", re.I)
WEAK_START = re.compile(r"^(and|but|so|because|or|also|which|then|he|she|they|it|that|those|um|uh)\b", re.I)


def split_up(segs):
    """Whisper sometimes returns several sentences as one lump. Share its time out by length."""
    for a, b, text in segs:
        parts = re.split(r"(?<=[a-z0-9][.?!])\s+(?=[A-Z\"'])", text)
        if len(parts) == 1 or b <= a:
            yield a, b, text
            continue
        size = float(sum(len(p) for p in parts))
        for p in parts:
            end = a + (b - a) * len(p) / size
            size -= len(p)
            yield a, end, p
            a = end


def to_sentences(segs):
    out, cur = [], None
    segs = split_up(segs)
    for a, b, text in segs:
        laugh = bool(LAUGH.search(text))
        clean = re.sub(r"\s+", " ", NOISE.sub(" ", text)).strip()
        if not clean:
            if laugh and out:
                out[-1]["laugh"] = True
            continue
        if cur and a - cur["b"] > 2.0:
            out.append(cur)
            cur = None
        if cur is None:
            cur = {"a": a, "b": b, "text": clean, "laugh": laugh}
        else:
            cur["b"], cur["text"] = b, cur["text"] + " " + clean
            cur["laugh"] = cur["laugh"] or laugh
        if re.search(r"[.?!][\"']?$", clean) or cur["b"] - cur["a"] > 15:
            out.append(cur)
            cur = None
    if cur:
        out.append(cur)
    return out


def excitement(loud):
    """How much louder each half second is than the surrounding minute."""
    res, w = [], int(30 / STEP)
    base = 0.0
    for i, x in enumerate(loud):
        if i % 10 == 0:
            near = sorted(loud[max(0, i - w):i + w])
            base = near[len(near) // 2]
        res.append(max(0.0, min(15.0, x - max(base, -50.0))))
    return res


EMOTION = re.compile(
    r"\b(cried|cry|crying|laughed|scream\w*|sad|happy|proud|angry|alone|saved|lost|won|broke|failed|fail|"
    r"best|worst|only|always|not (?:one|a single)|everything|nothing|dream|dreams|kill\w*|"
    r"friend|friends|mother|father|mom|dad|years old|speechless|could not|couldn't|promise)\b", re.I)
OPENER = re.compile(
    r"\b(let me tell you|here's|here is|what if|do you know|did you know|have you ever|imagine|"
    r"the (?:secret|truth|reason|worst|best|biggest)|nobody|no one|i (?:quit|lost|almost|never))\b", re.I)
TOPIC = re.compile(
    r"^(?:okay,? |ok,? |alright,? |all right,? |so,? |and |now,? )*(?:"
    r"(?:tip |step |rule |lesson |reason |mistake |thing )?number (?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\b|"
    r"(?:tip|step|rule|lesson|reason|mistake) (?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\b|"
    r"(?:first|second|third|fourth|fifth|last|next)(?:ly| of all| up| off)?,|"
    r"(?:the|my|our) (?:first|second|third|fourth|fifth|next|last|final) (?:one|thing|tip|step|rule|reason|mistake|question)\b|"
    r"(?:let's|let us) (?:talk about|move on|get into)|moving on|(?:another|one more) (?:thing|tip|reason|mistake)\b|"
    r"next question|finally,)", re.I)
PLUG = re.compile(
    r"\b(subscribe|sponsor\w*|link in the|promo code|welcome back|welcome to|thank you for (?:listening|watching)|"
    r"thanks for (?:listening|watching)|see you next|next (?:week|episode)|goodbye|check the notes)\b", re.I)


def interest(s, exc):
    """How gripping one sentence is. An ordinary sentence gets about zero."""
    t = s["text"]
    v = 1.0 * min(3, len(HOOKS.findall(t))) + 0.7 * min(3, len(EMOTION.findall(t)))
    v += 1.5 * min(2, len(REACT.findall(t))) + (2.0 if s["laugh"] else 0.0)
    v += 0.8 * ("?" in t) + 0.8 * ("!" in t)
    part = sorted(exc[int(s["a"] / STEP):int(s["b"] / STEP) + 1]) or [0.0]
    v += 0.15 * part[int((len(part) - 1) * 0.9)]
    return v - 4.0 * bool(PLUG.search(t))


def value(sents, marks):
    """Interest gathered, minus a price per second: dull beginnings and endings don't pay."""
    dur = max(1.0, sents[-1]["b"] - sents[0]["a"])
    first, last = sents[0]["text"], sents[-1]["text"]
    v = low = top = 0.0
    for s, m in zip(sents, marks):
        v += m - 0.17 * (s["b"] - s["a"])
        top = max(top, v)
        low = max(low, top - v)
    v -= 4.0 * low              # a dull stretch in the middle means these are two separate moments
    v += 4.5 if TOPIC.search(first) else 2.0 if OPENER.search(first) else 0.0
    v -= 8.0 * sum(bool(TOPIC.search(s["text"])) for s in sents[1:])      # never run into the next topic
    v += 0.5 * min(2.0, marks[0])
    v -= 1.5 if WEAK_START.match(first) else 0.0
    v += min(1.0, marks[-1]) if re.search(r"[.?!][\"']?$", last) else -1.0
    v -= 2.5 if sum(len(s["text"].split()) for s in sents) / dur < 0.8 else 0.0
    return v


def overlaps(x, y):
    return x["a"] < y["b"] and y["a"] < x["b"]


def candidates(sents, exc, lo, hi, limit):
    marks = [interest(s, exc) for s in sents]
    found = []
    # a little breathing room is added around the words later, so this comes out at least as long as asked
    for least in (lo - 0.7, lo * 0.7):
        for i in range(len(sents)):
            for j in range(i, len(sents)):
                d = sents[j]["b"] - sents[i]["a"]
                if d > hi - 0.7:
                    break
                if d >= least:
                    found.append({"a": sents[i]["a"], "b": sents[j]["b"], "i": i, "j": j,
                                  "score": value(sents[i:j + 1], marks[i:j + 1])})
        if found:
            break       # shorter ones only if the video has nothing long enough
    found.sort(key=lambda c: -c["score"])
    picked = []
    for c in found:
        if not any(overlaps(c, p) for p in picked):
            c["text"] = " ".join(s["text"] for s in sents[c.pop("i"):c.pop("j") + 1])
            picked.append(c)
        if len(picked) >= limit:
            break
    return picked


# ---------------------------------------------------------------- small local AI
class LocalAI:
    def __init__(self, job):
        """If this can't start, the clips are still made, with simpler picks and titles."""
        self.proc = None
        self.log = open(os.path.join(job.work, "ai.log"), "wb")
        self.proc = subprocess.Popen(
            [job.ai(job.llama), "-m", job.model("qwen2.5-1.5b-instruct-q4_k_m.gguf"), "-c", "3072", "-np", "1",
             "-t", str(job.threads), "--host", "127.0.0.1", "--port", str(PORT)],
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log, cwd=job.work)
        job.proc = self.proc
        for _ in range(180):
            if job.cancelled:
                self.close()
                raise Cancelled()
            if self.proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/health" % PORT, timeout=2) as r:
                    if r.status == 200:
                        return
            except OSError:
                pass
            time.sleep(1)
        self.close()

    def ask(self, prompt, schema, tokens, examples=(), role="You are a short-form video editor. Reply only with JSON."):
        if not self.proc:
            return None
        body = json.dumps({
            "messages": [{"role": "system", "content": role}] +
                        [m for said, answer in examples for m in (
                            {"role": "user", "content": said},
                            {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)})] +
                        [{"role": "user", "content": prompt}],
            "temperature": 0.3, "max_tokens": tokens,
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "answer", "schema": schema}}}).encode()
        req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % PORT,
                                     data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(json.load(r)["choices"][0]["message"]["content"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return None

    def close(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None
        self.log.close()


RATE = {"type": "object", "required": ["score"],
        "properties": {"score": {"type": "integer", "minimum": 1, "maximum": 10}}}
WRITE = {"type": "object", "required": ["title", "caption", "hashtags"],
         "properties": {"title": {"type": "string", "maxLength": 60},
                        "caption": {"type": "string", "maxLength": 240},
                        "hashtags": {"type": "array", "minItems": 3, "maxItems": 5,
                                     "items": {"type": "string", "maxLength": 25}}}}


WRITER = (
    "You write titles for short vertical videos. The user sends what is said in a clip. Reply only with JSON.\n"
    "title: 3 to 9 words, in the voice of the speaker (I, my, you). Promise the most surprising or useful "
    "thing in the clip, so that people keep watching, but don't give away the ending. Plain words, correct "
    "grammar, no colon.\n"
    "caption: one natural sentence for the post, up to 15 words.\n"
    "hashtags: 3 to 5 words about the subject.\n"
    "Use only what is really said. Never invent names, numbers or events.")
EXAMPLES = (
    ("My boss laughed at my drawing in front of everyone. I went home and almost threw it away. Two years "
     "later his company paid me to put it on every truck they own.",
     {"title": "My Boss Laughed at My Drawing", "caption": "Two years later, it was on every truck he owned.",
      "hashtags": ["art", "drawing", "comeback"]}),
    ("Okay, tip number two, your microphone. Everybody buys a new camera first. Don't. If people can't hear you "
     "they leave in three seconds. A twenty dollar clip-on mic beats a two thousand dollar camera.",
     {"title": "Stop Buying Cameras, Buy This First", "caption": "Bad sound makes people leave faster than bad video.",
      "hashtags": ["microphone", "filmmaking", "videotips"]}),
    ("You know what nobody says about moving abroad? The first Christmas. I bought a small tree, I cooked for "
     "four people, and then I sat there alone and called my mom.",
     {"title": "Nobody Warns You About This When Moving Abroad", "caption": "I cooked for four people and ate alone.",
      "hashtags": ["movingabroad", "christmas", "homesick"]}))


def cached(path):
    return load_json(path) if os.path.exists(path) else {}


def key(text):
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def rate(job, cands, ai):
    path = os.path.join(job.work, "ratings.json")
    memo = cached(path)
    began = time.time()
    for i, c in enumerate(cands):
        job.progress(3, i / len(cands), eta(began, i / len(cands)), True)
        k = key(c["text"])
        if k not in memo:
            ans = ai.ask(
                "Rate this transcript as a stand-alone short clip, from 1 to 10. "
                "High: grabs attention at once, funny, surprising, emotional or useful, and makes "
                "sense without the rest of the video. Low: boring, confusing, greetings, ads or "
                "sponsor messages.\n\nTranscript:\n" + c["text"][:2500], RATE, 30)
            if isinstance(ans, dict) and isinstance(ans.get("score"), int):
                memo[k] = max(1, min(10, ans["score"]))
                save_json(path, memo)
        c["ai"] = memo.get(k)
    top = max(c["score"] for c in cands)
    low = min(c["score"] for c in cands)
    for c in cands:
        base = (c["score"] - low) / (top - low) if top > low else 1.0
        c["final"] = base if c["ai"] is None else 0.5 * base + 0.5 * (c["ai"] / 10.0)
    cands.sort(key=lambda c: -c["final"])


def fallback_copy(text):
    parts = [p for p in re.split(r"(?<=[.?!])\s+", text) if 3 <= len(p.split()) <= 12]
    parts.sort(key=lambda p: -(len(HOOKS.findall(p)) * 2 + ("?" in p) + ("!" in p)))
    title = parts[0] if parts else " ".join(text.split()[:8])
    return {"title": title, "caption": title, "hashtags": ["shorts", "clips", "fyp"]}


def write_copy(job, clip, ai):
    path = os.path.join(job.work, "titles.json")
    memo = cached(path)
    k = key(clip["text"])
    if k not in memo:
        ans = ai.ask(clip["text"][:2500], WRITE, 160, EXAMPLES, WRITER)
        if not (isinstance(ans, dict) and str(ans.get("title", "")).strip()):
            return fallback_copy(clip["text"])
        cap = str(ans.get("caption", "")).strip()
        if len(cap) > 200 and not cap.endswith((".", "!", "?")):      # cut off in the middle
            ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", cap)]
            cap = cap[:ends[-1]] if ends else cap.rsplit(" ", 1)[0] + "\u2026"
        ans["caption"] = cap
        memo[k] = ans
        save_json(path, memo)
    return memo[k]


# ---------------------------------------------------------------- subtitles
def words_from(raw):
    words = []
    for seg in raw:
        new_seg = True
        for t in seg.get("tokens", []):
            text = t.get("text", "")
            if text.startswith("[_") or text.startswith("<|") or not text:
                continue
            off = t.get("offsets", seg["offsets"])
            a, b = off["from"] / 1000.0, off["to"] / 1000.0
            if text.startswith(" ") or new_seg or not words:
                words.append([a, b, text])
            else:
                words[-1][1] = max(words[-1][1], b)
                words[-1][2] += text
            new_seg = False
    # drop sound notes such as [MUSIC PLAYING] or (laughs), even over several words
    out, closer = [], None
    for a, b, w in words:
        w = w.strip()
        if closer is None and w[:1] in ("[", "("):
            closer = "]" if w[0] == "[" else ")"
        if closer:
            if closer in w:
                closer = None
            continue
        w = w.strip("♪♫ ")
        if not re.search(r"\w", w):
            if out and w and w in ".,!?":
                out[-1][2] += w
            continue
        a = max(a, out[-1][0] + 0.04) if out else a
        out.append([a, max(b, a + 0.08), w])
    return out


def bare(text):
    return re.findall(r"[a-z0-9']+", text.lower())


def line_up(words, text, at, end):
    """The exact first and last word of the chosen text, near where they were expected (seconds)."""
    heard = [(bare(w[2]) or [""])[0] for w in words]
    want = bare(text)

    def find(goal, expected, when):
        best = None
        for i in range(len(words) - len(goal) + 1):
            same = sum(x == y for x, y in zip(heard[i:], goal))
            off = abs(when(i) - expected)
            if same * 2 > len(goal) and off < 5 and (best is None or (same - off * 0.3) > best[0]):
                best = (same - off * 0.3, i)
        return best[1] if best else None
    n = min(4, len(want))
    if not words or not n:
        return None
    first = find(want[:n], at, lambda i: words[i][0])
    last = find(want[-n:], end, lambda i: words[i + n - 1][1])
    if first is None or last is None or last + n - 1 <= first:
        return None
    return first, last + n - 1


def ass_time(t):
    c = max(0, int(round(t * 100)))
    return "%d:%02d:%02d.%02d" % (c // 360000, c // 6000 % 60, c // 100 % 60, c % 100)


def ass_text(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def plain(s):
    """Keep only characters the subtitle font can draw (no emoji)."""
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[^\x20-\x7e\u00a0-\u024f\u2013\u2014\u2026]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def group_words(words):
    groups, cur = [], []
    for w in words:
        if cur and (len(cur) >= 4 or w[0] - cur[-1][1] > 0.6
                    or len(" ".join(x[2] for x in cur)) + len(w[2]) > 18
                    or re.search(r"[.?!]$", cur[-1][2])):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


PLACES = {"low": 1660, "normal": 1480, "high": 1190}


def make_ass(path, words, title, dur, place="normal"):
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Word,Anton,104,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,1,0,1,8,3,2,70,70,440,1
Style: Title,Anton,74,&H00101010,&H00101010,&H00FFFFFF,&H00FFFFFF,0,0,0,0,100,100,0,0,3,16,0,8,110,110,270,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if title:
        lines.append("Dialogue: 1,%s,%s,Title,,0,0,0,,%s" % (ass_time(0), ass_time(dur), ass_text(title)))
    groups = group_words(words)
    free = 0.0
    for gi, g in enumerate(groups):
        limit = groups[gi + 1][0][0] if gi + 1 < len(groups) else dur
        end = min(limit, g[-1][1] + 0.35)
        for i, w in enumerate(g):
            begin = max(free, w[0])
            free = stop = max(begin + 0.04, g[i + 1][0] if i + 1 < len(g) else end)
            text = " ".join(
                ("{\\c&H00E5FF&\\fscx108\\fscy108}%s{\\r}" if i == j else "%s") % ass_text(plain(x[2]).upper())
                for j, x in enumerate(g))
            lines.append("Dialogue: 0,%s,%s,Word,,0,0,0,,{\\pos(540,%d)}%s" % (
                ass_time(begin), ass_time(stop), PLACES.get(place, 1480), text))
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")


# ---------------------------------------------------------------- video
def render(job, start, dur, fps, at, span, text, out):
    w, h = (720, 1280) if job.small else (1080, 1920)
    slow = "fps=30," if fps > 31 else ""        # first, so that dropped frames cost nothing
    if job.style == "center":
        # cut first, then resize: far fewer pixels to work on
        base = ("[0:v:0]%scrop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=%d:%d,setsar=1[v0]" % (slow, w, h))
    else:
        side = "crop='min(iw,ih*4/3)':ih," if job.style == "blur" else ""
        base = ("[0:v:0]%ssplit[x][y];"
                "[x]crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=%d:%d,boxblur=8:2,"
                "scale=%d:%d,eq=brightness=-0.12,setsar=1[bg];"
                "[y]%sscale=%d:%d:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1[fg];"
                "[bg][fg]overlay=(W-w)/2:(H-h)/2[v0]" % (slow, w // 4, h // 4, w, h, side, w, h))
    before = ["-ss", "%.3f" % start, "-t", "%.3f" % dur]

    def go(form, encoder):
        ffmpeg(job, before + job.source() +
               ["-filter_complex", base + ";[v0]ass=clip.ass:fontsdir=fonts,format=%s[v]" % form,
                "-map", "[v]", "-map", "0:a:0"] + encoder +
               ["-af", "loudnorm=I=-14:TP=-1.5", "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "160k",
                "-movflags", "+faststart", out], 5, dur, at, span, text)
    if job.chip:
        try:
            go("nv12", ["-c:v", "h264_mediacodec", "-b:v", "5M" if job.small else "10M", "-g", "60"])
            if whole(job, out, dur):
                job.info["maker"] = "the phone's video chip"
                return
        except Stop as e:
            job.info["chip"] = str(e)[-300:]
        job.chip = False        # it doesn't work on this phone: don't try again for the next clips
    go("yuv420p", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"])
    job.info["maker"] = "software"


def whole(job, path, dur):
    """The phone's own video chip is not always reliable: check that the clip can be read to its end."""
    try:
        got = job.run([job.ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                       "stream=nb_read_frames,duration", "-of", "json", path])
        v = json.loads(got)["streams"][0]
        return abs(float(v["duration"]) - dur) < 0.7 and int(v["nb_read_frames"]) > dur * 10
    except (Stop, KeyError, IndexError, ValueError):
        return False


def hear_again(job, c, total, wav, on_part):
    """The exact words of a chosen clip, and where it should start and end."""
    wide = max(0.0, c["a"] - 2.5)
    path = os.path.join(job.work, "words-%s.json" % key("%.2f %.2f" % (c["a"], c["b"])))
    if not os.path.exists(path):
        # listen with the better model, a little wider than the clip
        part = os.path.join(job.work, "clip.wav")
        ffmpeg(job, ["-ss", "%.3f" % wide, "-t", "%.3f" % (min(total, c["b"] + 2.5) - wide),
                     "-i", wav, "-c", "copy", part])
        save_json(path, words_from(whisper(job, job.model("ggml-small.en-q5_1.bin"), part, ["-ojf"], on_part)))
        os.remove(part)
    words = load_json(path)
    exact = line_up(words, c["text"], c["a"] - wide, c["b"] - wide)
    if exact:
        first, last = exact
        before = words[first - 1][1] if first else 0.0
        after = words[last + 1][0] if last + 1 < len(words) else words[last][1] + 0.6
        begin = max(words[first][0] - 0.2, min(before, words[first][0]))
        finish = max(words[last][1] + 0.05, min(words[last][1] + 0.6, after - 0.05))
        words = words[first:last + 1]
    else:
        begin, finish = max(0.0, c["a"] - wide - 0.25), c["b"] - wide + 0.5
        words = [w for w in words if w[0] >= begin and w[1] <= finish + 0.2]
    c["start"] = wide + begin
    c["dur"] = min(total - c["start"], finish - begin)
    c["words"] = [[max(0.0, w[0] - begin), w[1] - begin, w[2]] for w in words]
    if len(words) > 8:
        c["text"] = " ".join(w[2] for w in words)       # better words for the title too


def make(job):
    job.progress(1, 0.0, "", True)
    total, fps = probe(job)
    if job.minutes:
        total = min(total, job.minutes * 60.0)
    job.info["length"] = total
    job.work = os.path.join(job.home, "work", key("%s|%d|%.1f" % (job.name, job.size, total)))
    os.makedirs(job.work, exist_ok=True)
    fonts = os.path.join(job.work, "fonts")
    if not os.path.isdir(fonts):
        shutil.copytree(os.path.join(job.home, "fonts"), fonts)

    wav = os.path.join(job.work, "audio.wav")
    if not os.path.exists(wav):
        ffmpeg(job, job.source() + ["-map", "0:a:0", "-t", "%.3f" % total, "-ac", "1", "-ar", "16000",
                                    "-c:a", "pcm_s16le", "audio.tmp.wav"], 1, total)
        os.replace(os.path.join(job.work, "audio.tmp.wav"), wav)
    loud = loudness(job, wav)

    sents = to_sentences(rough_transcript(job, wav, total, loud))
    job.info["words"] = sum(len(s["text"].split()) for s in sents)
    if not sents:
        raise Stop("I couldn't hear clear English speech in this video, so there was nothing to clip.")

    cands = candidates(sents, excitement(loud), job.shortest, job.longest, max(job.clips + 2, job.clips * 2))
    job.info["checked"] = len(cands)
    if not cands:
        raise Stop("No part had enough talking for clips this long. Try a shorter clip length.")
    job.progress(3, 0.0, "", True)
    ai = LocalAI(job)
    try:
        rate(job, cands, ai)
        job.info["rated"] = sum(c["ai"] is not None for c in cands)
    finally:
        ai.close()          # frees memory before the bigger speech model loads
        job.proc = None
    chosen = cands[:job.clips]
    for i, c in enumerate(chosen):
        hear_again(job, c, total, wav, lambda f: job.progress(4, 0.7 * (i + f) / len(chosen), "listening again to the chosen clips"))
    job.progress(4, 0.7, "", True)
    ai = LocalAI(job)
    try:
        for i, c in enumerate(chosen):
            job.progress(4, 0.7 + 0.3 * i / len(chosen), "", True)
            c.update(write_copy(job, c, ai))
    finally:
        ai.close()
        job.proc = None

    donepath = os.path.join(job.work, "done.json")
    done = cached(donepath)
    results = []
    for i, c in enumerate(chosen):
        n = len(chosen)
        text = "clip %d of %d" % (i + 1, n)
        job.progress(5, i / n, text, True)
        title = plain(str(c["title"])).strip("\"' .")
        if len(title) > 70:
            title = title[:70].rsplit(" ", 1)[0]
        tag = key("%.2f %.2f %s %s %s %s %s" % (c["a"], c["b"], job.style, job.small, job.title, job.place, title))
        if tag not in done:
            start, dur = c["start"], c["dur"]
            make_ass(os.path.join(job.work, "clip.ass"), c["words"], title if job.title else "", dur, job.place)
            safe = re.sub(r"[^\w -]+", "", title).strip()[:45] or "clip"
            out = os.path.join(job.work, "%02d %s.mp4" % (i + 1, safe))
            render(job, start, dur, fps, i / n, 1.0 / n, text, out)
            tags = [re.sub(r"\W+", "", str(t)) for t in c.get("hashtags") or []]
            info = {"title": title, "caption": str(c.get("caption", "")),
                    "hashtags": " ".join("#" + t for t in tags if t),
                    "start": start, "duration": dur, "file": out}
            # the phone moves the clip to the gallery and answers with its address there
            info["uri"] = str(job.listener.onClip(json.dumps(info)))
            done[tag] = info
            save_json(donepath, done)
        results.append(done[tag])
    os.remove(wav)
    os.remove(donepath)
    job.progress(5, 1.0, "", True)
    return results


def main(config, listener):
    """Called by the app. Returns JSON: {"clips": [...]}, {"error": text} or {"cancelled": true}."""
    global CURRENT
    job = Job(json.loads(config), listener)
    job.work = job.home
    CURRENT = job
    answer = attempt(job)
    CURRENT = None
    job.info["quick"] = job.quick
    answer["info"] = job.info
    return json.dumps(answer)


def attempt(job):
    try:
        return {"clips": make(job)}
    except Cancelled:
        return {"cancelled": True}
    except Stop as e:
        return {"error": str(e)}
    except OSError as e:
        if e.errno == 28:
            return {"error": "The phone's storage is full. Free some space and tap Start again."}
        return {"error": "Something went wrong: %r" % e}
    except Exception as e:
        return {"error": "Something went wrong: %r" % e}
