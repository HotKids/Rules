"""Render a snapshot over private pipes, outside the authenticated publisher."""
import json
from pathlib import Path
import sys

from publish_gist import _render_changes


def main():
    files, template = json.load(sys.stdin)
    changes = _render_changes({'public': False, 'files': files}, template, False, False, None,
                              *map(Path, sys.argv[1:]))
    json.dump(changes, sys.stdout)


if __name__ == '__main__':
    main()
