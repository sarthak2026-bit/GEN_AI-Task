"""Image Studio: free text-to-image with FLUX.1 on Hugging Face, with a free Pollinations.ai backup."""

from __future__ import annotations

from typing import Any, Dict, List

import streamlit as st

import satya_ui as ui
from src.config import get_settings
from src.tools import image_gen as ig

st.set_page_config(layout="centered")

ADVICE = {
    "auth": ":material/key:",
    "quota": ":material/credit_card_off:",
    "rate_limit": ":material/hourglass_top:",
    "unavailable": ":material/cloud_off:",
    "bad_prompt": ":material/edit_off:",
    "other": ":material/error:",
}
EXAMPLES = [
    "A tea stall on a rainy Mumbai street at dusk",
    "A futuristic Indian railway station in 2050",
    "Madhubani-style painting of a peacock",
    "Minimal logo of a bridge made of light",
]

st.session_state.setdefault("image_history", [])
history: List[Dict[str, Any]] = st.session_state.image_history
token_ready = bool(get_settings().hf_token)
backup_ready = get_settings().image_backup
can_generate = token_ready or backup_ready

st.title(":material/image: Image Studio", anchor=False)
st.caption("Make visuals for your projects, slides and posters: turn a description into an image with FLUX.1, free "
           "through Hugging Face"
           + (", with a free backup engine when Hugging Face is busy or out of credits" if backup_ready else "")
           + ". Short ideas work too: turn on **Enhance prompt with AI** and the assistant writes a detailed "
             "prompt for you.")

if not token_ready:
    with st.container(border=True):
        st.markdown("**:material/key: Connect a free Hugging Face token**" if backup_ready
                    else "**:material/key: Connect a free Hugging Face token to start**")
        if backup_ready:
            st.caption("Until then, images are made by the free backup engine (FLUX via Pollinations.ai).")
        st.markdown(
            "1. Sign in at [huggingface.co](https://huggingface.co/join) (free).\n"
            "2. Open [Access tokens](https://huggingface.co/settings/tokens) and create a **Fine-grained** token "
            "with **Make calls to Inference Providers** enabled.\n"
            "3. Add `HF_TOKEN=hf_...` to the `.env` file in `satyasetu-ai/`, then restart the app."
        )
        st.caption("The free tier includes monthly inference credits; FLUX.1 schnell uses very little per image.")


def use_example(text: str) -> None:
    st.session_state.img_prompt = text


prompt = st.text_area("Describe the image", key="img_prompt", height=110, max_chars=ig.MAX_PROMPT_CHARS,
                      placeholder="e.g. A cozy library inside a banyan tree, warm evening light")
with st.container(horizontal=True, gap="small"):
    for example in EXAMPLES:
        st.button(example, key=f"img_ex_{example}", type="tertiary", icon=":material/lightbulb:",
                  on_click=use_example, args=(example,))

with st.container(horizontal=True, vertical_alignment="bottom"):
    aspect = st.segmented_control("Aspect ratio", list(ig.ASPECT_RATIOS), required=True, default="1:1",
                                  key="img_aspect", format_func=ig.ASPECT_LABELS.get)
    default_model = get_settings().image_model if get_settings().image_model in ig.IMAGE_MODELS else ig.SCHNELL
    model = st.selectbox("Model", list(ig.IMAGE_MODELS), key="img_model", index=list(ig.IMAGE_MODELS).index(default_model),
                         format_func=lambda m: str(ig.IMAGE_MODELS[m]["label"]), icon=":material/neurology:",
                         help="  \n".join(f"**{v['label']}**: {v['note']}" for v in ig.IMAGE_MODELS.values()))
enhance = st.checkbox("Enhance prompt with AI", value=True, key="img_enhance",
                      help="Uses SatyaSetu's language model to expand your idea with subject, lighting, "
                           "composition and style before generating.", disabled=not ui.llm_ready())

go = st.button("Generate image", icon=":material/auto_awesome:", type="primary", width="stretch",
               disabled=not can_generate or not (prompt or "").strip())

if go:
    final_prompt = prompt.strip()
    if enhance and ui.llm_ready():
        with st.spinner("Enhancing your prompt..."):
            try:
                final_prompt = ig.enhance_prompt(final_prompt)
            except Exception as exc:
                st.warning(f"Could not enhance the prompt ({exc.__class__.__name__}); using it as written.",
                           icon=":material/edit_note:")
    width, height = ig.ASPECT_RATIOS[aspect]
    engine_label = ig.model_label(model) if token_ready else ig.model_label(ig.POLLINATIONS)
    with st.spinner(f"Generating a {width}x{height} image with {engine_label}... "
                    "(if Hugging Face is busy, the free backup can take up to a minute)"):
        try:
            result = ig.generate_image(final_prompt, aspect=aspect, model=model)
        except ig.ImageGenerationError as exc:
            st.error(str(exc), icon=ADVICE.get(exc.kind, ":material/error:"), title="Image not generated")
            if exc.kind == "unavailable":
                st.caption("Free providers sometimes queue requests. Trying FLUX.1 schnell usually helps.")
            st.stop()
    if result.engine == "pollinations" and token_ready:
        st.toast(f"Hugging Face could not make this image ({result.backup_reason.split('.')[0].lower()}), "
                 "so the free backup engine was used.", icon=":material/swap_horiz:")
    elif result.used_fallback:
        st.toast(f"{ig.model_label(model)} was unavailable, so {ig.model_label(result.model)} was used.",
                 icon=":material/swap_horiz:")
    ui.log_usage("image", mode=aspect, model=result.model, latency_ms=int(result.seconds * 1000), usage={})
    history.insert(0, {"id": ui.new_id(), "png": result.png, "idea": prompt.strip(), "prompt": result.prompt,
                       "model": result.model, "size": f"{result.width}x{result.height}",
                       "seconds": result.seconds, "enhanced": result.prompt != prompt.strip()})
    del history[12:]  # keep the session light: last 12 images

if history:
    latest = history[0]
    st.divider()
    st.image(latest["png"], caption=latest["idea"][:160], width="stretch")
    with st.container(horizontal=True, vertical_alignment="center"):
        st.download_button("Download PNG", latest["png"], file_name=f"satyasetu-image-{latest['id'][:8]}.png",
                           mime="image/png", icon=":material/download:", type="primary", on_click="ignore")
        st.caption(f":material/neurology: {ig.model_label(latest['model'])} "
                   f"· {latest['size']} · {latest['seconds']:.1f}s")
    if latest["model"] == ig.POLLINATIONS and not get_settings().pollinations_key:
        st.caption(":material/info: Images from the anonymous free backup carry a small Pollinations logo. Add a "
                   "free `POLLINATIONS_API_KEY` from [enter.pollinations.ai](https://enter.pollinations.ai) to "
                   "`.env` to remove it.")
    if latest["enhanced"]:
        with st.expander("Prompt used", icon=":material/auto_fix_high:"):
            st.write(latest["prompt"])

    if len(history) > 1:
        st.subheader("This session", anchor=False)
        cols = st.columns(3)
        for i, item in enumerate(history[1:]):
            with cols[i % 3]:
                st.image(item["png"], caption=item["idea"][:60], width="stretch")
                st.download_button("PNG", item["png"], file_name=f"satyasetu-image-{item['id'][:8]}.png",
                                   mime="image/png", icon=":material/download:", type="tertiary",
                                   on_click="ignore", key=f"dl_{item['id']}")
