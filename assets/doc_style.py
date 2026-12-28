"""Penumbra colors and frames for standalone SVG documentation images."""
import re

GROUND, SURFACE, HAIRLINE = "#0d0d10", "#17171d", "#423f4c"
INK, MUTED, FLOW = "#ebe9f3", "#9d99ac", "#9a92d6"

# SVGs are loaded as images on GitHub. Presentation attributes supply the light
# palette and the SVG's own media rule follows the embedding page's color scheme.
PALETTE = {
    GROUND: "#f4f4f7", SURFACE: "#ffffff", HAIRLINE: "#d7d4e1",
    INK: "#141318", MUTED: "#686677", FLOW: "#6258b8",
    "#c2b9e8": "#514586", "#a09ab3": "#71697c",
}

# Recorded benchmark and workflow figures already share this palette vocabulary.
# Preserve the role of each paint while porting the drawings and their data.
LEGACY = {
    "#080b14": GROUND, "#11192b": SURFACE, "#2f3b55": HAIRLINE,
    "#f1f4fc": INK, "#ffffff": INK, "#c2cadd": MUTED,
    "#93b4ff": FLOW, "#b5a1ff": "#c2b9e8", "#87dced": "#a09ab3",
}


def adaptive(source):
    """Apply both palettes to figure colors, preserving text and drawing geometry."""
    overrides = {}

    def replace(match):
        attribute, old = match.groups()
        dark = LEGACY.get(old, old)
        light = PALETTE.get(dark)
        if light is None:
            return match[0]
        overrides[attribute, light] = dark
        return f'{attribute}="{light}"'

    source = re.sub(r'\b(fill|stroke)="(#[0-9a-f]{6})"', replace, source.replace('fill="url(#sky)"', f'fill="{GROUND}"'))
    rules = "\n    ".join(f'[{attribute}="{light}"] {{ {attribute}: {dark}; }}'
                          for (attribute, light), dark in sorted(overrides.items()))
    style = '\n  <style>\n  @media (prefers-color-scheme: dark) {\n    ' + rules + '\n  }\n  </style>'
    return source.replace('</desc>', '</desc>' + style, 1)


def card(width, height):
    return (f'<rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="20" '
            f'fill="{GROUND}" stroke="{HAIRLINE}" stroke-width="2"/>')


def svg(width, height, title, description, body):
    source = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-labelledby="title desc">
  <title id="title">{title}</title>
  <desc id="desc">{description}</desc>
  {body.strip()}
</svg>
'''
    return adaptive('\n'.join(line.rstrip() for line in source.splitlines()) + '\n')
