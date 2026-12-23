"""Write results/table.md into README.md between the results markers; --check fails if they differ."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
readme = (ROOT / "README.md").read_text()
table = (ROOT / "results" / "table.md").read_text()
a, b = "<!-- results:start -->\n", "<!-- results:end -->"
head, rest = readme.split(a)
_, tail = rest.split(b)
new = head + a + table + b + tail
if "--check" in sys.argv:
    if new != readme:
        sys.exit("README table differs from results/table.md")
else:
    (ROOT / "README.md").write_text(new)
