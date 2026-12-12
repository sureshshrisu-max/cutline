# Cutline

An AI-assisted video editor. The full plan is in [docs/spec.md](docs/spec.md).

## What works now

Raw footage in, a cleanly cut MP4 with captions out, without the ums and uhs.

Needs Python 3.10+ and FFmpeg (`ffmpeg` and `ffprobe` on PATH).
On Windows: `winget install Gyan.FFmpeg.Essentials`, then open a new terminal.

Set up once:

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

Then cut the silences and filler words, add captions and render:

```powershell
.venv\Scripts\python -m services.worker.ai.silence raw.mp4 -o timeline.json
```

```powershell
.venv\Scripts\python -m services.worker.ai.fillers timeline.json
```

```powershell
.venv\Scripts\python -m services.worker.ai.captions timeline.json
```

```powershell
.venv\Scripts\python -m services.worker.render.timeline_to_ffmpeg timeline.json -o cut.mp4
```

`timeline.json` is the edit decision list. Edit it by hand and render again;
source files are never modified.

- Too much or too little cut: adjust `--threshold` (dBFS, default -35),
  `--min-silence` and `--padding`.
- Filler removal cuts "um", "uh" and "er" by default. `--words like,basically`
  replaces that list. It can miss fillers that Whisper does not write down.
- A caption word is wrong: fix it under `captions.words` and render again.
- Captions use timeline time, so rerun the captions step after changing clips.
- Caption options: `--language en` or `hi`, `--style karaoke` or `plain`, and
  `--model` (default `small`, downloaded on first use, about 480 MB).

## Tests

```powershell
.venv\Scripts\python -m unittest -v
```

## Not built yet

Text and audio tracks, transitions, crop, colour temperature, proxies,
the API, the web editor, the desktop shell and every AI feature except silence
and filler removal and captions. The renderer refuses a timeline that uses something it cannot draw.
