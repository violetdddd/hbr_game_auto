"""Generate the standalone README shipped beside HBRTool.exe."""
from pathlib import Path
import re
import sys

from PySide6.QtGui import QGuiApplication, QTextDocument

from updater import APP_VERSION, manual_filename


STYLE = """
* { box-sizing: border-box }
body { margin: 0; background: #f3f6fa; color: #23334a;
       font: 16px/1.85 "Segoe UI","Microsoft YaHei",sans-serif; overflow-wrap: anywhere }
main { max-width: 960px; margin: 32px auto; padding: 5%; background: white;
       border-top: 5px solid #265ead; border-radius: 12px }
header { color: #265ead; font-weight: 600 }
h1,h2,h3 { line-height: 1.4; margin: 1.55em 0 .6em; color: #142c50 }
h1 { margin-top: .3em }
h2 { padding-bottom: .35em; border-bottom: 1px solid #dbe4f2 }
p,ul,ol { margin: .8em 0 }
li { margin: .42em 0 }
table { width: 100%; border-collapse: collapse; font-size: .94em }
td,th { padding: .6em .9em; border: 1px solid #dbe4f2; vertical-align: top }
td:first-child { width: 33% }
td p,th p { margin: 0 }
tr:nth-child(even) { background: #f7f9fc }
tr:first-child { background: #e6effc; color: #143b71; font-weight: 600 }
a { color: #1958a7 }
pre { overflow: auto; padding: 1em; background: #f3f6fa }
@media print { body { background: white } main { margin: 0; padding: 0 }
               h2,h3 { break-after: avoid } tr { break-inside: avoid } }
"""


def build_manual(output_dir):
    app = QGuiApplication.instance() or QGuiApplication([])
    source = Path(__file__).with_name('README.md').read_text(encoding='utf-8-sig')
    doc = QTextDocument()
    doc.setMarkdown(source)
    body = doc.toHtml().split('<body', 1)[1].split('>', 1)[1].split('</body>', 1)[0]
    body = body.replace(r'\|', '|')
    # Keep Qt's inline emphasis, but let the browser lay out paragraphs and tables.
    body = re.sub(r'(<(?:p|li|ul|ol|h[1-6]|table|td|th)\b[^>]*?) style="[^"]*"', r'\1', body)
    page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HBRTool v{APP_VERSION} 使用说明</title>
<style>{STYLE}</style></head>
<body><main><header>使用说明 · v{APP_VERSION}</header>
{body}
</main></body></html>
"""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / manual_filename(APP_VERSION)
    path.write_text(page, encoding='utf-8')
    return path


if __name__ == '__main__':
    print(build_manual(Path(sys.argv[1]) if len(sys.argv) > 1 else Path('dist/HBRTool')))
