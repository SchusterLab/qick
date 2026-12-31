#!/usr/bin/env python3
"""Build QICK II's documentation: the .md pages here become one folder of HTML.

    python3 build.py OUTDIR          (needs the packages markdown and pygments)

In a page, a line of its own: {{svg NAME}} puts in figures/NAME.svg, {{code PATH}} a file of this repository, {{gen WHAT}} a reference made
from the code: python, tables, sequences, header, config, registers, clocks. So the references cannot fall behind the code."""
import ast
import html
import inspect
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
PAGES = [("index", "Overview"), ("how-it-works", "How it works"), ("first-measurement", "First measurement"), ("examples", "Examples"),
         ("sequences", "Sequence descriptions"), ("conductor", "Conductor programs"), ("python", "Python reference"),
         ("configuration", "Configuration and builds"), ("hardware", "Hardware reference"), ("status", "Status and plans")]
LIB = os.path.join(REPO, "qick_lib", "qick", "qick2")
sys.path[:0] = [os.path.join(REPO, "qick_lib"), os.path.join(REPO, "firmware", "qick2")]


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


def esc(s):
    return html.escape(s, quote=False)


def pre(s, lang=""):
    return '\n<pre class="%s"><code>%s</code></pre>\n' % (lang, esc(s.rstrip()))


# ------------------------------------------------------------------ references from the code
def signature(f):
    a = f.args
    out, d = [], [None] * (len(a.args) - len(a.defaults)) + a.defaults
    for x, v in zip(a.args, d):
        out.append(x.arg if v is None else "%s=%s" % (x.arg, ast.unparse(v)))
    if a.vararg or a.kwonlyargs:
        out.append("*" + (a.vararg.arg if a.vararg else ""))
    out += [x.arg if v is None else "%s=%s" % (x.arg, ast.unparse(v)) for x, v in zip(a.kwonlyargs, a.kw_defaults)]
    if a.kwarg:
        out.append("**" + a.kwarg.arg)
    return ", ".join(x for x in out if x not in ("self", "cls"))


def members(path, cls=None, only=None):
    """HTML list of a module's functions, or of a class's methods, that have a docstring."""
    tree = ast.parse(read(LIB, path))
    body = tree.body
    out = []
    if cls:
        c = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == cls)
        out.append('<h3 id="%s">class %s</h3>' % (cls.lower(), cls))
        if ast.get_docstring(c):
            out.append('<pre class="doc">%s</pre>' % esc(ast.get_docstring(c)))
        body = c.body
    n = 0
    for f in body:
        if isinstance(f, ast.FunctionDef) and not f.name.startswith("_") and ast.get_docstring(f) and (only is None or f.name in only):
            out.append('<div class="api"><code class="sig"><b>%s</b>(%s)</code><pre class="doc">%s</pre></div>'
                       % (f.name, esc(signature(f)), esc(ast.get_docstring(f))))
            n += 1
    assert n or only == (), (path, cls)
    return "\n".join(out)


def gen_python():
    return ("## On the board: `qick.qick2.top`\n\n" + members("top.py", "Qick2Soc", ()) + members("top.py", "Qick2Core")
            + "\n\n### Functions of the module\n\n" + members("top.py")
            + "\n\n## The emulator: `qick.qick2.top_emu`\n\n" + members("top_emu.py", "Q2Emu"))


def gen_tables():
    src = read(LIB, "player_emu.py")
    out = []
    for c in ("Pulse", "Entry", "Block", "Slot", "Stop", "Fixed", "Lookup", "Loop"):
        node = next(n for n in ast.parse(src).body if isinstance(n, ast.ClassDef) and n.name == c)
        out.append(pre("\n".join(src.split("\n")[node.lineno - 1:node.end_lineno]), "python"))
    return "".join(out) + members("player_emu.py", "Tables") + "\n\n### Building tables and commands: `qick.qick2.player_drv`\n\n" + members("player_drv.py")


def gen_sequences():
    return '<pre class="doc">%s</pre>' % esc(ast.get_docstring(ast.parse(read(LIB, "seq.py"))))


def gen_header():
    return pre(read(REPO, "firmware", "qick2", "sw", "qick2.h"), "c")


