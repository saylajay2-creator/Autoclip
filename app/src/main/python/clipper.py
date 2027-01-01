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
        w, h = int(video[0]["width"]), int(video[0]["height"])
        turned = any(abs(int(d.get("rotation", 0))) % 180 == 90 for d in video[0].get("side_data_list", []))
        job.shape = h / w if turned else w / h       # width for each unit of height
    except (KeyError, ValueError, ZeroDivisionError):
        job.shape = 16 / 9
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


LANGUAGES = {"en": "English", "tl": "Tagalog", "es": "Spanish", "ru": "Russian", "ko": "Korean", "ja": "Japanese",
             "zh": "Chinese", "fr": "French", "de": "German", "pt": "Portuguese", "it": "Italian", "id": "Indonesian",
             "ms": "Malay", "hi": "Hindi", "ar": "Arabic", "vi": "Vietnamese", "th": "Thai", "uk": "Ukrainian",
             "pl": "Polish", "tr": "Turkish", "nl": "Dutch", "fa": "Persian", "ro": "Romanian", "sv": "Swedish"}


def check_language(job, wav, total, loud):
    """Listens to three short pieces. Says so at once when the video is clearly in another language."""
    model = job.model("ggml-tiny-q5_1.bin")
    flag = os.path.join(job.work, "language-%s.json" % job.lang)
    if os.path.exists(flag) or not os.path.exists(model):
        return
    job.progress(1, 0.9, "checking the language", True)
    found = []
    for share in (0.2, 0.5, 0.8):
        # the liveliest half minute near this point
        mid = int(total * share / STEP)
        near = range(max(0, mid - 120), max(1, min(len(loud) - 40, mid + 120)), 10)
        at = max(near, key=lambda i: sum(loud[i:i + 40]), default=0) * STEP
        part = os.path.join(job.work, "lang.wav")
        ffmpeg(job, ["-ss", "%.2f" % at, "-t", "20", "-i", wav, "-c", "copy", part])
        seen = []
        job.run([job.ai(job.whisper), "-m", model, "-f", part, "-t", str(job.threads), "-l", "auto", "-dl"],
                on_line=seen.append)
        os.remove(part)
        m = re.search(r"auto-detected language: (\w+) \(p = ([\d.]+)", "".join(seen))
        if m:
            found.append((m.group(1), float(m.group(2))))
    job.info["language"] = ", ".join("%s %d%%" % (a, 100 * p) for a, p in found)
    save_json(flag, found)              # a second try goes on, in case this was wrong
    fine = {"en": ("en",), "tl": ("tl", "en", "id", "ms", "jw", "su")}[job.lang]
    sure = [a for a, p in found if p > 0.6 and a not in fine]
    for a in set(sure):
        if sure.count(a) >= 2:
            name = LANGUAGES.get(a, "another language")
            tip = ("Choose %s under Language in the video." % name) if a in ("en", "tl") else \
                "AutoClip understands English and Tagalog only for now."
            raise Stop("This video sounds like %s. %s If that's wrong, tap Make clips again to go on anyway." % (name, tip))


def whisper(job, model, wav, extra, on_part=None):
    out = os.path.join(job.work, "heard")

    def line(x):
        m = re.search(r"progress\s*=\s*(\d+)%", x)
        if m and on_part:
            on_part(int(m.group(1)) / 100.0)
    args = ["-m", model, "-f", wav, "-t", str(job.threads), "-of", out, "-np", "-pp",
            "-l", job.lang] + extra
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


def quickest(job, model):
    """The same AI in a slightly larger file is about a quarter faster. Used when the app could fetch it."""
    other = job.model(model.replace("-q5_1", "-q8_0"))
    return other if os.path.exists(other) else job.model(model)


def english_scan(job, total):
    # Long videos get the smaller, twice as fast model. Chosen clips are heard again with the best one anyway.
    if total > 20 * 60 and os.path.exists(job.model("ggml-tiny.en-q5_1.bin")):
        return True, "ggml-tiny.en-q5_1.bin", "quick"
    return False, "ggml-base.en-q5_1.bin", "rough"


def rough_transcript(job, wav, total, loud):
    if job.lang == "tl":
        model, name = "ggml-base-tl-q5_1.bin", "tl"
        job.info["scan"] = "Tagalog"
    else:
        tiny, model, name = english_scan(job, total)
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
            raw = whisper(job, quickest(job, model), wavpart,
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
    r"wrong|impossible|honestly|story|problem|lesson|advice|"
    r"sikreto|totoo|katotohanan|pagkakamali|grabe|bakit|paano|akala ko|hindi ko (?:akalain|makakalimutan|alam)|"
    r"kahit (?:isa|isang|sino|ano)|bigla(?:ng)?|unang beses|pera|ipon|utang|milyon|libo|takot|mahal|galit|"
    r"problema|aral|payo|kuwento|kwento|nag-?resign|imposible|pinaka\w+)\b", re.I)
REACT = re.compile(r"\b(oh my god|naku|hala|grabe|susmaryosep|ay nako|diyos ko|ano raw|omg|wow|what\?|no way|let's go|haha\w*|holy)\b", re.I)
LAUGH = re.compile(r"laugh|chuckl|applause|cheer", re.I)
WEAK_START = re.compile(r"^(and|at|pero|kaya|kasi|tapos|saka|tsaka|siya|sila|yun|yon|iyon|nito|nun|but|so|because|or|also|which|then|he|she|they|it|that|those|um|uh)\b", re.I)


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


def split_quiet(segs, loud):
    """The Tagalog model writes no full stops. Break its long lines where the speaker pauses."""
    for a, b, text in segs:
        words, cuts = text.split(), []
        lo, hi = int(a / STEP), int(b / STEP)
        part = sorted(loud[lo:hi + 1]) or [0.0]
        usual, last = part[len(part) // 2], a
        for i in range(lo + 1, hi):
            t = (i + 0.5) * STEP
            dip = loud[i] <= min(loud[i - 1:i + 2]) and loud[i] < usual - 7
            if t - last > 2.5 and b - t > 2.0 and (dip or t - last > 11):
                cuts.append(t)
                last = t
        done = 0
        for t0, t1 in zip([a] + cuts, cuts + [b]):
            upto = round(len(words) * (t1 - a) / max(0.1, b - a))
            piece = " ".join(words[done:upto])
            done = upto
            if piece:
                yield t0, t1, piece if piece[-1] in ".?!" else piece + "."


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
    r"friend|friends|mother|father|mom|dad|years old|speechless|could not|couldn't|promise|"
    r"umiyak|umiiyak|iyak|masaya|malungkot|namatay|nawala|naligtas|nagligtas|nanay|tatay|mama|papa|lola|lolo|"
    r"kaibigan|pamilya|mag-isa|nag-iisa|pangarap|sayang|pangako|nagulat|natawa|nasaktan|nahiya)\b", re.I)
