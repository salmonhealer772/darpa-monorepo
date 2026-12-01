INSERT INTO `darpa-pipeline.darpa.dim_campaign`
  (campaign_id, campaign_name, brand_id, confidence, allocation_pct, mapping_basis)
VALUES
  ('806052465', 'Wine Tours', 3, 'HIGH', 1.0,
   'Name is unambiguous and it is the largest wine-campaign spender (~$21,954 deduped 3y). Wine Tours brand.'),
  ('9222446295', 'clientco Winery Tour', 3, 'LOW', 1.0,
   'CONFLICT: the name says wine (Wine Tours) but the historical performance data leans Adventure Co. Mapped to Wine Tours on the name; low confidence, revisit with the owner (~$8,496 deduped 3y is material).'),
  ('19760378769', 'clientco.com', 4, 'HIGH', 1.0,
   'Campaign name is the clientco domain. Clear (~$9,228 deduped 3y).'),
  ('14541808', 'clientco', 2, 'HIGH', 1.0,
   'clientco = clientco brand, name is exact (~$485 deduped 3y).'),
  ('21434214431', 'Website traffic-Search-clientco', 2, 'HIGH', 1.0,
   'clientco = clientco = clientco, and it is a search-traffic campaign for that brand (~$5,582 deduped 3y).'),
  ('21386379987', 'Website traffic Display-clientco', 2, 'HIGH', 1.0,
   'clientco = clientco, display variant of the clientco traffic campaign. $0 spend to date but mapped so it is not orphaned if it starts spending.'),
  ('12143548', 'Activities and Tours', 1, 'MEDIUM', 1.0,
   'Generic name covering the parent companys core activities (kayak/snorkel/tour). Named brand not present, so it belongs to the parent Adventure Co rather than a sub-brand (~$19,141 deduped 3y).'),
  ('51897508', 'Outdoor Ed', 1, 'MEDIUM', 1.0,
   'Outdoor education programs are run by the parent Adventure Co, not a separate brand (~$6,738 deduped 3y).'),
  ('21366937104', 'clientco_Website traffic-Performance', 1, 'MEDIUM', 1.0,
   'clientco = clientco = the parent brand, named in the campaign (~$5,337 deduped 3y).'),
  ('1001110748', 'clientco Tour Center', 0, 'MEDIUM', 1.0,
   'DELIBERATELY UNALLOCATED. ~$12,094 deduped 3y of real spend on a storefront/campaign nobody on the team can identify. No brand is guessed; it is exposed at brand_id 0 so the spend is visible as unassigned. Resolve with the owner before allocating.');
