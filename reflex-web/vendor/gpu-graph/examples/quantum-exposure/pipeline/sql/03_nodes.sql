-- Dense integer ids, so the rest of the pipeline works on typed arrays.
CREATE OR REPLACE TABLE `{dataset}.nodes` AS
SELECT
  ROW_NUMBER() OVER (ORDER BY system, name) - 1 AS id,
  system, name, version, deprecated, description
FROM `{dataset}.latest`;
