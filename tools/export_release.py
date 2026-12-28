#!/usr/bin/env python3
# Write the public release tree for one commit, then scan it for private
# details. Fails (exit 1) on any hit, and then leaves nothing behind.
#
#   python3 tools/export_release.py REF FOLDER --words WORDS.txt
#
# REF is a commit, branch or tag of this repo. FOLDER must not exist yet.
# WORDS.txt holds private words, one per line. It never goes in any repo.
#
# What goes in (docs/PUBLIC_RELEASE.md, section 3): klipper/, config/,
# install/ (without its README.md), LICENSE and HARDWARE.md, all from REF.
# Then every file in release/ at REF is copied over it at the same path:
# release/README.md becomes README.md, release/config/options.cfg replaces
# config/options.cfg, and so on.
#
#   python3 tools/export_release.py --scan FOLDER --words WORDS.txt
#
# only scans a folder.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import argparse
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IN_GIT = ['klipper', 'config', 'install', 'LICENSE', 'HARDWARE.md']
LEAVE_OUT = ['install/README.md']
# Never in the release, wherever they are
BAD_NAMES = re.compile(r'(\.so|\.o|\.pyc|\.log|\.gcode|\.3mf|\.tar\.gz|'
                       r'\.zip|\.bak)$|backup|__pycache__|(^|/)private(/|$)',
                       re.I)

RULES = [
    ('IP address', re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])'),
     lambda m, line: m.group(0) in ('127.0.0.1', '0.0.0.0')),
    ('MAC address', re.compile(
        r'(?<![\w:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![\w:-])'),
     None),
    ('e-mail address', re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+'),
     lambda m, line: 'copyright' in line.lower() or '(c)' in line.lower()),
    ('Mac user folder', re.compile(r'/Users/'), None),
    ('Windows path', re.compile(r'\b[A-Za-z]:\\\\?[A-Za-z]'), None),
    ('Linux home folder', re.compile(r'/home/(?!user\b)\w+'), None),
    ('the word "owner"', re.compile(r'\bowners?\b', re.I), None),
    # Serial numbers: long runs of capitals and digits with both in them
    ('serial-like number', re.compile(
        r'\b(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{12,}\b'),
     # Part numbers of Klipper's own thermistor list
     lambda m, line: line.startswith('[thermistor ')),
    ('password', re.compile(r'passw(or)?d\s*[:=]\s*\S', re.I), None),
]


def word_rules(path):
    rules = []
    with open(path, encoding='utf-8') as f:
        for word in f.read().splitlines():
            word = word.strip()
            if not word or word.startswith('#'):
                continue
            pat = re.escape(word)
            if word[0].isalnum():
                pat = r'(?<![A-Za-z0-9])' + pat
            if word[-1].isalnum():
                pat += r'(?![A-Za-z0-9])'
            # The word itself is never printed: only its line number in the
            # list, so a scan's output can be shared
            rules.append(('private word %d' % (len(rules) + 1,),
                          re.compile(pat, re.I), None))
    return rules


def scan(folder, rules):
    """[(file, line number, rule, text)] for every hit."""
    hits = []
    for top, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d != '.git')
        for name in sorted(names):
            path = os.path.join(top, name)
            rel = os.path.relpath(path, folder).replace(os.sep, '/')
            if BAD_NAMES.search(rel):
                hits.append((rel, 0, 'file that must not be released', ''))
                continue
            if os.path.islink(path):
                hits.append((rel, 0, 'link', ''))
                continue
            with open(path, 'rb') as f:
                data = f.read()
            try:
                text = data.decode('utf-8')
            except UnicodeDecodeError:
                hits.append((rel, 0, 'not a text file', ''))
                continue
            # The file names count too
            lines = [rel] + text.splitlines()
            for number, line in enumerate(lines):
                for what, pattern, allowed in rules:
                    for m in pattern.finditer(line):
                        if allowed and allowed(m, line):
                            continue
                        hits.append((rel, number, what,
                                     '' if what.startswith('private word')
                                     else line.strip()[:120]))
    return hits


def export(ref, folder):
    names = [n for n in IN_GIT]
    data = subprocess.check_output(
        ['git', '-C', REPO, 'archive', '--format=tar', ref] + names)
    os.makedirs(folder)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(folder)
    for name in LEAVE_OUT:
        path = os.path.join(folder, name)
        if os.path.exists(path):
            os.unlink(path)
    listed = subprocess.check_output(
        ['git', '-C', REPO, 'ls-tree', '-r', '--name-only', ref, 'release'])
    if not listed.strip():
        raise SystemExit("%s has no release/ folder" % (ref,))
    data = subprocess.check_output(
        ['git', '-C', REPO, 'archive', '--format=tar', ref, 'release'])
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            rel = member.name[len('release/'):]
            dest = os.path.join(folder, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with tar.extractfile(member) as src, open(dest, 'wb') as out:
                shutil.copyfileobj(src, out)
            os.chmod(dest, member.mode & 0o777)


def main(argv):
    ap = argparse.ArgumentParser(
        description="Write and scan the public release tree.")
    ap.add_argument('ref', nargs='?')
    ap.add_argument('folder')
    ap.add_argument('--words', required=True,
                    help="file of private words, one per line")
    ap.add_argument('--scan', action='store_true',
                    help="only scan FOLDER")
    args = ap.parse_args(argv)
    if args.scan == bool(args.ref):
        ap.error("give REF and FOLDER, or --scan FOLDER")
    rules = RULES + word_rules(args.words)
    if not args.scan:
        if os.path.exists(args.folder):
            ap.error("%s exists already" % (args.folder,))
        export(args.ref, args.folder)
    hits = scan(args.folder, rules)
    for rel, number, what, text in hits:
        print("%s:%d: %s%s" % (rel, number, what,
                               ": " + text if text else ""))
    files = sum(len(n) for t, d, n in os.walk(args.folder)
                if '.git' not in os.path.relpath(t, args.folder).split(os.sep))
    if hits:
        print("FAILED: %d hits in %d files." % (len(hits), files))
        if not args.scan:
            shutil.rmtree(args.folder)
            print("Removed %s." % (args.folder,))
        return 1
    print("Scan clean: %d files in %s." % (files, args.folder))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
