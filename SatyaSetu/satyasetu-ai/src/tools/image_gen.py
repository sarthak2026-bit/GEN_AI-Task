"""Free text-to-image generation: Hugging Face Inference Providers (FLUX.1), with a free Pollinations.ai backup.

* generate_image  - prompt -> PNG, with FLUX.1-schnell by default and FLUX.1-dev as an option/fallback.
                    When Hugging Face fails (no token, credits used up, rate limit, outage) the image is made
                    by Pollinations.ai's free FLUX endpoint instead (no key needed; IMAGE_BACKUP=off disables).
* enhance_prompt  - turns a short idea into a detailed visual prompt with the project's own Groq/Gemini LLM.

HF_TOKEN (free): https://huggingface.co/settings/tokens. Errors are raised as `ImageGenerationError`
with a `kind` ("auth", "quota", "rate_limit", "unavailable", "bad_prompt", "other") so the UI can explain
what to do next.
"""

from __future__ import annotations

import io
import logging
import random
import time
from dataclasses import dataclass
from urllib.parse import quote
from typing import Dict, List, Optional, Tuple

from src.config import ImageConfigError, get_llm, get_settings, require_hf_token

log = logging.getLogger(__name__)

SCHNELL = "black-forest-labs/FLUX.1-schnell"
DEV = "black-forest-labs/FLUX.1-dev"

IMAGE_MODELS: Dict[str, Dict[str, object]] = {
    SCHNELL: {"label": "FLUX.1 schnell", "note": "Fast, about 5-10 seconds", "steps": 4, "guidance": 0.0},
    DEV: {"label": "FLUX.1 dev", "note": "Higher detail, slower and uses more free credits", "steps": 28,
          "guidance": 3.5},
}

POLLINATIONS = "pollinations/flux"
POLLINATIONS_URL = "https://image.pollinations.ai/prompt/"  # anonymous: rate limited, adds a small logo
POLLINATIONS_KEY_URL = "https://gen.pollinations.ai/image/"  # with POLLINATIONS_API_KEY: no logo
POLLINATIONS_MAX_WAIT = 75.0  # seconds spent waiting out "busy, retry after N s" replies

ASPECT_RATIOS: Dict[str, Tuple[int, int]] = {
    "1:1": (1024, 1024),
    "16:9": (1024, 576),
    "9:16": (576, 1024),
}
ASPECT_LABELS = {"1:1": "Square 1:1", "16:9": "Landscape 16:9", "9:16": "Portrait 9:16"}

MAX_PROMPT_CHARS = 1500

ENHANCE_SYSTEM = (
    "You write prompts for a text-to-image model (FLUX). Rewrite the user's idea as ONE detailed visual prompt "
    "in English, 40 to 80 words: the main subject, setting, composition and camera angle, lighting, colour "
    "palette, mood and art style (photo, illustration, 3D render, watercolour, etc.). Keep every element the "
    "user asked for and do not add text or letters to the image unless they asked for it. If the idea is "
    "written in Hindi or another language, translate it. Reply with the prompt only: no quotes, no preface."
)


class ImageGenerationError(RuntimeError):
    """A failed generation, with a `kind` the UI can turn into advice."""

    def __init__(self, message: str, kind: str = "other"):
        super().__init__(message)
        self.kind = kind


@dataclass
class GeneratedImage:
    png: bytes
    width: int
    height: int
    model: str
    prompt: str
    seconds: float
    used_fallback: bool = False  # another FLUX model on Hugging Face was used
    engine: str = "huggingface"  # "huggingface" or "pollinations"
    backup_reason: str = ""  # why Hugging Face was skipped, when the backup made the image


def model_label(model: str) -> str:
    """A short display name for an image model id."""
    if model == POLLINATIONS:
        return "FLUX via Pollinations (free backup)"
    return str(IMAGE_MODELS.get(model, {}).get("label", model))


