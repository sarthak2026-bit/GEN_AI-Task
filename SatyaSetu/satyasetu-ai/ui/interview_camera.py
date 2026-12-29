"""Browser-only face expression & confidence monitor for the AI Interviewer (a Streamlit CCv2 component).

Privacy model: the video never leaves the browser. The component asks for the camera only
(`getUserMedia({video: true, audio: false})`), analyses frames locally with MediaPipe's Face Landmarker
(@mediapipe/tasks-vision, loaded by the browser from a public CDN; falls back to the browser's own FaceDetector,
then to a plain preview) and keeps nothing but four anonymous counters: face presence, eye contact / gaze,
positive or composed expression and head stability. No frame, image or landmark is ever sent to the server; there
is no server-side ML package at all.

Python only ever receives the four percentages, and only when it asks for them (`sync`): at "End Interview &
Evaluate". Sending state from a CCv2 component reruns the app, so periodic updates would interrupt a streaming
question; instead the counts live in the browser (sessionStorage, scoped to one interview, so a remount keeps them)
and are reported once.

Graceful fallback: camera off, permission denied, no camera, offline (CDN unreachable) or a headless browser all
leave the interview running in audio / text mode, and the report marks the camera "Not recorded".
"""

from __future__ import annotations

from typing import Any, Dict

import streamlit as st

HTML = """
<div class="cam" data-status="starting" role="group" aria-label="Camera preview. Video stays in your browser.">
  <video playsinline muted aria-hidden="true"></video>
  <div class="dots" aria-hidden="true">
    <span class="d live" title="Live"></span>
    <span class="d face" title="Face"></span>
    <span class="d gaze" title="Eye contact"></span>
    <span class="d expr" title="Expression"></span>
  </div>
  <div class="label" aria-live="polite">Starting camera…</div>
</div>
"""

CSS = """
.cam {
  position: relative; width: 132px; height: 99px; border-radius: 12px; overflow: hidden;
  background: var(--st-secondary-background-color, #1e293b);
  border: 1px solid color-mix(in srgb, var(--st-text-color, #94a3b8) 25%, transparent);
  font-family: var(--st-font, sans-serif);
}
.cam video { width: 100%; height: 100%; object-fit: cover; transform: scaleX(-1); display: block; }
.cam .dots { position: absolute; left: 6px; top: 6px; display: flex; gap: 4px; }
.cam .d { width: 8px; height: 8px; border-radius: 50%; background: rgba(148, 163, 184, .85);
  box-shadow: 0 0 0 1px rgba(0, 0, 0, .25); }
.cam .d[data-on="1"] { background: #22c55e; }
.cam[data-status="on"] .d.live { background: #ef4444; animation: pulse 1.6s ease-in-out infinite; }
.cam .label { position: absolute; left: 0; right: 0; bottom: 0; padding: 2px 6px; font-size: 11px; line-height: 1.35;
  font-weight: 600; color: #fff; background: rgba(2, 6, 23, .62); white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; }
.cam:not([data-status="on"]):not([data-status="preview"]) video { visibility: hidden; }
@keyframes pulse { 50% { opacity: .35; } }
@media (prefers-reduced-motion: reduce) { .cam .d.live { animation: none !important; } }
"""

