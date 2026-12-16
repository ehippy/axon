"""Render the iOS home-screen icon from the header logo with librsvg."""
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

LOGO = Path(__file__).resolve().parents[1] / 'server/axon_server/web/logo.svg'


def render(out, size=180):
    # Reverse the header colors and leave room for the iOS corner mask.
    svg = ElementTree.parse(LOGO).getroot()
    background = svg.attrib['color']
    svg.set('color', '#131614')
    svg.set('viewBox', '-10 -10 120 120')
    subprocess.run([
        'rsvg-convert', '--background-color', background,
        '--width', str(size), '--output', out,
    ], input=ElementTree.tostring(svg), check=True)


if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else 'apple-touch-icon.png'
    render(out, int(sys.argv[2]) if len(sys.argv) > 2 else 180)
    print(out)
