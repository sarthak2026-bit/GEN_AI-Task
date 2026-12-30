"""Holographic Spatial Prism look for the dark theme.

Palette: background #0B0D17, sidebar #121526, primary glow #38BDF8 (sky), accents #C084FC (lavender)
and #5EEAD4 (aqua), text #FFFFFF with slate #94A3B8 for secondary text.

Colours live in `.streamlit/config.toml`; this file adds only what config cannot do (glow, blur,
iridescent edges, pill shapes). Rules are scoped to keyed containers (`.st-key-<key>`); the sidebar
panel and its resize handle have no key, so they target Streamlit's `stSidebar` and
`stSidebarResizeHandle` test ids. The prism styles apply only in dark mode, so the light theme keeps its
plain look; both themes get the visible resize grip (`_resize_css`). Which set applies is decided in the
browser (`<html data-ss-theme>`, kept in sync by a small watcher), so switching the theme never leaves the
other theme's styles behind; see `inject`.

Keys used: home_hero, top_bar, home_controls, ask_box, ask_wrap, ask_pickers, ask_depth, ask_model,assistant_box, assistant_tools, nav_new_chat_on,
user_card, guest_entry, sso_entry, sso_google, auth_page, auth_card, auth_brand, auth_or.
"""

from __future__ import annotations

import base64
from pathlib import Path

import streamlit as st

SKY = "56, 189, 248"        # #38BDF8
LAVENDER = "192, 132, 252"  # #C084FC
AQUA = "94, 234, 212"       # #5EEAD4
PRISM = "linear-gradient(100deg, #C084FC 0%, #38BDF8 30%, #5EEAD4 55%, #38BDF8 75%, #C084FC 100%)"

# Iridescent edge drawn by a masked pseudo-element: follows any border radius and is not covered by
# the widget's own inner layers.
_EDGE = (
    'content: ""; position: absolute; inset: -1px; border-radius: inherit; padding: {w}; '
    "background: {grad}; pointer-events: none; "
    "-webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0); "
    "-webkit-mask-composite: xor; mask-composite: exclude;"
)
_BAR_EDGE = _EDGE.format(w="2px", grad=PRISM)

