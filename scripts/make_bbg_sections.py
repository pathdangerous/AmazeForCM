"""Prints the Bloomberg section map (phase 7.37a) built from fixtures/masters/Bloomberg_SM_Feed.csv, as
fixtures/masters/bbg_sections.json holds it. Writes nothing: save the output with an editor.

Run: python scripts/make_bbg_sections.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.steps.master_sections import build_sections  # noqa: E402

def dumps(m: dict) -> str:
    """One field per line, so a diff of the file reads like the skeleton."""
    j = lambda v: json.dumps(v, ensure_ascii=False)  # noqa: E731
    sections = []
    for s in m["sections"]:
        fields = ",\n".join(f"    {j(f)}" for f in s["fields"])
        sections.append(f'  {{"section": {j(s["section"])}, "title": {j(s["title"])}, "table": {j(s["table"])},\n'
                        f'   "fields": [\n{fields}\n   ]}}')
    columns = ",\n".join(f"  {j(c)}" for c in m["columns"])
    elements = ",\n".join(f"  {j(c)}: {j(k)}" for c, k in m["elements"].items())
    return (f'{{\n "description": {j(m["description"])},\n "provider": {j(m["provider"])},\n'
            f' "provider_id": {j(m["provider_id"])},\n "sections": [\n' + ",\n".join(sections) +
            f'\n ],\n "columns": [\n{columns}\n ],\n "elements": {{\n{elements}\n }}\n}}')


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(dumps(build_sections()))
