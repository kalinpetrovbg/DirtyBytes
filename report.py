"""Produce a standalone, paginated report without embedding media."""
import csv
import json
import tempfile
from pathlib import Path


def html_report(csv_path):
    template = (Path(__file__).parent / "web" / "report.html").read_text(encoding="utf-8")
    before, after = template.split("__SCAN_DATA__")
    target = csv_path.with_suffix(".html")
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, encoding="utf-8", delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(before + "[")
            with csv_path.open(encoding="utf-8-sig", newline="") as handle:
                for i, row in enumerate(csv.DictReader(handle, delimiter=";")):
                    if i:
                        out.write(",")
                    out.write(json.dumps(row, ensure_ascii=False).replace("<", "\\u003c"))
            out.write("]" + after)
            out.close()
            temporary.replace(target)
        finally:
            out.close()
            temporary.unlink(missing_ok=True)
    return target
