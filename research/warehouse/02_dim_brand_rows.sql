INSERT INTO `darpa-pipeline.darpa.dim_brand`
  (brand_id, brand_name, parent_brand_id, is_parent, is_allocated, business_model, brand_description)
VALUES
  (0, 'UNALLOCATED', NULL, FALSE, FALSE, 'UNALLOCATED',
   'Not a brand. Holds spend that cannot be attributed to a brand with the current loaders: all Meta spend (account-level loader, no campaign or brand) and any Google Ads campaign with no confident brand match.'),
  (1, 'Adventure Co', NULL, TRUE, TRUE, 'ECOMMERCE',
   'clientco - the parent company and the main consumer brand (kayaking, snorkeling, clientco tours, outdoor education).'),
  (2, 'clientco', 1, FALSE, TRUE, 'ECOMMERCE',
   'clientco - clientco brand, sells online.'),
  (3, 'Wine Tours', 1, FALSE, TRUE, 'ECOMMERCE',
   'clientco - wine country tour brand, sells online.'),
  (4, 'clientco', 1, FALSE, TRUE, 'LEAD_GEN',
   'clientco - corporate team building and group programs. LEAD_GEN: no online revenue, it sells via calls and quotes, so GA4 revenue is meaningless here (currently 0).');
