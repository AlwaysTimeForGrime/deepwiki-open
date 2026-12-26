CREATE OR REPLACE TABLE `{dataset}.edge_ids` AS
SELECT s.id AS src, t.id AS dst
FROM `{dataset}.edges` AS e
JOIN `{dataset}.nodes` AS s ON s.system = e.system AND s.name = e.src
JOIN `{dataset}.nodes` AS t ON t.system = e.system AND t.name = e.dst;