def gen_config():
    from q2cfg import schema
    rows = []
    for k, f in schema.SCHEMA.items():
        d = "required" if f.get("required") else "" if f.get("default") is None else str(f["default"])
        rows.append("<tr><td><code>%s</code></td><td>%s</td><td>%s</td></tr>" % (esc(k), esc(d), esc(str(f.get("doc", "")))))
    return '<div class="wide"><table><tr><th>Field</th><th>Default</th><th>Meaning</th></tr>%s</table></div>' % "".join(rows)


def gen_registers():
    from qick.qick2 import top
    out = []
    for name, what, regs in (("q2_sys", "system: identity, time, flags (region 0)", top.SYS_REGS), ("q2_cmd_sw", "commands from the computer (region 1)", top.CMD_REGS),
                             ("q2_cond", "the conductor, as the computer sees it (region 2)", top.COND_REGS),
                             ("q2_capture", "raw ADC capture (region 128 + 2c)", top.CAP_REGS), ("q2_avg", "averager", top.AVG_REGS)):
        out.append("<h4><code>%s</code>: %s</h4><p class='regs'>%s</p>" % (name, what, " ".join("<span><code>0x%02X</code> %s</span>" % (o, r) for r, o in regs.items())))
    s = read(REPO, "firmware", "qick2", "hdl", "q2_ro.sv").split("\n")
    a = next(i for i, x in enumerate(s) if x.startswith("// Registers"))
    b = next(i for i in range(a, len(s)) if s[i].startswith("// BITS = 1"))
    out.append("<h4><code>q2_ro</code>: a readout (region 160 + r)</h4><pre class='doc'>%s</pre>" % esc("\n".join(x[3:] for x in s[a:b]).rstrip()))
    return "".join(out)


def gen_clocks():
    r = "".join("<tr><td>%d</td><td>%.2f</td><td>%.2f</td><td>%.2f</td><td>%.2f</td><td>%.3f</td></tr>"
                % (n, 245.76 * n, 61.44 * n, 15.36 * n, 7.68 * n, 1e3 / (15.36 * n)) for n in range(35, 41))
    return ('<div class="wide"><table><tr><th>N</th><th>DAC (MS/s)</th><th>ADC (MS/s)</th><th>G (MHz)</th><th>R (MHz)</th><th>one G cycle (ns)</th></tr>%s</table></div>' % r)


GEN = dict(python=gen_python, tables=gen_tables, sequences=gen_sequences, header=gen_header, config=gen_config, registers=gen_registers, clocks=gen_clocks)

# ------------------------------------------------------------------ pages
CSS = """
:root{--bg:#fbfbf9;--fg:#1d2328;--soft:#5a646d;--line:#d9dcd8;--box:#f0f2ef;--acc:#0b6e69;--dac:#0b6e69;--adc:#9a4b12;--ctl:#4a4fa3;--ok:#2f7d32}
@media (prefers-color-scheme:dark){:root{--bg:#14181b;--fg:#e4e8ea;--soft:#9aa5ad;--line:#323a40;--box:#1d2328;--acc:#5cc4bc;--dac:#5cc4bc;--adc:#e59a5c;--ctl:#a3a8f0;--ok:#7bc47f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,sans-serif}
.page{display:grid;grid-template-columns:230px minmax(0,1fr);max-width:1240px;margin:0 auto}
nav{border-right:1px solid var(--line);padding:28px 16px;position:sticky;top:0;height:100vh;overflow:auto}nav b{display:block;margin-bottom:12px;font-size:18px}
nav a{display:block;padding:5px 10px;color:var(--fg);text-decoration:none;border-radius:5px}nav a:hover{background:var(--box)}nav a.here{background:var(--box);color:var(--acc);font-weight:600}
nav .sub a{padding:2px 10px 2px 22px;font-size:14px;color:var(--soft)}
main{padding:28px 40px 80px;min-width:0}main>p,main>ul,main>ol{max-width:46em}h1{font-size:32px;line-height:1.2;margin:0 0 16px}h2{margin-top:44px;font-size:23px}h3{margin-top:30px;font-size:18px}
a{color:var(--acc)}code{font:14px/1.5 ui-monospace,Menlo,Consolas,monospace;background:var(--box);padding:1px 4px;border-radius:3px}
pre{background:var(--box);padding:12px 14px;border-radius:6px;overflow-x:auto;font:13.5px/1.5 ui-monospace,Menlo,Consolas,monospace}pre code{background:none;padding:0;font-size:inherit}
table{border-collapse:collapse;margin:14px 0}th,td{border-bottom:1px solid var(--line);padding:6px 14px 6px 0;text-align:left;vertical-align:top}th{font-weight:600}.wide{overflow-x:auto}
figure{margin:24px 0;overflow-x:auto}figure svg{display:block;min-width:720px;width:100%;height:auto}figcaption{color:var(--soft);font-size:14.5px;max-width:52em;margin-top:8px}
.api{border-top:1px solid var(--line);padding:10px 0 2px}.sig{background:none;padding:0}.api .doc,pre.doc{white-space:pre-wrap;background:none;padding:4px 0 4px 18px;color:var(--soft)}
.regs span{display:inline-block;margin:0 16px 4px 0}
svg text{fill:var(--fg);font:14px system-ui,sans-serif}svg .s{fill:var(--soft);font-size:12.5px}svg .b{font-weight:600}svg .m{text-anchor:middle}svg .e{text-anchor:end}
svg .box{fill:var(--box);stroke:var(--line)}svg .dac{stroke:var(--dac)}svg .adc{stroke:var(--adc)}svg .ctl{stroke:var(--ctl)}svg .fdac{fill:var(--dac)}svg .fadc{fill:var(--adc)}svg .fctl{fill:var(--ctl)}
svg .w{stroke-width:1.8;fill:none}svg .thin{stroke:var(--soft);stroke-width:.9;opacity:.75;fill:none}svg .t{fill:var(--bg);font-weight:600}
@media (max-width:820px){.page{display:block}nav{position:static;height:auto;border-right:0;border-bottom:1px solid var(--line)}nav .sub{display:none}nav a{display:inline-block}main{padding:20px 16px 60px}figcaption::before{content:"Scroll the figure sideways. "}}
"""


