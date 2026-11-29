-- Micro-query tables: a probe table p of N = 2e8 rows and build tables b3 .. b8 of K = 1e3 .. 1e8 rows.
-- At roughly 50-60 B per row in DuckDB's join hash table, a build table sits in L2 (b3, b4), in L3 (b5), or in DRAM
-- (b6 64 MB, b7 640 MB, b8 6.4 GB). Keys are scattered by a multiplicative hash modulo a prime (a bijection, so build
-- keys are unique), so that no perfect hash join is used. Probe keys: uniform over the K build keys (kNu), or 90% on
-- one hot key (key 0, present in every build side) and 10% uniform (kNs). Case Study 1 uses comp, j5u, j8u and scan.
CREATE TABLE b3 AS SELECT ((range * 2654435761) % 2147483647)::INTEGER AS k, range * 3 AS v FROM range(1000);
CREATE TABLE b4 AS SELECT ((range * 2654435761) % 2147483647)::INTEGER AS k, range * 3 AS v FROM range(10000);
CREATE TABLE b5 AS SELECT ((range * 2654435761) % 2147483647)::INTEGER AS k, range * 3 AS v FROM range(100000);
CREATE TABLE b6 AS SELECT ((range * 2654435761) % 2147483647)::INTEGER AS k, range * 3 AS v FROM range(1000000);
CREATE TABLE b7 AS SELECT ((range * 2654435761) % 2147483647)::INTEGER AS k, range * 3 AS v FROM range(10000000);
CREATE TABLE b8 AS SELECT ((range * 2654435761) % 2147483647)::INTEGER AS k, range * 3 AS v FROM range(100000000);
CREATE TABLE p AS
SELECT id,
       (((h % 1000) * 2654435761) % 2147483647)::INTEGER AS k3u,
       (CASE WHEN id % 10 < 9 THEN 0 ELSE ((h % 1000) * 2654435761) % 2147483647 END)::INTEGER AS k3s,
       (((h % 10000) * 2654435761) % 2147483647)::INTEGER AS k4u,
       (CASE WHEN id % 10 < 9 THEN 0 ELSE ((h % 10000) * 2654435761) % 2147483647 END)::INTEGER AS k4s,
       (((h % 100000) * 2654435761) % 2147483647)::INTEGER AS k5u,
       (CASE WHEN id % 10 < 9 THEN 0 ELSE ((h % 100000) * 2654435761) % 2147483647 END)::INTEGER AS k5s,
       (((h % 1000000) * 2654435761) % 2147483647)::INTEGER AS k6u,
       (CASE WHEN id % 10 < 9 THEN 0 ELSE ((h % 1000000) * 2654435761) % 2147483647 END)::INTEGER AS k6s,
       (((h % 10000000) * 2654435761) % 2147483647)::INTEGER AS k7u,
       (CASE WHEN id % 10 < 9 THEN 0 ELSE ((h % 10000000) * 2654435761) % 2147483647 END)::INTEGER AS k7s,
       (((h % 100000000) * 2654435761) % 2147483647)::INTEGER AS k8u,
       (CASE WHEN id % 10 < 9 THEN 0 ELSE ((h % 100000000) * 2654435761) % 2147483647 END)::INTEGER AS k8s
FROM (SELECT range AS id, (range * 2246822519) % 4294967291 AS h FROM range(200000000));