OPENER = re.compile(
    r"\b(let me tell you|here's|here is|what if|do you know|did you know|have you ever|imagine|"
    r"the (?:secret|truth|reason|worst|best|biggest)|nobody|no one|i (?:quit|lost|almost|never)|"
    r"alam (?:mo|niyo|nyo|ninyo) ba|hindi ko (?:akalain|makakalimutan)|(?:yung|ang) (?:sikreto|totoo|pinaka\w+)|"
    r"akala ko|paano kung|bakit|may kuwento|may kwento)\b", re.I)
TOPIC = re.compile(
    r"^(?:okay,? |ok,? |alright,? |all right,? |so,? |and |now,? )*(?:"
    r"(?:tip |step |rule |lesson |reason |mistake |thing )?number (?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\b|"
    r"(?:tip|step|rule|lesson|reason|mistake) (?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\b|"
    r"(?:first|second|third|fourth|fifth|last|next)(?:ly| of all| up| off)?,|"
    r"(?:the|my|our) (?:first|second|third|fourth|fifth|next|last|final) (?:one|thing|tip|step|rule|reason|mistake|question)\b|"
    r"(?:let's|let us) (?:talk about|move on|get into)|moving on|(?:another|one more) (?:thing|tip|reason|mistake)\b|"
    r"next question|finally,|(?:pang)?una,|una sa lahat|pangalawa|pangatlo|pang-?apat|panglima|"
    r"susunod(?: na)?\b|(?:tip|hakbang) (?:na )?(?:una|pangalawa|pangatlo)|isa pa,|ang (?:huli|susunod))", re.I)
PLUG = re.compile(
    r"\b(subscribe|sponsor\w*|link in the|promo code|welcome back|welcome to|thank you for (?:listening|watching)|"
    r"thanks for (?:listening|watching)|see you next|next (?:week|episode)|goodbye|check the notes|"
    r"mag-?subscribe|i-?like|i-?follow|i-?share|salamat sa (?:panonood|pakikinig)|code ko|link sa|sponsored)\b", re.I)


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
    v -= 3.0 if WEAK_START.match(first) else 0.0
    v += min(1.0, marks[-1]) if re.search(r"[.?!][\"']?$", last) else -1.0
    v -= 2.5 if sum(len(s["text"].split()) for s in sents) / dur < 0.8 else 0.0
    return v


def overlaps(x, y):
    return x["a"] < y["b"] and y["a"] < x["b"]


def candidates(sents, exc, lo, hi, limit):
    marks = [interest(s, exc) for s in sents]
    found = []
    # a little breathing room is added around the words later, so this comes out at least as long as asked
    for least in (lo + 0.3, lo - 0.7, lo * 0.7):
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


def loud_moments(sents, exc, total, lo, hi, limit):
    """Clips for games: built around the loudest reactions, with the lead-up before them."""
    calm = [sum(exc[max(0, i - 1):i + 2]) / len(exc[max(0, i - 1):i + 2]) for i in range(len(exc))]
    size = min(total, lo + 0.25 * (hi - lo))
    marks = [(s, interest(s, exc)) for s in sents]
    found = []
    for i, v in enumerate(calm):
        if v < 3.0 or v < max(calm[max(0, i - 4):i + 5]):
            continue
        t = i * STEP
        a = max(0.0, min(t - 0.62 * size, total - size))
        b = a + size
        # don't start or stop in the middle of a sentence when a gap is close by
        for s in sents:
            if s["a"] < a < s["b"]:
                a = s["a"] if a - s["a"] < 2.5 else a
            if s["a"] < b < s["b"]:
                b = s["b"] if s["b"] - b < 2.5 else b
        b = min(total, max(b, a + min(lo + 0.3, total)), a + hi)
        inside = [(s, m) for s, m in marks if s["b"] > a and s["a"] < b]
        words = sum(max(-2.0, min(3.0, m)) for s, m in inside)
        loud = sum(x > 4.0 for x in calm[int(a / STEP):int(b / STEP)])
        found.append({"a": a, "b": b, "game": True, "score": v + 0.25 * min(12, loud) + 0.5 * max(-4.0, min(6.0, words)),
                      "text": " ".join(s["text"] for s, _ in inside)})
    found.sort(key=lambda c: -c["score"])
    picked = []
    for c in found:
        if not any(overlaps(c, p) for p in picked):
            picked.append(c)
    return picked[:limit]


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
    share = 0.3 if job.lang == "tl" else 0.5      # the small AI follows Tagalog less well
    for c in cands:
        base = (c["score"] - low) / (top - low) if top > low else 1.0
        c["final"] = base if c["ai"] is None else (1 - share) * base + share * (c["ai"] / 10.0)
    cands.sort(key=lambda c: -c["final"])


def fallback_copy(text):
    parts = [p for p in re.split(r"(?<=[.?!])\s+", text) if 3 <= len(p.split()) <= 12]
    parts.sort(key=lambda p: -(len(HOOKS.findall(p)) * 2 + ("?" in p) + ("!" in p)))
    title = parts[0] if parts else " ".join(text.split()[:8])
    return {"title": title, "caption": title, "hashtags": ["shorts", "clips", "fyp"]}


PICK = {"type": "object", "required": ["best", "hashtags"],
        "properties": {"best": {"type": "integer", "minimum": 1, "maximum": 4},
                       "hashtags": {"type": "array", "minItems": 3, "maxItems": 5,
                                    "items": {"type": "string", "maxLength": 20}}}}


