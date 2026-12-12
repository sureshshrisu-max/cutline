# Cutline: an AI-assisted video editor

## 1. What it is and who it's for

Cutline is a desktop and web video editor for creators who make talking-head, vlog, podcast and short-form content. Most of their editing time goes on repetitive work: cutting silences, adding captions, reframing for vertical, and finding the good parts. The AI handles that work. The user keeps full manual control through a normal timeline.

The pitch: drop in raw footage and get a rough cut with captions in 2 minutes. Then polish it on a real timeline.

## 2. Features

### Core editor (works without AI)

- Import video, audio and images, with a media bin and thumbnails
- Multi-track timeline: video, text/overlay and audio tracks
- Trim, split, ripple delete, reorder, snapping and zoom
- Clip properties: speed, volume, fades, crop and position, fit or fill
- Colour adjustments: brightness, contrast, saturation, temperature and LUTs
- Text and titles with animation presets, plus transitions (crossfade, dip to black)
- Undo/redo, keyboard shortcuts (J/K/L, S to split, Space to play) and autosave
- Export to MP4 (H.264/AAC) or WebM, in 16:9, 9:16 and 1:1 presets

### AI features, in build order

| # | Feature | How it works |
|---|---------|--------------|
| 1 | Silence and filler-word removal | Audio RMS for silences, plus the transcript for "um/uh/like" |
| 2 | Auto captions | Whisper (faster-whisper) gives word-level timestamps, then styled caption tracks |
| 3 | Text-based editing | Delete words in the transcript and the video cuts to match (Descript-style) |
| 4 | Scene detection | PySceneDetect or frame-difference histograms split clips at cuts |
| 5 | Auto reframe (16:9 to 9:16) | Face/person tracking (MediaPipe or YOLO), with a smoothed crop path |
| 6 | Highlight reel | An LLM scores transcript segments with audio energy and motion, then picks the best N seconds |
| 7 | Natural-language edit commands | An LLM with tool calls, e.g. "remove silences, add a title, make it warmer" |
| 8 | Auto colour enhance | Frame statistics give exposure, contrast and white-balance correction |
| 9 | Audio cleanup and auto-ducking | Denoise (RNNoise/DeepFilterNet), and music volume drops under speech |
| 10 | Title, chapters and description | A vision LLM reads sampled frames and the transcript |
| 11 | B-roll and music suggestions | Semantic search over stock libraries, plus beat detection to sync cuts |

## 3. Architecture

```
┌──────────────── Frontend (React + TS, Electron/Tauri for desktop) ───────────────┐
│ Media bin │ Preview (WebGL/Canvas compositor) │ Inspector │ AI panel │ Timeline │
│           State: Zustand store + command pattern (undo/redo)                      │
└───────────────┬───────────────────────────────────────────────┬──────────────────┘
                │ REST + WebSocket (job progress)               │ local file access
┌───────────────▼────────────────┐              ┌───────────────▼────────────────┐
│ API server (FastAPI)           │              │ Render engine                  │
│ projects, media, jobs, auth    │──queue──────▶│ FFmpeg filter graphs           │
└───────────────┬────────────────┘  (Redis +    │ (timeline JSON → ffmpeg cmd)   │
                │                    Celery/RQ) └────────────────────────────────┘
┌───────────────▼────────────────────────────────────────────────────────────────┐
│ AI workers (Python, GPU optional)                                               │
│ whisper · scenedetect · mediapipe/yolo · deepfilternet · LLM client (tool calls) │
└───────────────┬────────────────────────────────────────────────────────────────┘
        Postgres (projects, transcripts) · S3/local disk (media, proxies, exports)
```

Key design decisions:

- **Timeline as JSON** (an edit decision list). Both the browser preview and the FFmpeg renderer read the same document. That single source of truth is what makes export match the preview.
- **Proxy media.** On import, transcode a 540p proxy for smooth scrubbing. Use the originals only at export.
- **AI never edits directly.** Every AI feature outputs proposed timeline operations, which the user sees as a diff to accept or reject. That keeps AI changes undoable and trustworthy.
- **Non-destructive editing.** Source files are never modified.

## 4. Data model (simplified)

```json
{
  "project": {"id": "p1", "aspect": "16:9", "fps": 30, "resolution": [1920,1080]},
  "media":  [{"id":"m1","path":"raw.mp4","duration":312.4,"proxy":"m1_540p.mp4","transcript_id":"t1"}],
  "tracks": [
    {"id":"V1","type":"video","clips":[{"id":"c1","media":"m1","in":4.2,"out":18.9,"start":0,
      "speed":1,"volume":1,"color":{"b":1,"c":1.1,"s":1.05,"temp":0.1},"crop":null,"fadeIn":0.3}]},
    {"id":"T1","type":"text","items":[{"text":"Day in Delhi","start":0,"dur":3,"style":"title-bold"}]},
    {"id":"A1","type":"audio","clips":[{"media":"m2","start":0,"in":0,"out":60,"volume":0.4,"duck":true}]}
  ],
  "captions": {"track":"C1","style":"karaoke","words":[{"w":"hello","s":0.42,"e":0.71}]}
}
```