CSS = f"""
<style>
/* --- Deep-space canvas: faint star dust and a soft prismatic aurora ------------------------ */
/* The glow is wider than the page on laptops and with a wide sidebar: clip it at the edges of the main
   area instead of showing a sideways scrollbar. */
[data-testid="stMain"] {{ overflow-x: hidden; }}
.st-key-home_hero {{ position: relative; isolation: isolate; gap: 1.1rem; }}
.st-key-home_hero::before {{
  content: ""; position: absolute; z-index: -1; pointer-events: none;
  left: 50%; top: 46%; width: min(1100px, 135%); height: 640px; transform: translate(-50%, -50%);
  background:
    radial-gradient(closest-side at 50% 42%, rgba({SKY}, 0.10), transparent 70%),
    radial-gradient(closest-side at 32% 60%, rgba({LAVENDER}, 0.12), transparent 72%),
    radial-gradient(closest-side at 70% 58%, rgba({AQUA}, 0.09), transparent 72%);
  filter: blur(46px);
}}
.st-key-home_hero::after {{
  content: ""; position: absolute; z-index: -1; pointer-events: none; inset: -220px -40% -320px -40%;
  background-image:
    radial-gradient(1px 1px at 12% 18%, rgba(255,255,255,.35), transparent 60%),
    radial-gradient(1px 1px at 72% 12%, rgba(255,255,255,.25), transparent 60%),
    radial-gradient(1px 1px at 38% 82%, rgba(255,255,255,.22), transparent 60%),
    radial-gradient(1px 1px at 88% 66%, rgba(255,255,255,.28), transparent 60%),
    radial-gradient(1px 1px at 55% 35%, rgba(255,255,255,.18), transparent 60%),
    radial-gradient(1.5px 1.5px at 22% 64%, rgba({SKY},.35), transparent 60%),
    radial-gradient(1.5px 1.5px at 64% 90%, rgba({LAVENDER},.30), transparent 60%);
  background-size: 520px 420px;
  opacity: .7;
}}
.st-key-home_hero h4 {{ color: #E2E8F0; font-size: 1.3rem; font-weight: 400; line-height: 1.4; }}
.st-key-home_hero h4 [data-testid="stIconMaterial"] {{ color: #C084FC; text-shadow: 0 0 10px rgba({SKY}, .8); }}
.st-key-home_hero h2 {{ color: #FFFFFF; font-size: 2rem; font-weight: 650; letter-spacing: -0.015em; line-height: 1.25;
  margin-top: -0.4rem; padding-bottom: .5rem; }}

/* --- Floating glass command bar with an iridescent, glowing edge -------------------------- */
.st-key-ask_box > div {{
  position: relative; overflow: hidden;
  border-radius: 999px !important;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.09), rgba(255, 255, 255, 0.04)) !important;
  border: 1px solid transparent !important;
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
  box-shadow: 0 0 22px -2px rgba({SKY}, 0.55), 0 0 40px -6px rgba({LAVENDER}, 0.50),
              0 0 34px -8px rgba({AQUA}, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.10);
}}
.st-key-ask_box > div::before {{ {_BAR_EDGE} z-index: 2; inset: 0; }}
.st-key-ask_box > div > div {{ background: transparent !important; }}
.st-key-ask_box > div:focus-within {{
  box-shadow: 0 0 0 3px rgba({SKY}, 0.12), 0 0 26px -2px rgba({SKY}, 0.55), 0 0 36px -6px rgba({LAVENDER}, 0.5);
}}
.st-key-ask_box textarea::placeholder {{ color: #94A3B8; }}
.st-key-ask_box button[data-testid="stChatInputSubmitButton"] {{
  border-radius: 999px; color: #FFFFFF;
  background: linear-gradient(135deg, #38BDF8, #C084FC 55%, #5EEAD4);
  box-shadow: 0 0 16px rgba({SKY}, 0.65), 0 0 22px -6px rgba({LAVENDER}, 0.7);
}}
.st-key-ask_box button[data-testid="stChatInputSubmitButton"]:disabled {{ opacity: 0.6; }}

/* --- Frosted mode pills with iridescent hairlines ----------------------------------------- */
.st-key-home_controls button[role="radio"],
.st-key-home_controls [data-baseweb="select"] > div,
.st-key-home_controls a {{
  position: relative;
  border-radius: 999px !important;
  background: rgba(255, 255, 255, 0.06) !important;
  border: 1px solid rgba(165, 180, 252, 0.30) !important;
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.07), 0 0 10px -6px rgba({AQUA}, 0.6);
  transition: box-shadow .18s ease, background .18s ease, border-color .18s ease;
}}
.st-key-home_controls a {{ padding: 0.3rem 0.9rem !important; }}
.st-key-home_controls button[role="radio"] {{ margin-right: .45rem; padding: 0 .95rem; }}
.st-key-home_controls button[aria-haspopup] {{ background: transparent !important; border: 0 !important; box-shadow: none !important; }}
.st-key-home_controls button[role="radio"]:hover,
.st-key-home_controls [data-baseweb="select"] > div:hover,
.st-key-home_controls a:hover {{
  border-color: rgba({LAVENDER}, 0.6) !important;
  background: rgba({LAVENDER}, 0.10) !important;
  box-shadow: 0 0 16px -2px rgba({LAVENDER}, 0.50), 0 0 14px -4px rgba({AQUA}, 0.55);
}}
.st-key-home_controls button[aria-checked="true"] {{
  color: #FFFFFF !important;
  background: linear-gradient(135deg, rgba({SKY}, 0.18), rgba({LAVENDER}, 0.18)) !important;
  border-color: rgba({SKY}, 0.95) !important;
  box-shadow: 0 0 0 1px rgba({LAVENDER}, 0.55), 0 0 14px -2px rgba({SKY}, 0.7), 0 0 20px -4px rgba({LAVENDER}, 0.6);
}}
.st-key-home_controls p, .st-key-home_controls [data-baseweb="select"] div {{ font-weight: 650; }}

/* --- Top-right floating glass pills ---------------------------------------------------------- */
.st-key-top_share button, .st-key-top_bar .status-pill {{
  border-radius: 999px !important;
  background: rgba(18, 21, 38, 0.75) !important;
  border: 1px solid rgba(255, 255, 255, 0.12) !important;
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
}}
.st-key-top_share button {{
  border-color: rgba({AQUA}, 0.55) !important;
  box-shadow: 0 0 12px -3px rgba({AQUA}, 0.6), 0 0 10px -4px rgba({SKY}, 0.5);
}}
.st-key-top_share button:hover {{ box-shadow: 0 0 16px -2px rgba({AQUA}, 0.7) !important; }}
.st-key-top_bell button, .st-key-top_help button {{ color: #CBD5E1 !important; }}
.st-key-top_bell button:hover, .st-key-top_help button:hover {{ color: #FFFFFF !important; text-shadow: 0 0 10px rgba({SKY}, .8); }}
.status-pill {{ display: inline-flex; align-items: center; gap: .55rem; padding: .38rem .9rem;
  font-size: .82rem; color: #94A3B8; white-space: nowrap; }}
.status-pill strong {{ color: #FFFFFF; font-weight: 600; }}
.status-pill .sep {{ opacity: .45; }}
.status-pill .sp-extra {{ display: inline-flex; align-items: center; gap: .55rem; }}
.status-dot {{ width: 8px; height: 8px; border-radius: 50%; background: #38BDF8;
  box-shadow: 0 0 8px rgba({SKY}, .9); animation: satya-pulse 1.8s infinite; }}
.status-dot.off {{ background: #F87171; animation: none; box-shadow: none; }}
@keyframes satya-pulse {{
  0% {{ box-shadow: 0 0 0 0 rgba({SKY}, .7), 0 0 8px rgba({SKY}, .9); }}
  70% {{ box-shadow: 0 0 0 8px rgba({SKY}, 0), 0 0 8px rgba({SKY}, .9); }}
  100% {{ box-shadow: 0 0 0 0 rgba({SKY}, 0), 0 0 8px rgba({SKY}, .9); }}
}}
@media (prefers-reduced-motion: reduce) {{ .status-dot {{ animation: none; }} }}

/* --- Frosted sidebar panel with a glowing iridescent right edge ----------------------------- */
[data-testid="stSidebar"] {{
  background: rgba(18, 21, 38, 0.88) !important;
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
  box-shadow: 6px 0 40px -18px rgba({LAVENDER}, 0.35);
}}
[data-testid="stSidebar"]::after {{
  content: ""; position: absolute; top: 0; right: 0; width: 1.5px; height: 100%; pointer-events: none;
  background: linear-gradient(180deg, rgba({SKY}, .9), rgba({LAVENDER}, .85) 50%, rgba({AQUA}, .9));
  box-shadow: 0 0 10px rgba({LAVENDER}, .6), 0 0 18px rgba({SKY}, .35);
}}

/* Sign-in screen: "Continue as Guest" as a frosted pill with the prism edge */
.st-key-guest_entry button {{
  position: relative; min-height: 2.75rem; border-radius: 999px !important; font-weight: 650;
  color: #FFFFFF !important; border: 1px solid transparent !important;
  background: linear-gradient(135deg, rgba({LAVENDER}, 0.22), rgba({SKY}, 0.16) 55%, rgba({AQUA}, 0.16)) !important;
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
  box-shadow: 0 0 18px -4px rgba({LAVENDER}, 0.6), 0 0 22px -8px rgba({AQUA}, 0.6);
  transition: box-shadow .18s ease;
}}
.st-key-guest_entry button::before {{ {_EDGE.format(w="1.5px", grad=PRISM)} }}
.st-key-guest_entry button:hover {{ box-shadow: 0 0 24px -2px rgba({LAVENDER}, 0.75), 0 0 28px -6px rgba({SKY}, 0.7); }}
.st-key-guest_entry button:focus-visible {{ outline: 2px solid #38BDF8; outline-offset: 2px; }}
.st-key-guest_entry [data-testid="stIconMaterial"] {{ color: #5EEAD4 !important; }}

/* Active "New chat": holographic lavender -> aqua pill with a soft glow and crisp white text */
.st-key-nav_new_chat_on a {{
  border-radius: 10px;
  background: linear-gradient(90deg, #A78BFA 0%, #C084FC 25%, #818CF8 55%, #5EEAD4 100%) !important;
  border: 1px solid rgba(255, 255, 255, 0.28);
  box-shadow: 0 0 16px -2px rgba({LAVENDER}, 0.65), 0 0 20px -6px rgba({AQUA}, 0.7);
}}
.st-key-nav_new_chat_on a p, .st-key-nav_new_chat_on a span {{
  color: #FFFFFF !important; text-shadow: 0 1px 2px rgba(15, 23, 42, 0.55);
}}

.st-key-user_card {{
  border-radius: 12px; padding: .45rem .6rem;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.10);
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
}}

/* ============ Refinements from the side-by-side review against the reference ============ */
/* Brighter nebula and star dust */
.st-key-home_hero::before {{
  top: 40%; width: min(1400px, 170%); height: 900px; filter: blur(60px);
  background:
    radial-gradient(closest-side at 50% 38%, rgba({SKY}, 0.20), transparent 75%),
    radial-gradient(closest-side at 30% 58%, rgba({LAVENDER}, 0.22), transparent 75%),
    radial-gradient(closest-side at 72% 55%, rgba({AQUA}, 0.14), transparent 75%),
    radial-gradient(ellipse 60% 25% at 55% 30%, rgba(203, 213, 225, 0.08), transparent 70%);
}}
.st-key-home_hero::after {{
  opacity: 1;
  background-image:
    radial-gradient(1px 1px at 12% 18%, rgba(255,255,255,.55), transparent 60%),
    radial-gradient(1px 1px at 72% 12%, rgba(255,255,255,.45), transparent 60%),
    radial-gradient(1px 1px at 38% 82%, rgba(255,255,255,.40), transparent 60%),
    radial-gradient(1px 1px at 88% 66%, rgba(255,255,255,.45), transparent 60%),
    radial-gradient(1px 1px at 55% 35%, rgba(255,255,255,.35), transparent 60%),
    radial-gradient(1.5px 1.5px at 22% 64%, rgba({SKY},.55), transparent 60%),
    radial-gradient(1.5px 1.5px at 64% 90%, rgba({LAVENDER},.50), transparent 60%);
}}
.st-key-home_hero h2 {{ margin-top: -0.75rem; padding-bottom: 1.1rem; }}

/* Milky glass command bar, wider glow, bright send orb */
.st-key-ask_box > div {{
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.16), rgba(203, 213, 225, 0.08)) !important;
  box-shadow: 0 -4px 26px -4px rgba({AQUA}, 0.55), 0 6px 34px -6px rgba({LAVENDER}, 0.60),
              0 0 48px -10px rgba({SKY}, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.18);
}}
.st-key-ask_box button[data-testid="stChatInputSubmitButton"] {{
  background: radial-gradient(circle at 40% 35%, #E0F2FE 0%, #38BDF8 45%, #C084FC 100%);
  box-shadow: 0 0 18px rgba({SKY}, 0.85), 0 0 28px -4px rgba({LAVENDER}, 0.8);
}}
.st-key-ask_box button[data-testid="stChatInputSubmitButton"]:disabled {{ opacity: 0.9; }}

/* Lighter frosted pills, one height, lavender-tinted active pill */
.st-key-home_controls button[role="radio"],
.st-key-home_controls [data-baseweb="select"] > div,
.st-key-home_controls a {{
  height: 2.25rem !important; min-height: 2.25rem !important; align-items: center;
  background: rgba(255, 255, 255, 0.10) !important;
  border: 1px solid rgba({LAVENDER}, 0.38) !important;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.12), 0 0 12px -5px rgba({AQUA}, 0.55),
              0 0 10px -6px rgba({LAVENDER}, 0.5);
}}
.st-key-home_controls a {{ display: inline-flex; }}
.st-key-home_controls button[aria-checked="true"] {{
  background: linear-gradient(135deg, rgba({LAVENDER}, 0.28), rgba({SKY}, 0.18)) !important;
  border-color: rgba({LAVENDER}, 0.85) !important;
  box-shadow: 0 0 0 1px rgba({SKY}, 0.45), 0 0 14px -2px rgba({LAVENDER}, 0.7), 0 0 18px -4px rgba({SKY}, 0.6);
}}

/* Top bar: a right-aligned row at the top of the page, under Streamlit's header, as in the light theme. It used to
   be pinned (position: fixed) over the header's area, which only worked while the header was transparent: on
   Streamlit Community Cloud the header shows "Fork" and the GitHub link on a solid background and hid it. */
.st-key-top_bar {{ justify-content: flex-end !important; align-items: center; }}
.st-key-top_bar .status-pill {{ border-radius: 8px !important; background: rgba(255, 255, 255, 0.04) !important;
  border: 1px solid rgba(255, 255, 255, 0.10) !important; }}
.st-key-top_share button {{ border-radius: 8px !important; padding: .3rem .8rem !important; }}

/* Sidebar: lighter frosted fill, soft diffuse edge, roomier nav, edge-to-edge dividers */
[data-testid="stSidebar"] {{
  background: linear-gradient(180deg, rgba(255,255,255,0.035), rgba(255,255,255,0.015)), rgba(18, 21, 38, 0.96) !important;
  box-shadow: inset -1px 0 0 rgba(255, 255, 255, 0.06), 8px 0 48px -20px rgba({LAVENDER}, 0.45);
}}
[data-testid="stSidebar"]::after {{
  width: 1px; opacity: .8;
  background: linear-gradient(180deg, rgba(255,255,255,.10), rgba({LAVENDER},.55) 35%, rgba({AQUA},.45) 60%,
              rgba({LAVENDER},.40) 85%, rgba(255,255,255,.08));
  box-shadow: 0 0 14px rgba({LAVENDER}, .35), 0 0 24px rgba({AQUA}, .18);
}}
[data-testid="stSidebar"] hr {{ margin: 0.6rem -1.5rem 0.35rem !important; border-color: rgba(255, 255, 255, 0.08) !important; }}
[data-testid="stSidebar"] [data-testid="stPageLink"] a {{ min-height: 2.25rem; padding: 0.4rem 0.7rem !important;
  gap: 0.7rem; align-items: center; border-radius: 10px; }}
[data-testid="stSidebar"] [data-testid="stPageLink"] [data-testid="stIconMaterial"] {{ color: #CBD5E1 !important; }}
.st-key-nav_new_chat_on a {{
  min-height: 2.25rem; border-radius: 8px;
  background: linear-gradient(90deg, #C084FC 0%, #A78BFA 22%, #38BDF8 58%, #5EEAD4 100%) !important;
  border: 1px solid rgba(255, 255, 255, 0.32);
  box-shadow: 0 0 20px -2px rgba({LAVENDER}, 0.7), 0 0 24px -6px rgba({AQUA}, 0.75);
}}
.st-key-nav_new_chat_on [data-testid="stIconMaterial"] {{ color: #FFFFFF !important; }}

/* Tablet drawer toggle (glass_theme.RESPONSIVE_CSS): a frosted tile like the top bar's pills */
.ss-drawer-toggle {{ --ss-drawer-bg: rgba(18, 21, 38, 0.80); --ss-drawer-fg: #E2E8F0;
  --ss-drawer-line: rgba({LAVENDER}, 0.38); --ss-drawer-focus: #38BDF8;
  box-shadow: 0 0 12px -5px rgba({AQUA}, 0.55), 0 0 10px -6px rgba({LAVENDER}, 0.5); }}

/* Profile row: pinned to the bottom, plain row under a full-width divider */
.st-key-user_card {{
  padding: 0.75rem 0.25rem 0.25rem !important;
  border: 0 !important; border-top: 1px solid rgba(255, 255, 255, 0.08) !important; border-radius: 0 !important;
  background: transparent !important; backdrop-filter: none;
}}
</style>
"""