BIG = re.compile(r"[$\u20b1]\s?\d[\d,.]*|\b\d[\d,.]* (?:million|billion|thousand|milyon|libo)\b|\b\d{1,3}(?:,\d{3})+\b", re.I)
HANGING = re.compile(      # a line that stops here is only half a thought
    r"\b(?:said|says|say|and|but|or|to|of|the|a|an|in|on|at|for|from|with|was|were|is|are|that|because|like|about|if|when|i|my|his|her|"
    r"sabi|ng|sa|ang|at|na|kasi|pero|yung|si|ko|mga)$", re.I)
VAGUE = re.compile(r"^(?:he|she|it|they|his|her|their|this|that|that's|it's|he's|she's|one of them)\b", re.I)


def unquote(x):
    """Takes out quotation marks that were left without their other half."""
    x = x.strip()
    return re.sub(r"[\"\u201c\u201d]", "", x) if len(re.findall(r"[\"\u201c\u201d]", x)) % 2 else x


def strong_lines(text):
    """Short lines out of the clip that could be its title, the strongest first."""
    lines = []
    for s in re.split(r"(?:(?<=[.?!])|(?<=[.?!][\"\u201d]))\s+", text):
        n = len(s.split())
        if n > 11:
            bits, cur = re.split(r",\s+", s), ""
            for b in bits:
                if cur and len((cur + " " + b).split()) > 11:
                    lines.append(cur)
                    cur = b
                else:
                    cur = cur + ", " + b if cur else b
            lines.append(cur)
        else:
            lines.append(s)
    lines = [re.sub(r"^(?:at|tapos|kaya|kasi|so|and|okay guys|okay),?\s+", "", unquote(x), flags=re.I).strip(" ,.") for x in lines]
    good = [x for x in lines if 3 <= len(x.split()) <= 11 and not PLUG.search(x)]
    worth = {x: 1.5 * len(HOOKS.findall(x)) + min(2, len(EMOTION.findall(x))) + 1.5 * bool(OPENER.search(x))
             + ("?" in x) - 0.3 * abs(len(x.split()) - 6) + 1.5 * bool(BIG.search(x)) - 3.0 * bool(HANGING.search(x))
             - 1.2 * bool(VAGUE.match(x)) - 1.5 * bool(re.match(r"(?:mom|dad|mama|papa|bro|man|guys|yeah|yes|no|well|oh),", x, re.I))
             for x in good}
    good = sorted(dict.fromkeys(good), key=lambda x: -worth[x])[:4]
    return good or [" ".join(text.split()[:8]).strip(" ,.") + "\u2026"]


def own_words(clip, lang):
    """A title without any AI: the strongest real line of the speaker."""
    if len(clip["text"].split()) < 3:           # a game moment without talking
        line = "Abangan mo 'to" if lang == "tl" else "Wait for it"
        return {"title": line, "caption": line + ".", "hashtags": ["gaming", "clips", "fyp"]}
    lines = strong_lines(clip["text"])
    title = lines[0]
    more = next((x for x in lines if x != title), " ".join(clip["text"].split()[:14]).strip(" ,."))
    more += "" if more[-1:] in ".!?" else "."
    return {"title": title[:1].upper() + title[1:], "caption": more[:1].upper() + more[1:],
            "hashtags": ["pinoy", "tagalog", "fyp"] if lang == "tl" else ["shorts", "clips", "fyp"]}


def tagalog_copy(clip, ai):
    """Small AIs write poor Tagalog, so the title is a real line of the speaker. The AI only chooses."""
    lines = strong_lines(clip["text"])
    ans = ai.ask("A Filipino video clip says:\n" + clip["text"][:1500] + "\n\nWhich line is the best title?\n" +
                 "\n".join("%d. %s" % (i + 1, x) for i, x in enumerate(lines)) +
                 "\n\nbest: the number of the line.\nhashtags: 3 to 5 simple English or Tagalog words about the subject.",
                 PICK, 80) if len(lines) > 1 else None
    ans = ans if isinstance(ans, dict) else {}
    n = ans.get("best")
    n = n - 1 if isinstance(n, int) and 0 < n <= len(lines) else 0
    title = lines[n]
    rest = [x for x in lines if x != title]
    more = rest[0] + ("" if rest[0][-1] in ".!?" else ".") if rest else " ".join(clip["text"].split()[:14]).strip(" ,.") + "\u2026"
    return {"title": title[:1].upper() + title[1:], "caption": more[:1].upper() + more[1:],
            "hashtags": ans.get("hashtags") or ["pinoy", "tagalog", "fyp"]}


def write_copy(job, clip, ai):
    path = os.path.join(job.work, "titles.json")
    memo = cached(path)
    k = key(clip["text"])
    if job.lang == "tl":
        if k not in memo:
            memo[k] = tagalog_copy(clip, ai)
            save_json(path, memo)
        return memo[k]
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
            if t.get("t_dtw", -1) >= 0:         # the moment this bit of the word is really heard
                a = t["t_dtw"] / 100.0
                b = a + 0.28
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
        if out:
            out[-1][1] = min(out[-1][1], max(a, out[-1][0] + 0.04))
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


GHOST = re.compile(r"^(?:thank you(?: (?:so|very) much)?(?: for watching)?|thanks for watching|bye|you|"
                   r"(?:maraming )?salamat(?: po)?(?: sa panonood)?|please subscribe)$")


