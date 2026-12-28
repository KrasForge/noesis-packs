WITH keys AS (
    SELECT employer, count(*) AS open_positions,
           trim(regexp_replace(regexp_replace(lower(employer), '\b(gmbh|ag|se|kg|inc|llc|ltd|limited|plc|corp|corporation|co|bv|nv|sa|sas|srl|ab|oy|as)\b\.?', ' ', 'g'), '[^\p{L}\p{N}]+', ' ', 'g')) AS name_key
    FROM vacancies WHERE employer IS NOT NULL GROUP BY employer
), known AS (
    SELECT trim(regexp_replace(regexp_replace(lower(canonical_name), '\b(gmbh|ag|se|kg|inc|llc|ltd|limited|plc|corp|corporation|co|bv|nv|sa|sas|srl|ab|oy|as)\b\.?', ' ', 'g'), '[^\p{L}\p{N}]+', ' ', 'g')) AS name_key,
           any_value(entity_id) AS d000_id, any_value(lei) AS lei, any_value(wikidata_qid) AS wikidata_qid, any_value(ror_id) AS ror_id
    FROM identifiers WHERE entity_kind = 'organization' GROUP BY 1 HAVING count(*) = 1
)
SELECT employer, coalesce(nullif(keys.name_key, ''), lower(employer)) AS name_key, d000_id, lei, wikidata_qid, ror_id, open_positions
FROM keys LEFT JOIN known ON keys.name_key = known.name_key AND known.name_key <> ''
