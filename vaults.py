"""The two vaults of the test report, through the real commands, with the page before and after."""
import shutil, subprocess, sys
from pathlib import Path
import locus, ompa
N = 120
def note(i, style):
    t, j = i % 8, (i + 1) % N
    if style == "locus":
        return f"# Person {i:02}\n\n[[Person {i:02}]] leads [[Project {i:02}]].\n"
    return f"# Person {i:02}\n\n[[Person {j:02}]] [[Project {i:02}]] [[Team {t}]]\n"
def run(*a): print("$", *a, flush=True); subprocess.run(a, check=True)
def pages(pkg, name, cmd):
    page = Path(pkg.__file__).with_name("kg_view.html"); new = Path("locus/kg_view.html").read_text(encoding="utf-8") if pkg is ompa else page.read_text(encoding="utf-8")
    for which, text in (("old", Path("old_view.html").read_text(encoding="utf-8")), ("new", new)):
        page.write_text(text, encoding="utf-8"); run(*cmd, "--out", f"shots/{name}-{which}.html")
    page.write_text(new, encoding="utf-8")
Path("shots").mkdir(exist_ok=True)
def vault(name, where, **kw):
    v = Path(name); shutil.rmtree(v, ignore_errors=True)
    for i in range(N):
        f = v / where(i) / f"person-{i:02}.md"; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(note(i, "ompa"), encoding="utf-8")
    run("ompa", "kg-populate", "--vault-path", str(v)); return v
one = vault("v-one", lambda i: "notes")
pages(ompa, "ompa-one", ["ompa", "kg-view", "--vault-path", str(one), "--no-open"])
many = vault("v-many", lambda i: ["brain", "work/active", "work/archive", "org/people", "org/teams", "perf", "work"][i % 7])
pages(ompa, "ompa-many", ["ompa", "kg-view", "--vault-path", str(many), "--no-open"])