def _resize_css(*, pill: str, dots: str, glow: str, tip_bg: str, tip_fg: str, tip_border: str, edge_hover: str) -> str:
    """Make Streamlit's sidebar resize handle visible: a grip on the sidebar edge and a hover hint.

    The handle (`stSidebarResizeHandle`) is Streamlit's own: drag it to set the width (Streamlit keeps it in
    the browser's localStorage), double-click it to reset. It has no key, so it is targeted by test id.
    The hit area grows to the right only, so the sidebar's own scrollbar stays easy to grab.
    """
    return f"""
<style>
[data-testid="stSidebarResizeHandle"] {{ width: 12px; }}
[data-testid="stSidebarResizeHandle"]::before {{
  content: ""; position: absolute; top: 50%; left: -2px; width: 7px; height: 44px; transform: translateY(-50%);
  border-radius: 999px; background: radial-gradient(circle, {dots} 0 1px, transparent 1.5px) center / 7px 7px repeat-y, {pill};
  box-shadow: {glow}; opacity: .8; transition: opacity .15s ease, height .15s ease, box-shadow .15s ease;
  pointer-events: none; /* drawing only: the pill pokes into the sidebar's scrollbar */
}}
[data-testid="stSidebarResizeHandle"]:hover::before {{ opacity: 1; height: 64px; box-shadow: {glow}, {glow}; }}
[data-testid="stSidebar"]:has([data-testid="stSidebarResizeHandle"]:hover)::after {{ width: 2px; opacity: 1; }}
[data-testid="stSidebar"]:has([data-testid="stSidebarResizeHandle"]:hover) {{ box-shadow: {edge_hover}; }}
@media (hover: hover) {{
  [data-testid="stSidebarResizeHandle"]::after {{
    content: "Drag to resize · double-click to reset";
    content: "Drag to resize · double-click to reset" / "";  /* decorative: screen readers skip it */
    position: absolute; top: calc(50% + 42px); left: 10px;
    padding: .25rem .55rem; border-radius: 6px; white-space: nowrap; pointer-events: none;
    font-size: .75rem; line-height: 1.3; color: {tip_fg}; background: {tip_bg}; border: 1px solid {tip_border};
    opacity: 0; transition: opacity .15s ease;
  }}
  [data-testid="stSidebarResizeHandle"]:hover::after {{ opacity: 1; transition-delay: .35s; }}
  [data-testid="stSidebarResizeHandle"]:active::after {{ opacity: 0; transition: none; }}  /* hidden while dragging */
}}
/* Phones and narrow windows: the sidebar is an overlay there and Streamlit closes it on any press outside its
   content, the handle included, then saves the 175px minimum. So no grip and no resize at that width. */
@media (max-width: 767.98px) {{
  [data-testid="stSidebar"] div:has(> [data-testid="stSidebarResizeHandle"]) {{ pointer-events: none; }}
  [data-testid="stSidebarResizeHandle"]::before, [data-testid="stSidebarResizeHandle"]::after {{ display: none; }}
}}
@media (prefers-reduced-motion: reduce) {{
  [data-testid="stSidebarResizeHandle"]::before, [data-testid="stSidebarResizeHandle"]::after {{ transition: none; }}
}}
</style>
"""


RESIZE_CSS = _resize_css(
    pill=f"linear-gradient(180deg, rgba({LAVENDER}, .75), rgba({SKY}, .75) 55%, rgba({AQUA}, .75))",
    dots="rgba(255, 255, 255, .9)", glow=f"0 0 10px rgba({LAVENDER}, .55)",
    tip_bg="rgba(18, 21, 38, .96)", tip_fg="#E2E8F0", tip_border="rgba(255, 255, 255, .14)",
    edge_hover=f"inset -1px 0 0 rgba(255, 255, 255, 0.06), 8px 0 48px -16px rgba({SKY}, 0.6)",
)

LIGHT_RESIZE_CSS = _resize_css(
    pill="#CBD5E1", dots="#475569", glow="0 0 0 1px rgba(79, 70, 229, .18)",
    tip_bg="#0F172A", tip_fg="#F8FAFC", tip_border="#0F172A",
    edge_hover="inset -2px 0 0 #4F46E5",
)

LIGHT_CSS = """
<style>
.status-pill { display: inline-flex; align-items: center; gap: .55rem; padding: .38rem .9rem; font-size: .82rem;
  white-space: nowrap; border-radius: 999px; border: 1px solid rgba(0, 0, 0, 0.10); color: #475569; }
.status-pill strong { color: #0F172A; font-weight: 600; }
.status-pill .sep { opacity: .45; }
.status-pill .sp-extra { display: inline-flex; align-items: center; gap: .55rem; }
.status-dot { width: 8px; height: 8px; border-radius: 50%; background: #0284C7; }
.status-dot.off { background: #DC2626; }
.ss-drawer-toggle { --ss-drawer-bg: rgba(255, 255, 255, 0.92); --ss-drawer-fg: #334155;
  --ss-drawer-line: #E4E4EC; --ss-drawer-focus: #4F46E5; box-shadow: 0 1px 3px rgba(15, 23, 42, .08); }
</style>
"""


# Google's multicolour "G" (from Google's sign-in branding), drawn before the "Continue with Google" label.
_GOOGLE_G = (
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 48 48'%3E"
    "%3Cpath fill='%23EA4335' d='M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 "
    "5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z'/%3E"
    "%3Cpath fill='%234285F4' d='M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 "
    "7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z'/%3E"
    "%3Cpath fill='%23FBBC05' d='M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 "
    "20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z'/%3E"
    "%3Cpath fill='%2334A853' d='M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 "
    "0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z'/%3E%3C/svg%3E\")"
)


def _sso_css(*, dark: bool) -> str:
    """The "Continue with Google" pill: white with the G mark (Google's light button), plus a prism glow in dark."""
    if dark:
        surface = (f"background: rgba(255, 255, 255, 0.94) !important; border: 1px solid transparent !important; "
                   f"backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); "
                   f"box-shadow: 0 0 18px -4px rgba({SKY}, 0.55), 0 0 22px -8px rgba({LAVENDER}, 0.6);")
        edge = f".st-key-sso_entry button::before {{ {_EDGE.format(w='1.5px', grad=PRISM)} }}"
        hover = f"box-shadow: 0 0 24px -2px rgba({SKY}, 0.7), 0 0 28px -6px rgba({LAVENDER}, 0.75);"
    else:
        surface = "background: #FFFFFF !important; border: 1px solid #747775 !important;"
        edge = ""
        hover = "background: #F8FAFF !important; box-shadow: 0 1px 3px rgba(60, 64, 67, 0.25);"
    return f"""
<style>
.st-key-sso_entry button {{
  position: relative; min-height: 2.75rem; border-radius: 999px !important; font-weight: 600;
  color: #1F1F1F !important; transition: box-shadow .18s ease, background-color .18s ease; {surface}
}}
{edge}
.st-key-sso_entry button:hover {{ {hover} }}
.st-key-sso_entry button:focus-visible {{ outline: 2px solid {"#38BDF8" if dark else "#4F46E5"}; outline-offset: 2px; }}
.st-key-sso_entry button p {{ color: #1F1F1F !important; font-weight: 600; }}
.st-key-sso_entry [data-testid="stIconMaterial"] {{ color: #4F46E5 !important; }}
.st-key-sso_google button p::before {{
  content: ""; display: inline-block; width: 18px; height: 18px; margin-right: 12px; vertical-align: -3px;
  background: {_GOOGLE_G} center / contain no-repeat;
}}
</style>
"""


SSO_CSS = _sso_css(dark=True)
LIGHT_SSO_CSS = _sso_css(dark=False)


