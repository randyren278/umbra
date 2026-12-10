#!/usr/bin/env python3
"""Check documentation SVG text and adaptive colors in real WebKit."""
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
import test_umbra as base
from server import Server

ASSETS = ROOT / 'assets'
paths = sorted([*(ASSETS / 'docs').glob('*.svg'), *ASSETS.glob('penumbra-*.svg')])
site = Server()
profile = base.new_profile()
gallery = ''.join(path.read_text().replace('<svg ', f'<svg data-file="{path.name}" ', 1) for path in paths)
site.page('/gallery', '<!doctype html><style>svg{position:absolute;left:0;top:0;visibility:hidden}</style>' + gallery)

samples = {
    'README benchmark panel': next((ASSETS / 'docs').glob('competitive-benchmarks-mobile-*.svg')),
    'Accounts rows': ASSETS / 'penumbra-sign-in.svg',
    'Workflow diagram': ASSETS / 'penumbra-the-loop.svg',
}
# Verify both paints even on a host with one system appearance. The untouched
# image also exercises WebKit's real prefers-color-scheme selection.
for scheme, media in [('system', None), ('light', 'not all'), ('dark', 'all')]:
    images = []
    for label, path in samples.items():
        image_url = f'/{scheme}-{path.name}'
        source = path.read_text()
        if media:
            source = source.replace('(prefers-color-scheme: dark)', media, 1)
        site.page(image_url, source, ctype='image/svg+xml')
        images.append(f'<img alt="{label}" src="{image_url}" width="480">')
    site.page('/' + scheme, '<!doctype html>' + ''.join(images))


def call(*args):
    result = base.umbra(*args, '--json', profile=profile, binary=base.UMBRA,
                        env={'UMBRA_UNSEEN': '1', 'UMBRA_UPDATES': 'off'})
    assert result.code == 0, (args[0], result.err)
    return json.loads(result.text)


try:
    call('open', site.url('/gallery'), '--until', f'document.querySelectorAll("svg").length === {len(paths)}')
    value = call('eval', """
        await document.fonts.ready;
        const violations = [];
        const figures = document.querySelectorAll('svg');
        let texts = 0;
        for (const svg of figures) {
            const view = svg.viewBox.baseVal;
            for (const text of svg.querySelectorAll('text')) {
                texts++;
                const bounds = text.getBBox();
                const limit = Number(text.dataset.maxWidth);
                if (text.getComputedTextLength() > limit + 1 ||
                    bounds.x < -.5 || bounds.y < -.5 ||
                    bounds.x + bounds.width > view.width + .5 ||
                    bounds.y + bounds.height > view.height + .5) {
                    violations.push({file: svg.dataset.file, text: text.textContent,
                                     width: text.getComputedTextLength(), limit,
                                     bounds: [bounds.x, bounds.y, bounds.width, bounds.height],
                                     viewBox: [view.width, view.height]});
                }
            }
        }
        return {figures: figures.length, texts, violations};
    """)['value']
    value['schemes'] = {}
    for scheme in ('system', 'light', 'dark'):
        call('open', site.url('/' + scheme))
        value['schemes'][scheme] = call('eval', """
            const pixels = {};
            for (const image of document.images) {
                await image.decode();
                const canvas = document.createElement('canvas');
                canvas.width = image.width;
                canvas.height = image.height;
                const ctx = canvas.getContext('2d');
                ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
                pixels[image.alt] = [...ctx.getImageData(30, 30, 1, 1).data];
            }
            return {pixels, dark:matchMedia("(prefers-color-scheme: dark)").matches};
        """)['value']
finally:
    site.close()
    base.cleanup()

value['cleanup'] = {
    'daemonGone': profile not in base.daemons().values(),
    'profileFilesGone': not any(path.exists() for path in base.profile_files(profile)),
}
print(json.dumps(value, indent=2))
assert not value['violations'], 'SVG text exceeds its column or viewBox'
assert all(value['cleanup'].values()), 'verification profile was not cleaned up'
ground = {'light': [244, 244, 247, 255], 'dark': [13, 13, 16, 255]}
for scheme, result in value['schemes'].items():
    selected = ('dark' if result['dark'] else 'light') if scheme == 'system' else scheme
    assert len(result['pixels']) == len(samples)
    assert all(pixel == ground[selected] for pixel in result['pixels'].values()), f'{scheme} palette did not render'
