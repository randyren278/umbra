"""Exact-output tests for assets/doc_style.py's adaptive(), card() and svg()."""
import importlib.util
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    'doc_style', Path(__file__).resolve().parent.parent / 'assets/doc_style.py')
doc_style = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(doc_style)


class DocStyleTests(unittest.TestCase):
    def test_adaptive_maps_ground_fill_to_light(self):
        source = '<svg><desc>d</desc><rect fill="#0d0d10"/></svg>'
        expected = ('<svg><desc>d</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    [fill="#f4f4f7"] { fill: #0d0d10; }\n'
                    '  }\n'
                    '  </style><rect fill="#f4f4f7"/></svg>')
        self.assertEqual(expected, doc_style.adaptive(source))

    def test_adaptive_maps_ground_stroke_to_light(self):
        source = '<svg><desc>d</desc><rect stroke="#0d0d10"/></svg>'
        expected = ('<svg><desc>d</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    [stroke="#f4f4f7"] { stroke: #0d0d10; }\n'
                    '  }\n'
                    '  </style><rect stroke="#f4f4f7"/></svg>')
        self.assertEqual(expected, doc_style.adaptive(source))

    def test_adaptive_maps_legacy_color_through_ground(self):
        source = '<svg><desc>d</desc><rect fill="#080b14"/></svg>'
        expected = ('<svg><desc>d</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    [fill="#f4f4f7"] { fill: #0d0d10; }\n'
                    '  }\n'
                    '  </style><rect fill="#f4f4f7"/></svg>')
        self.assertEqual(expected, doc_style.adaptive(source))

    def test_adaptive_leaves_unknown_color_untouched(self):
        source = '<svg><desc>d</desc><rect fill="#abcdef"/></svg>'
        expected = ('<svg><desc>d</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    \n'
                    '  }\n'
                    '  </style><rect fill="#abcdef"/></svg>')
        self.assertEqual(expected, doc_style.adaptive(source))

    def test_adaptive_resolves_sky_gradient_then_light(self):
        source = '<svg><desc>d</desc><rect fill="url(#sky)"/></svg>'
        expected = ('<svg><desc>d</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    [fill="#f4f4f7"] { fill: #0d0d10; }\n'
                    '  }\n'
                    '  </style><rect fill="#f4f4f7"/></svg>')
        self.assertEqual(expected, doc_style.adaptive(source))

    def test_adaptive_preserves_other_attributes_and_text(self):
        source = ('<svg><desc>d</desc>'
                  '<text x="#0d0d10">#0d0d10</text>'
                  '<rect fill="#0d0d10"/></svg>')
        expected = ('<svg><desc>d</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    [fill="#f4f4f7"] { fill: #0d0d10; }\n'
                    '  }\n'
                    '  </style><text x="#0d0d10">#0d0d10</text>'
                    '<rect fill="#f4f4f7"/></svg>')
        self.assertEqual(expected, doc_style.adaptive(source))

    def test_adaptive_sorts_rules_and_dedupes_pairs(self):
        source = ('<svg><desc>d</desc>'
                  '<rect fill="#0d0d10" stroke="#423f4c"/>'
                  '<rect fill="#17171d"/>'
                  '<rect fill="#0d0d10"/></svg>')
        expected = ('<svg><desc>d</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    [fill="#f4f4f7"] { fill: #0d0d10; }\n'
                    '    [fill="#ffffff"] { fill: #17171d; }\n'
                    '    [stroke="#d7d4e1"] { stroke: #423f4c; }\n'
                    '  }\n'
                    '  </style><rect fill="#f4f4f7" stroke="#d7d4e1"/>'
                    '<rect fill="#ffffff"/><rect fill="#f4f4f7"/></svg>')
        self.assertEqual(expected, doc_style.adaptive(source))

    def test_adaptive_inserts_style_once_after_first_desc(self):
        source = ('<svg><desc id="a">one</desc><desc>two</desc>'
                  '<rect fill="#0d0d10"/></svg>')
        expected = ('<svg><desc id="a">one</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    [fill="#f4f4f7"] { fill: #0d0d10; }\n'
                    '  }\n'
                    '  </style><desc>two</desc><rect fill="#f4f4f7"/></svg>')
        self.assertEqual(expected, doc_style.adaptive(source))

    def test_card_exact_rect_string(self):
        expected = ('<rect x="1" y="1" width="398" height="298" rx="20" '
                    'fill="#0d0d10" stroke="#423f4c" stroke-width="2"/>')
        self.assertEqual(expected, doc_style.card(400, 300))

    def test_svg_header_title_desc_and_closing(self):
        expected = ('<svg xmlns="http://www.w3.org/2000/svg" '
                    'viewBox="0 0 400 300" width="400" height="300" '
                    'role="img" aria-labelledby="title desc">\n'
                    '  <title id="title">Chart</title>\n'
                    '  <desc id="desc">A chart.</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    \n'
                    '  }\n'
                    '  </style>\n'
                    '  <rect/>\n'
                    '</svg>\n')
        self.assertEqual(expected, doc_style.svg(400, 300, 'Chart', 'A chart.', '<rect/>'))

    def test_svg_strips_trailing_spaces_on_body_lines(self):
        expected = ('<svg xmlns="http://www.w3.org/2000/svg" '
                    'viewBox="0 0 400 300" width="400" height="300" '
                    'role="img" aria-labelledby="title desc">\n'
                    '  <title id="title">Chart</title>\n'
                    '  <desc id="desc">A chart.</desc>\n'
                    '  <style>\n'
                    '  @media (prefers-color-scheme: dark) {\n'
                    '    \n'
                    '  }\n'
                    '  </style>\n'
                    '  <rect/>\n'
                    '<line/>\n'
                    '</svg>\n')
        self.assertEqual(expected, doc_style.svg(400, 300, 'Chart', 'A chart.',
                                                '<rect/>   \n<line/>'))

    def test_svg_passes_the_body_through_adaptive(self):
        out = doc_style.svg(400, 300, 'Chart', 'A chart.', doc_style.card(400, 300))
        self.assertIn('fill="#f4f4f7" stroke="#d7d4e1"', out)  # card's GROUND and HAIRLINE, as light paints
        self.assertIn('    [fill="#f4f4f7"] { fill: #0d0d10; }\n    [stroke="#d7d4e1"] { stroke: #423f4c; }\n', out)
        self.assertEqual(out.count('<style>'), 1)

if __name__ == '__main__':
    unittest.main()