def _auth_css(*, dark: bool) -> str:
    """The sign-in screen: a centered frosted-glass card (auth_card) on a soft prism glow, with the brand header,
    the "or use a SatyaSetu account" divider (auth_or) and evenly split Sign in | Create account tabs. Sized to fit
    a laptop screen without scrolling on the Sign in tab; tighter padding on phones."""
    if dark:
        card = (f"background: linear-gradient(160deg, rgba(30, 34, 62, 0.74), rgba(13, 15, 29, 0.82)); "
                f"border: 1px solid rgba(255, 255, 255, 0.07); "
                f"box-shadow: 0 28px 64px -28px rgba(0, 0, 0, 0.8), 0 0 56px -20px rgba({LAVENDER}, 0.42), "
                f"0 0 52px -24px rgba({SKY}, 0.40), inset 0 1px 0 rgba(255, 255, 255, 0.07);")
        edge = f".st-key-auth_card::before {{ {_EDGE.format(w='1px', grad=PRISM)} opacity: .55; }}"
        glow = (f"radial-gradient(closest-side at 50% 38%, rgba({SKY}, 0.16), transparent 72%), "
                f"radial-gradient(closest-side at 34% 62%, rgba({LAVENDER}, 0.18), transparent 74%), "
                f"radial-gradient(closest-side at 68% 58%, rgba({AQUA}, 0.10), transparent 74%)")
        title, line, icon = "#FFFFFF", "rgba(255, 255, 255, 0.16)", "#C084FC"
        # The theme's violet (#8B5CF6) is 4.3:1 on the card: the selected tab's text gets a lighter violet
        # (about 6:1, WCAG AA); its underline keeps the theme colour.
        extra = ('.st-key-auth_card [data-testid="stTab"][aria-selected="true"], '
                 '.st-key-auth_card [data-testid="stTab"][aria-selected="true"] * { color: #A78BFA !important; }')
    else:
        card = ("background: rgba(255, 255, 255, 0.80); border: 1px solid rgba(15, 23, 42, 0.08); "
                "box-shadow: 0 24px 56px -28px rgba(79, 70, 229, 0.38), 0 2px 8px rgba(15, 23, 42, 0.06), "
                "inset 0 1px 0 rgba(255, 255, 255, 0.9);")
        edge = ""
        glow = (f"radial-gradient(closest-side at 50% 38%, rgba({SKY}, 0.14), transparent 72%), "
                f"radial-gradient(closest-side at 34% 62%, rgba({LAVENDER}, 0.16), transparent 74%), "
                f"radial-gradient(closest-side at 68% 58%, rgba({AQUA}, 0.12), transparent 74%)")
        title, line, icon = "#0F172A", "rgba(15, 23, 42, 0.12)", "#4F46E5"
        extra = f"""
.st-key-guest_entry button {{
  min-height: 2.75rem; border-radius: 999px !important; font-weight: 650; color: #312E81 !important;
  background: linear-gradient(135deg, rgba({LAVENDER}, 0.18), rgba({SKY}, 0.12) 55%, rgba({AQUA}, 0.14)) !important;
  border: 1px solid rgba(79, 70, 229, 0.28) !important; transition: box-shadow .18s ease;
}}
.st-key-guest_entry button:hover {{ box-shadow: 0 4px 16px -6px rgba(79, 70, 229, 0.45); }}
.st-key-guest_entry button:focus-visible {{ outline: 2px solid #4F46E5; outline-offset: 2px; }}
.st-key-guest_entry [data-testid="stIconMaterial"] {{ color: #4F46E5 !important; }}"""
    return f"""
<style>
/* Only on the sign-in screen: the card starts just below Streamlit's fixed header bar (about 3.3rem), with
   less empty space than the default page padding */
body:has(.st-key-auth_card) [data-testid="stMainBlockContainer"] {{
  padding-top: calc(3.5rem + clamp(0.5rem, 3vh, 1.75rem)); padding-bottom: 2rem; }}
.st-key-auth_page {{ position: relative; isolation: isolate; }}
.st-key-auth_page::before {{
  content: ""; position: absolute; z-index: -1; left: 50%; top: 0; width: min(900px, 100vw); height: 100%;
  transform: translateX(-50%); pointer-events: none; background: {glow};
}}
.st-key-auth_card {{
  position: relative; max-width: 100%; padding: 1.6rem 1.75rem 1.15rem; border-radius: 22px;
  backdrop-filter: blur(22px); -webkit-backdrop-filter: blur(22px); {card}
}}
{edge}
.st-key-auth_brand h2 {{ color: {title}; font-size: 1.7rem; font-weight: 700; letter-spacing: -0.015em;
  padding: 0.1rem 0 0.15rem; margin: 0; line-height: 1.3; }}
.st-key-auth_brand [data-testid="stMarkdownContainer"], .st-key-auth_brand [data-testid="stHeading"],
.st-key-auth_brand [data-testid="stHeadingWithActionElements"] {{ margin: 0 !important; }}
.st-key-auth_brand [data-testid="stIconMaterial"] {{ color: {icon}; }}
.st-key-auth_or .auth-or-line {{ height: 1px; background: linear-gradient(90deg, transparent, {line} 30%, {line} 70%, transparent); }}
.st-key-auth_or [data-testid="stCaptionContainer"] {{ white-space: nowrap; }}
.st-key-auth_card [role="tablist"] {{ gap: 0; }}
.st-key-auth_card [role="tablist"] [data-testid="stTab"] {{ flex: 1 1 0; justify-content: center; }}
{extra}
@media (max-width: 560px) {{
  .st-key-auth_card {{ padding: 1.15rem 1rem 0.9rem; border-radius: 18px; }}
  .st-key-auth_brand h2 {{ font-size: 1.45rem; }}
}}
</style>
"""


AUTH_CSS = _auth_css(dark=True)
LIGHT_AUTH_CSS = _auth_css(dark=False)


def _vaani_css(*, dark: bool) -> str:
    """VaaniSetu hub: a soft glow behind the hero and frosted mode cards; the open mode's card (the one whose
    button is primary) gets the prism edge. Keyed containers only, so no other page is affected."""
    card = '[class*="st-key-vaani_card_"]'
    on = f'{card}:has([data-testid="stBaseButton-primary"])'
    if dark:
        return f"""
<style>
.st-key-vaani_hero {{ position: relative; isolation: isolate; padding: .4rem 0 .2rem; }}
.st-key-vaani_hero::before {{ content: ""; position: absolute; z-index: -1; pointer-events: none; left: 50%; top: 50%;
  width: min(760px, 100%); height: 220px; transform: translate(-50%, -50%); filter: blur(42px);
  background: radial-gradient(closest-side at 38% 50%, rgba({LAVENDER}, .20), transparent 75%),
              radial-gradient(closest-side at 64% 50%, rgba({SKY}, .16), transparent 75%); }}
.st-key-vaani_hero h1 [data-testid="stIconMaterial"] {{ color: #5EEAD4; text-shadow: 0 0 14px rgba({SKY}, .8); }}
.st-key-vaani_hero [data-testid="stCaptionContainer"] {{ color: #CBD5E1; font-size: .95rem; }}
{card} {{ position: relative; border-radius: 16px !important; border: 1px solid rgba({LAVENDER}, .28) !important;
  background: linear-gradient(180deg, rgba(255, 255, 255, .07), rgba(255, 255, 255, .025)) !important;
  backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .08), 0 0 18px -12px rgba({SKY}, .7);
  transition: border-color .18s ease, box-shadow .18s ease; }}
{card}:hover {{ border-color: rgba({LAVENDER}, .6) !important;
  box-shadow: 0 0 20px -6px rgba({LAVENDER}, .5), 0 0 22px -10px rgba({AQUA}, .6); }}
{card} [data-testid="stMarkdownContainer"] p strong {{ color: #FFFFFF; font-size: 1.02rem; }}
{card} strong [data-testid="stIconMaterial"] {{ color: #5EEAD4; }}
{on} {{ border-color: transparent !important;
  box-shadow: 0 0 22px -4px rgba({LAVENDER}, .55), 0 0 26px -10px rgba({AQUA}, .7) !important; }}
{on}::before {{ {_EDGE.format(w="1.5px", grad=PRISM)} }}
</style>"""
    return f"""
<style>
{card} {{ border-radius: 16px !important; border: 1px solid rgba(79, 70, 229, .16) !important;
  background: linear-gradient(180deg, #FFFFFF, #F8FAFC) !important;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .05), 0 8px 24px -18px rgba(79, 70, 229, .35);
  transition: border-color .18s ease, box-shadow .18s ease; }}
{card}:hover {{ border-color: rgba(79, 70, 229, .40) !important; }}
{card} strong [data-testid="stIconMaterial"] {{ color: #4F46E5; }}
{on} {{ border-color: #4F46E5 !important; box-shadow: 0 0 0 1px rgba(79, 70, 229, .35), 0 10px 28px -16px rgba(79, 70, 229, .55); }}
.st-key-vaani_hero h1 [data-testid="stIconMaterial"] {{ color: #4F46E5; }}
</style>"""


VAANI_CSS = _vaani_css(dark=True)
LIGHT_VAANI_CSS = _vaani_css(dark=False)

# Room kept inside the ask box for the model picker (and kept clear of typed text). The picker sits left of
# Streamlit's mic and send buttons, which take the last 4.81rem of the chat input: 67.5px with the theme's 14px
# base font, 77px with Streamlit's default 16px (what Community Cloud shows when it does not load the theme).
# In rem, so the picker stays ~4px left of the mic at any base font size.
_MODEL_RIGHT = "calc(4.82rem + 4px)"
_MODEL_LABEL = "6.4rem"      # longest label shown in full ("GPT-OSS 120B"); longer ones end in "..."
_MODEL_ROOM = "8.6rem"       # label + padding + chevron
_MODEL_LABEL_SM = "3.6rem"   # phones
_MODEL_ROOM_SM = "5.8rem"
_DEPTH_ROOM = "5rem"         # the depth picker left of it: "Quick" / "Pro" / "Deep" + chevron
_DEPTH_ROOM_SM = "4.5rem"