def drop_ghosts(words, loud, offset):
    """In silence Whisper likes to 'hear' a polite goodbye. Remove it if the sound there is quiet."""
    if len(words) < 8 or not loud:
        return words
    usual = sorted(loud[int((offset + words[0][0]) / STEP):int((offset + words[-1][1]) / STEP) + 1] or [0.0])
    usual = usual[len(usual) // 2]
    for n in range(6, 0, -1):
        tail = words[-n:]
        if GHOST.match(" ".join(bare(" ".join(w[2] for w in tail)))):
            part = loud[int((offset + tail[0][0]) / STEP):int((offset + tail[-1][1]) / STEP) + 1]
            if part and sum(part) / len(part) < usual - 10:
                return words[:-n]
    return words


def snap(words, at, end, most=999):
    """When the two hearings differ too much to match: the nearest beginning and end of a sentence."""
    if len(words) < 6:
        return None
    stops = [i for i, w in enumerate(words) if re.search(r"[.?!][\"']?$", w[2])
             or i + 1 < len(words) and words[i + 1][0] - w[1] > 0.45]
    starts = [0] + [i + 1 for i in stops if i + 1 < len(words)]
    first = min(starts, key=lambda i: abs(words[i][0] - at))
    if abs(words[first][0] - at) > 2.6:
        first = min(range(len(words)), key=lambda i: abs(words[i][0] - at))
    if first == 0 and words[0][0] < 1.2:        # the very edge is probably the tail of another sentence
        first = next((i for i in starts[1:] if words[i][0] <= at + 4.5), 0)
    fits = [i for i in stops + [len(words) - 1] if words[i][1] - words[first][0] < most]
    last = min(fits or [len(words) - 1], key=lambda i: abs(words[i][1] - end))
    if abs(words[last][1] - end) > 2.6:
        last = min(range(len(words)), key=lambda i: abs(words[i][1] - end))
    return (first, last) if last - first > 4 else None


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


MEME = (560, 1640)       # where the picture sits in the white meme layout
PLACES = {"low": 1660, "normal": 1480, "high": 1190}
SIZES = {"small": 0.8, "medium": 1.0, "large": 1.22}
# colours are written blue-green-red, as subtitle files want them
LOOKS = {
    "marker": {"hit": "00E5FF"},                                        # the spoken word turns yellow
    "green": {"hit": "4DFF39"},
    "fill": {"hit": "B45CFF", "stay": True},                            # words stay coloured once spoken
    "box": {"hit": "101010", "edge": "00E5FF", "bord": 15, "shadow": 0},  # black word on a yellow patch
    "pop": {"size": 150, "words": 1, "chars": 12, "bounce": True},      # one big word at a time
    "neon": {"font": "Poppins", "size": 108, "words": 4, "chars": 16, "glow": True},     # glowing words in changing colours
    "clean": {"font": "Poppins", "size": 66, "caps": False, "bord": 4, "shadow": 2, "words": 6, "chars": 30},
}
PLAIN = {"font": "Anton", "size": 104, "caps": True, "hit": "", "edge": "", "bord": 8, "shadow": 3,
         "words": 4, "chars": 18, "stay": False, "bounce": False, "glow": False}
NEON = ("FFF000", "00F0FF", "FF30E0", "40FF30", "2860FF")


def group_words(words, most=4, chars=18):
    groups, cur = [], []
    for w in words:
        if cur and (len(cur) >= most or w[0] - cur[-1][1] > 0.6
                    or len(" ".join(x[2] for x in cur)) + len(w[2]) > chars
                    or re.search(r"[.?!]$", cur[-1][2])):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def make_ass(path, words, title, dur, place="normal", look="marker", size="medium", until=None, hits=(), meme=False, high=270, seam=0):
    k = dict(PLAIN, **LOOKS.get(look, {}))
    scale = SIZES.get(size, 1.0)
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Word,%s,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,%d,0,0,0,100,100,1,0,1,%d,%d,2,70,70,440,1
Style: Meme,Poppins,100,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,1,0,0,2,80,80,1370,1
Style: Title,Anton,%d,&H00101010,&H00101010,&H00FFFFFF,&H00FFFFFF,0,0,0,0,100,100,0,0,3,16,0,8,110,110,%d,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" % (k["font"], round(k["size"] * scale), -1 if k["font"] == "Poppins" else 0,
       8 if look == "box" else k["bord"], k["shadow"], 96 if len(title) <= 42 else 80, high)
    lines = []
    if title and meme:
        lines.append("Dialogue: 2,%s,%s,Meme,,0,0,0,,%s" % (ass_time(0), ass_time(dur), ass_text(title)))
    elif title:
        lines.append("Dialogue: 2,%s,%s,Title,,0,0,0,,%s" % (
            ass_time(0), ass_time(min(dur, until or dur)), ass_text(title)))
    top, bottom = MEME if meme else (0, 1920)
    for t, kind in hits:            # a flash of light over the picture that fades away
        colour, start, ms = ("2020FF", "70", 550) if kind == "boom" else ("FFFFFF", "38", 260)
        lines.append("Dialogue: 0,%s,%s,Word,,0,0,0,,{\\an7\\pos(0,0)\\bord0\\shad0\\fscx100\\fscy100\\1c&H%s&\\1a&H%s&"
                     "\\t(0,%d,\\1a&HFF&)\\p1}m 0 %d l 1080 %d 1080 %d 0 %d{\\p0}" % (
                         ass_time(t), ass_time(t + ms / 1000.0), colour, start, ms, top, top, bottom, bottom))

    def paint(word, on):
        t = ass_text(plain(word))
        t = t.upper() if k["caps"] else t
        if not on or not k["hit"]:
            return t
        edge = "\\3c&H%s&\\bord%d\\shad0" % (k["edge"], k["bord"]) if k["edge"] else ""
        grow = "" if k["stay"] or k["edge"] else "\\fscx108\\fscy108"
        return "{\\c&H%s&%s%s}%s{\\r}" % (k["hit"], edge, grow, t)
    # large letters need fewer of them on a line
    groups = group_words(words, k["words"], round(k["chars"] / max(1.0, scale)))
    # in a split picture "high" means on the line between the face and the game
    spot = "\\pos(540,%d)" % (seam + 60 if seam and place == "high" else PLACES.get(place, 1480))
    free = 0.0
    for gi, g in enumerate(groups):
        limit = groups[gi + 1][0][0] if gi + 1 < len(groups) else dur
        end = min(limit, g[-1][1] + 0.35)
        turns = [(g[0][0], end, -1)] if not k["hit"] and not k["glow"] else [
            (w[0], g[i + 1][0] if i + 1 < len(g) else end, i) for i, w in enumerate(g)]
        for a, b, i in turns:
            begin = max(free, a)
            free = stop = max(begin + 0.04, b)
            text = " ".join(paint(x[2], j == i or (k["stay"] and j < i)) for j, x in enumerate(g))
            move = "\\fscx78\\fscy78\\t(0,80,\\fscx108\\fscy108)\\t(80,150,\\fscx100\\fscy100)" if k["bounce"] else ""
            if k["glow"]:           # words light up one after the other; a blurred copy behind makes the glow
                shade = NEON[gi % len(NEON)]
                said = [ass_text(plain(x[2])).upper() for x in g]
                text = " ".join(said[:i + 1]) + ("{\\alpha&HFF&} " + " ".join(said[i + 1:]) if said[i + 1:] else "")
                lines.append("Dialogue: 1,%s,%s,Word,,0,0,0,,{%s\\1c&H%s&\\3c&H%s&\\bord16\\blur18\\shad0\\3a&H40&}%s" % (
                    ass_time(begin), ass_time(stop), spot, shade, shade, text))
                move = "\\1c&H%s&\\3c&H202020&\\bord3\\shad0" % shade
            lines.append("Dialogue: 1,%s,%s,Word,,0,0,0,,{%s%s}%s" % (ass_time(begin), ass_time(stop), spot, move, text))
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")


