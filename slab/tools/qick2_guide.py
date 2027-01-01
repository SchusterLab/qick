#!/usr/bin/env python3
"""A page of qick_lib/qick/qick2/experiments (guide.md unless named) as HTML: its ```python blocks are run in order on the simulator, and what they print and draw
is put under them. With ```python errors every line is run by itself and its message shown.    qick2_guide.py OUT.html [README.md]    (needs matplotlib, scipy, markdown)"""
import base64
import contextlib
import html
import io
import os
import re
import sys

import matplotlib
matplotlib.use('Agg')
import markdown                                                                   # noqa: E402
import matplotlib.pyplot as plt                                                   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'qick_lib'))
CSS = """:root{--bg:#fbfbf9;--fg:#1d1f21;--dim:#61666b;--line:#dedfd9;--code:#f1f1ec;--out:#fff}
@media(prefers-color-scheme:dark){:root{--bg:#16181a;--fg:#e6e6e3;--dim:#a2a7ab;--line:#34383b;--code:#202326;--out:#1b1e20}}
body{background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,sans-serif;max-width:50rem;margin:0 auto;padding:2rem 16px 4rem}
h1{font-size:1.7rem;line-height:1.2}h2{font-size:1.2rem;margin-top:2.4rem;border-top:1px solid var(--line);padding-top:1.2rem}
pre{background:var(--code);padding:.8rem 1rem;overflow-x:auto;font-size:.82rem;line-height:1.45;border-radius:4px;white-space:pre-wrap}code{font-size:.9em}
pre.out{background:var(--out);border:1px solid var(--line);color:var(--dim);margin-top:-.5rem;white-space:pre-wrap;overflow-wrap:anywhere}
.fig{background:#fff;border:1px solid var(--line);border-radius:4px;padding:4px;margin:0 0 1rem;text-align:center}.fig img{max-width:100%}
table{border-collapse:collapse;display:block;overflow-x:auto}td,th{border-bottom:1px solid var(--line);padding:.35rem .8rem .35rem 0;text-align:left;vertical-align:top}thead{display:none}"""


def figures():
    out = ''
    for n in plt.get_fignums():
        b = io.BytesIO()
        plt.figure(n).savefig(b, format='png', dpi=110)
        out += '<div class="fig"><img alt="" src="data:image/png;base64,%s"></div>' % base64.b64encode(b.getvalue()).decode()
    plt.close('all')
    return out


def run(code, names, errors):
    if errors:
        rows = []
        for line in code.strip().splitlines():
            try:
                exec(line, names)
                raise SystemExit('the guide says this is a mistake, and it was accepted: ' + line)
            except ValueError as e:
                rows.append('>>> %s\n%s' % (line, e))
        plt.close('all')
        return '<pre class="out">%s</pre>' % html.escape('\n\n'.join(rows))
    o = io.StringIO()
    with contextlib.redirect_stdout(o):
        exec(compile(code, 'guide', 'exec'), names)
    t = o.getvalue().strip()
    return ('<pre class="out">%s</pre>' % html.escape(t) if t else '') + figures()


def main(out, page='guide.md'):
    text, names, parts = open(os.path.join(HERE, '..', '..', 'qick_lib', 'qick', 'qick2', 'experiments', page)).read(), {}, []

    def block(m):
        kind, code = m.group(1).strip(), m.group(2)
        show = '' if kind == 'python errors' else '<pre><code>%s</code></pre>' % html.escape(code.rstrip())
        parts.append(show + (run(code, names, 'errors' in kind) if kind.startswith('python') else ''))
        return '\n\nBLOCK%dEND\n\n' % (len(parts) - 1)
    page = markdown.markdown(re.sub(r'```([^\n]*)\n(.*?)```', block, text, flags=re.S), extensions=['tables'])
    page = re.sub(r'<p>BLOCK(\d+)END</p>', lambda m: parts[int(m.group(1))], page)
    with open(out, 'w') as f:
        f.write('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>QICK II experiments</title><style>%s</style><body>%s' % (CSS, page))


if __name__ == '__main__':
    main(*sys.argv[1:])