def enhance_prompt(user_prompt: str) -> str:
    """Expand a short idea into a detailed visual prompt with the existing LLM (fast model)."""
    idea = (user_prompt or "").strip()
    if not idea:
        raise ValueError("Write a prompt first.")
    from langchain_core.messages import HumanMessage, SystemMessage

    response = get_llm(temperature=0.7, fast=True).invoke(
        [SystemMessage(content=ENHANCE_SYSTEM), HumanMessage(content=idea[:MAX_PROMPT_CHARS])]
    )
    content = getattr(response, "content", response)
    if isinstance(content, list):
        content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    text = str(content or "").strip().strip('"').strip()
    return text[:MAX_PROMPT_CHARS] or idea


def _classify(exc: Exception) -> ImageGenerationError:
    """Turn provider/network errors into a short message plus a `kind`."""
    from huggingface_hub.errors import HfHubHTTPError, InferenceTimeoutError

    status = getattr(getattr(exc, "response", None), "status_code", None)
    detail = str(exc).split("\n")[0][:240]
    if isinstance(exc, InferenceTimeoutError) or status in (503, 504) or "timed out" in detail.lower():
        return ImageGenerationError("The image model is busy or loading. Try again in a minute.", "unavailable")
    if status in (401, 403):
        return ImageGenerationError(
            "Hugging Face rejected the token. Check that HF_TOKEN is correct and has the "
            "'Make calls to Inference Providers' permission.", "auth")
    if status == 402:
        return ImageGenerationError(
            "Your free Hugging Face inference credits for this month are used up. They reset monthly, or "
            "you can add credits on huggingface.co.", "quota")
    if status == 429:
        return ImageGenerationError("Too many image requests right now (rate limit). Wait a minute and try again.",
                                    "rate_limit")
    if status in (400, 422):
        return ImageGenerationError(f"The provider refused this prompt: {detail}", "bad_prompt")
    if status == 404:
        return ImageGenerationError("This model is not available from any free provider right now.", "unavailable")
    if isinstance(exc, HfHubHTTPError):
        return ImageGenerationError(f"Hugging Face error: {detail}", "other")
    return ImageGenerationError(f"{exc.__class__.__name__}: {detail}", "other")


def _call(client, prompt: str, model: str, width: int, height: int, seed: Optional[int]):
    spec = IMAGE_MODELS.get(model, {})
    kwargs = {"model": model, "width": width, "height": height}
    if spec.get("steps"):
        kwargs["num_inference_steps"] = int(spec["steps"])
    if spec.get("guidance"):
        kwargs["guidance_scale"] = float(spec["guidance"])
    if seed is not None:
        kwargs["seed"] = int(seed)
    return client.text_to_image(prompt, **kwargs)


def _generate_hf(prompt: str, token: str, width: int, height: int, order: List[str], seed: Optional[int],
                 timeout: float) -> GeneratedImage:
    """Try each FLUX model on Hugging Face in order."""
    from huggingface_hub import InferenceClient

    client = InferenceClient(provider="auto", api_key=token, timeout=timeout)
    last: Optional[ImageGenerationError] = None
    for i, name in enumerate(order):
        started = time.perf_counter()
        try:
            image = _call(client, prompt, name, width, height, seed)
        except Exception as exc:  # noqa: BLE001 - classified below
            last = _classify(exc)
            log.warning("Image generation with %s failed (%s): %s", name, last.kind, exc)
            if last.kind in ("auth", "quota", "bad_prompt"):
                break  # another model will fail the same way
            continue
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return GeneratedImage(png=buffer.getvalue(), width=image.width, height=image.height, model=name,
                              prompt=prompt, seconds=time.perf_counter() - started, used_fallback=i > 0)
    raise last or ImageGenerationError("Image generation failed.", "other")


def _retry_after(response) -> float:
    try:
        return max(1.0, float(response.headers.get("retry-after", "")))
    except ValueError:
        return 10.0


