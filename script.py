def png(pg, name): pg.wait_for_timeout(600); print(f"SHOT {name} {base64.b64encode(pg.screenshot(type='jpeg', quality=82)).decode()}", flush=True)
for w in ("old", "new"):
    pg = go(f"locus-company-{w}"); ball(pg, "Team 0"); info(pg, w); png(pg, f"1-locus-group-{w}")
    pg = go(f"ompa-one-{w}"); png(pg, f"2-ompa-layers-{w}"); layer(pg, "Folders"); png(pg, f"3-ompa-one-folder-{w}")
    pg = go(f"ompa-many-{w}"); layer(pg, "Folders"); png(pg, f"4-ompa-many-folders-{w}")
ball(pg, "work"); png(pg, "5-inside-work")
pg = go("ompa-one-new", 390, 844, touch=True, is_mobile=True); layer(pg, "Folders"); pg.locator("#panel").get_by_role("button", name="notes, folder").click(); pg.evaluate("scrollTo(0,0)"); png(pg, "6-phone-folder")
pg = go("locus-company-new", 390, 844, touch=True, is_mobile=True); pg.locator("#panel").get_by_role("button", name="Team 0, group").click(); pg.evaluate("scrollTo(0,0)"); png(pg, "7-phone-group")
