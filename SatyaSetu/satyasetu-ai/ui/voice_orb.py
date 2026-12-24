"""The Voice page's animated orb: a glass circle with a rocket core that shows what the assistant is doing.

Pure CSS and inline SVG rendered with st.html (no JavaScript, no extra package), so it works the same locally and
on Streamlit Community Cloud. States follow the real session:

    idle          setup screen: a calm, softly glowing emblem
    ready         conversation open, waiting for the user
    listening     shown by CSS alone while the browser records: the page's microphone button reads
                  "Stop recording" (its accessible label) only while it records
    transcribing  turning the recording into text
    searching     looking in the knowledge base or on the web
    translating   the live translator is putting the user's words into the other language
    thinking      writing the answer
    speaking      the answer is playing; after its length the orb settles back to "ready" on its own
"""

from __future__ import annotations

import base64
import html
import math

from glass_theme import AQUA, LAVENDER, SKY

MIC_KEY = "voice_mic"  # key of the container around the conversation's microphone (CSS: .st-key-voice_mic)
TRANSLATOR_MIC_KEY = "translator_mic"  # the live translator's microphone: its orb listens to this one only

LABELS = {
    "idle": "Ready when you are",
    "ready": "Ready",
    "listening": "Listening…",
    "transcribing": "Transcribing…",
    "searching": "Searching…",
    "translating": "Translating…",
    "thinking": "Thinking…",
    "speaking": "Speaking…",
}
_BUSY = {"transcribing", "searching", "translating", "thinking"}

# The rocket is drawn as CSS background images: st.html sanitizes its markup and removes inline <svg>, but keeps
# the <style> block, so SVG data URIs there render everywhere. Body and flame are separate so the flame can flicker.
_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">{}</svg>'
_ROCKET_BODY = _SVG.format(
    '<defs><linearGradient id="b" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#C084FC"/>'
    '<stop offset=".55" stop-color="#38BDF8"/><stop offset="1" stop-color="#5EEAD4"/></linearGradient></defs>'
    '<path d="M24.5 33 L15 45 L25 42.5 Z" fill="#C084FC" opacity=".9"/>'
    '<path d="M39.5 33 L49 45 L39 42.5 Z" fill="#C084FC" opacity=".9"/>'
    '<path d="M32 5 C42.5 13 45 28 40.5 45 H23.5 C19 28 21.5 13 32 5 Z" fill="url(#b)"/>'
    '<path d="M32 5 C36 8.5 38.6 13 39.6 18 H24.4 C25.4 13 28 8.5 32 5 Z" fill="#FFFFFF" opacity=".25"/>'
    '<circle cx="32" cy="25" r="5.2" fill="#0B0D17" stroke="#FFFFFF" stroke-width="2"/>'
    '<circle cx="30.4" cy="23.6" r="1.4" fill="#FFFFFF" opacity=".85"/>')
_ROCKET_FLAME = _SVG.format(
    '<defs><linearGradient id="f" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFFFFF"/>'
    '<stop offset=".45" stop-color="#5EEAD4"/><stop offset="1" stop-color="#38BDF8" stop-opacity="0"/>'
    '</linearGradient></defs><path d="M26.5 45 Q32 63 37.5 45 Q32 50 26.5 45 Z" fill="url(#f)"/>')


