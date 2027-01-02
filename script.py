pg = go("locus-company-new"); ball(pg, "Team 0")
pg.locator("#panel").get_by_role("button", name="Person 08", exact=True).click(); info(pg, "picked"); shot(pg, "locus-pick")
pg = go("locus-company-new", 390, 844, touch=True); pg.locator("#panel").get_by_role("button", name="Team 0, group").click(); info(pg, "phone"); pg.evaluate("scrollTo(0,0)"); shot(pg, "locus-phone")
for w in ("old", "new"):
    pg = go("filed-big-" + w); pg.locator("#scope").select_option("0"); info(pg, "150 singles " + w); shot(pg, "singles-" + w)
pg = go("locus-company-new"); ball(pg, "Team 0"); pg.get_by_role("button", name="Zoom in").click(); pg.get_by_role("button", name="Zoom in").click(); info(pg, "zoom2"); shot(pg, "locus-zoom2-1280")
