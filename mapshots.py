import base64, random, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0, "tests")
from test_kg_view_browser import SAMPLE, OVERLAPS, traders, universe
import locus.kg_view as V
out = Path("shots"); out.mkdir(exist_ok=True); P = {}
here = Path(V.__file__).with_name("kg_view.html"); NEW, OLD = here.read_text(encoding="utf-8"), Path("old_view.html").read_text(encoding="utf-8")
def page(name, facts, **kw):
    kw = {"title": name, "command": "ompa kg-view", **kw}
    for which, text in (("old", OLD), ("new", NEW)):
        here.write_text(text, encoding="utf-8"); f = out / f"{name}-{which}.html"; f.write_text(V.build_page(facts, **kw), encoding="utf-8")
    here.write_text(NEW, encoding="utf-8")
def company():
    f = []
    for i in range(120):
        a, p, t, n = f"Person {i:02}", f"Project {i:02}", f"Team {i % 8}", f"person-{i:02}.md"
        f += [(a, "leads", p), (a, "member of", t), (a, "works with", f"Person {(i + 1) % 120:02}"), (p, "owned by", t), (a, "mentioned_in", n), (p, "mentioned_in", n), (t, "mentioned_in", n)]
    return [(*x, None, None, None) for x in f]
def filed(n, folders, seed=1):
    r = random.Random(seed); f = []
    for i in range(n):
        f += [(f"note {i}", "links_to", f"note {r.randrange(n)}") for _ in range(2)]
        d = folders[min(int(r.paretovariate(.7)) - 1, len(folders) - 1)]; f.append((f"note {i}", "in_folder", d.split("/")[0]))
        if "/" in d: f.append((f"note {i}", "in_subfolder", d))
    return [(*x, None, None, None) for x in f]
H = ("in_folder", "in_subfolder", "created_on")
page("locus-company", company(), command="locus kg-view")
page("filed-40", filed(3000, [f"area {k // 4}/topic {k}" if k % 3 else f"area {k // 4}" for k in range(48)]), hide=H)
page("filed-big", universe(40, 50, 50) + [(f"Planet {g}-{s}-{p}", "in_folder", f"sector {g % 9}", None, None, None) for g in range(1, 41) for s in range(1, 51) for p in range(1, 51)], hide=H)
page("sample", SAMPLE)
P = {f.stem: f.resolve().as_uri() for f in out.glob("*.html")}
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    def go(key, w=1280, h=800, scheme="light", touch=False, slow=1, **kw):
        ctx = b.new_context(viewport={"width": w, "height": h}, color_scheme=scheme, has_touch=touch, reduced_motion="reduce", **kw); pg = ctx.new_page()
        pg.on("console", lambda m: print("CONSOLE", key, m.type, m.text)); pg.on("pageerror", lambda e: print("PAGEERROR", key, e))
        if slow > 1: ctx.new_cdp_session(pg).send("Emulation.setCPUThrottlingRate", {"rate": slow})
        t = time.time(); pg.goto(P[key]); pg.locator("body:not([aria-busy]) .node").first.wait_for(state="attached"); print("OPEN", key, round(time.time() - t, 2), "s", flush=True)
        return pg
    def shot(pg, name, full=False): pg.wait_for_timeout(500); print(f"SHOT {name} {base64.b64encode(pg.screenshot(type='jpeg', quality=70, full_page=full)).decode()}", flush=True)
    def layer(pg, name):
        ms = pg.evaluate("""(n) => new Promise((done) => { const t = performance.now(), b = [...document.querySelectorAll('#layers button')].find((b) => b.textContent.startsWith(n)); b.click();
          const look = () => document.body.hasAttribute('aria-busy') ? setTimeout(look, 5) : done(performance.now() - t); look(); })""", name); print("MS", name, round(ms), flush=True)
    def ball(pg, name): pg.locator(".ball", has_text=name).first.click()
    def info(pg, what): print("INFO", what, "names", pg.locator(".node:not(.off) text").count(), "of", pg.locator(".node").count(), "words", pg.locator(".edge:not(.off) text").count(), "overlaps", len(pg.evaluate(OVERLAPS)), "| layers", pg.locator("#layers button").all_text_contents(), "| scale", pg.evaluate("document.querySelector('#scope').value"), flush=True)
    try: exec(Path("script.py").read_text())
    finally: b.close()
