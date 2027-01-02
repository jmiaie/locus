pg = go("locus-company-new"); ball(pg, "Team 0"); info(pg, "1280"); shot(pg, "locus-1280")
pg.get_by_role("button", name="Zoom in").click(); pg.get_by_role("button", name="Zoom in").click(); info(pg, "zoom2"); shot(pg, "locus-zoom2-1280")
pg = go("locus-company-old"); ball(pg, "Team 0"); shot(pg, "locus-1280-old")
pg = go("ompa-one-new"); layer(pg, "Folders"); shot(pg, "ompa-one-new"); 
pg = go("ompa-one-old"); shot(pg, "ompa-one-default-old"); layer(pg, "Folders"); shot(pg, "ompa-one-old")
pg = go("ompa-many-new"); layer(pg, "Folders"); shot(pg, "ompa-many-new"); ball(pg, "work"); shot(pg, "ompa-many-new-work")
pg = go("ompa-many-old"); layer(pg, "Folders"); shot(pg, "ompa-many-old")
pg = go("locus-company-new", 390, 844, touch=True, is_mobile=True); pg.locator("#panel").get_by_role("button", name="Team 0, group").click(); pg.evaluate("scrollTo(0,0)"); shot(pg, "locus-phone")
pg = go("filed-big-new"); layer(pg, "Folders"); ball(pg, "sector 1"); info(pg, "in a folder of 12500")
