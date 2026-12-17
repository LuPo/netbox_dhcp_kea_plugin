"""Print a version's section of CHANGELOG.md, without its heading, as release notes.

Usage: python3 .github/scripts/release-notes.py 1.0.1
Exits 1 when the changelog has no section for the version.
"""

import re
import sys
from pathlib import Path

version = sys.argv[1]
changelog = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
text = changelog.read_text()

# A section starts at "## <version> (<date>)" and runs to the next "## "
match = re.search(rf"^## {re.escape(version)} \(.*?\)\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
if match is None or not match.group(1).strip():
    sys.exit(f"CHANGELOG.md has no section for {version}")
print(match.group(1).strip())
