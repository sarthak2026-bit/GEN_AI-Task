"""The page scripts glass_theme.inject() adds must survive st.html's sanitizer.

st.html runs DOMPurify before executing scripts. DOMPurify drops a whole element, without any error, when its text
contains "<" directly followed by a letter, "/" or "!" (it looks like markup). A comment such as
"// inside <main ...>" once silently removed the smart auto-scroll script this way."""

import re
import unittest

from ui import glass_theme

LOOKS_LIKE_MARKUP = re.compile(r"<[/\w!]")


class PageScriptTests(unittest.TestCase):
    def test_each_script_body_survives_the_sanitizer(self):
        bodies = re.findall(r"<script>(.*?)</script>", glass_theme.page_script(), flags=re.S)
        self.assertEqual(len(bodies), 2, "theme watcher + auto-scroll, each in its own script")
        for body in bodies:
            hit = LOOKS_LIKE_MARKUP.search(body)
            self.assertIsNone(hit, f"'{hit and body[max(0, hit.start() - 30):hit.end() + 30]}' would make "
                                   "DOMPurify drop the script: write it without '<' before a letter, '/' or '!'")

    def test_auto_scroll_is_guarded_and_hidden(self):
        script = glass_theme.page_script()
        self.assertIn("window.__ssTurnScroll", script)  # installs once per page, however often inject() runs
        self.assertIn("prefers-reduced-motion", script)
        self.assertIn("sessionStorage", script)


if __name__ == "__main__":
    unittest.main()
