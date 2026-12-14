// Schema the graph writers and readers depend on.
// Apply with: cypher-shell --file schema.cypher
//
// Existing indexes came from CodeGraphContext and cover Function/Class identity
// as (name, path, line_number, occurrence_index). Those do not serve lookups by
// (path, line_number), which is how every writer resolves a caller or callee —
// that query planned as a full NodeByLabelScan over 1,206 nodes.

// Writers: MATCH (f:Function {path, line_number}) and (k:Class {path, line_number})
CREATE INDEX function_location IF NOT EXISTS FOR (f:Function) ON (f.path, f.line_number);
CREATE INDEX class_location IF NOT EXISTS FOR (k:Class) ON (k.path, k.line_number);

// write_chunks: MERGE (c:Chunk {path, chunk_index}); context export filters by start_line
CREATE CONSTRAINT chunk_identity IF NOT EXISTS FOR (c:Chunk) REQUIRE (c.path, c.chunk_index) IS UNIQUE;
CREATE INDEX chunk_start IF NOT EXISTS FOR (c:Chunk) ON (c.path, c.start_line);

// lsp_calls: MERGE (e:ExternalFunction {qualified_name})
CREATE CONSTRAINT external_function_identity IF NOT EXISTS FOR (e:ExternalFunction) REQUIRE e.qualified_name IS UNIQUE;

// structure: MERGE (m:Module {name}); one node per package/file module, and
// package modules own their submodules, so the layer is a tree, not a flat list.
CREATE CONSTRAINT module_identity IF NOT EXISTS FOR (m:Module) REQUIRE m.name IS UNIQUE;

// structure: MERGE (k:ExternalClass {name}) for raised and inherited exceptions
CREATE CONSTRAINT external_class_identity IF NOT EXISTS FOR (k:ExternalClass) REQUIRE k.name IS UNIQUE;

// Unchanged from the CGC schema, listed here because they are load-bearing:
//   File(path) unique, Repository(path) unique, Directory(path) unique,
//   Function(name, path, line_number, occurrence_index) unique,
//   Class(name, path, line_number, occurrence_index) unique.
