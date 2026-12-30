"""Unit tests for the Live Translator's "Custom" source language (ui/voice_engine.py): the user may speak any
language, unknown in advance. Whisper must detect it (no language pinned, no script hint or script rewrite) and the
prompts must tell the model to detect it; the reply language stays a fixed, chosen language.

Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
No network: Whisper and the models are patched.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "ui")]

import voice_engine as ve  # noqa: E402
from test_voice_quiet import recording, speech_like  # noqa: E402


def _raw(text: str) -> dict:
    return {"text": text, "model": "whisper-large-v3",
            "segments": [{"text": text, "avg_logprob": -0.2, "no_speech_prob": 0.0}]}


class CustomSourceLanguage(unittest.TestCase):
    def test_custom_is_a_source_only(self):
        self.assertEqual(ve.SOURCE_LANGUAGES[0], ve.AUTO_LANG)
        self.assertEqual(list(ve.SOURCE_LANGUAGES[1:]), list(ve.LANGUAGES))
        self.assertNotIn(ve.AUTO_LANG, ve.LANGUAGES, "Custom must never be offered as a reply language")
        self.assertIn("Custom", ve.AUTO_LABEL)
        self.assertEqual(ve.source_name(ve.AUTO_LANG), "any language")
        self.assertEqual(ve.source_name("hi"), "Hindi")

    def test_listen_lets_whisper_detect_the_language(self):
        calls = []

        def fake(audio, filename, language, prompt, models=None):
            calls.append((language, prompt))
            return _raw("Vanakkam, eppadi irukkeenga?")  # Tamil in Latin letters: kept as said

        with mock.patch.object(ve, "_transcribe", side_effect=fake), \
                mock.patch.object(ve, "_rewrite_in_script") as rewrite:
            text = ve.listen(recording(speech_like(), -20), ve.AUTO_LANG)
        self.assertEqual(text, "Vanakkam, eppadi irukkeenga?")
        self.assertEqual(calls, [(None, None)], "Custom must not pin a language or a script hint")
        rewrite.assert_not_called()

    def test_fixed_language_is_still_pinned(self):
        calls = []

        def fake(audio, filename, language, prompt, models=None):
            calls.append(language)
            return _raw("नमस्ते, आप कैसे हैं?")

        with mock.patch.object(ve, "_transcribe", side_effect=fake):
            ve.listen(recording(speech_like(), -20), "hi")
        self.assertEqual(calls, ["hi"])

    def test_translation_prompt_detects_the_source(self):
        system = ve.translation_system(ve.AUTO_LANG, "hi")
        self.assertIn("detect it yourself", system)
        self.assertIn("any language", system)
        self.assertIn("Translate it into Hindi", system)
        self.assertIn("Never answer", system)  # still a translation, not an answer
        self.assertNotIn("auto", system.lower().replace("automatic", ""))
        fixed = ve.translation_system("bn", "en")
        self.assertIn("said in Bengali", fixed)
        self.assertNotIn("detect", fixed)

    def test_translate_with_custom_source(self):
        with mock.patch.object(ve, "_spoken_reply", return_value="मैं ठीक हूँ।") as reply:
            out = ve.translate("Estoy bien.", ve.AUTO_LANG, "hi", model=None)
        self.assertEqual(out, "मैं ठीक हूँ।")
        system = reply.call_args.args[0][0].content
        self.assertIn("detect it yourself", system)

    def test_translate_and_answer_with_custom_source(self):
        with mock.patch.object(ve, "talk_reply", return_value=("Paris.", [])) as talk:
            out, docs = ve.translate_answer([], "Quelle est la capitale de la France ?", src=ve.AUTO_LANG,
                                            tgt="en", model=None)
        self.assertEqual((out, docs), ("Paris.", []))
        kwargs = talk.call_args.kwargs
        self.assertIn("Detect the language of the question", kwargs["instructions"])
        self.assertEqual(kwargs["lang"], "en")
        self.assertEqual(kwargs["source_lang"], ve.AUTO_LANG)

    def test_custom_source_searches_in_english(self):
        # A Custom question may be in any language, so the knowledge-base search query is always translated.
        llm = mock.MagicMock()
        llm.invoke.return_value = mock.MagicMock(content="leave policy")
        with mock.patch.object(ve.chat_engine, "search_query", return_value="politique de congés"), \
                mock.patch("src.config.get_llm", return_value=llm):
            self.assertEqual(ve.english_search_query([], "politique de congés", ve.AUTO_LANG), "leave policy")


if __name__ == "__main__":
    unittest.main()
