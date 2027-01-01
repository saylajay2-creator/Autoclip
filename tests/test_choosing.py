"""The planted good moments must be found, cut cleanly, and the dull parts left out."""
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "../app/src/main/python"))
import clipper
for name in ("talk_transcript.json", "talk_transcript_lumps.json"):     # the second has several sentences per line
    sents = clipper.to_sentences(json.load(open(os.path.join(here, name))))
    got = clipper.candidates(sents, [0.0] * 400, 25, 60, 9)[:3]
    text = " | ".join(c["text"] for c in got)
    for good in ("worst mistake", "saved my whole business", "nobody tells you", "look at first", "What if I told you", "number one"):
        assert good in text, (name, good, text)
    for dull in ("shelves", "Welcome", "map on the wall"):
        assert dull not in text, (name, dull, text)
    got = clipper.candidates(sents, [0.0] * 400, 15, 30, 9)
    assert all(c["b"] - c["a"] >= 14.2 for c in got) and not any("parking" in c["text"] for c in got[:4]), got
# a numbered list: a clip must not start in one topic and end in the next
lines = ["Number two, angles are the fun part.", "You can go high, you can go low.", "You can go from side to side.",
         "People perceive things from a different perspective than what they're used to.", "It's just a fun way to keep things different.",
         "Number three, let's talk about lighting.", "Lighting is huge.", "Lighting will make or break your footage.",
         "You want to have some source of light on your face.", "Always have light on the subject and make the quality the best it can be."]
got = clipper.candidates([{"a": i * 4.0, "b": i * 4 + 3.8, "text": t, "laugh": False} for i, t in enumerate(lines)], [0.0] * 200, 15, 30, 5)
assert sorted(c["text"][:12] for c in got) == ["Number three", "Number two, "], got
c = {"a": 20.0, "b": 32.0, "said": "x", "text": "x"}
near = [{"a": 16.0, "b": 19.8, "text": "Before."}, {"a": 32.1, "b": 36.0, "text": "After."}, {"a": 36.0, "b": 40.0, "text": "Number four, next."}]
more = clipper.longer(c, near, 30)
assert (more["b"], more["text"]) == (36.0, "x After."), more
more = clipper.longer(more, near, 30)
assert (more["a"], more["text"]) == (16.0, "Before. x After."), more
quiet = [-20.0] * 20 + [-60.0] * 10
talk = [[i * 1.0, i + .9, "salita"] for i in range(10)] + [[11, 11.5, "Thank"], [11.5, 12, "you."]]
assert len(clipper.drop_ghosts(talk, quiet, 0)) == 10 and len(clipper.drop_ghosts(talk, [-20.0] * 30, 0)) == 12
assert clipper.strong_lines("Alam niyo ba, nag-resign ako nang walang ipon. Tapos umulan. Umiyak ako sa kusina.")[0].startswith("Alam niyo ba")
lump = list(clipper.split_quiet([[0.0, 12.0, "isa dalawa tatlo apat lima anim pito walo"]], [-20.0] * 11 + [-50.0] + [-20.0] * 13))
assert [x[2] for x in lump] == ["isa dalawa tatlo apat.", "lima anim pito walo."], lump
tail = [[.8 + i * .2, 1 + i * .2, "buntot"] for i in range(4)] + [[6.5 + i * .5, 6.9 + i * .5, "salita"] for i in range(20)]
assert clipper.snap(tail, 2.5, 16.3)[0] == 4
words = [[0, .3, "wall."], [1, 1.2, "What"], [1.2, 1.4, "if"], [1.4, 1.5, "I"], [1.5, 1.9, "told"], [2, 2.2, "you"],
         [3, 3.2, "our"], [3.2, 3.5, "number"], [3.5, 3.9, "one."], [5, 5.3, "That"]]
assert clipper.line_up(words, "What if I told you our number one.", 1.4, 3.2) == (1, 8)
clipper.make_ass("/tmp/t.ass", [[0, .5, "a"], [.5, .5, "b"], [.5, .52, "c."], [.53, 1, "d"]], "", 2)
times = [l.split(",")[1:3] for l in open("/tmp/t.ass") if l.startswith("Dialogue")]
assert all(x[1] <= y[0] for x, y in zip(times, times[1:])), times
print("ok")

# titles: whole thoughts that make sense alone
for text, want in (
    ('Yeah, Kai is my best friend, man. I like Kai. Somebody asked me, "Was Kai your best friend?" I said, "Yes." Speed lets in a fight here.',
     'Somebody asked me, "Was Kai your best friend?"'),
    ("In 2025, Forbes put Speed at about $20 million for the year. It's an estimate, but that is $82,000 a day. Here's where it goes. "
     "A house for his mom, about a million. And in July, 2026, nearly 11 million for a warehouse in Miami. It's 26,000 square feet.", None),
    ("I Show Speed made about 30 million dollars in one year. His friend Kai did it another way. He says he put 3 million dollars into it. "
     "Nobody does it alone. I\'m like, \"Mom, I was 12 years old.\" I\'m like, \"Mom, I want to be a streamer.\"", None)):
    got = clipper.strong_lines(text)
    print(got)
    assert got[0] == (want or got[0]) and not got[0].startswith("Mom,") and not got[0].endswith("said") and got[0].count('"') % 2 == 0, got
# the cut follows the people and shows the whole picture where there are none
face = lambda x: [x - .05, .2, .1, .25]
looks = [[face(.8)]] * 6 + [[]] * 6 + [[face(.2), face(.8)]] * 6 + [[face(.2 + i * .04)] for i in range(12)]
shots = clipper.framing(looks, [2.0, 4.0, 6.0], 10.0, 16 / 9)
assert [(a, b, bool(w)) for a, b, w in shots] == [(0.0, 2.0, True), (2.0, 6.0, False), (6.0, 10.0, True)], shots
assert abs(shots[0][2][0][1] - (.8 - .158)) < .01 and shots[2][2][0][1] < .2 < shots[2][2][-1][1], shots
assert clipper.path_of(shots, 16 / 9).count("(") < 60 and clipper.framing([], [], 5.0, 16 / 9) == [[0.0, 5.0, None]]

# games: the loudest moments, each with what came before it
loud = [1.0] * 240
loud[80:86] = [12.0] * 6
loud[150:153] = [9.0] * 3
got = clipper.loud_moments([{"a": 27.0, "b": 29.5, "text": "Wait, who is there?", "laugh": False}], loud, 120.0, 15, 30, 5)
assert len(got) == 2 and got[0]["a"] < 36 < 43 < got[0]["b"] and got[1]["a"] < 70 < 76 < got[1]["b"] and all(15 <= c["b"] - c["a"] <= 30 for c in got), got
assert clipper.loud_moments([], [1.0] * 240, 120.0, 15, 30, 5) == []
grey = [[200 if 240 <= x < 310 and 5 <= y < 60 else 60 for x in range(320)] for y in range(180)]
cam = clipper.facecam([[[.82, .1, .08, .14]]] * 20, grey, 16 / 9)
assert cam and .74 < cam["cam"][0] < .80 and cam["cam"][0] + cam["cam"][2] < .975 and cam["tall"] % 2 == 0, cam
assert clipper.facecam([[[.45, .2, .12, .3]]] * 20, [[60] * 320] * 180, 16 / 9) is None