JS = """
const MP_VERSION = "0.10.14";
const MP_BASE = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@" + MP_VERSION;
const MODEL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";
const RUNS = new WeakMap();
const LOOKS = ["eyeLookOutLeft", "eyeLookOutRight", "eyeLookInLeft", "eyeLookInRight",
               "eyeLookUpLeft", "eyeLookUpRight", "eyeLookDownLeft", "eyeLookDownRight"];

function load(id) {
  try { return JSON.parse(window.sessionStorage.getItem("ss_ai_cam_" + id) || "null"); } catch (e) { return null; }
}
function save(id, counts) {
  try { window.sessionStorage.setItem("ss_ai_cam_" + id, JSON.stringify(counts)); } catch (e) { /* private mode */ }
}
function pct(part, whole, samples) {
  if (whole > 0) return Math.round(1000 * part / whole) / 10;
  return samples > 0 ? 0 : null;
}
function summary(run) {
  const c = run.counts;
  return {
    status: run.status, engine: run.engine, samples: c.samples, sync: run.sync,
    face: pct(c.face, c.samples, c.samples),
    gaze: pct(c.gaze, c.face, c.samples),
    expression: run.engine === "mediapipe" ? pct(c.expr, c.face, c.samples) : null,
    stability: pct(c.stable, c.face, c.samples),
  };
}
function timeout(promise, ms) {
  return Promise.race([promise, new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), ms))]);
}
function moved(run, x, y, scale) {
  const p = run.last;
  run.last = { x: x, y: y };
  if (!p) return true;
  return Math.hypot(x - p.x, y - p.y) / (scale || 1e-6) < 0.12;
}

async function loadDetector(run) {
  try {
    const vision = await timeout(import(MP_BASE + "/vision_bundle.mjs"), 15000);
    const files = await timeout(vision.FilesetResolver.forVisionTasks(MP_BASE + "/wasm"), 15000);
    run.detector = await timeout(vision.FaceLandmarker.createFromOptions(files, {
      baseOptions: { modelAssetPath: MODEL, delegate: "CPU" }, runningMode: "VIDEO", numFaces: 1,
      outputFaceBlendshapes: true,
    }), 20000);
    return "mediapipe";
  } catch (e) { /* offline or blocked CDN: try the browser's own detector */ }
  if ("FaceDetector" in window) {
    try { run.detector = new window.FaceDetector({ fastMode: true, maxDetectedFaces: 1 }); return "facedetector"; }
    catch (e) { /* not supported */ }
  }
  return "";
}

async function sample(run) {
  const video = run.video;
  if (!run.detector || !video || video.readyState < 2 || document.hidden || run.busy) return;
  run.busy = true;
  let face = false, gaze = false, expr = false, stable = false;
  try {
    if (run.engine === "mediapipe") {
      const r = run.detector.detectForVideo(video, performance.now());
      const lm = r && r.faceLandmarks && r.faceLandmarks[0];
      if (lm) {
        face = true;
        const L = lm[33], R = lm[263], N = lm[1];
        const eye = Math.hypot(R.x - L.x, R.y - L.y) || 1e-6;
        const yaw = (N.x - (L.x + R.x) / 2) / eye;
        const bs = {};
        const cats = (r.faceBlendshapes && r.faceBlendshapes[0] && r.faceBlendshapes[0].categories) || [];
        cats.forEach(k => { bs[k.categoryName] = k.score; });
        const look = Math.max(0, ...LOOKS.map(n => bs[n] || 0));
        gaze = Math.abs(yaw) < 0.2 && look < 0.55;
        const smile = ((bs.mouthSmileLeft || 0) + (bs.mouthSmileRight || 0)) / 2;
        const tense = Math.max(bs.browDownLeft || 0, bs.browDownRight || 0, bs.mouthFrownLeft || 0,
                               bs.mouthFrownRight || 0);
        expr = smile > 0.25 || tense < 0.45;
        stable = moved(run, N.x, N.y, eye);
      }
    } else if (run.engine === "facedetector") {
      const faces = await run.detector.detect(video);
      if (faces && faces[0]) {
        face = true;
        const b = faces[0].boundingBox, w = video.videoWidth || 1, h = video.videoHeight || 1;
        const cx = (b.x + b.width / 2) / w, cy = (b.y + b.height / 2) / h;
        gaze = Math.abs(cx - 0.5) < 0.18 && Math.abs(cy - 0.45) < 0.22;
        stable = moved(run, cx, cy, b.width / w);
      }
    }
  } catch (e) {
    run.busy = false;
    return;
  }
  run.busy = false;
  const c = run.counts;
  c.samples += 1;
  if (face) {
    c.face += 1; if (gaze) c.gaze += 1; if (expr) c.expr += 1; if (stable) c.stable += 1;
  } else {
    run.last = null;
  }
  const root = run.root;
  if (root) {
    root.querySelector(".d.face").dataset.on = face ? "1" : "0";
    root.querySelector(".d.gaze").dataset.on = gaze ? "1" : "0";
    root.querySelector(".d.expr").dataset.on = expr ? "1" : "0";
  }
  if (c.samples % 5 === 0) save(run.id, c);
}

async function start(run) {
  run.starting = true;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    run.starting = false;
    run.setStatus("unavailable", "No camera here: audio/text mode");
    return;
  }
  try {
    run.stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 320 }, height: { ideal: 240 }, facingMode: "user" }, audio: false });
  } catch (e) {
    run.starting = false;
    run.setStatus(e && e.name === "NotAllowedError" ? "denied" : "unavailable", "Camera off: audio/text mode");
    return;
  }
  run.video.srcObject = run.stream;
  run.video.muted = true;
  try { await run.video.play(); } catch (e) { /* autoplay of a muted preview is allowed; ignore */ }
  run.setStatus("loading", "Loading face analysis…");
  run.engine = await loadDetector(run);
  run.starting = false;
  if (!run.stream) return;  // unmounted meanwhile
  if (run.engine) {
    run.setStatus("on", "Live · stays in your browser");
    run.timer = setInterval(() => { sample(run); }, 600);
  } else {
    run.setStatus("preview", "Preview only (analysis unavailable)");
  }
}

function stop(run) {
  if (run.timer) clearInterval(run.timer);
  run.timer = null;
  if (run.stream) run.stream.getTracks().forEach(t => t.stop());
  run.stream = null;
  if (run.counts && run.id) save(run.id, run.counts);
}

export default function (component) {
  const { data, parentElement, setStateValue } = component;
  const root = parentElement.querySelector(".cam");
  if (!root) return;
  let run = RUNS.get(parentElement);
  if (!run) {
    run = { status: "starting", engine: "", counts: null, sync: 0, sent: -1, id: null, stream: null, timer: null,
            detector: null, last: null, starting: false, busy: false };
    RUNS.set(parentElement, run);
  }
  run.root = root;
  run.video = root.querySelector("video");
  const label = root.querySelector(".label");
  run.setStatus = (status, text) => { run.status = status; root.dataset.status = status; label.textContent = text; };
  const id = String((data && data.session) || "interview");
  if (run.id !== id) {
    run.id = id;
    run.counts = load(id) || { samples: 0, face: 0, gaze: 0, expr: 0, stable: 0 };
  }
  if (!run.stream && !run.starting && run.status === "starting") start(run);
  const sync = Number((data && data.sync) || 0);
  if (sync > 0 && sync !== run.sent) {
    run.sent = sync;
    run.sync = sync;
    save(run.id, run.counts);
    setStateValue("metrics", summary(run));
  }
  return () => { stop(run); RUNS.delete(parentElement); };
}
"""

_CAMERA = st.components.v2.component("satyasetu_interview_camera", html=HTML, css=CSS, js=JS)


def camera_monitor(session_id: str, sync: int = 0, *, key: str = "ai_camera") -> Dict[str, Any]:
    """Mount the corner preview. Returns the last metrics the browser reported ({} until a sync): status
    ("on" / "preview" / "denied" / "unavailable" / "loading"), engine, samples, and face / gaze / expression /
    stability percentages (None when not measurable)."""
    _CAMERA(key=key, data={"session": session_id, "sync": int(sync)}, width=134, height="content",
            on_metrics_change=lambda: None)
    state = st.session_state.get(key) or {}
    metrics = state.get("metrics") if isinstance(state, dict) else getattr(state, "metrics", None)
    return dict(metrics or {})
