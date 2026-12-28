SELECT vacancy_id, ats, board, nullif(trim(employer), '') AS employer, nullif(trim(title), '') AS title,
       nullif(department, '') AS department, nullif(employment_type, '') AS employment_type, nullif(work_mode, '') AS work_mode,
       nullif(city, '') AS city, nullif(country, '') AS country, nullif(locations, '') AS locations,
       nullif(salary_min, '') AS salary_min, nullif(salary_max, '') AS salary_max, nullif(currency, '') AS currency,
       nullif(salary_period, '') AS salary_period, nullif(sponsorship, '') AS sponsorship, nullif(languages, '') AS languages,
       nullif(published_on, '') AS published_on, nullif(apply_url, '') AS apply_url, sha256(apply_url) AS apply_url_sha256,
       sha256(nullif(description, '')) AS description_sha256, nullif(description, '') AS description
FROM raw