## 5. Tech stack

- **Frontend:** React, TypeScript, Vite and Zustand. Canvas or WebGL (PixiJS) for the preview. A custom timeline built on DOM with virtualised rows.
- **Desktop:** Tauri, which is lighter than Electron. It bundles an FFmpeg binary and runs the Python worker as a sidecar.
- **Backend:** FastAPI, Celery with Redis, and Postgres. MinIO locally, S3 in the cloud.
- **AI:** faster-whisper, PySceneDetect, MediaPipe/YOLOv8, DeepFilterNet and librosa (beats). An LLM API for commands, highlights and titles.
- **Rendering:** FFmpeg (filter_complex is generated from the timeline JSON). Use NVENC when a GPU is present.
- **Infra:** Docker Compose for development, and Terraform for AWS (ECS/EKS for workers, GPU spot instances for Whisper and tracking).

## 6. How the natural-language command feature works

1. The user types: "cut the silences and add a title 'Weekend in Shillong'".
2. The LLM gets a compact timeline summary and a set of tools: `split_at`, `delete_clip`, `trim_clip`, `remove_silences`, `add_text`, `set_color`, `set_speed`, `make_highlights` and `set_aspect`.
3. The tool calls run against a copy of the timeline, and the user sees the result as a preview diff.
4. Accept applies everything as one undo step.

Guardrails: validate every tool argument against the schema, cap the number of operations, and never touch source files.

## 7. Roadmap (about 12 weeks solo, part-time)

| Phase | Weeks | Deliverable |
|-------|-------|-------------|
| 0. Setup | 1 | Repo, Docker, FastAPI skeleton, React shell, FFmpeg wrapper |
| 1. Core editor | 2–4 | Import, proxies, timeline (trim/split/reorder), preview playback, undo, text |
| 2. Export | 5 | Timeline JSON to an FFmpeg render, export presets, a progress WebSocket |
| 3. AI v1 | 6–7 | Silence removal, Whisper captions, scene detection, auto colour |
| 4. AI v2 | 8–9 | Text-based editing, LLM command bar, highlight reel, title/chapters |
| 5. AI v3 | 10 | Auto reframe to 9:16, audio denoise and ducking |
| 6. Desktop and polish | 11 | Tauri packaging, autosave, shortcuts, onboarding demo project |
| 7. Testing and launch | 12 | Test suite, performance passes, landing page, beta users |

MVP cut: if time is short, ship phases 0–3 plus the command bar. That alone is a strong portfolio or final-year project.

## 8. Testing plan

- **Unit tests:** timeline operations such as split, trim and ripple. Use property tests to check that total duration is conserved and that clips never overlap.
- **Render parity test:** render the timeline in FFmpeg, grab frames at N timestamps, and compare them with the preview frames (SSIM > 0.95).
- **Golden-file tests:** fixed sample clips run through silence removal and scene detection, with expected cut points checked within ±100 ms.
- **AI evals:** about 30 command prompts with an expected timeline diff. Track the success rate.
- **End-to-end:** Playwright tests covering import, edit and export, with the exported file checked by ffprobe.
- **Performance budgets:** 60 fps scrubbing on proxies, captions for a 10-minute video in under 1 minute on a GPU, and export at 1× realtime or better at 1080p.
- **Error handling:** corrupt files, variable-frame-rate phone video, missing audio tracks and huge files (stream the upload, never load the whole file into memory).

## 9. Risks and how to handle them

- **Variable-frame-rate phone footage breaks sync.** Normalise to a constant frame rate when generating proxies.
- **Preview and export don't match.** Keep one timeline JSON and run the parity tests above.
- **Whisper is slow on CPU.** Use faster-whisper int8 locally, and offer a cloud GPU job.
- **LLM makes bad edits.** It only proposes a diff, the user accepts it, and it's always one undo away.
- **Codec licensing (H.264).** Use system FFmpeg and offer WebM/AV1 as an alternative.

## 10. Repo structure

```
cutline/
├── apps/web/          # React editor
├── apps/desktop/      # Tauri shell
├── services/api/      # FastAPI
├── services/worker/   # Celery AI + render jobs
│   ├── ai/ (silence.py, captions.py, scenes.py, reframe.py, llm_tools.py)
│   └── render/ (timeline_to_ffmpeg.py)
├── packages/timeline/ # shared TS types + ops (used by UI and validated by API)
├── infra/ (docker-compose.yml, terraform/)
└── tests/ (unit, golden, e2e, evals)
```

The quickest way to see results: start with `timeline_to_ffmpeg.py` and `silence.py` as plain Python scripts in week 1. When those two produce a cleanly cut MP4 from raw footage, you have the core working, and the rest is UI around it.