def _ask_css(*, dark: bool) -> str:
    """Ask page: the depth and model pickers drawn inside the chat input (ask_wrap > ask_box + ask_pickers >
    ask_depth + ask_model; depth only in Search), and the Assistant
    pill with its tools arrow inside the same box (assistant_box > Assistant switch + assistant_tools)."""
    fg, hover_bg = ("#CBD5E1", "rgba(255, 255, 255, 0.10)") if dark else ("#475569", "rgba(15, 23, 42, 0.06)")
    if dark:  # the home row's frosted pills; "on" gets their lavender prism glow
        box = (f"background: rgba(255, 255, 255, 0.10); border: 1px solid rgba({LAVENDER}, 0.38); "
               f"box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.12), 0 0 12px -5px rgba({AQUA}, 0.55), "
               f"0 0 10px -6px rgba({LAVENDER}, 0.5);")
        box_hover = f"border-color: rgba({LAVENDER}, 0.6); box-shadow: 0 0 16px -2px rgba({LAVENDER}, 0.5);"
        box_on = (f"background: linear-gradient(135deg, rgba({LAVENDER}, 0.28), rgba({SKY}, 0.18)); "
                  f"border-color: rgba({LAVENDER}, 0.85); box-shadow: 0 0 0 1px rgba({SKY}, 0.45), "
                  f"0 0 14px -2px rgba({LAVENDER}, 0.7), 0 0 18px -4px rgba({SKY}, 0.6);")
        text, text_on, divider = "#FFFFFF", "#FFFFFF", f"rgba({LAVENDER}, 0.35)"
    else:
        box = "background: #FFFFFF; border: 1px solid #E4E4EC;"
        box_hover = "border-color: rgba(79, 70, 229, 0.45);"
        box_on = "background: rgba(79, 70, 229, 0.10); border-color: #4F46E5;"
        text, text_on, divider = "#14151C", "#4F46E5", "rgba(15, 23, 42, 0.12)"
    # In the 2 x 2 grid of tablets and phones the light theme's plain links would float in their cells beside the
    # Assistant pill, so there they get the same white pill (dark mode's frosted pills already have one).
    grid_links = "" if dark else f"""
@media (max-width: 1023.98px) {{
  .st-key-home_controls a[data-testid="stPageLink-NavLink"] {{ {box} border-radius: 999px;
    transition: border-color .18s ease, background-color .18s ease; }}
  .st-key-home_controls a[data-testid="stPageLink-NavLink"]:hover {{ {box_hover} background: #F5F5FF; }}
}}"""
    inner = ".st-key-assistant_box button"
    return f"""
<style>
.st-key-ask_wrap {{ position: relative; }}
/* Anchored to the bottom: mic and send stay 25px above the bottom edge whether the box holds one line or
   wraps onto several (then they move to a row under the text), so the picker always sits beside the mic. */
.st-key-ask_pickers {{
  position: absolute; z-index: 5; right: {_MODEL_RIGHT}; bottom: 12px; width: auto !important;
}}
/* The "5/4000" counter would sit under the pickers; the box still stops at 4000 characters. */
.st-key-ask_wrap [data-testid="InputInstructions"] {{ display: none; }}
/* Live Translator "Or type": its Send button is beside it, and the 10.5px "Press Enter to submit form" hint was
   under the 11px minimum on phones. */
.st-key-tr_typed [data-testid="InputInstructions"] {{ display: none; }}
.st-key-ask_pickers [data-testid="stPopover"] {{ width: auto; }}
/* Depth ("Quick") and model ("Auto") look the same: flat label + chevron, a soft fill on hover. */
.st-key-ask_pickers button {{
  min-height: 1.9rem; height: 1.9rem; padding: 0 .45rem 0 .6rem !important; gap: .1rem;
  border: 0 !important; border-radius: 999px !important; background: transparent !important; box-shadow: none !important;
  color: {fg} !important;
}}
.st-key-ask_pickers button:hover:not(:disabled) {{ background: {hover_bg} !important; }}
.st-key-ask_pickers button p {{
  font-size: .84rem; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}}
.st-key-ask_model button p {{ max-width: {_MODEL_LABEL}; }}
.st-key-ask_wrap [data-testid="stChatInputTextArea"] {{ padding-right: {_MODEL_ROOM} !important; }}
.st-key-ask_wrap:has(.st-key-ask_depth) [data-testid="stChatInputTextArea"] {{
  padding-right: calc({_MODEL_ROOM} + {_DEPTH_ROOM}) !important;
}}
/* While a voice note is recording the waveform needs the whole bar. */
.st-key-ask_wrap:has([data-testid="stChatInputMicButton"][aria-label*="Stop"]) .st-key-ask_pickers {{ display: none; }}
@media (max-width: 640px) {{
  .st-key-ask_model button p {{ max-width: {_MODEL_LABEL_SM}; }}
  .st-key-ask_pickers button {{ padding: 0 .3rem 0 .45rem !important; }}
  .st-key-ask_wrap [data-testid="stChatInputTextArea"] {{ padding-right: {_MODEL_ROOM_SM} !important; }}
  .st-key-ask_wrap:has(.st-key-ask_depth) [data-testid="stChatInputTextArea"] {{
    padding-right: calc({_MODEL_ROOM_SM} + {_DEPTH_ROOM_SM}) !important;
  }}
}}

/* Assistant pill with its tools arrow inside: the box draws border, fill and glow; the switch and the arrow
   inside are flat, split by a hairline. Selectors repeat the row keys so they outrank the home row's pill rules. */
.st-key-assistant_box {{
  height: 2.25rem; border-radius: 999px; overflow: visible; transition: box-shadow .18s ease, border-color .18s ease;
  {box}
}}
.st-key-assistant_box:hover {{ {box_hover} }}
.st-key-assistant_box:has(button[role="radio"][aria-checked="true"]) {{ {box_on} }}
.st-key-home_controls {inner}, .st-key-ask_controls {inner} {{
  height: calc(2.25rem - 2px) !important; min-height: 0 !important; margin: 0 !important;
  background: transparent !important; border: 0 !important; box-shadow: none !important; color: {text} !important;
}}
.st-key-home_controls {inner}[role="radio"], .st-key-ask_controls {inner}[role="radio"] {{
  padding: 0 .55rem 0 .95rem !important; border-radius: 999px 0 0 999px !important;
}}
.st-key-assistant_box:has(button[aria-checked="true"]) {inner} {{ color: {text_on} !important; }}
.st-key-assistant_box:has(button[aria-checked="true"]) {inner} [data-testid="stIconMaterial"] {{ color: {text_on} !important; }}
.st-key-home_controls .st-key-assistant_tools button, .st-key-ask_controls .st-key-assistant_tools button {{
  padding: 0 .6rem 0 .45rem !important; border-radius: 0 999px 999px 0 !important;
  border-left: 1px solid {divider} !important;
}}
.st-key-home_controls {inner}:hover, .st-key-ask_controls {inner}:hover {{ background: {hover_bg} !important; }}
.st-key-assistant_tools [data-testid="stIconMaterial"] {{ font-size: 1.15rem; }}
{grid_links}
</style>"""


ASK_CSS = _ask_css(dark=True)
LIGHT_ASK_CSS = _ask_css(dark=False)

# Phones and tablets, the same in both themes (added after each theme's rules, so it wins over them).
# Below 768px Streamlit turns the sidebar into a drawer; below 640px st.columns stack.
_MAIN = '[data-testid="stMain"]'
# Mic and send at 40px plus Streamlit's rem-sized margins take the last 80px + 1.5625rem (102px at a 14px base,
# 105px at 16px); the picker sits 5px left of that.
_CHEVRONS = ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath "
             "d='M6.41 6 5 7.41 9.58 12 5 16.59 6.41 18l6-6zM13 6l-1.41 1.41L16.17 12l-4.58 4.59L13 18l6-6z'/%3E"
             "%3C/svg%3E\")")  # Material "keyboard_double_arrow_right", like Streamlit's own phone toggle
_MODEL_RIGHT_TOUCH = "calc(85px + 1.5625rem)"
_TOUCH_EXTRA = "(81px - 3.2575rem)"  # = _MODEL_RIGHT_TOUCH - _MODEL_RIGHT, used inside calc()
_CLOUD_HEADER = ('header[data-testid="stHeader"] :is([data-testid="stToolbarActionButton"], '
                 '[data-testid="stMainMenu"])')
