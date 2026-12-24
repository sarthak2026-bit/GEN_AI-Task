"""Unit tests for soft-speech handling in ui/voice_engine.py (used by voice chat, placement practice and the
Live Translator): quiet speech must reach Whisper, while silence, a muted microphone and boosted noise must not
turn into words.

Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
No network: the recordings are synthetic, Whisper's answers are the ones measured on real clips.
"""

from __future__ import annotations

import io
import sys
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ui")]

import voice_engine as ve  # noqa: E402

RATE = 16000
NOISE_RMS = 18.0  # a typical laptop microphone's noise floor (about -65 dBFS)


def speech_like(seconds: float = 3.0) -> np.ndarray:
    """A voice-like test signal: a 140 Hz voice with harmonics up to 3 kHz, in syllables of ~0.2 s with gaps."""
    t = np.arange(int(RATE * seconds)) / RATE
    voice = sum(np.sin(2 * np.pi * 140 * k * t) / k for k in range(1, 22))
    syllables = np.clip(np.sin(2 * np.pi * 2.5 * t), 0, None) ** 0.5  # ~0.2 s on, ~0.2 s off
    return voice * syllables


def recording(signal: np.ndarray, peak_dbfs: float, seed: int = 0, noise: float = NOISE_RMS) -> bytes:
    """16-bit mono WAV like st.audio_input records: 0.7 s of room noise, the signal at `peak_dbfs`, 0.7 s more."""
    rng = np.random.default_rng(seed)
    pad = np.zeros(int(0.7 * RATE))
    peak = np.abs(signal).max() or 1.0
    x = np.concatenate([pad, signal / peak * 32767 * 10 ** (peak_dbfs / 20), pad])
    x = x + rng.normal(0, 1, len(x)) * noise + 9.0  # noise floor + a small DC offset (cheap mics)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.clip(x, -32768, 32767).astype("<i2").tobytes())
    return out.getvalue()


class SoftSpeechDetection(unittest.TestCase):
    def test_normal_speech_passes_the_loudness_gate(self):
        stats = ve.check_recording(recording(speech_like(), -20))
        self.assertEqual(stats["soft"], 0.0)
        self.assertGreater(stats["voiced"], ve.MIN_SPEECH_SECONDS)

    def test_soft_speech_is_heard_by_the_soft_detector(self):
        # Quiet enough that the old fixed gate rejects it (voiced < 0.25 s), as happened with real soft speech.
        wav = recording(speech_like(), -54)
        stats = ve.audio_stats(wav)
        self.assertLess(stats["voiced"], ve.MIN_SPEECH_SECONDS, "this level must be below the loudness gate")
        checked = ve.check_recording(wav)
        self.assertEqual(checked["soft"], 1.0)
        self.assertGreaterEqual(checked["speech_seconds"], ve.MIN_SPEECH_SECONDS)

    def test_room_noise_alone_is_not_speech(self):
        for seed in range(1, 8):
            with self.subTest(seed=seed), self.assertRaises(ve.VoiceError):
                ve.check_recording(recording(np.zeros(RATE * 3), -90, seed=seed))

    def test_louder_room_noise_alone_is_not_speech(self):
        for seed in range(1, 4):
            with self.subTest(seed=seed), self.assertRaises(ve.VoiceError):
                ve.check_recording(recording(np.zeros(RATE * 3), -90, seed=seed, noise=300.0))

    def test_muted_microphone_is_not_speech(self):
        with self.assertRaises(ve.VoiceError):
            ve.check_recording(recording(speech_like(), -90, noise=0.5))

    def test_too_short_is_rejected(self):
        with self.assertRaises(ve.VoiceError):
            ve.check_recording(recording(speech_like(0.1), -20)[: 44 + int(0.2 * RATE) * 2])

    def test_quiet_audio_is_boosted_and_loud_audio_left_alone(self):
        _, gain = ve.normalize(recording(speech_like(), -40))
        self.assertGreater(gain, 10)
        _, gain = ve.normalize(recording(speech_like(), -3))
        self.assertEqual(gain, 1.0)


def _raw(text: str, logprob: float, no_speech: float = 0.0) -> dict:
    return {"text": text, "model": "whisper-large-v3",
            "segments": [{"text": text, "avg_logprob": logprob, "no_speech_prob": no_speech}]}


class SoftTranscriptGuard(unittest.TestCase):
    """Whisper's answers measured on real clips: soft speech vs boosted noise."""

    def test_real_soft_speech_is_kept(self):
        for text, logprob in (("मुझे कल सुबह दल्ली जाना है, क्या ट्रेन का टिकट अभी मिल जाएगा?", -0.09),
                              ("I need to reach the railway station by 9, which bus should I take?", -0.20),
                              ("Haan bhai, kal subah milte hain", -0.30)):
            with self.subTest(text=text):
                self.assertTrue(ve.soft_transcript_ok(_raw(text, logprob), text))

    def test_boosted_noise_is_dropped(self):
        for text, logprob, no_speech in (("I'm going to go to the next slide.", -1.36, 0.0),
                                         ("I'm going to leave the old description by the end of the video.", -1.09, 0.0),
                                         ("प्रश्न प्रश्न प्रश्न", -0.56, 0.34),
                                         ("यह जो पैसे पांग दिशा है, यह जो पैसे पांग दिशा है।", -0.19, 0.16),
                                         ("Something quiet", -0.2, 0.8)):
            with self.subTest(text=text):
                self.assertFalse(ve.soft_transcript_ok(_raw(text, logprob, no_speech), text))

    def test_repetition(self):
        self.assertTrue(ve._repetitive("प्रश्न प्रश्न प्रश्न"))
        self.assertTrue(ve._repetitive("yeh jo paise, yeh jo paise"))
        self.assertFalse(ve._repetitive("haan haan theek hai, kal milte hain"))
        self.assertFalse(ve._repetitive("hello"))

    def test_thank_you_from_silence_is_still_dropped(self):
        self.assertEqual(ve.clean_transcript("Thank you.", {"voiced": 0.0, "speech_seconds": 0.1}), "")
        self.assertEqual(ve.clean_transcript("Thank you.", {"voiced": 0.0, "speech_seconds": 1.2}), "Thank you.")


if __name__ == "__main__":
    unittest.main()
