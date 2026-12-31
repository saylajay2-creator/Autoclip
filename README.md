# AutoClip

An Android app that turns a long English video into short vertical clips, with word-by-word subtitles and a title.
Everything runs on the phone. It only uses the internet once, to download its AI models (about 1.4 GB).

**Get it:** open [Releases](../../releases/latest) on your phone and download `AutoClip.apk`. Needs a 64-bit phone from about 2019 or later with Android 10+.

## How it works
1. FFmpeg takes out the audio.
2. Whisper (base.en) writes a quick transcript of the whole video.
3. The app scores every possible clip, and Qwen2.5 1.5B rates the best ones and writes titles.
4. Whisper (small.en) listens again to the chosen clips for accurate word timing.
5. FFmpeg cuts, reframes and subtitles them.

`native/build.sh` builds the engines, `app/` is the app, `app/src/main/python/clipper.py` does the choosing.
GitHub builds the APK, and uses the whole app on a virtual phone, on every push.

## Licenses
The app includes FFmpeg with x264 (GPL v2 or later), so the app as a whole is offered under the GPL. It also includes
whisper.cpp and llama.cpp (MIT), libass (ISC), FreeType, HarfBuzz, FriBidi, dav1d, Chaquopy (MIT) and the Anton font (OFL).
`app/autoclip.keystore` is public on purpose: it only lets new homemade builds install over old ones.
Only install builds from this repository.