RESPONSIVE_CSS = f"""
<style>
/* Home top bar below Streamlit's header (3.75rem high). When the header shows buttons (Community Cloud: "Fork",
   GitHub, menu) Streamlit paints it solid and already pads the page by its height; phones always get that room.
   Only an empty header on a desktop leaves just the theme's 1rem, so then the bar adds the rest (tablets get the
   room for every page below, because the drawer toggle sits in the header there). */
@media (min-width: 1024px) {{
  .stApp:not(:has({_CLOUD_HEADER})) .st-key-top_bar {{ margin-top: 3.75rem; }}
}}

/* ---- Every screen: content never pushes the page sideways --------------------------------------------- */
/* Long words and URLs wrap inside their block; links and inline code may break anywhere (an unbroken URL is the
   usual culprit). Plain text keeps break-word, which does not shrink a flex item's minimum width, so rows of
   pills and cards still wrap as whole items instead of breaking their labels mid-word. */
{_MAIN} :is([data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"]) :is(p, li, blockquote, td, th) {{
  overflow-wrap: break-word; }}
{_MAIN} :is([data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"]) :is(a, code) {{
  overflow-wrap: anywhere; }}
/* Code blocks and markdown tables scroll inside their own box, never the page. */
{_MAIN} [data-testid="stCode"], {_MAIN} [data-testid="stMarkdownContainer"] pre {{ max-width: 100%; overflow-x: auto; }}
{_MAIN} [data-testid="stMarkdownContainer"] table {{ display: block; max-width: 100%; overflow-x: auto; }}
{_MAIN} [data-testid="stMarkdownContainer"] code {{ font-size: max(.85em, 12px); }}
{_MAIN} [data-testid="stImage"] img {{ max-width: 100%; height: auto; }}
/* Badges (answer tiers, the resume page estimate) wrap onto a second line instead of being cut off. */
{_MAIN} [data-testid="stMarkdownBadge"] {{ white-space: normal; max-width: 100%; height: auto; }}
/* An uploaded file's size ("2.3KB", next to its name) is 10.5px in Streamlit: raise it to the 12px floor. */
{_MAIN} [data-testid="stFileChipName"] + * {{ font-size: max(.8rem, 12px); }}
/* Menus, popovers, dialogs and toasts stay on a narrow phone's screen. */
[data-testid="stPopoverBody"], [data-baseweb="popover"] > div, [data-testid="stToast"],
div[role="dialog"][aria-modal="true"] {{ max-width: calc(100vw - 24px) !important; }}
/* Fluid page titles: about 22px on a 360px phone, growing to the theme's own 28px (config.toml headingFontSizes)
   from about 900px wide, never larger. */
{_MAIN} h1 {{ font-size: clamp(1.6rem, 1.2rem + 1.3vw, 28px); }}

/* ---- Small laptops and landscape tablets (1024-1279px): Streamlit's wide-mode side padding (5rem) next to the
   open sidebar wasted a fifth of the width, so it is trimmed to 2rem (the ask bar's dock follows). ---------- */
@media (min-width: 1024px) and (max-width: 1279.98px) {{
  [data-testid="stMainBlockContainer"], [data-testid="stBottomBlockContainer"] {{
    padding-left: 2rem !important; padding-right: 2rem !important; }}
}}

/* ---- Wide monitors: content stays a readable width, centred, instead of running edge to edge ---------- */
@media (min-width: 1600px) {{
  [data-testid="stMainBlockContainer"], [data-testid="stBottomBlockContainer"] {{
    max-width: 1500px !important; margin-inline: auto !important; }}
}}

/* ---- Tablets (768-1023px): the sidebar is an overlay drawer, as on phones --------------------------------
   Streamlit only turns the sidebar into a drawer below 768px (its own breakpoint, set in its JS). Between 768 and
   1023px the "locked" sidebar would take a third of the screen, so it slides in over the page instead, from a
   toggle in the header's corner (.ss-drawer-toggle, added by the page script, which also closes it after a page
   link or a session is picked, on Escape and on a tap outside). Desktop (1024px and up) keeps it locked open. */
.ss-drawer-toggle, .ss-drawer-scrim {{ display: none; }}
@media (min-width: 768px) and (max-width: 1023.98px) {{
  [data-testid="stSidebar"] {{
    position: fixed !important; top: 0; left: 0; bottom: 0; height: 100dvh !important; z-index: 999995;
    width: min(20rem, 85vw) !important; min-width: 0 !important; max-width: 85vw !important;
    transform: translateX(-105%); visibility: hidden;
    transition: transform .26s cubic-bezier(.2, .8, .2, 1), visibility 0s linear .26s; }}
  body[data-ss-drawer="open"] [data-testid="stSidebar"] {{ transform: none; visibility: visible;
    transition: transform .26s cubic-bezier(.2, .8, .2, 1), visibility 0s; }}
  [data-testid="stSidebar"] div:has(> [data-testid="stSidebarResizeHandle"]) {{ pointer-events: none; }}
  [data-testid="stSidebarResizeHandle"]::before, [data-testid="stSidebarResizeHandle"]::after {{ display: none; }}
  body:has([data-testid="stSidebar"]):not(:has(.st-key-auth_card)) .ss-drawer-toggle {{ display: inline-flex; }}
  body[data-ss-drawer="open"] .ss-drawer-scrim {{ display: block; }}
  /* Room for the header (and the toggle in it) above every page, as Streamlit gives phones. */
  .stApp:not(:has({_CLOUD_HEADER})):not(:has(.st-key-auth_card)) [data-testid="stMainBlockContainer"] {{
    padding-top: 4.75rem; }}
}}
.ss-drawer-toggle {{
  position: fixed; z-index: 999996; top: calc((3.75rem - 40px) / 2); left: .75rem; width: 40px; height: 40px;
  align-items: center; justify-content: center; padding: 0; border-radius: 10px; cursor: pointer;
  border: 1px solid var(--ss-drawer-line); background: var(--ss-drawer-bg); color: var(--ss-drawer-fg);
  backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px); transition: left .26s cubic-bezier(.2, .8, .2, 1); }}
.ss-drawer-toggle::before {{  /* chevrons drawn with a mask, so they take the theme's text colour */
  content: ""; width: 22px; height: 22px; background: currentColor;
  -webkit-mask: {_CHEVRONS} center / contain no-repeat; mask: {_CHEVRONS} center / contain no-repeat;
  transition: transform .26s ease; }}
.ss-drawer-toggle:focus-visible {{ outline: 2px solid var(--ss-drawer-focus); outline-offset: 2px; }}
body[data-ss-drawer="open"] .ss-drawer-toggle {{ left: calc(min(20rem, 85vw) + .6rem); }}
body[data-ss-drawer="open"] .ss-drawer-toggle::before {{ transform: scaleX(-1); }}
.ss-drawer-scrim {{ position: fixed; inset: 0; z-index: 999994; background: rgba(2, 6, 23, .45);
  animation: ss-fade .2s ease; }}
@keyframes ss-fade {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
@media (prefers-reduced-motion: reduce) {{
  [data-testid="stSidebar"], .ss-drawer-toggle, .ss-drawer-toggle::before {{ transition: none !important; }}
  .ss-drawer-scrim {{ animation: none; }}
}}

/* Home top bar on tablets and phones: the status pill keeps only the dot and the version and Share becomes an
   icon, so the bar stays one row and clear of the sidebar. */
@media (max-width: 1023.98px) {{
  .status-pill .sp-extra {{ display: none; }}
  .st-key-top_share [data-testid="stPopoverButton"] [data-testid="stMarkdownContainer"] {{  /* still read aloud */
    position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }}
}}

@media (max-width: 1023.98px) {{
  /* Touch targets on phones and tablets: at least 40px (chart and table toolbars and the small "?" help icons
     excepted). */
  [data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapseButton"] button,
  [data-testid="stLogoLink"], [data-testid="stSidebar"] [data-testid="stPopoverButton"] {{
    min-width: 40px !important; min-height: 40px !important; }}
  [data-testid="stExpander"] summary {{ min-height: 40px; }}
  /* A heading's "#" link only shows on hover, which touch screens don't have: a 14px target that can't be seen. */
  {_MAIN} [data-testid="stHeaderActionElements"] a[href^="#"] {{ display: none; }}
  {_MAIN} [data-testid="stRadio"] label {{ min-height: 40px; align-items: center; }}
  {_MAIN} [data-baseweb="select"] > div {{ min-height: 40px; }}
  {_MAIN} [data-testid^="stBaseButton-"]:not([data-testid="stBaseButton-elementToolbar"]),
  {_MAIN} [data-testid="stPopoverButton"], {_MAIN} [data-testid="stMenuButtonButton"],
  {_MAIN} [data-testid="stTab"], {_MAIN} [data-testid^="stTabsScroll"],
  {_MAIN} [data-testid="stButtonGroup"] button, {_MAIN} [data-testid="stPageLink-NavLink"],
  {_MAIN} [data-testid="stChatInput"] button, {_MAIN} [data-testid="stAudioInputActionButton"] {{
    min-height: 40px !important; }}
  {_MAIN} [data-testid="stFeedbackButton"], {_MAIN} [data-testid="stChatInput"] button,
  {_MAIN} [data-testid="stAudioInputActionButton"], {_MAIN} [data-testid="stTextInputRootElement"] button {{
    min-width: 40px !important; min-height: 40px !important; }}
  {_MAIN} [data-testid="stCheckbox"] label {{ min-height: 40px; align-items: center; }}
  {_MAIN} [data-testid="stNumberInputContainer"] {{ min-height: 40px; height: auto; }}
  {_MAIN} [data-testid="stNumberInput"] button {{ min-width: 40px !important; min-height: 40px !important; }}
  [data-testid="stToast"] button {{ min-width: 40px !important; min-height: 40px !important; }}
  [data-testid="stSidebar"] [data-testid="stPageLink-NavLink"],
  [data-testid="stSidebar"] [data-testid^="stBaseButton-"] {{ min-height: 40px !important; }}
  {_MAIN} [data-testid="stCaptionContainer"] code {{ font-size: max(.75em, 12px); }}

  .status-pill {{ font-size: .875rem !important; padding: .4rem .75rem !important; }}
  .st-key-top_bar {{ flex-wrap: nowrap !important; gap: .25rem !important; }}
  .st-key-top_bar [data-testid="stPopoverButton"] {{ min-width: 40px; padding-inline: .5rem !important; }}

  /* Ask box: mic and send are 40px here, so the pickers move left of them ({_MODEL_RIGHT_TOUCH}) and grow to
     40px with their centre on the mic's; labels at least 12px. */
  .st-key-ask_pickers {{ right: {_MODEL_RIGHT_TOUCH}; bottom: 13px; }}
  .st-key-ask_pickers button {{ min-height: 40px !important; height: 40px !important; }}
  .st-key-ask_pickers button p {{ font-size: .875rem; }}
  .st-key-ask_wrap [data-testid="stChatInputTextArea"] {{
    padding-right: calc({_MODEL_ROOM} + {_TOUCH_EXTRA}) !important; }}
  .st-key-ask_wrap:has(.st-key-ask_depth) [data-testid="stChatInputTextArea"] {{
    padding-right: calc({_MODEL_ROOM} + {_DEPTH_ROOM} + {_TOUCH_EXTRA}) !important; }}

  /* Home quick row (Assistant, VaaniSetu, Image Studio, ResumeGrill, AI Interviewer): the Assistant pill spans
     the first row, then a 2 x 2 grid of equal link pills, each filling its cell, in reading order; a project
     picker, when shown, takes the next cell. */
  .st-key-home_controls {{ display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: .5rem !important; align-items: center; }}
  .st-key-home_controls > * {{ width: auto !important; min-width: 0 !important; max-width: none !important;
    flex: none !important; }}
  .st-key-home_controls > .st-key-assistant_box,
  .st-key-home_controls > :has(> .st-key-assistant_box) {{ grid-column: 1 / -1; }}
  .st-key-home_controls .st-key-assistant_box {{ width: 100% !important; flex-wrap: nowrap !important; }}
  .st-key-home_controls .st-key-ask_assistant {{ flex: 1 1 0 !important; width: auto !important;
    min-width: 0 !important; }}
  .st-key-home_controls .st-key-ask_assistant [data-testid="stButtonGroup"],
  .st-key-home_controls .st-key-ask_assistant [data-testid="stButtonGroup"] > div,
  .st-key-home_controls .st-key-ask_assistant button {{ width: 100% !important; min-width: 0 !important; }}
  .st-key-home_controls .st-key-ask_assistant button {{ justify-content: center; }}
  .st-key-home_controls [data-testid="stPageLink"], .st-key-home_controls [data-testid="stPageLink"] > div,
  .st-key-home_controls [data-testid="stPageLink"] > div > div {{ width: 100% !important; }}
  .st-key-home_controls a[data-testid="stPageLink-NavLink"] {{ width: 100%; justify-content: center; }}
}}

@media (max-width: 1023.98px) {{
  /* Assistant pill with its tools arrow and the home row's links: 40px touch targets on tablets and phones */
  .st-key-assistant_box {{ height: 42px; }}
  .st-key-home_controls .st-key-assistant_box button, .st-key-ask_controls .st-key-assistant_box button {{
    height: 40px !important; min-height: 40px !important; }}
  .st-key-home_controls a {{ height: 40px !important; min-height: 40px !important; }}
}}

@media (max-width: 640px) {{
  .st-key-ask_wrap [data-testid="stChatInputTextArea"] {{
    padding-right: calc({_MODEL_ROOM_SM} + {_TOUCH_EXTRA}) !important; }}
  .st-key-ask_wrap:has(.st-key-ask_depth) [data-testid="stChatInputTextArea"] {{
    padding-right: calc({_MODEL_ROOM_SM} + {_DEPTH_ROOM_SM} + {_TOUCH_EXTRA}) !important; }}

  /* VaaniSetu: each mode card is one row (name + button); the description shows in the open tab instead. */
  [class*="st-key-vaani_card_"] {{ flex-direction: row !important; align-items: center !important;
    padding: .5rem .6rem .5rem .9rem !important; gap: .5rem !important; }}
  [class*="st-key-vaani_card_"] > div:has([data-testid="stCaptionContainer"]),
  [class*="st-key-vaani_card_"] > div:has(> [data-testid="stSpace"]),
  [class*="st-key-vaani_card_"] > [data-testid="stSpace"] {{ display: none !important; }}
  [class*="st-key-vaani_card_"] > div:has([data-testid="stMarkdownContainer"]) {{ flex: 1 1 auto; min-width: 0; }}
  [class*="st-key-vaani_open_"] {{ flex: 0 0 auto !important; width: auto !important; }}
  [class*="st-key-vaani_open_"] button {{ width: auto !important; padding-inline: .85rem !important; }}
  .st-key-vaani_guide {{ gap: .35rem !important; }}

  /* Live Translator: "Speak in", Swap and "AI replies in" stack, each picker full width. */
  .st-key-tr_pickers {{ flex-wrap: wrap !important; justify-content: center !important; }}
  .st-key-tr_pickers > .st-key-tr_src, .st-key-tr_pickers > .st-key-tr_tgt {{
    flex: 1 1 100% !important; width: 100% !important; max-width: 100% !important; }}
}}
</style>
"""


