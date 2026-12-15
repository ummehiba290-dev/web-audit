from html.parser import HTMLParser
from pathlib import Path
import subprocess
import tempfile


class InlineScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "script":
            attrs = dict(attrs)
            kind = (attrs.get("type") or "").lower()
            if kind in ("", "text/javascript", "application/javascript", "module"):
                self.current = []

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self.current is not None:
            source = "".join(self.current)
            if source.strip():
                self.scripts.append(source)
            self.current = None


html = Path("index.html").read_text(encoding="utf-8")
parser = InlineScripts()
parser.feed(html)
if not parser.scripts:
    raise SystemExit("No inline JavaScript found in index.html")

for index, source in enumerate(parser.scripts):
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as handle:
        handle.write(source)
        handle.flush()
        subprocess.run(["node", "--check", handle.name], check=True)
    print(f"Inline JavaScript block {index + 1}: syntax OK")
