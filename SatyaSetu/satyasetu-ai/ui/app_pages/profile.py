"""Profile: identity, personalization, account security and data."""

from __future__ import annotations

import functools
import io
import json
import zipfile
from datetime import datetime

import streamlit as st

import accounts
import auth_view
import satya_ui as ui
from src.config import MODEL_CATALOG

user = ui.current_user()
prof = ui.profile()
guest = ui.is_guest()
COLORS = ["blue", "green", "violet", "orange", "red", "gray"]
LANGUAGES = ["English", "Hindi", "Hinglish", "Bengali", "Tamil", "Telugu", "Marathi", "Gujarati", "Auto"]
STYLES = ["Concise", "Balanced", "Detailed"]

with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
    if photo := accounts.avatar_path(user["id"]):
        st.image(str(photo), width=88)
    else:
        st.markdown(f"# :{prof.get('avatar_color', 'blue')}-badge[{accounts.initials(user)}]", width="content")
    with st.container(gap=None, width="content"):
        st.markdown(f"### {ui.escape_md(user.get('display_name', ''))}")
        if guest:
            st.caption("Guest Mode · nothing is saved after you leave")
        else:
            idp = user.get("sso_provider")
            how = (f"{idp} sign-in" if idp in ("Google", "Microsoft") else "Single sign-on")                 if user.get("auth") == "oidc" else "SatyaSetu account"
            st.caption(f"@{user['username']} · {user['role'].title()} · {how} · "
                       f"member since {user.get('created', '')[:10]}")

if guest:
    with st.container(border=True, key="guest_profile_note"):
        st.markdown(":material/timer: **You are using SatyaSetu as a guest.** Changes here apply to this browser "
                    "session only. Create a free account to keep your sessions, projects and settings.")
        with st.container(horizontal=True, gap="small"):
            if st.button("Create Free Account", icon=":material/person_add:", type="primary", key="profile_signup"):
                auth_view.leave_guest(create_account=True)
            if st.button("Exit Guest Mode", icon=":material/logout:", key="profile_guest_exit"):
                auth_view.leave_guest()
    account_tab, personal_tab, data_tab = st.tabs(
        [":material/badge: Account", ":material/tune: Personalization", ":material/database: Your data"])
    security_tab = None
else:
    account_tab, personal_tab, security_tab, data_tab = st.tabs(
        [":material/badge: Account", ":material/tune: Personalization", ":material/lock: Security",
         ":material/database: Your data"])

def save_photo(data: bytes) -> None:
    try:
        accounts.save_avatar(user["id"], data)
    except ValueError as exc:
        st.session_state.photo_error = str(exc)
        return
    st.session_state.photo_n = st.session_state.get("photo_n", 0) + 1  # fresh, empty uploader
    st.session_state.pop("photo_camera", None)
    st.toast("Profile photo updated.", icon=":material/check:")


def on_photo_upload() -> None:
    upload = st.session_state.get(f"photo_upload_{st.session_state.get('photo_n', 0)}")
    if upload is not None:
        save_photo(upload.getvalue())


def on_photo_camera() -> None:
    shot = st.session_state.get(f"photo_cam_{st.session_state.get('photo_n', 0)}")
    if shot is not None:
        save_photo(shot.getvalue())


def remove_photo() -> None:
    accounts.remove_avatar(user["id"])
    st.toast("Profile photo removed.", icon=":material/delete:")


with account_tab:
    if guest:
        st.caption(":material/photo_camera: Profile photos need a free account.")
    else:
        st.markdown("**:material/photo_camera: Profile photo**")
        with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
            has_photo = accounts.avatar_path(user["id"]) is not None
            ui.user_avatar(user, width=72)
            with st.container(gap="small"):
                n = st.session_state.get("photo_n", 0)
                st.file_uploader("Upload a photo", type=accounts.AVATAR_TYPES, key=f"photo_upload_{n}",
                                 on_change=on_photo_upload, label_visibility="collapsed",
                                 help=f"PNG, JPG or WebP, up to {accounts.AVATAR_MAX_BYTES // (1024 * 1024)} MB. "
                                      "It is cropped to a circle and shown in the sidebar, members list and chats.")
                with st.container(horizontal=True, gap="small"):
                    use_camera = st.toggle("Use camera", key="photo_camera", help="Take a photo with your webcam.")
                    if has_photo:
                        st.button("Remove photo", icon=":material/delete:", type="tertiary", on_click=remove_photo)
        if use_camera:
            st.camera_input("Take a photo", key=f"photo_cam_{n}", on_change=on_photo_camera,
                            label_visibility="collapsed")
        if error := st.session_state.pop("photo_error", None):
            st.error(error, icon=":material/error:")
        st.caption(":material/lock: Location and other hidden data in the picture are removed when it is saved.")
        st.divider()

