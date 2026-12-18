"""Prepare the next main patch, updating docs and the dashboard changelog together."""
import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def bump(root, notes):
    version = root/'VERSION'
    old = version.read_text().strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:-dev)?', old):
        raise ValueError('Unexpected VERSION')
    major, minor, patch = map(int, old.split('-')[0].split('.'))
    if patch >= 9:
        minor += 1
        patch = 0
    else:
        patch += 1
    new = f'{major}.{minor}.{patch}'
    if not notes.strip():
        raise ValueError('Add release notes')
    changelog = root/'CHANGELOG.md'
    history = changelog.read_text() if changelog.exists() else '# ServerCore\n'
    title, _, rest = history.partition('\n')
    changelog.write_text(f'{title}\n\n## {new}\n\n{notes.strip()}\n\n'+rest.lstrip())
    for name in ('README.md','README.fa.md','V2.md'):
        file = root/name
        if file.exists():
            file.write_text(file.read_text().replace(old,new,1 if name=="V2.md" else -1))
    version.write_text(new+'\n')
    return new


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('notes', help='User-visible changes for this update')
    print(bump(ROOT,parser.parse_args().notes))