def page(name, title):
    import markdown
    src = read(HERE, name + ".md")

    def put(m):
        what, arg = m.group(1), m.group(2)
        if what == "svg":
            return "\n" + re.sub(r"\n\s*\n", "\n", read(HERE, "figures", arg + ".svg")) + "\n"
        if what == "code":
            return pre(read(REPO, arg), arg.rsplit(".", 1)[-1])
        return "\n" + GEN[arg]() + "\n"
    src = re.sub(r"(?m)^\{\{(svg|code|gen) (\S+)\}\}$", put, src)
    md = markdown.Markdown(extensions=["tables", "fenced_code", "toc", "sane_lists"])
    body = md.convert(src)
    body = re.sub(r'href="([a-z-]+)\.md(#[^"]*)?"', lambda m: 'href="%s.html%s"' % (m.group(1), m.group(2) or ""), body)
    body = re.sub(r"<code>[^<]*</code>", lambda m: m.group(0).replace("\\|", "|"), body)
    body = body.replace("<table>", '<div class="wide"><table>').replace("</table>", "</table></div>")
    body = body.replace('<div class="wide"><div class="wide">', '<div class="wide">').replace("</table></div></div>", "</table></div>")
    nav = []
    for n, t in PAGES:
        nav.append('<a href="%s.html"%s>%s</a>' % (n, ' class="here"' if n == name else "", t))
        if n == name:
            tops = md.toc_tokens[0]["children"] if md.toc_tokens and md.toc_tokens[0]["level"] == 1 else md.toc_tokens
            nav.append('<div class="sub">%s</div>' % "".join('<a href="#%s">%s</a>' % (x["id"], x["name"]) for x in tops))
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>%s | QICK II</title>'
            '<style>%s</style><div class="page"><nav><b>QICK II</b>%s</nav><main>%s</main></div></html>') % (title, CSS, "".join(nav), body)


def main(argv):
    if len(argv) != 1:
        sys.exit(__doc__)
    out = argv[0]
    os.makedirs(out, exist_ok=True)
    made = {n + ".html": page(n, t) for n, t in PAGES}
    bad = 0
    for n, h in made.items():
        with open(os.path.join(out, n), "w", encoding="utf-8") as f:
            f.write(h)
        ids = {m: set(re.findall(r'id="([^"]+)"', x)) for m, x in made.items()}
        for link in re.findall(r'<a href="([^"]+)"', h):
            if not link.startswith("http"):
                file, _, frag = link.partition("#")
                file = file or n
                if file not in made or (frag and frag not in ids[file]):
                    print("%s: no such link %s" % (n, link))
                    bad = 1
    print("%d pages in %s" % (len(made), out))
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