with account_tab, st.form("account", border=False):
    name = st.text_input("Full name", value=user.get("display_name", ""), max_chars=60)
    email = "" if guest else st.text_input("Email", value=user.get("email", ""), max_chars=120,
                                           disabled=user.get("auth") == "oidc")
    department = st.text_input("Department / role", value=prof.get("department", ""), max_chars=80,
                               placeholder="e.g. B.Tech CSE, 3rd year")
    color = st.segmented_control("Avatar color", COLORS, default=prof.get("avatar_color", "blue"), required=True,
                                 format_func=lambda c: f":{c}-badge[{accounts.initials(user)}]")
    if st.form_submit_button("Save account", type="primary", icon=":material/save:"):
        ui.update_profile(display_name=(name or "Guest") if guest else (name or user["username"]),
                          email=None if guest or user.get("auth") == "oidc" else email,
                          profile_fields={"department": department.strip()[:80], "avatar_color": color})
        st.toast("Saved for this session." if guest else "Account saved.", icon=":material/check:")
        st.rerun()

with personal_tab, st.form("personal", border=False):
    about = st.text_area(
        "Introduce yourself", value=prof.get("about", ""), max_chars=1000, height=120,
        placeholder="e.g. I'm a final-year B.Tech student preparing for software placements. I prefer Python "
                    "examples and short, step-by-step explanations.",
        help="Shared with the answer writer and the Assistant to tailor depth and examples. Never used as evidence.",
    )
    lang_col, style_col = st.columns(2)
    language = lang_col.selectbox("Answer language", LANGUAGES,
                                  index=LANGUAGES.index(prof.get("language", "English")) if prof.get("language") in LANGUAGES else 0,
                                  help="Auto replies in the language you write in.")
    style = style_col.segmented_control("Answer style", STYLES, default=prof.get("style", "Balanced"), required=True)
    mode_col, model_col = st.columns(2)
    default_mode = mode_col.segmented_control("Default search depth", list(ui.MODES),
                                              default=prof.get("default_mode", "quick"), required=True,
                                              format_func=lambda m: ui.MODES[m][0])
    models = {m["id"]: m for m in MODEL_CATALOG}
    model_ids = list(models)
    default_model = model_col.selectbox(
        "Default model", model_ids,
        index=model_ids.index(prof.get("default_model")) if prof.get("default_model") in model_ids else 0,
        format_func=lambda m: f"{models[m]['label']} · {models[m]['note']}")
    if st.form_submit_button("Save personalization", type="primary", icon=":material/save:"):
        ui.update_profile(profile_fields={"about": about.strip(), "language": language, "style": style,
                                          "default_mode": default_mode, "default_model": default_model})
        for key in ("search_mode", "model_pick"):
            st.session_state.pop(key, None)  # pick up the new defaults on the Ask page
        st.toast("Personalization saved for this session." if guest else
                 "Personalization saved. New answers will follow it.", icon=":material/check:")
        st.rerun()

