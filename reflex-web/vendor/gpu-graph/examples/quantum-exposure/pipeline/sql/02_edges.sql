-- Runtime dependency edges declared by each package's newest version.
--   npm:  dependencies + optionalDependencies. Dev and peer dependencies are
--         left out: dev ones never ship, peer ones are the host's choice.
--         Aliases ("npm:real-name@range") point at the real package.
--   PyPI: requirements without an "extra ==" marker, so optional extras such
--         as "requests[socks]" do not count as always installed.
-- Edges to names that are not packages in the snapshot are dropped.
CREATE OR REPLACE TABLE `{dataset}.edges` AS
WITH npm AS (
  SELECT DISTINCT
    'NPM' AS system,
    r.Name AS src,
    IFNULL(REGEXP_EXTRACT(d.Requirement, r'^npm:((?:@[^/@]+/)?[^@]+)'), d.Name) AS dst
  FROM `bigquery-public-data.deps_dev_v1.NPMRequirements` AS r
  JOIN `{dataset}.latest` AS l
    ON l.system = 'NPM' AND l.name = r.Name AND l.version = r.Version
  CROSS JOIN UNNEST(ARRAY_CONCAT(r.Dependencies, r.OptionalDependencies)) AS d
  WHERE r.SnapshotAt >= TIMESTAMP('{snapshot}')
    AND r.SnapshotAt < TIMESTAMP_ADD(TIMESTAMP('{snapshot}'), INTERVAL 1 DAY)
),
pypi AS (
  SELECT DISTINCT
    'PYPI' AS system,
    LOWER(REGEXP_REPLACE(r.Name, r'[-_.]+', '-')) AS src,
    LOWER(REGEXP_REPLACE(d.ProjectName, r'[-_.]+', '-')) AS dst
  FROM `bigquery-public-data.deps_dev_v1.PyPIRequirements` AS r
  JOIN `{dataset}.latest` AS l
    ON l.system = 'PYPI'
    AND l.name = LOWER(REGEXP_REPLACE(r.Name, r'[-_.]+', '-'))
    AND l.version = r.Version
  CROSS JOIN UNNEST(r.Dependencies) AS d
  WHERE r.SnapshotAt >= TIMESTAMP('{snapshot}')
    AND r.SnapshotAt < TIMESTAMP_ADD(TIMESTAMP('{snapshot}'), INTERVAL 1 DAY)
    AND NOT REGEXP_CONTAINS(IFNULL(d.EnvironmentMarker, ''), r'\bextra\s*==')
)
SELECT e.system, e.src, e.dst
FROM (SELECT * FROM npm UNION ALL SELECT * FROM pypi) AS e
JOIN `{dataset}.latest` AS t ON t.system = e.system AND t.name = e.dst
WHERE e.src != e.dst;
