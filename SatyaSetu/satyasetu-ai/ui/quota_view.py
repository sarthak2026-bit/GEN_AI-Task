"""Quota governor UI: the session-only "Use my own free API key" (BYOK) panel, the polite quota notice and the
admin-only Daily Pool Status card. The governor itself is src/quota_governor.py.

BYOK keys live in `st.session_state` only (`satya_ui.BYOK_STATE`): never written to disk, the database, a log or
the URL, and gone when the browser session ends. They are shown back only masked (provider + last 4 characters).
"""

from __future__ import annotations

from typing import Any, Optional

import streamlit as st

import satya_ui as ui
from src import quota_governor as qg
from src.config import BYOK_PROVIDERS, byok_key_problem

PROVIDER_LABELS = {"groq": "Groq", "gemini": "Google Gemini"}
SIGNUP = {"groq": "https://console.groq.com/keys", "gemini": "https://aistudio.google.com/apikey"}
MODE_BADGE = {qg.GREEN: ("green", ":material/check_circle:"), qg.AMBER: ("orange", ":material/eco:"),
              qg.RED: ("red", ":material/shield:")}


def _masked(key: str) -> str:
    return f"••••{key[-4:]}" if len(key) > 8 else "••••"


def _save_key(provider_key: str, input_key: str) -> None:
    provider = st.session_state.get(provider_key) or "groq"
    value = str(st.session_state.get(input_key) or "").strip()
    st.session_state[input_key] = ""  # the field never keeps the key after it is saved
    problem = byok_key_problem(provider, value)
    if problem:
        st.session_state["byok_problem"] = problem
        return
    keys = dict(st.session_state.get(ui.BYOK_STATE) or {})
    keys[provider] = value
    st.session_state[ui.BYOK_STATE] = keys
    st.session_state.pop("byok_problem", None)
    st.toast(f"Your {PROVIDER_LABELS.get(provider, provider)} key is on for this session.",
             icon=":material/check_circle:")


def clear_keys() -> None:
    st.session_state.pop(ui.BYOK_STATE, None)
    st.session_state.pop("byok_problem", None)
    st.toast("Your key is cleared. Questions use the shared free models again.", icon=":material/delete:")


def byok_panel(key: str, *, expanded: bool = False) -> None:
    """A collapsed box where a user can paste their own free Groq or Gemini key for this browser session only."""
    keys = ui.byok_keys() or {}
    label = "Using your own free API key" if keys else "Use my own free API key"
    problem = st.session_state.pop("byok_problem", None)
    # No key on the expander: a changed `expanded` (a key is on, or a hint to show) then opens it after a rerun.
    with st.container(key=f"{key}_byok"), st.expander(label, icon=":material/key:",
                                                       expanded=expanded or bool(keys) or bool(problem)):
        st.caption("Paste your own free key to keep going without touching the shared quota. It is kept in this "
                   "browser session only: never saved, logged or sent anywhere except the provider, and gone when "
                   "you close the tab.")
        if keys:
            with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                for provider, value in keys.items():
                    st.badge(f"{PROVIDER_LABELS[provider]} {_masked(value)}", icon=":material/vpn_key:",
                             color="green")
            st.button("Clear my key", icon=":material/delete:", key=f"{key}_byok_clear", on_click=clear_keys)
        provider_key, input_key = f"{key}_byok_provider", f"{key}_byok_value"
        st.segmented_control("Provider", BYOK_PROVIDERS, default="groq", required=True, key=provider_key,
                             format_func=PROVIDER_LABELS.get)
        provider = st.session_state.get(provider_key) or "groq"
        st.text_input(f"{PROVIDER_LABELS[provider]} API key", type="password", key=input_key,
                      placeholder="gsk_..." if provider == "groq" else "AIza...", autocomplete="off",
                      help=f"Free at {SIGNUP[provider]}")
        st.button("Use for this session", icon=":material/check:", type="primary", key=f"{key}_byok_save",
                  on_click=_save_key, args=(provider_key, input_key))
        if problem:
            st.warning(problem, icon=":material/key_off:")


def quota_notice(decision: Any = None, *, key: str) -> None:
    """The polite notice for a refused request (or the RED reserve), with the reset time and the BYOK panel."""
    status = ui.pool_status()
    message = getattr(decision, "message", "") or (
        "Today's shared free AI quota is almost used up, so the rest is held in reserve. Saved (cached) answers "
        f"still work. The quota resets at {qg.reset_text()}. You can also add your own free API key to keep "
        "going now.")
    title = "Free quota held in reserve" if status.mode == qg.RED else "Today's free allowance is used"
    with st.container(key=f"{key}_quota_notice"):
        st.warning(message, icon=":material/hourglass_top:", title=title)
        byok_panel(key)


def reserve_banner(key: str) -> bool:
    """On a page that asks the AI: the RED notice up front for anyone who would be refused. True when shown."""
    if ui.unlimited() or ui.byok_keys():
        return False
    status = ui.pool_status()
    if status.mode != qg.RED:
        return False
    daily, _ = qg.allowance(ui.quota_role(), qg.RED)
    if daily:
        return False
    quota_notice(key=key)
    return True


def pool_meter() -> None:
    """Admin only: today's shared free pool (mode, % used, requests, heavy jobs, cache hits saved, active users)."""
    if not ui.unlimited():
        return
    qg.flush()
    status = ui.pool_status(fresh=True)
    b = qg.budget()
    color, icon = MODE_BADGE[status.mode]
    with st.container(border=True, key="pool_meter"):
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            st.markdown("**:material/water_drop: Daily Pool Status**", width="content")
            st.badge(status.label + (" · pinned" if status.forced else ""), icon=icon, color=color,
                     help="GREEN below {:.0f}% · AMBER {:.0f}-{:.0f}% · RED (reserve) from {:.0f}%".format(
                         b.amber_at, b.amber_at, b.red_at, b.red_at))
        if not status.enabled:
            st.caption("The governor is off (QUOTA_DAILY_REQUESTS = 0): no daily allowances apply.")
        st.progress(min(status.used_pct, 100.0) / 100.0, text=f"{status.used_pct:.0f}% of today's free pool used")
        stats = [
            f"**{status.requests:,}** requests" + (f" of {b.requests:,}" if b.enabled else ""),
            f"**{status.heavy:,}** heavy jobs",
            f"**{status.cache_hits:,}** cache hits saved",
            f"**{status.active_users:,}** active " + ("user" if status.active_users == 1 else "users"),
            f"**~{status.tokens:,}** tokens" + (f" of {b.tokens:,}" if b.tokens else ""),
        ]
        with st.container(horizontal=True, gap="medium", key="pool_stats"):
            for item in stats:
                st.markdown(item, width="content")
        st.caption(f":material/schedule: Resets at {qg.reset_text()} · "
                   f"{'Shared through Redis' if _redis_backend() else 'This server only (no Redis)'}")


def _redis_backend() -> bool:
    from src.cache import redis_layer

    return redis_layer.backend() == "redis"


def handle_refusal(exc: Exception, *, key: str) -> bool:
    """Show a QuotaLimited refusal as the notice with the BYOK panel. False for any other exception."""
    if isinstance(exc, ui.QuotaLimited):
        quota_notice(exc.decision, key=key)
        return True
    return False


def conserve_caption() -> Optional[str]:
    """A one-line note while the pool is in AMBER (shown to non-admins without their own key)."""
    if ui.unlimited() or ui.byok_keys():
        return None
    if ui.pool_status().mode == qg.AMBER:
        return ":material/eco: Saving the shared free quota: answers use lighter models for now."
    return None