def _data_uri(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def _css(speak_seconds: float, mic_key: str = MIC_KEY) -> str:
    sky, lav, aqua = SKY, LAVENDER, AQUA
    # Speaking animations repeat just long enough to cover the reply's audio, then stop: the orb returns to
    # "ready" by itself (the server cannot see when the browser finishes playing).
    ripples = max(1, math.ceil(speak_seconds / 1.6))
    bars = max(1, math.ceil(speak_seconds / 0.9))
    after = f"{max(speak_seconds, 0.5):.1f}s"
    # Each orb listens only to its own microphone (Talk and the live translator are both on the page).
    mic_on = f'body:has(.st-key-{mic_key} [aria-label="Stop recording"]) .ss-voice[data-mic="{mic_key}"]'
    body_uri, flame_uri = _data_uri(_ROCKET_BODY), _data_uri(_ROCKET_FLAME)
    return f"""
<style>
.ss-voice {{ display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 6px 0 2px; }}
.ss-orb {{ position: relative; width: 188px; height: 188px; }}
.ss-orb > span {{ position: absolute; border-radius: 50%; }}
.ss-halo {{ inset: -22px; background: radial-gradient(circle, rgba({sky}, .30), rgba({lav}, .14) 46%, transparent 70%);
  filter: blur(6px); animation: ss-breathe 4.5s ease-in-out infinite; }}
.ss-ring {{ inset: 0; border: 1.5px solid rgba({sky}, .34);
  box-shadow: inset 0 0 18px -6px rgba({sky}, .55), 0 0 22px -8px rgba({lav}, .55); }}
.ss-r2 {{ inset: 13px; border-color: rgba({lav}, .36); }}
.ss-r3 {{ inset: 26px; border-color: rgba({aqua}, .34); }}
.ss-trail {{ inset: 5px; opacity: 0;
  background: conic-gradient(from 0deg, transparent 0 62%, rgba({aqua}, .55) 80%, rgba({sky}, .95) 92%, rgba({lav}, 1) 100%);
  -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 5px), #000 calc(100% - 4px));
          mask: radial-gradient(farthest-side, transparent calc(100% - 5px), #000 calc(100% - 4px)); }}
.ss-core {{ inset: 44px; display: grid; place-items: center; overflow: hidden;
  background: radial-gradient(circle at 34% 28%, rgba(255, 255, 255, .20), rgba(18, 21, 38, .92) 62%);
  border: 1px solid rgba(255, 255, 255, .16); backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px);
  box-shadow: 0 0 30px -6px rgba({sky}, .80), 0 0 46px -10px rgba({lav}, .70), inset 0 1px 0 rgba(255, 255, 255, .12); }}
.ss-ship {{ position: relative; width: 58%; height: 58%; filter: drop-shadow(0 0 6px rgba({sky}, .85)); }}
.ss-ship > span {{ position: absolute; inset: 0; background-position: center; background-size: contain;
  background-repeat: no-repeat; }}
.ss-body {{ background-image: url("{body_uri}"); }}
.ss-flame {{ background-image: url("{flame_uri}"); transform-origin: 50% 72%;
  animation: ss-flicker .32s ease-in-out infinite alternate; }}
.ss-wave {{ left: 50% !important; bottom: 14px; transform: translateX(-50%); display: flex; gap: 4px; height: 22px;
  align-items: flex-end; opacity: 0; border-radius: 0 !important; }}
.ss-wave i {{ display: block; width: 4px; height: 25%; border-radius: 2px;
  background: linear-gradient(180deg, #5EEAD4, #38BDF8); box-shadow: 0 0 8px rgba({aqua}, .8); }}
.ss-status {{ display: inline-flex; align-items: center; gap: 8px; padding: 5px 14px; border-radius: 999px;
  font-size: .86rem; color: #E2E8F0; background: rgba(18, 21, 38, .72); border: 1px solid rgba(255, 255, 255, .14);
  box-shadow: 0 0 14px -6px rgba({sky}, .7); }}
.ss-dot {{ width: 8px; height: 8px; border-radius: 50%; background: #94A3B8; }}
.ss-labels {{ display: inline-grid; }}
.ss-label {{ grid-area: 1 / 1; white-space: nowrap; }}
.ss-label.ss-listen, .ss-label.ss-after {{ opacity: 0; visibility: hidden; }}
.ss-hint {{ font-size: .875rem; color: #94A3B8; text-align: center; max-width: 34rem; min-height: 1.1em; }}
@media (max-width: 400px) {{ .ss-orb {{ zoom: .85; }} }}  /* smaller orb on small phones */

/* idle: calm emblem */
.ss-voice[data-state="idle"] .ss-core {{ animation: ss-glow 4.5s ease-in-out infinite; }}
/* ready: gentle breathing, sky dot */
.ss-voice[data-state="ready"] .ss-dot {{ background: #38BDF8; box-shadow: 0 0 8px rgba({sky}, .9); }}
.ss-voice[data-state="ready"] .ss-r1 {{ animation: ss-breathe 3.2s ease-in-out infinite; }}
/* transcribing / searching / thinking: the rocket boosts, a trail circles the orb */
.ss-voice[data-busy="1"] .ss-trail {{ opacity: 1; animation: ss-spin 1.15s linear infinite; }}
.ss-voice[data-state="searching"] .ss-trail {{ animation-duration: .75s; }}
.ss-voice[data-busy="1"] .ss-ship {{ animation: ss-boost .5s ease-in-out infinite alternate; }}
.ss-voice[data-busy="1"] .ss-flame {{ animation-duration: .16s; }}
.ss-voice[data-busy="1"] .ss-dot {{ background: #C084FC; box-shadow: 0 0 8px rgba({lav}, .9);
  animation: ss-blink .9s ease-in-out infinite; }}
/* speaking: rhythmic ripples and a voice wave, for as long as the reply plays */
.ss-voice[data-state="speaking"] .ss-ring {{ animation: ss-ripple 1.6s ease-out {ripples}; }}
.ss-voice[data-state="speaking"] .ss-r2 {{ animation-delay: .25s; }}
.ss-voice[data-state="speaking"] .ss-r3 {{ animation-delay: .5s; }}
.ss-voice[data-state="speaking"] .ss-wave {{ opacity: 1; animation: ss-fade-out .4s ease {after} forwards; }}
.ss-voice[data-state="speaking"] .ss-wave i {{ animation: ss-bar .9s ease-in-out {bars}; }}
.ss-voice[data-state="speaking"] .ss-wave i:nth-child(2) {{ animation-delay: .12s; }}
.ss-voice[data-state="speaking"] .ss-wave i:nth-child(3) {{ animation-delay: .24s; }}
.ss-voice[data-state="speaking"] .ss-wave i:nth-child(4) {{ animation-delay: .36s; }}
.ss-voice[data-state="speaking"] .ss-wave i:nth-child(5) {{ animation-delay: .48s; }}
.ss-voice[data-state="speaking"] .ss-dot {{ background: #5EEAD4; box-shadow: 0 0 8px rgba({aqua}, .9);
  animation: ss-blink .7s ease-in-out {bars}; }}
.ss-voice[data-state="speaking"] .ss-main {{ animation: ss-fade-out .3s ease {after} forwards; }}
.ss-voice[data-state="speaking"] .ss-after {{ visibility: visible; animation: ss-fade-in .3s ease {after} forwards; }}

/* listening: only while the browser is recording */
{mic_on}[data-live="1"] .ss-ring {{ border-color: rgba({sky}, .85) !important;
  animation: ss-ping 1.3s ease-out infinite !important; }}
{mic_on}[data-live="1"] .ss-r2 {{ border-color: rgba({lav}, .85) !important; animation-delay: .3s !important; }}
{mic_on}[data-live="1"] .ss-r3 {{ border-color: rgba({aqua}, .85) !important; animation-delay: .6s !important; }}
{mic_on}[data-live="1"] .ss-core {{ animation: ss-core-blink 1s ease-in-out infinite !important; }}
{mic_on}[data-live="1"] .ss-wave {{ opacity: 0 !important; }}
{mic_on}[data-live="1"] .ss-label {{ opacity: 0 !important; visibility: hidden !important;
  animation: none !important; }}
{mic_on}[data-live="1"] .ss-label.ss-listen {{ opacity: 1 !important; visibility: visible !important; }}
{mic_on}[data-live="1"] .ss-dot {{ background: #F472B6 !important; box-shadow: 0 0 10px rgba(244, 114, 182, .95) !important;
  animation: ss-blink .8s ease-in-out infinite !important; }}

@keyframes ss-breathe {{ 0%, 100% {{ transform: scale(1); opacity: .85; }} 50% {{ transform: scale(1.04); opacity: 1; }} }}
@keyframes ss-glow {{ 0%, 100% {{ box-shadow: 0 0 24px -8px rgba({sky}, .6), 0 0 38px -12px rgba({lav}, .5); }}
  50% {{ box-shadow: 0 0 34px -4px rgba({sky}, .85), 0 0 52px -8px rgba({lav}, .75); }} }}
@keyframes ss-spin {{ to {{ transform: rotate(360deg); }} }}
@keyframes ss-boost {{ from {{ transform: translateY(2px); }} to {{ transform: translateY(-3px); }} }}
@keyframes ss-flicker {{ from {{ transform: scaleY(.75); opacity: .75; }} to {{ transform: scaleY(1.15); opacity: 1; }} }}
@keyframes ss-blink {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: .25; }} }}
@keyframes ss-ripple {{ 0% {{ transform: scale(1); opacity: .9; }} 70% {{ transform: scale(1.12); opacity: .35; }}
  100% {{ transform: scale(1); opacity: .9; }} }}
@keyframes ss-ping {{ 0% {{ transform: scale(.96); opacity: 1; }} 80%, 100% {{ transform: scale(1.18); opacity: 0; }} }}
@keyframes ss-core-blink {{ 0%, 100% {{ box-shadow: 0 0 26px -6px rgba({sky}, .7), 0 0 40px -10px rgba({lav}, .6); }}
  50% {{ box-shadow: 0 0 44px 0 rgba({sky}, 1), 0 0 64px -4px rgba({lav}, .95); }} }}
@keyframes ss-bar {{ 0%, 100% {{ height: 25%; }} 50% {{ height: 100%; }} }}
@keyframes ss-fade-out {{ to {{ opacity: 0; }} }}
@keyframes ss-fade-in {{ to {{ opacity: 1; }} }}
@media (prefers-reduced-motion: reduce) {{
  .ss-voice *, .ss-voice {{ animation: none !important; }}
  .ss-voice[data-state="speaking"] .ss-after {{ visibility: hidden; }}
}}
</style>"""


def orb_html(state: str, *, hint: str = "", speak_seconds: float = 0.0, live: bool = False,
             mic_key: str = MIC_KEY) -> str:
    """HTML for st.html: the orb in `state` with a status badge and an optional hint line under it.

    `live` enables the CSS-only "Listening…" state (only during a conversation), driven by the microphone inside
    the container keyed `mic_key`; `speak_seconds` is how long the reply's audio plays, so the speaking animation
    stops with it.
    """
    state = state if state in LABELS else "ready"
    label = LABELS[state]
    after = (f'<span class="ss-label ss-after">{LABELS["ready"]}</span>' if state == "speaking" else "")
    return (
        _css(speak_seconds, mic_key)
        + f'<div class="ss-voice" data-state="{state}" data-busy="{1 if state in _BUSY else 0}" '
          f'data-live="{1 if live else 0}" data-mic="{html.escape(mic_key)}" role="img" aria-label="Voice assistant status: {html.escape(label)}">'
          '<div class="ss-orb"><span class="ss-halo"></span><span class="ss-ring ss-r1"></span>'
          '<span class="ss-ring ss-r2"></span><span class="ss-ring ss-r3"></span><span class="ss-trail"></span>'
          '<span class="ss-core"><span class="ss-ship"><span class="ss-flame"></span><span class="ss-body"></span>'
          '</span></span>'
          '<span class="ss-wave"><i></i><i></i><i></i><i></i><i></i></span></div>'
          '<div class="ss-status" aria-live="polite"><span class="ss-dot"></span><span class="ss-labels">'
          f'<span class="ss-label ss-main">{html.escape(label)}</span>'
          f'<span class="ss-label ss-listen">{LABELS["listening"]}</span>{after}</span></div>'
          f'<div class="ss-hint">{html.escape(hint)}</div></div>'
    )


def mp3_seconds(audio: bytes) -> float:
    """Approximate play time of edge-tts MP3 (24 kHz mono, 48 kbit/s = 6000 bytes a second)."""
    return round(len(audio or b"") / 6000.0 + 0.4, 1) if audio else 0.0