# ---------------------------------------------------------------- video
def find_hits(job, c, exc):
    """The punches of a clip: strong words and loud moments, a few seconds apart."""
    found = []
    for a, b, w in c["words"]:
        if a < 0.8 or a > c["dur"] - 0.8:
            continue
        i = int((c["start"] + a) / STEP)
        v = 1.6 * bool(HOOKS.search(w) or EMOTION.search(w)) + 2.0 * bool(REACT.search(w)) + 1.0 * w.endswith("!")
        found.append((v + max(exc[i:i + 2] or [0.0]) / 4.0, a))
    picked = []
    for v, a in sorted(found, reverse=True):
        if v >= 1.2 and all(abs(a - b) > 2.6 for b in picked):
            picked.append(a)
        if len(picked) >= c["dur"] / 4.5:
            break
    strongest = picked[:max(1, len(picked) // 3)]
    return [(a, "boom" if a in strongest else "flash") for a in sorted(picked)]


def zoom(hits):
    """The picture jumps closer on a punch, then settles; every second time it stays a little closer."""
    parts, level = [(0.0, 1.0, 0.0)], 1.0
    for t, kind in hits:
        level = 1.1 if level == 1.0 else 1.0
        parts.append((t, level, 0.14 if kind == "boom" else 0.09))
    expr = ""
    for n in range(len(parts) - 1, -1, -1):
        t, level, kick = parts[n]
        now = "%.2f+%.2f*max(0,1-(it-%.2f)/0.3)" % (level, kick, t) if kick else "%.2f" % level
        expr = "if(lt(it,%.2f),%s,%s)" % (parts[n + 1][0], now, expr) if expr else now
    return expr


LOOKS_A_SECOND = 3


def framing(samples, cuts, dur, shape):
    """Where to cut the upright picture out of a wide one, shot by shot.

    samples: for every look at the video, the faces in it as [left, top, width, height], all from 0 to 1.
    Returns [from, to, None or [[time, left edge], ...]]. None means the whole picture has to be shown.
    """
    wide = 9 / 16 / shape                       # the part of the width that fits on an upright screen
    edges = [0.0] + [t for t in cuts if 0.05 < t < dur - 0.05] + [dur]
    shots = []
    for a, b in zip(edges, edges[1:]):
        if b - a < 0.02:
            continue
        # a look right at a cut can still show the shot before it
        near = [(i / LOOKS_A_SECOND, f) for i, f in enumerate(samples) if a + 0.04 <= i / LOOKS_A_SECOND < b - 0.02]
        spots, apart = [], 0
        for t, faces in near:
            big = max([f[3] for f in faces] or [0.0])
            if big < 0.09:                      # nobody, or only people far away
                continue
            main = [f for f in faces if f[3] > 0.55 * big]
            left, right = min(f[0] for f in main), max(f[0] + f[2] for f in main)
            if right - left > 0.85 * wide:
                apart += 1
            else:
                spots.append([t, (left + right) / 2])
        if not near or len(spots) < 0.5 * len(near) or apart > len(spots) * 0.5:
            way = None
        else:
            # one wrong look must not make the picture jump, so each spot is the middle one of its neighbours
            calm = [[t, sorted(x for _, x in spots[max(0, i - 2):i + 3])[len(spots[max(0, i - 2):i + 3]) // 2]]
                    for i, (t, _) in enumerate(spots)]
            xs = sorted(x for _, x in calm)
            if xs[-1] - xs[0] < 0.3 * wide:     # sitting still: a still picture looks best
                calm = [[a, (xs[0] + xs[-1]) / 2]]
            else:                               # walking: follow slowly
                calm = [[sum(t for t, _ in calm[i:i + 3]) / len(calm[i:i + 3]), sum(x for _, x in calm[i:i + 3]) / len(calm[i:i + 3])]
                        for i in range(0, len(calm), 3)]
            way = [[t, max(0.0, min(1.0 - wide, x - wide / 2))] for t, x in calm]
        if shots and way is None and shots[-1][2] is None:
            shots[-1][1] = b
        else:
            shots.append([a, b, way])
    return shots


def path_of(shots, shape):
    """The left edge of the cut as a formula of time for FFmpeg, in parts of the width."""
    steps = []                                  # from when on, which formula
    for a, b, way in shots:
        if way is None:
            steps.append((a, "%.4f" % ((1 - 9 / 16 / shape) / 2)))
            continue
        steps.append((a, "%.4f" % way[0][1]))
        for (t, x), (u, y) in zip(way, way[1:]):
            steps.append((t, "%.4f+%.4f*(t-%.3f)" % (x, (y - x) / max(0.01, u - t), t)))
        if len(way) > 1:
            steps.append((way[-1][0], "%.4f" % way[-1][1]))

    def halves(some):                           # a tree: FFmpeg allows only so many brackets inside each other
        if len(some) == 1:
            return some[0][1]
        m = len(some) // 2
        return "if(lt(t,%.3f),%s,%s)" % (some[m][0] - 0.01, halves(some[:m]), halves(some[m:]))
    return halves(steps) if steps else "%.4f" % ((1 - 9 / 16 / shape) / 2)


def facecam(samples, mean, shape):
    """Finds the small camera picture of a streamer inside a game video.

    mean: all looks averaged, as rows of grey. The game moves and blurs away, the edges of the camera picture stay.
    Returns {"cam": [left, top, width, height], "game": [left, width], "tall": height of the face part}, or None.
    """
    best = []
    small = [[f for f in faces if 0.035 < f[3] < 0.38] for faces in samples]
    mid = lambda f: (f[0] + f[2] / 2, f[1] + f[3] / 2)
    for seed in [f for faces in small for f in faces][::3]:
        x, y = mid(seed)
        near = [fs[0] for fs in ([f for f in faces if abs(mid(f)[0] - x) < 0.05 and abs(mid(f)[1] - y) < 0.08] for faces in small) if fs]
        if len(near) > len(best):
            best = near
    if not samples or len(best) < 0.4 * len(samples):
        return None
    fx, fy, fw, fh = (sorted(f[k] for f in best)[len(best) // 2] for k in range(4))
    rows, cols = len(mean), len(mean[0])

    def edge(low, high, span, across):
        """The strongest straight line between low and high that runs along the whole span."""
        n, m = (cols, rows) if across else (rows, cols)
        a, b = max(0, int(span[0] * m)), min(m, int(span[1] * m) + 1)
        lines = []
        for p in range(max(1, int(low * n)), min(n - 1, int(high * n) + 1)):
            steps = sorted(abs(mean[q][p] - mean[q][p - 1]) if across else abs(mean[p][q] - mean[p - 1][q]) for q in range(a, b))
            if steps and steps[len(steps) // 4] >= 5.0:
                lines.append((steps[len(steps) // 4], p / n))
        face = fx + fw / 2 if across else fy + fh / 2       # the game has lines too, so the nearest clear one counts
        clear = [p for v, p in lines if v >= 0.5 * max(lines)[0]]
        return min(clear, key=lambda p: abs(p - face)) if clear else None
    down, along = (fy - 0.2 * fh, fy + 1.3 * fh), (fx - 0.3 * fw, fx + 1.3 * fw)
    left = edge(fx - 4.5 * fw, fx - 0.15 * fw, down, True)
    right = edge(fx + 1.15 * fw, fx + 5.5 * fw, down, True)
    top = edge(fy - 2.0 * fh, fy + 0.01 * fh, along, False)
    bottom = edge(fy + 1.1 * fh, fy + 4.0 * fh, along, False)
    seen = sum(x is not None for x in (left, right, top, bottom))
    corner = not 0.3 < fx + fw / 2 < 0.7
    if seen < (1 if corner and fh < 0.2 else 2 if corner else 4):
        return None                 # just a person in the picture, not a camera in a corner
    left = (0.0 if fx < 1.6 * fw else fx - 1.2 * fw) if left is None else left
    right = (1.0 if 1 - fx - fw < 1.6 * fw else fx + 2.2 * fw) if right is None else right
    top = (0.0 if fy < 1.2 * fh else fy - 0.7 * fh) if top is None else top
    bottom = (1.0 if 1 - fy - fh < 1.5 * fh else fy + 2.2 * fh) if bottom is None else bottom
    if not (0.11 <= right - left <= 0.5 and 0.14 <= bottom - top <= 0.75):
        return None
    left, top, right, bottom = left + 0.004, top + 0.007, right - 0.004, bottom - 0.007      # without its frame
    wide, high = right - left, bottom - top
    tall = 2 * round(max(560, min(820, 1080 * high / (wide * shape))) / 2)
    want = 1080 / tall / shape                  # width for each unit of height, in parts of the picture
    if wide > high * want:
        w = high * want
        left, wide = max(left, min(right - w, fx + fw / 2 - w / 2)), w
    else:
        h = wide / want
        top, high = max(top, min(bottom - h, fy + 0.4 * fh - h / 2)), h
    part = min(1.0, 1080 / (1920 - tall) / shape)
    at = (1 - part) / 2                         # the middle of the game, moved a little if the camera is in the way
    if left < at + part and left + wide > at:
        at = min(at + 0.12, left + wide) if left + wide / 2 < 0.5 else max(at - 0.12, left - part)
    return {"cam": [left, top, wide, high], "game": [max(0.0, min(1 - part, at)), part], "tall": tall}


def watch(job, start, dur, at, span, text):
    """Looks at a clip a few times a second and finds the cuts and the faces. None if that is not possible.
    For the split look the answer is the place of the streamer's camera, if there is one."""
    folder = os.path.join(job.work, "looks")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    try:
        # the first picture always counts: FFmpeg stops with an error when a clip has no cuts at all
        ffmpeg(job, ["-ss", "%.3f" % start, "-t", "%.3f" % dur] + job.source() +
               ["-filter_complex", "[0:v:0]scale=%d:-2:flags=fast_bilinear,split[a][b];[a]fps=%d:round=up:start_time=0[faces];"
                                   "[b]scale=160:-2:flags=fast_bilinear,select='eq(n,0)+gt(scene,0.22)',metadata=print:file=looks/cuts.txt[cuts]" % (1120 if job.style == "split" else 640, LOOKS_A_SECOND),
                "-map", "[faces]", "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-q:v", "4", "looks/%05d.jpg", "-map", "[cuts]", "-f", "null", "-"],
               5, dur, at, span * 0.6, text)
        if job.style == "split":
            samples = json.loads(str(job.listener.corners(folder)))
            job.info.setdefault("camera", []).append(sum(bool(x) for x in samples))
            spot = facecam(samples, json.loads(str(job.listener.average(folder))), job.shape)
            if spot:
                return spot
        samples = json.loads(str(job.listener.faces(folder)))
        with open(os.path.join(folder, "cuts.txt")) as f:
            cuts = [float(x) for x in re.findall(r"pts_time:([\d.]+)", f.read())]
        return framing(samples, cuts, dur, job.shape) if samples else None
    except (Cancelled, WrongChip):
        raise
    except Exception as e:                      # a clip with a plain cut is better than no clip
        job.info["faces"] = "failed: %r" % e
        return None
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def render(job, start, dur, fps, at, span, text, out, hits=(), shots=None):
    w, h = (720, 1280) if job.small else (1080, 1920)
    slow = "fps=30," if fps > 31 else ""        # first, so that dropped frames cost nothing

    def punch(wide, high):
        if not hits:
            return ""
        rate = "30" if fps > 31 or fps < 10 else "%.3f" % fps
        return ",format=yuv420p,fps=%s,zoompan=z='%s':d=1:x='iw/2-iw/zoom/2':y='ih/2.3-ih/zoom/2.3':s=%dx%d:fps=%s" % (
            rate, zoom(hits), wide, high, rate)
    if isinstance(shots, dict):     # the streamer above, the game below
        tall = 2 * round(shots["tall"] * h / 1920 / 2)
        cam, (left, part) = shots["cam"], shots["game"]
        base = ("[0:v:0]%ssplit[x][y];[x]crop=iw*%.4f:ih*%.4f:iw*%.4f:ih*%.4f,scale=%d:%d,setsar=1[cam];"
                "[y]crop=iw*%.4f:ih:iw*%.4f:0,scale=%d:%d%s,setsar=1[game];[cam][game]vstack[v0]" % (
                    slow, cam[2], cam[3], cam[0], cam[1], w, tall, part, left, w, h - tall, punch(w, h - tall)))
    elif job.style == "meme":
        top, bottom = (round(x * h / 1920) for x in MEME)
        base = ("[0:v:0]%scrop='min(iw,ih)':'min(iw,ih)':(iw-ow)/2:(ih-oh)*0.3,scale=%d:%d%s,pad=%d:%d:0:%d:white,setsar=1[v0]" % (
            slow, w, bottom - top, punch(w, bottom - top), w, h, top))
    elif job.style in ("center", "split") or 0.5 < job.shape < 0.63:      # already upright: nothing to blur
        # cut first, then resize: far fewer pixels to work on
        left = ":x='iw*(%s)':y=0" % path_of(shots, job.shape) if shots else ""
        whole = [(a, b) for a, b, way in shots or [] if way is None]
        base = "[0:v:0]%scrop='min(iw,ih*9/16)':'min(ih,iw*16/9)'%s,scale=%d:%d%s,setsar=1" % (slow, left, w, h, punch(w, h))
        if whole:                   # these shots lose too much when cut, so the whole picture goes over a blurred one
            on = "+".join("between(t,%.3f,%.3f)" % (a - 0.01, b - 0.011) for a, b in whole)
            tall = 2 * round(w / job.shape / 2)
            base = base.replace("[0:v:0]" + slow, "[0:v:0]%ssplit=3[in][back][all];[in]" % slow)
            base += ("[cut];[back]crop='min(iw,ih*9/16)':ih,scale=%d:%d,boxblur=8:2,eq=brightness=-0.12,"
                     "scale=%d:%d:flags=fast_bilinear,setsar=1[bg];[all]scale=%d:%d,setsar=1[fg];"
                     "[cut][bg]overlay=enable='%s'[mid];[mid][fg]overlay=0:%d:enable='%s'" % (
                         w // 4, h // 4, w, h, w, tall, on, (h - tall) // 2, on))
        base += "[v0]"              # only the cut picture jumps closer: a zoom would push text off the sides of a whole one
    else:
        side = "crop='min(iw,ih*4/3)':ih," if job.style == "blur" else ""
        base = ("[0:v:0]%ssplit[x][y];"
                "[x]crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=%d:%d,boxblur=8:2,eq=brightness=-0.12,"
                "scale=%d:%d:flags=fast_bilinear,setsar=1[bg];"
                "[y]%sscale=%d:%d:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1[fg];"
                "[bg][fg]overlay=(W-w)/2:(H-h)/2%s[v0]" % (slow, w // 4, h // 4, w, h, side, w, h, punch(w, h)))
    graph = base + ";[v0]ass=clip.ass:fontsdir=fonts,format=yuv420p[v];[0:a:0]aresample=44100,aformat=channel_layouts=stereo"
    if hits:                        # short sounds, made here, so nobody owns them
        graph += "[talk]"
        for n, (t, kind) in enumerate(hits):
            sound = ("aevalsrc='0.55*sin(2*PI*(48*t-9*exp(-12*t)))*exp(-5*t)':d=0.7:s=44100" if kind == "boom" else
                     "anoisesrc=d=0.34:c=white:a=0.3:r=44100,highpass=f=900,lowpass=f=6500,afade=t=in:d=0.2,afade=t=out:st=0.2:d=0.14")
            early = 0 if kind == "boom" else 0.2
            graph += ";%s,aformat=channel_layouts=stereo,adelay=%d:all=1[s%d]" % (sound, 1000 * max(0, t - early), n)
        graph += ";[talk]%samix=inputs=%d:duration=first:normalize=0" % ("".join("[s%d]" % n for n in range(len(hits))), len(hits) + 1)
    graph += ",loudnorm=I=-14:TP=-1.5,aresample=44100[a]"
    ffmpeg(job, ["-ss", "%.3f" % start, "-t", "%.3f" % dur] + job.source() +
           ["-filter_complex", graph, "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "ultrafast" if job.fast else "superfast", "-crf", "21",
            "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "160k", "-t", "%.3f" % dur,
            "-movflags", "+faststart", out], 5, dur, at, span, text)


def hear_again(job, c, total, wav, on_part):
    """The exact words of a chosen clip, and where it should start and end."""
    wide = max(0.0, c["a"] - 2.5)
    # "dtw" follows the sound itself. Without it the words come up to a second too early.
    if job.fast or job.look == "none":          # the small model is enough to find where to cut
        model, kind = ("ggml-base-tl-q5_1.bin", "base") if job.lang == "tl" else ("ggml-base.en-q5_1.bin", "base.en")
    elif job.lang == "tl":                      # Tagalog needs the big one to be right most of the time
        model, kind = "ggml-large-v3-turbo-q5_0.bin", "large.v3.turbo"
    else:
        model, kind = "ggml-small.en-q5_1.bin", "small.en"
    path = os.path.join(job.work, "exact-%s.json" % key("%.2f %.2f %s" % (c["a"], c["b"], model)))
    if not os.path.exists(path):
        # listen with the better model, a little wider than the clip
        part = os.path.join(job.work, "clip.wav")
        ffmpeg(job, ["-ss", "%.3f" % wide, "-t", "%.3f" % (min(total, c["b"] + 3.2) - wide),
                     "-i", wav, "-c", "copy", part])
        extra = ["-ojf", "-dtw", kind, "-nfa"] + ([] if kind == "small.en" else ["-bs", "1", "-bo", "1"])
        save_json(path, words_from(whisper(job, quickest(job, model), part, extra, on_part)))
        os.remove(part)
    words = drop_ghosts(load_json(path), job.loud, wide)
    def matched():
        return line_up(words, c["text"], c["a"] - wide, c["b"] - wide)

    def paused():
        return snap(words, c["a"] - wide, c["b"] - wide, job.longest)
    # the quick Tagalog model writes no full stops, so there the speaker's pauses say more than its text
    exact = paused() or matched() if job.lang == "tl" else matched() or paused()
    if c.get("game"):               # the sound chose this moment, so its edges stay where they are
        begin, finish = c["a"] - wide, c["b"] - wide
        words = [w for w in words if w[0] >= begin - 0.1 and w[1] <= finish + 0.2]
    elif exact:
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
    if len(words) > 8 or c.get("game"):
        c["text"] = " ".join(w[2] for w in words)       # better words for the title too


def longer(c, sents, hi):
    """Adds the next sentence, or the one before, without running into another topic."""
    after = next((s for s in sents if s["a"] >= c["b"] - 0.05), None)
    before = next((s for s in reversed(sents) if s["b"] <= c["a"] + 0.05), None)
    if after and not TOPIC.search(after["text"]) and after["b"] - c["a"] <= hi:
        return dict(c, b=after["b"], text=c["said"] + " " + after["text"], said=c["said"] + " " + after["text"])
    if before and not TOPIC.search(c["said"]) and c["b"] - before["a"] <= hi:
        return dict(c, a=before["a"], text=before["text"] + " " + c["said"], said=before["text"] + " " + c["said"])
    return None


def make(job):
    job.progress(1, 0.0, "", True)
    total, fps = probe(job)
    if job.minutes:
        total = min(total, job.minutes * 60.0)
    job.info["length"] = total
    job.work = os.path.join(job.home, "work", key("%s|%d|%.1f" % (job.name, job.size, total)))
    os.makedirs(job.work, exist_ok=True)
    fonts = os.path.join(job.work, "fonts")
    shutil.copytree(os.path.join(job.home, "fonts"), fonts, dirs_exist_ok=True)

    wav = os.path.join(job.work, "audio.wav")
    if not os.path.exists(wav):
        ffmpeg(job, job.source() + ["-map", "0:a:0", "-t", "%.3f" % total, "-ac", "1", "-ar", "16000",
                                    "-c:a", "pcm_s16le", "audio.tmp.wav"], 1, total)
        os.replace(os.path.join(job.work, "audio.tmp.wav"), wav)
    loud = job.loud = loudness(job, wav)

    check_language(job, wav, total, loud)
    exc = excitement(loud)
    segs = rough_transcript(job, wav, total, loud)
    sents = to_sentences(list(split_quiet(segs, loud)) if job.lang == "tl" else segs)
    job.info["words"] = sum(len(s["text"].split()) for s in sents)
    if not sents and not job.game:
        raise Stop("I couldn't hear clear speech in this video, so there was nothing to clip.")

    many = max(job.clips + 2, job.clips * 2)
    cands = loud_moments(sents, exc, total, job.shortest, job.longest, many) if job.game else []
    job.info["loud"] = len(cands)
    for c in candidates(sents, exc, job.shortest, job.longest, many) if len(cands) < job.clips and sents else []:
        if not any(overlaps(c, x) for x in cands):      # a quiet game video: good talking fills it up
            cands.append(c)
    job.info["checked"] = len(cands)
    if not cands:
        raise Stop("No part had enough talking for clips this long. Try a shorter clip length.")
    job.progress(3, 0.0, "", True)
    job.info["rated"] = 0
    if not job.fast and not job.game:       # the candidates already come with the best first
        ai = LocalAI(job)
        try:
            rate(job, cands, ai)
            job.info["rated"] = sum(c["ai"] is not None for c in cands)
        finally:
            ai.close()          # frees memory before the bigger speech model loads
            job.proc = None
    chosen = cands[:job.clips]
    for i, c in enumerate(chosen):
        c["said"] = c["text"]
        for _ in range(4):
            hear_again(job, c, total, wav, lambda f: job.progress(4, 0.7 * (i + f) / len(chosen), "listening again to the chosen clips"))
            more = longer(c, sents, job.longest) if c["dur"] < job.shortest - 0.2 and not c.get("game") else None      # exact cuts can come out shorter
            if not more:
                break
            c.update(more)
    job.progress(4, 0.7, "", True)
    if job.fast or not any(len(c["text"].split()) > 8 for c in chosen):
        for c in chosen:
            c.update(own_words(c, job.lang))
    else:
        ai = LocalAI(job)
        try:
            for i, c in enumerate(chosen):
                job.progress(4, 0.7 + 0.3 * i / len(chosen), "", True)
                c.update(write_copy(job, c, ai) if len(c["text"].split()) > 8 else own_words(c, job.lang))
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
        title = unquote(plain(str(c["title"])).strip(" .")).strip("' .")
        if re.fullmatch(r"[\"\u201c][^\"\u201c\u201d]*[\"\u201d]", title):
            title = title[1:-1].strip(" .")
        if len(title) > 70:
            title = title[:69].rsplit(" ", 1)[0].strip(" ,") + "\u2026"
        tag = key("%.2f %.2f %s %s %s %s %s %s %s %s %s" % (
            c["a"], c["b"], job.hype, job.style, job.small, job.title, job.place, job.look, job.letters, job.fast, title))
        if tag not in done:
            start, dur = c["start"], c["dur"]
            hits = find_hits(job, c, exc) if job.hype else []
            look = 0.0
            shots = None
            if job.style in ("center", "split") and job.shape > 0.63:
                look = 0.3
                shots = watch(job, start, dur, i / n, look / n, text)
                if isinstance(shots, dict):
                    job.info["split"] = job.info.get("split", 0) + 1
                for a, b, way in shots if isinstance(shots, list) else []:
                    job.info["on_faces" if way else "on_whole"] = job.info.get("on_faces" if way else "on_whole", 0.0) + b - a
            seam = shots["tall"] if isinstance(shots, dict) else 0
            high = (seam + (150 if job.place == "high" else 50)) if seam else 150 if job.style in ("center", "split") else 270
            make_ass(os.path.join(job.work, "clip.ass"), [] if job.look == "none" else c["words"],
                     "" if job.title == "off" else title, dur, job.place, job.look, job.letters, 3.0 if job.title == "start" else dur,
                     hits, job.style == "meme", high, seam)
            safe = re.sub(r"[^\w -]+", "", title).strip()[:45] or "clip"
            out = os.path.join(job.work, "%02d %s.mp4" % (i + 1, safe))
            render(job, start, dur, fps, (i + look) / n, (1.0 - look) / n, text, out, hits, shots)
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