def _generate_pollinations(prompt: str, width: int, height: int, seed: Optional[int], timeout: float,
                           max_wait: float = POLLINATIONS_MAX_WAIT) -> GeneratedImage:
    """Free FLUX image from Pollinations.ai (no key). Waits out its "busy, retry after N s" replies."""
    import requests
    from PIL import Image

    key = get_settings().pollinations_key
    url = (POLLINATIONS_KEY_URL if key else POLLINATIONS_URL) + quote(prompt, safe="")
    params = {"width": width, "height": height, "model": "flux", "nologo": "true", "private": "true",
              "seed": seed if seed is not None else random.randint(1, 2_147_483_647)}
    headers = {"User-Agent": "SatyaSetu-ImageStudio/1.0"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    started = time.perf_counter()
    deadline = started + max_wait
    while True:
        try:
            response = requests.get(url, params=params, headers=headers, timeout=timeout)
        except requests.Timeout as exc:
            raise ImageGenerationError("The free backup engine (Pollinations.ai) timed out.", "unavailable") from exc
        except requests.RequestException as exc:
            raise ImageGenerationError(
                f"Could not reach the free backup engine (Pollinations.ai): {exc.__class__.__name__}.",
                "unavailable") from exc
        status = response.status_code
        if status == 200 and response.headers.get("content-type", "").startswith("image/"):
            try:
                image = Image.open(io.BytesIO(response.content))
                image.load()
            except Exception as exc:  # noqa: BLE001
                raise ImageGenerationError("The free backup engine returned an unreadable image.", "other") from exc
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            return GeneratedImage(png=buffer.getvalue(), width=image.width, height=image.height, model=POLLINATIONS,
                                  prompt=prompt, seconds=time.perf_counter() - started, engine="pollinations")
        if status in (402, 429, 500, 502, 503, 504):  # free queue is full: it says how long to wait
            wait = min(_retry_after(response), 40.0)
            if time.perf_counter() + wait > deadline:
                raise ImageGenerationError("The free backup engine (Pollinations.ai) is busy right now. "
                                           "Try again in a minute.", "rate_limit")
            log.info("Pollinations busy (HTTP %s); retrying in %.0fs", status, wait)
            time.sleep(wait)
            continue
        if status in (400, 422):
            raise ImageGenerationError("The free backup engine refused this prompt.", "bad_prompt")
        if status in (401, 403) and key:
            raise ImageGenerationError("Pollinations rejected POLLINATIONS_API_KEY. Check the key in .env, or "
                                       "remove it to use the anonymous tier.", "auth")
        raise ImageGenerationError(f"The free backup engine (Pollinations.ai) returned HTTP {status}.", "other")


def generate_image(prompt: str, aspect: str = "1:1", model: Optional[str] = None, *, seed: Optional[int] = None,
                   fallback: bool = True, backup: Optional[bool] = None, timeout: float = 120.0) -> GeneratedImage:
    """Generate one image.

    Hugging Face first (the chosen FLUX model, then the other one). If that fails for any reason except a
    refused prompt, or there is no HF_TOKEN, the free Pollinations.ai backup makes the image instead.
    """
    prompt = (prompt or "").strip()[:MAX_PROMPT_CHARS]
    if not prompt:
        raise ImageGenerationError("Write a prompt first.", "bad_prompt")
    settings = get_settings()
    use_backup = settings.image_backup if backup is None else backup
    width, height = ASPECT_RATIOS.get(aspect, ASPECT_RATIOS["1:1"])
    first = model or settings.image_model or SCHNELL
    order: List[str] = [first] + ([m for m in (SCHNELL, DEV) if m != first] if fallback else [])

    try:
        token = require_hf_token()
    except ImageConfigError as exc:
        hf_error = ImageGenerationError(str(exc), "auth")
        hf_reason = "No Hugging Face token is set."
    else:
        try:
            return _generate_hf(prompt, token, width, height, order, seed, timeout)
        except ImageGenerationError as exc:
            hf_error, hf_reason = exc, str(exc)

    if not use_backup or hf_error.kind == "bad_prompt":
        raise hf_error
    log.info("Hugging Face unavailable (%s); using the Pollinations.ai backup", hf_error.kind)
    try:
        result = _generate_pollinations(prompt, width, height, seed, timeout)
    except ImageGenerationError as exc:
        raise ImageGenerationError(f"{hf_reason} The free backup engine also failed: {exc}", exc.kind) from exc
    result.backup_reason = hf_reason
    return result