def _rules(*blocks: str) -> str:
    """The CSS inside several <style> blocks, as one string of rules."""
    return "\n".join(b.replace("<style>", "").replace("</style>", "") for b in blocks)


def _split_keyframes(css: str) -> tuple:
    """(css without @keyframes, the @keyframes blocks): keyframes are global and cannot be nested in a rule."""
    out, frames, i = [], [], 0
    while (start := css.find("@keyframes", i)) != -1:
        out.append(css[i:start])
        depth, j = 0, css.index("{", start)
        while True:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
            if depth == 0:
                break
        frames.append(css[start:j])
        i = j
    out.append(css[i:])
    return "".join(out), "\n".join(frames)


def _logo_rule(name: str) -> str:
    """Show this logo in the sidebar whatever st.logo was given (st.logo takes one image; this follows the theme)."""
    data = base64.b64encode((Path(__file__).parent / "assets" / name).read_bytes()).decode()
    return f'\n[data-testid="stSidebarLogo"] {{ content: url("data:image/svg+xml;base64,{data}"); }}\n'


_DARK_RULES, _DARK_FRAMES = _split_keyframes(
    _rules(CSS, RESIZE_CSS, SSO_CSS, AUTH_CSS, VAANI_CSS, ASK_CSS, RESPONSIVE_CSS) + _logo_rule("logo_dark.svg"))
_LIGHT_RULES, _LIGHT_FRAMES = _split_keyframes(
    _rules(LIGHT_CSS, LIGHT_RESIZE_CSS, LIGHT_SSO_CSS, LIGHT_AUTH_CSS, LIGHT_VAANI_CSS, LIGHT_ASK_CSS, RESPONSIVE_CSS)
    + _logo_rule("logo_light.svg"))

# Keeps <html data-ss-theme> equal to the theme the browser is showing right now. Streamlit sets
# `color-scheme` on .stApp the moment the theme changes (Settings -> Appearance, or the OS theme with "Use system
# setting"), with no rerun, so st.context.theme can lag behind; this does not.
_THEME_WATCH = """<script>
(() => {
  const sync = () => {
    const app = document.querySelector('.stApp');
    if (!app) return;
    const theme = getComputedStyle(app).colorScheme.includes('dark') ? 'dark' : 'light';
    if (document.documentElement.dataset.ssTheme !== theme) document.documentElement.dataset.ssTheme = theme;
  };
  sync();
  if (window.__ssThemeWatch) return;  // one watcher per page, however often the script runs
  window.__ssThemeWatch = true;
  let watched = null;
  const observer = new MutationObserver(sync);
  setInterval(() => {  // re-attach if Streamlit replaces .stApp; also a cheap fallback check
    const app = document.querySelector('.stApp');
    if (app && app !== watched) { observer.disconnect(); observer.observe(app, {attributes: true}); watched = app; }
    sync();
  }, 400);
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => requestAnimationFrame(sync));
  // The home hero's glow and starfield reach past the page on purpose; stMain hides that overflow (overflow-x:
  // hidden), but a hidden overflow can still be scrolled by code (scroll-into-view, find in page, a text-selection
  // drag), which would shift the whole page sideways with no way back. Snap it straight back.
  document.addEventListener('scroll', (ev) => {
    const el = ev.target;
    if (el && el.dataset && el.dataset.testid === 'stMain' && el.scrollLeft) el.scrollLeft = 0;
  }, true);
  // Tablets (768-1023px): the sidebar is an overlay drawer drawn by RESPONSIVE_CSS (Streamlit itself only makes it
  // one below 768px). This adds its toggle in the header's corner and a scrim behind it; body[data-ss-drawer] holds
  // the state (on body, not html: the theme's rules are nested inside html[data-ss-theme]), so reruns and page
  // switches keep it.
  const TABLET = window.matchMedia('(min-width: 768px) and (max-width: 1023.98px)');
  const root = document.body;
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'ss-drawer-toggle';
  toggle.dataset.testid = 'ssDrawerToggle';
  const scrim = document.createElement('div');
  scrim.className = 'ss-drawer-scrim';
  const isOpen = () => root.dataset.ssDrawer === 'open';
  const setDrawer = (open) => {
    if (open) root.dataset.ssDrawer = 'open'; else delete root.dataset.ssDrawer;
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
  };
  setDrawer(false);
  toggle.addEventListener('click', () => setDrawer(!isOpen()));
  scrim.addEventListener('click', () => setDrawer(false));
  document.body.append(scrim, toggle);
  TABLET.addEventListener('change', () => setDrawer(false));
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && isOpen()) setDrawer(false); });
  // Phones and tablets: Streamlit leaves its drawer open after a page link or a session is picked, covering the
  // page just opened, so close it then (other sidebar controls, such as the "More" expander, keep it open). Page
  // links in the sidebar's settings menu render outside the sidebar, so they are listed too.
  const NAV = ['a[data-testid="stPageLink-NavLink"]', '[class*="st-key-thread_"] button',
               '[class*="st-key-mate_"] button', '[class*="st-key-proj_"] button']
    .map(s => '[data-testid="stSidebar"] ' + s)
    .concat(['[data-testid="stPopoverBody"] a[data-testid="stPageLink-NavLink"]']).join(', ');
  document.addEventListener('click', (ev) => {
    if (window.innerWidth >= 1024 || !ev.target.closest || !ev.target.closest(NAV)) return;
    setTimeout(() => {
      if (TABLET.matches) { setDrawer(false); return; }
      const close = document.querySelector('[data-testid="stSidebarCollapseButton"] button');
      if (close && window.innerWidth < 768) close.click();
    }, 80);
  }, true);
})();
</script>"""


