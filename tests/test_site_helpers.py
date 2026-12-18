#!/usr/bin/env python3
"""Tests for the pure helpers in bench/site/server.py: png, fill, document, session_cookie, safe_next."""
import importlib.util
import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bench/site'))
_spec = importlib.util.spec_from_file_location('server', ROOT / 'bench/site/server.py')
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def parse_chunks(data):
    """Split a PNG into (kind, payload, crc) tuples, walking past the signature."""
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError('not a PNG: missing signature')
    pos = len(PNG_SIGNATURE)
    chunks = []
    while pos < len(data):
        (length,) = struct.unpack('>I', data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack('>I', data[pos + 8 + length:pos + 12 + length])
        chunks.append((kind, payload, crc))
        pos += 12 + length
    return chunks


class SiteHelpersTests(unittest.TestCase):
    def test_png_chunks_crc_order_and_filter_bytes(self):
        """A 2x1 RGB PNG carries signature, IHDR, IDAT, IEND with valid CRCs."""
        data = server.png(2, 1, [b'\x00\x00\x00\xff\xff\xff'], 2)
        self.assertTrue(data.startswith(PNG_SIGNATURE))
        chunks = parse_chunks(data)
        self.assertEqual([kind for kind, _, _ in chunks], [b'IHDR', b'IDAT', b'IEND'])
        for kind, payload, crc in chunks:
            self.assertEqual(crc, zlib.crc32(kind + payload), f'bad CRC on {kind!r}')
        self.assertEqual(struct.unpack('>IIBBBBB', chunks[0][1]), (2, 1, 8, 2, 0, 0, 0))
        self.assertEqual(zlib.decompress(chunks[1][1]), b'\x00' + b'\x00\x00\x00\xff\xff\xff')
        self.assertEqual(chunks[2][1], b'')

    def test_fill_replaces_every_key_and_leaves_others(self):
        """fill() substitutes every {{key}} occurrence, str()s values, and leaves unknowns."""
        self.assertEqual(server.fill('{{a}} and {{a}}', a='x'), 'x and x')
        self.assertEqual(server.fill('{{n}}', n=42), '42')
        self.assertEqual(server.fill('{{other}}', a='x'), '{{other}}')
        self.assertEqual(server.fill('{{a}} {a} {{a}', a='x'), 'x {a} {{a}')

    def test_document_escapes_title_and_wraps_body(self):
        """document() escapes the title, appends the site suffix, styles and scripts the body."""
        html = server.document('Ops <b>& "x"', '<p>hi</p>')
        self.assertTrue(html.startswith('<!doctype html>'))
        self.assertIn('<title>Ops &lt;b&gt;&amp; &quot;x&quot; · Northwind Ops</title>', html)
        self.assertIn('<body>', html)
        self.assertNotIn('<script>', html)
        styled = server.document('t', '<p>hi</p>', accent='#123456')
        self.assertIn('<body style="--accent:#123456">', styled)
        scripted = server.document('t', '<p>hi</p>', script='alert(1)')
        self.assertIn('<script>alert(1)</script>', scripted)

    def test_session_cookie_builds_the_set_cookie_header(self):
        """session_cookie() emits name, Path, SameSite, optional HttpOnly and Max-Age last."""
        self.assertEqual(server.session_cookie('sess', 'on'),
                         ('Set-Cookie', 'sess=on; Path=/; SameSite=Lax; HttpOnly'))
        aged = server.session_cookie('sess', 'on', max_age=60)
        self.assertEqual(aged, ('Set-Cookie', 'sess=on; Path=/; SameSite=Lax; HttpOnly; Max-Age=60'))
        self.assertEqual(aged[1].split('; ')[-1], 'Max-Age=60')
        open_cookie = server.session_cookie('sess', 'on', http_only=False)
        self.assertEqual(open_cookie, ('Set-Cookie', 'sess=on; Path=/; SameSite=Lax'))
        self.assertNotIn('HttpOnly', open_cookie[1])
        expired = server.session_cookie('sess', 'on', max_age=0)
        self.assertEqual(expired, ('Set-Cookie', 'sess=on; Path=/; SameSite=Lax; HttpOnly; Max-Age=0'))

    def test_safe_next_allows_only_root_relative_paths(self):
        """safe_next() keeps '/...' targets (but never '//host') and otherwise falls back."""
        self.assertEqual(server.safe_next('/app/home'), '/app/home')
        self.assertEqual(server.safe_next('/x?y=1'), '/x?y=1')
        for bad in ('//evil.example', 'http://evil.example', 'https://evil.example',
                    'evil.example', 'javascript:alert(1)', ''):
            self.assertEqual(server.safe_next(bad), '/app', f'{bad!r} should fall back to /app')
        self.assertEqual(server.safe_next('//evil.example', default='/home'), '/home')
        self.assertEqual(server.safe_next('/app/home', default='/home'), '/app/home')


if __name__ == '__main__':
    unittest.main()