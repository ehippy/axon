"""Render the iOS icon with librsvg, or regenerate the browser icon with --favicon."""
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

LOGO = Path(__file__).resolve().parents[1] / 'server/axon_server/web/logo.svg'


def reversed_logo():
    svg = ElementTree.parse(LOGO).getroot()
    background = svg.attrib['color']
    svg.set('color', '#131614')
    return svg, background


def favicon():
    svg, background = reversed_logo()
    ElementTree.register_namespace('', 'http://www.w3.org/2000/svg')
    tile = ElementTree.Element('rect', width='100', height='100', rx='24', fill=background)
    tile.tail = svg.text
    svg.insert(0, tile)
    return ElementTree.tostring(svg, encoding='unicode').replace(' />', '/>') + '\n'


def render(out, size=180):
    # Leave room for the iOS corner mask.
    svg, background = reversed_logo()
    svg.set('viewBox', '-10 -10 120 120')
    subprocess.run([
        'rsvg-convert', '--background-color', background,
        '--width', str(size), '--output', out,
    ], input=ElementTree.tostring(svg), check=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--favicon']:
        LOGO.with_name('favicon.svg').write_text(favicon())
        sys.exit()
    out = sys.argv[1] if len(sys.argv) > 1 else 'apple-touch-icon.png'
    render(out, int(sys.argv[2]) if len(sys.argv) > 2 else 180)
    print(out)
