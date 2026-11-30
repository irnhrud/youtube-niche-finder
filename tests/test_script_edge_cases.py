"""Requirement-level checks of «Вилучення невимовного вмісту» beyond the named scenarios.

These are not among the spec's ``#### Scenario`` items; they check the requirement
sentence itself ("remove link URLs keeping their text", "remove stage directions in
square brackets") on realistic input. A failure here is a product defect reported in
``.ai-pipeline/add-voice-narration/test-report.md``, not a test to be relaxed.
"""

import unittest

from narrator.script import parse_script


def texts(script):
    return [block.text for block in parse_script(script, 300)]


class UnspokenContentEdgeCases(unittest.TestCase):

    def test_link_url_with_parentheses_is_removed_completely(self):
        """Requirement «Вилучення невимовного вмісту»: URL посилань прибираються, текст лишається.

        Wikipedia-style URLs contain parentheses.
        """
        script = "See [Europa](https://en.wikipedia.org/wiki/Europa_(moon)) for more.\n"
        self.assertEqual(texts(script), ["See Europa for more."])

    def test_reference_link_definition_url_is_not_spoken(self):
        """Requirement «Вилучення невимовного вмісту»: URL посилань не озвучуються.

        A reference-style link definition must not leave its URL in a block.
        """
        script = "See [the docs][ref] for more.\n\n[ref]: https://example.com/docs\n"
        spoken = " ".join(texts(script))
        self.assertNotIn("https://", spoken)
        self.assertNotIn("example.com", spoken)

    def test_stage_direction_with_nested_brackets_is_removed_completely(self):
        """Requirement «Вилучення невимовного вмісту»: режисерські позначки у квадратних дужках прибираються.

        A direction that itself contains brackets must not leak its tail.
        """
        script = "[ON SCREEN: see chart [1] here] Jupiter is big.\n"
        self.assertEqual(texts(script), ["Jupiter is big."])


if __name__ == "__main__":
    unittest.main()
