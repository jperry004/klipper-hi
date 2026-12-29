# Reads hi_data/log_excerpts/cfs_change.txt: the frames stock Klipper sent to
# the CFS box on a real Hi and the box's replies, by part.
import pathlib
import re

LOG = (pathlib.Path(__file__).parents[1] / "hi_data" / "log_excerpts"
       / "cfs_change.txt")


def parts():
    """{part number: [(seconds, 'HOST'|'BOX'|'log', bytes or text)]}."""
    out = {}
    part = None
    for line in LOG.read_text().splitlines():
        m = re.match(r'^# (\d+)\. ', line)
        if m:
            part = int(m.group(1))
            out[part] = []
            continue
        m = re.match(r'^\s*([\d.]+)?\s+(HOST >|BOX  <|log)\s+(.*)$', line)
        if m and part is not None:
            t = float(m.group(1)) if m.group(1) else None
            kind = m.group(2)[:4].strip()
            if kind == 'log':
                out[part].append((t, 'log', m.group(3)))
            else:
                out[part].append((t, kind, bytes.fromhex(m.group(3))))
    return out


def frames(part):
    return [(t, k, f) for t, k, f in parts()[part] if k != 'log']


def requests(part, start=None, end=None):
    """The requests stock sent in a part, in order, optionally between two
    times."""
    return [f for t, k, f in frames(part) if k == 'HOST'
            and (start is None or t >= start) and (end is None or t < end)]
