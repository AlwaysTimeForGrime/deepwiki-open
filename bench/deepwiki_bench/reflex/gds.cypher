// Graph Data Science passes, run by uild.py --gds or cypher-shell -f.
// Order matters: project, then the algorithms that read the projection.

CALL gds.graph.drop('calls', false) YIELD graphName RETURN graphName AS dropped_dir;
CALL gds.graph.drop('callsU', false) YIELD graphName RETURN graphName AS dropped_undir;
CALL gds.graph.project('calls', 'Function', { CALLS: { type: 'CALLS', orientation: 'NATURAL' } }) YIELD nodeCount, relationshipCount RETURN nodeCount, relationshipCount;
CALL gds.graph.project('callsU', 'Function', { CALLS: { type: 'CALLS', orientation: 'UNDIRECTED' } }) YIELD nodeCount AS n2, relationshipCount AS r2 RETURN n2, r2;

CALL gds.pageRank.stream('calls') YIELD nodeId, score WITH gds.util.asNode(nodeId) AS n, score SET n.pagerank = score RETURN count(*) AS pagerank;
CALL gds.articleRank.stream('calls') YIELD nodeId, score WITH gds.util.asNode(nodeId) AS n, score SET n.articleRank = score RETURN count(*) AS article;
CALL gds.degree.stream('calls', { orientation: 'NATURAL' }) YIELD nodeId, score WITH gds.util.asNode(nodeId) AS n, score SET n.outDegree = score RETURN count(*) AS outdeg;
CALL gds.degree.stream('calls', { orientation: 'REVERSE' }) YIELD nodeId, score WITH gds.util.asNode(nodeId) AS n, score SET n.inDegree = score RETURN count(*) AS indeg;
CALL gds.betweenness.stream('calls') YIELD nodeId, score WITH gds.util.asNode(nodeId) AS n, score SET n.betweenness = score RETURN count(*) AS between;
CALL gds.closeness.stream('calls') YIELD nodeId, score WITH gds.util.asNode(nodeId) AS n, score SET n.closeness = score RETURN count(*) AS close;
CALL gds.eigenvector.stream('calls') YIELD nodeId, score WITH gds.util.asNode(nodeId) AS n, score SET n.eigenvector = score RETURN count(*) AS eigen;
CALL gds.scc.stream('calls') YIELD nodeId, componentId WITH gds.util.asNode(nodeId) AS n, componentId SET n.scc = componentId RETURN count(DISTINCT componentId) AS sccs;

CALL gds.wcc.stream('callsU') YIELD nodeId, componentId WITH gds.util.asNode(nodeId) AS n, componentId SET n.component = componentId RETURN count(DISTINCT componentId) AS wcc;
CALL gds.louvain.stream('callsU') YIELD nodeId, communityId WITH gds.util.asNode(nodeId) AS n, communityId SET n.louvain = communityId RETURN count(DISTINCT communityId) AS louvain_groups;
CALL gds.leiden.stream('callsU') YIELD nodeId, communityId WITH gds.util.asNode(nodeId) AS n, communityId SET n.leiden = communityId RETURN count(DISTINCT communityId) AS leiden_groups;
CALL gds.triangleCount.stream('callsU') YIELD nodeId, triangleCount WITH gds.util.asNode(nodeId) AS n, triangleCount SET n.triangles = triangleCount RETURN sum(triangleCount) AS total_triangles;
CALL gds.localClusteringCoefficient.stream('callsU') YIELD nodeId, localClusteringCoefficient WITH gds.util.asNode(nodeId) AS n, localClusteringCoefficient SET n.clustering = localClusteringCoefficient RETURN round(avg(localClusteringCoefficient) * 1000) / 1000 AS avg_clustering;
CALL gds.kcore.stream('callsU') YIELD nodeId, coreValue WITH gds.util.asNode(nodeId) AS n, coreValue SET n.core = coreValue RETURN max(coreValue) AS max_core;
CALL gds.articulationPoints.stream('callsU') YIELD nodeId WITH gds.util.asNode(nodeId) AS n SET n.isArticulation = true RETURN count(*) AS articulation_points;

CALL gds.bridges.stream('callsU') YIELD `from`, `to`, remainingSizes
WITH gds.util.asNode(`from`) AS a, gds.util.asNode(`to`) AS b, remainingSizes
SET a.isBridge = true, b.isBridge = true, a.bridgeCut = remainingSizes
RETURN count(*) AS bridges;
CALL gds.fastRP.stream('callsU', { embeddingDimension: 1024, iterationWeights: [0.0, 1.0, 1.0] }) YIELD nodeId, embedding
WITH gds.util.asNode(nodeId) AS n, embedding SET n.graphEmbedding = embedding RETURN count(*) AS fastrp;
CALL gds.node2vec.stream('callsU', { embeddingDimension: 128, walksPerNode: 10, walkLength: 80, windowSize: 10 }) YIELD nodeId, embedding
WITH gds.util.asNode(nodeId) AS n, embedding SET n.node2vec = embedding RETURN count(*) AS node2vec;
CALL gds.nodeSimilarity.stream('callsU', { topK: 10, similarityCutoff: 0.3, degreeCutoff: 1 }) YIELD node1, node2, similarity
WITH gds.util.asNode(node1) AS a, gds.util.asNode(node2) AS b, similarity
MERGE (a)-[s:SIMILAR_TO]-(b) SET s.score = similarity
RETURN count(*) AS similar_pairs;
