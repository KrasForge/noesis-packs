SELECT * FROM gold WHERE salary_min > salary_max OR salary_min < 0;
SELECT * FROM gold WHERE (salary_min IS NOT NULL OR salary_max IS NOT NULL) AND (currency IS NULL OR salary_period IS NULL);
SELECT * FROM gold WHERE description ILIKE '%<script%';
