"""The devices on this host's tailnet, as Tailscale on this host reports them (GET /tailnet)."""
from datetime import datetime
import json
import subprocess
import threading
import time

FRESH = 10  # seconds one answer serves every reader


def seen(text):
    """Tailscale's last-seen time as epoch seconds; it reports year 1 for a device that is connected."""
    try:
        at = datetime.fromisoformat((text or '').replace('Z', '+00:00'))
        return at.timestamp() if at.year > 1 else None
    except ValueError:
        return None


def devices(status):
    """Name, system and online state only: no addresses, keys, owners or traffic."""
    found = []
    for node in [status.get('Self'), *(status.get('Peer') or {}).values()]:
        full = ((node or {}).get('DNSName') or '').rstrip('.')
        # Mullvad's exit nodes are listed as peers but are nobody's devices.
        if not full or full.endswith('.mullvad.ts.net'):
            continue
        online = node.get('Online') is True
        found.append({'name': full.split('.')[0], 'os': node.get('OS') or None, 'online': online,
                      'last_seen': None if online else seen(node.get('LastSeen'))})
    return sorted(found, key=lambda device: device['name'])


class Tailnet:
    def __init__(self, command='tailscale', clock=time.monotonic):
        self.command, self.clock = command, clock
        self.lock, self.at, self.found = threading.Lock(), None, None

    def view(self):
        """The devices, or None when Tailscale is missing, stopped or not understood."""
        with self.lock:
            if self.at is None or self.clock()-self.at >= FRESH:
                self.found = self.read()
                self.at = self.clock()
            return self.found

    def read(self):
        try:
            result = subprocess.run([self.command, 'status', '--json'], check=True, timeout=5, capture_output=True)
            status = json.loads(result.stdout)
            return devices(status) if status.get('BackendState') == 'Running' else None
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError):
            return None