if not guest:  # guests have no password or recovery code
    with security_tab:
        if user.get("auth") == "oidc":
            st.info("You sign in with single sign-on. Your password and 2-step verification are managed by your "
                    "identity provider.", icon=":material/key:")
        else:
            with st.form("password", border=False, clear_on_submit=True):
                current = st.text_input("Current password", type="password", autocomplete="current-password")
                new = st.text_input("New password", type="password", autocomplete="new-password",
                                    help=f"At least {accounts.MIN_PASSWORD} characters with a letter and a number.")
                confirm = st.text_input("Confirm new password", type="password", autocomplete="new-password")
                if st.form_submit_button("Change password", icon=":material/lock_reset:"):
                    if new != confirm:
                        st.error("The new passwords do not match.", icon=":material/error:")
                    else:
                        try:
                            accounts.change_password(user["id"], current, new,
                                                     keep_token=st.session_state.get("session_token"))
                            st.success("Password changed.", icon=":material/check:")
                        except ValueError as exc:
                            st.error(str(exc), icon=":material/error:")

            st.markdown("**:material/key: Recovery code**")
            st.caption("A backup for when an email code can't reach you: it resets a forgotten password from the "
                       "sign-in screen ('Forgot password?' → 'Use a recovery code'). "
                       + ("You have one saved. Creating a new code makes the old one stop working."
                          if user.get("has_recovery") else "You do not have one yet: create it now and keep it safe."))
            if st.button("Create new recovery code" if user.get("has_recovery") else "Create recovery code",
                         icon=":material/key:"):
                st.session_state.new_recovery_code = accounts.new_recovery_code(user["id"])
                ui.refresh_user()
            if code := st.session_state.pop("new_recovery_code", None):
                st.code(code, language=None)
                st.warning("Save this code now: it is shown only once. Anyone who has it can reset your password.",
                           icon=":material/visibility_off:")
        st.caption(f"Last sign-in: {user.get('last_login', '-').replace('T', ' ')}")
        if st.button("Sign out", icon=":material/logout:"):
            auth_view.sign_out()


def export_zip(lib, owner: dict) -> bytes:
    """Build the data export. Runs when the button is clicked, outside the script run, so it gets the library
    and the user from the page instead of reading st.session_state (a guest's library lives there)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("profile.json", json.dumps(owner, indent=1, default=str))
        for t in lib.list_threads():
            zf.writestr(f"sessions/{t['id']}.json", json.dumps(t, indent=1, default=str))
        for a in lib.list_artifacts():
            zf.writestr(f"artifacts/{a['id']}.md", a.get("content", ""))
        for name, collection in (("projects", lib.projects), ("teammates", lib.teammates),
                                 ("automations", lib.automations)):
            zf.writestr(f"{name}.json", json.dumps(collection.all(), indent=1, default=str))
        zf.writestr("usage.json", json.dumps(lib.usage(), indent=1, default=str))
        if photo_path := accounts.avatar_path(owner["id"]):
            zf.write(photo_path, "avatar.png")
    return buffer.getvalue()


@st.dialog("Delete your account?", icon=":material/warning:")
def confirm_delete_account() -> None:
    st.markdown("Your account, sessions, projects, teammates, automations, artifacts and usage history will be "
                "**permanently deleted**. Indexed documents in the shared knowledge base are kept.")
    typed = st.text_input(f"Type your username **{user['username']}** to confirm")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel", type="tertiary"):
            st.rerun()
        if st.button("Delete account", type="primary", icon=":material/delete_forever:",
                     disabled=typed.strip().lower() != user["username"]):
            try:
                accounts.delete_user(user["id"])
            except ValueError as exc:
                st.error(str(exc), icon=":material/error:")
                return
            auth_view.sign_out()


with data_tab:
    lib = ui.lib()
    sessions, artifacts = len(lib.list_threads()), len(lib.list_artifacts())
    st.markdown(f"{ui.plural(sessions, 'session')} · {ui.plural(artifacts, 'artifact')} · "
                f"{ui.plural(len(lib.projects.all()), 'project')} · {ui.plural(len(lib.teammates.all()), 'teammate')}")
    st.download_button("Download all my data (.zip)", functools.partial(export_zip, lib, dict(user)),
                       file_name=f"satyasetu-{user['username']}-{datetime.now():%Y%m%d}.zip", mime="application/zip",
                       icon=":material/download:", on_click="ignore")
    st.divider()
    if guest:
        st.caption(":material/timer: Guest data is cleared when you choose **Exit Guest Mode** or close this "
                   "session. Download it first if you want a copy.")
    else:
        st.markdown("**Delete account**")
        st.caption("Permanently removes your account and everything you created.")
        if st.button("Delete account...", icon=":material/delete_forever:"):
            confirm_delete_account()
