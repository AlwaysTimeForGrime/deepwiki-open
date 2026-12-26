-- One row per npm or PyPI package: its newest stable release, or its newest
-- version of any kind when it never shipped one. deps.dev's IsRelease flag
-- counts some PyPI pre-releases (google-auth 3.0.0.dev0) as releases, so the
-- version string is checked too: a semver "-" suffix on npm, a PEP 440
-- a/b/rc/dev segment on PyPI. PyPI names are normalized the
-- way PEP 503 does it, so "Foo_Bar" and "foo-bar" are the same package.
CREATE OR REPLACE TABLE `{dataset}.latest` AS
SELECT
  System AS system,
  IF(System = 'PYPI', LOWER(REGEXP_REPLACE(Name, r'[-_.]+', '-')), Name) AS name,
  Version AS version,
  IFNULL(Deprecated, '') != '' AS deprecated,
  LEFT(IFNULL(Description, ''), 200) AS description
FROM `bigquery-public-data.deps_dev_v1.PackageVersions`
WHERE SnapshotAt >= TIMESTAMP('{snapshot}')
  AND SnapshotAt < TIMESTAMP_ADD(TIMESTAMP('{snapshot}'), INTERVAL 1 DAY)
  AND System IN ('NPM', 'PYPI')
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY System, IF(System = 'PYPI', LOWER(REGEXP_REPLACE(Name, r'[-_.]+', '-')), Name)
  ORDER BY
    VersionInfo.IsRelease
      AND NOT IF(
        System = 'NPM',
        REGEXP_CONTAINS(Version, r'^\d+\.\d+\.\d+-'),
        REGEXP_CONTAINS(Version, r'(?i)[0-9.](a|b|c|rc|alpha|beta|pre|preview|dev)[0-9]*([.+-]|$)')
      ) DESC,
    VersionInfo.Ordinal DESC
) = 1;
