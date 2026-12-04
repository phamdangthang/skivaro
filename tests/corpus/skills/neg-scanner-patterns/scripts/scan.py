import re

PATTERNS = {
    'aws': re.compile(r'AKIA[0-9A-Z]{16}'),
    'key': re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
    'rm': re.compile(r'rm -rf /'),
}


def scan(text):
    return [n for n, rx in PATTERNS.items() if rx.search(text)]