# Smart auto-scroll for new turns (chat and VaaniSetu). Every user turn is a keyed container
# (satya_ui.turn_anchor): .st-key-ssq_<group>_<id>, or .st-key-ssnew_<group>_<id> in the run that adds it.
#   * New turn: a fresh turn not seen before, or (once the page has been quiet for QUIET ms) a latest turn not seen
#     before in a conversation whose older turns were seen (a turn that arrived while away). The ids seen are kept
#     in sessionStorage, so a rerun (a menu, a picker, the theme, the sidebar) or opening a session never scrolls.
#   * Scroll: the page (<main data-testid="stMain">, else the document) brings the question's top just under the
#     header; a VaaniSetu transcript box shows the question at its top when it was cut off, and the box is put on
#     screen. Smooth, unless the user prefers reduced motion.
#   * While the answer is written the view keeps the question framed, until it is in place and the page is quiet.
#     Any wheel, touch, click or scroll key stops it at once: it never fights the user.
# Plain JS; page_script() wraps it in its own script tag. Never write "<" directly before a
# letter, "/" or "!" in it (not even in a comment): st.html's sanitizer (DOMPurify) then drops the whole script
# without any error. tests/test_page_script.py checks this.
_TURN_SCROLL = r"""
(() => {
  if (window.__ssTurnScroll) return;
  window.__ssTurnScroll = true;
  const STORE = 'ssSeenTurns', KEEP = 1000, GAP = 12, QUIET = 700, SETTLE = 2500, MAX = 90000;
  const MARK = /(?:^|\s)st-key-ss(new|q)_([a-z]+)_([A-Za-z0-9]+)(?=\s|$)/;
  let seen;
  try { seen = new Set(JSON.parse(sessionStorage.getItem(STORE) || '[]')); } catch (e) { seen = new Set(); }
  const save = () => {
    if (seen.size > KEEP) seen = new Set([...seen].slice(-KEEP));
    try { sessionStorage.setItem(STORE, JSON.stringify([...seen])); } catch (e) { /* storage full or blocked */ }
  };
  const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const shown = (el) => el.isConnected && el.getClientRects().length > 0;
  // A run is in progress: Streamlit marks the previous run's elements stale until it ends (the "Running..." status
  // widget is not shown with toolbarMode = "minimal", so it is only a second hint).
  const running = () => !!document.querySelector(
    '[data-stale="true"], [data-testid="stStatusWidgetRunningIcon"]');
  const markers = () => {
    const out = [];
    document.querySelectorAll('[class*="st-key-ssq_"], [class*="st-key-ssnew_"]').forEach((el) => {
      const m = String(el.className).match(MARK);
      if (m) out.push({el, fresh: m[1] === 'new', group: m[2], id: m[2] + ':' + m[3]});
    });
    return out;
  };
  const find = (id) => { let hit = null; for (const m of markers()) if (m.id === id && shown(m.el)) hit = m; return hit; };

  // The page scrolls inside the stMain element (else the document); a transcript box is a scroll area in it.
  const areas = (el) => {
    const found = [];
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (['auto', 'scroll', 'overlay'].includes(getComputedStyle(p).overflowY)) found.push(p);
    }
    const page = found.find((p) => p.dataset.testid === 'stMain') || found[found.length - 1]
      || document.scrollingElement;
    return {page, box: found[0] && found[0] !== page ? found[0] : null};
  };
  const topLimit = (page) => {  // just under Streamlit's header (solid on Community Cloud) or the scroll area's top
    let top = page === document.scrollingElement ? 0 : Math.max(0, page.getBoundingClientRect().top);
    const head = document.querySelector('[data-testid="stHeader"]');
    if (head && shown(head)) top = Math.max(top, head.getBoundingClientRect().bottom);
    return top + GAP;
  };
  const bottomLimit = () => {  // just above the sticky ask bar, when the page has one
    let bottom = window.innerHeight;
    const dock = document.querySelector('[data-testid="stBottom"]');
    if (dock && shown(dock)) bottom = Math.min(bottom, dock.getBoundingClientRect().top);
    return bottom - GAP;
  };
  const move = (area, delta, smooth) => {
    const to = Math.max(0, Math.min(area.scrollHeight - area.clientHeight, area.scrollTop + delta));
    if (Math.abs(to - area.scrollTop) < 2) return false;
    area.scrollTo({top: to, behavior: smooth && !reduced() ? 'smooth' : 'auto'});
    return true;
  };

  let follow = null, lastChange = performance.now(), pending = false;
  // Transcript boxes already placed. A box seen for the first time without a new turn (the page was opened) shows
  // its latest messages once, like a chat, without moving the page; after that only a new turn moves it.
  const framedBoxes = new WeakSet();
  const showLatest = (box, quiet) => {
    if (framedBoxes.has(box)) return;
    box.scrollTop = box.scrollHeight;
    if (quiet) framedBoxes.add(box);  // still drawing: do it again on the next scan
  };
  const stop = () => { follow = null; };
  for (const type of ['wheel', 'touchstart', 'pointerdown']) {
    window.addEventListener(type, stop, {capture: true, passive: true});
  }
  window.addEventListener('keydown', (e) => {
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(e.key)) stop();
  }, true);

  const frame = () => {
    if (!follow) return;
    const now = performance.now();
    if (now - follow.started > MAX || now < follow.busyUntil) { if (now - follow.started > MAX) stop(); return; }
    const m = find(follow.id);
    if (!m) return;  // being re-rendered: next tick
    const {page, box} = areas(m.el);
    const smooth = !follow.moved;  // the first move glides; later small corrections are instant, so nothing jitters
    let moved = false;
    if (box) {
      framedBoxes.add(box);
      const b = box.getBoundingClientRect(), into = m.el.getBoundingClientRect().top - b.top - 8;
      if (Math.abs(into) > 6) moved = move(box, into, smooth);  // can't move: as far as the box scrolls yet
      const top = topLimit(page), bottom = bottomLimit(), bb = box.getBoundingClientRect();
      const delta = (bb.height > bottom - top || bb.top < top) ? bb.top - top : Math.max(0, bb.bottom - bottom);
      if (Math.abs(delta) > 2) moved = move(page, delta, smooth) || moved;
    } else {
      const delta = m.el.getBoundingClientRect().top - topLimit(page);
      if (Math.abs(delta) > 4) moved = move(page, delta, smooth);  // can't move: as far as the page scrolls yet
    }
    if (moved) {
      follow.moved = true;
      follow.busyUntil = now + (smooth && !reduced() ? 700 : 80);  // let a smooth glide finish first
      return;
    }
    // In place (or as far as it can scroll), the run finished and nothing has changed for a while: done.
    if (!running() && now - lastChange > SETTLE) stop();
  };

  const scan = () => {
    pending = false;
    const quiet = performance.now() - lastChange >= QUIET && !running();
    const groups = new Map();
    for (const m of markers()) {
      if (!groups.has(m.group)) groups.set(m.group, []);
      groups.get(m.group).push(m);
    }
    let target = null, changed = false;
    for (const list of groups.values()) {
      const latest = list[list.length - 1];
      const unseen = !seen.has(latest.id);
      const isNew = unseen && (latest.fresh || (quiet && list.some((m) => m.id !== latest.id && seen.has(m.id))));
      for (const m of list) {  // while the page is still drawing, only a fresh turn counts as seen
        if ((quiet || m.fresh) && !seen.has(m.id)) { seen.add(m.id); changed = true; }
      }
      if (isNew && shown(latest.el)) target = latest;
      else if (!(follow && follow.id.startsWith(latest.group + ':')) && shown(latest.el)) {
        const {box} = areas(latest.el);
        if (box) showLatest(box, quiet);
      }
    }
    if (changed) save();
    if (target) follow = {id: target.id, started: performance.now(), busyUntil: 0, moved: false};
    frame();
  };
  const soon = () => { if (!pending) { pending = true; setTimeout(scan, 120); } };
  new MutationObserver(() => { lastChange = performance.now(); soon(); })
    .observe(document.body, {childList: true, subtree: true, characterData: true});
  setInterval(scan, 400);  // quiet-time decisions and framing while an answer is written
  scan();
})();
"""


def page_script() -> str:
    """The scripts inject() adds: the theme watcher, then the smart auto-scroll (separate, so one never stops the other)."""
    return f"{_THEME_WATCH}<script>{_TURN_SCROLL}</script>"


def inject() -> None:
    """Add both looks, each switched on by the theme the browser is showing (<html data-ss-theme>): the prism
    styles in dark mode, the plain light styles in light mode. Both get the resize grip, the "Continue with Google"
    button, the sign-in card, the VaaniSetu hub cards and the ask box's pickers.

    The choice is made in the browser, not from st.context.theme, which can be stale on a session's first run and
    right after a theme change until the next rerun: picking CSS from it left dark styles on a light page.
    Until the watcher has run, the server's guess applies, so the first paint looks as it did before."""
    guess_dark = st.context.theme.type == "dark"
    dark_sel = 'html[data-ss-theme="dark"]' + (", html:not([data-ss-theme])" if guess_dark else "")
    light_sel = 'html[data-ss-theme="light"]' + ("" if guess_dark else ", html:not([data-ss-theme])")
    # With a script inside, st.html renders as an element (0px high, but the page's gap would still push the
    # content down), so its container is hidden; styles inside a hidden container still apply.
    hide_self = ('[data-testid="stElementContainer"]:has(> [data-testid="stHtml"] .ss-theme-watch) '
                 "{ display: none; }")
    st.html(f"<style>\n{hide_self}\n{_DARK_FRAMES}\n{_LIGHT_FRAMES}\n"
            f"{dark_sel} {{\n{_DARK_RULES}\n}}\n{light_sel} {{\n{_LIGHT_RULES}\n}}\n</style>"
            f'<span class="ss-theme-watch" hidden></span>{page_script()}',
            unsafe_allow_javascript=True)


def status_pill(online: bool, version: str, model: str, latency: str) -> None:
    """Live status pill: glowing dot, app version, active model and median answer time (all real)."""
    import html

    # The model and the latency (with the dot before each) are hidden on phones to keep the top bar on one row.
    extra = [html.escape(model)] + ([html.escape(latency)] if latency else [])
    sep = '<span class="sep">•</span>'
    tail = "".join(f'<span class="sp-extra">{sep}{part}</span>' for part in extra)
    st.html(f'<div class="status-pill" role="status" aria-label="System status">'
            f'<span class="status-dot{"" if online else " off"}"></span>'
            f'<strong>SatyaSetu v{html.escape(version)}</strong>{tail}</div>', width="content")
