for w in ("old", "new"):
    pg = go(f"locus-company-{w}", 1920, 1080); ball(pg, "Team 0"); info(pg, w); shot(pg, f"locus-{w}")
for k in range(3):
    pg.get_by_role("button", name="Zoom in").click(); info(pg, f"zoom {k + 1}")
    if k == 1: shot(pg, "locus-new-zoom2")
for w in ("old", "new"):
    pg = go(f"ompa-one-{w}"); info(pg, w); layer(pg, "Folders"); info(pg, w + " folders"); shot(pg, f"ompa-one-{w}")
ball(pg, "notes"); info(pg, "inside"); shot(pg, "ompa-one-new-inside")
for w in ("old", "new"):
    pg = go(f"ompa-many-{w}"); layer(pg, "Folders"); shot(pg, f"ompa-many-{w}")
