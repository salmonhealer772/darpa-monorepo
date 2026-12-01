CREATE OR REPLACE TABLE `darpa-pipeline.darpa.dim_ga4_property` (
  property_id STRING
    OPTIONS(description="GA4 property id as it appears in darpa.daily_ga4.property_id (STRING there, so STRING here - no casting on the join)."),
  brand_id INT64
    OPTIONS(description="FK to darpa.dim_brand.brand_id. Every GA4 property maps 1:1 to exactly one brand."),
  confidence STRING
    OPTIONS(description="HIGH = mapped from the property's own GA4 brand value / verified property name. MEDIUM = inferred. LOW = a guess - should be treated as provisional."),
  mapping_basis STRING
    OPTIONS(description="Why this property_id was assigned to this brand_id."),
  ga4_brand_value STRING
    OPTIONS(description="The darpa.daily_ga4.brand value carried by this property, so the mapping can be checked against the source table without a join.")
)
OPTIONS(
  description="GA4 property -> brand map. darpa.daily_ga4 already carries a brand column that is 1:1 with property_id; this table makes that relationship explicit and keyed on property_id so GA4 can be joined to the shared dim_brand.brand_id. All four properties are HIGH confidence: the brand value is emitted by the GA4 export itself."
);
