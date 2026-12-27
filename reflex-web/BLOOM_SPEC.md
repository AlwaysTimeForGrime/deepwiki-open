This document serves as a comprehensive functional specification and capability breakdown of **Neo4j Bloom** (specifically referencing the v2.x series architecture current through late 2026). It is structured specifically to allow for feature-parity mapping and competitive benchmarking against rival graph visualization and link-analysis platforms (such as Linkurious Enterprise, GraphAware Hume, Cambridge Intelligence KeyLines/ReGraph, yFiles, or TigerGraph GraphStudio).

______________________________________________________________________

## 1. Architectural Overview & Deployment Topology

Neo4j Bloom is a codeless graph visualization, exploration, and communication client designed to translate native property graphs into intuitive business representations. It operates on a two-tier architecture:

1. **The Bloom Client (Frontend Application):** A high-performance, WebGL/GPU-accelerated graphical user interface responsible for physics simulation, rendering, user interaction, natural-language query parsing, and state management.
1. **The Bloom Server Plugin (Backend Extension):** A database-level runtime plugin required for Enterprise environments. It provides persistent storage (storing Perspectives and Scenes directly inside the Neo4j graph), Role-Based Access Control (RBAC), licensing enforcement, and multi-user sharing capabilities.

### Deployment Modes

- **Server-Hosted Web App:** Deployed directly alongside the Neo4j DBMS via the Bloom server plugin and accessed via standard web browsers, requiring zero local client installation.
- **Neo4j Aura Console (Cloud):** Natively integrated into Neo4j’s managed cloud platform (AuraDB/AuraDS) as the primary visualization interface.
- **Neo4j Desktop:** Bundled as a free local application for developers querying local DBMS instances.
- **Standalone Web App (`bloom.neo4j.io`):** Note: *Per Neo4j 2.39 deprecation schedules, standalone versions of Bloom are deprecated effective January 1, 2027, consolidating users onto integrated Aura, Server-hosted, or Desktop/Workspace environments.*

______________________________________________________________________

## 2. The Semantic Layer: Perspectives

The core abstraction mechanism in Neo4j Bloom is the **Perspective**. A Perspective defines a business-domain lens overlaid onto the raw physical schema of the Neo4j database.

### Functional Capabilities of Perspectives

- **Schema Mapping & Aliasing:** Translates developer-centric node labels and relationship types into human-readable business terminology (e.g., mapping a `:CUST_REC` label to a Category named `Customer`).
- **Category & Relationship Scoping:** Administrators can selectively expose or hide specific node labels, relationship types, and property keys. This allows a single physical database to power multiple tailored Perspectives (e.g., a *Fraud Investigation Perspective* vs. a *Marketing Attribution Perspective*).
- **Automated Database Scans:** Bloom can execute sampling scans against the underlying database to auto-generate categories, detect relationship topologies, infer property data types (string, integer, float, boolean, temporal, spatial), and build search indexes.
- **Perspective Refresh:** Supports manual or scheduled schema synchronization when new labels or properties are ingested into the underlying Neo4j DBMS.
- **Data Import/Export (Portability):** Perspectives can be serialized and exported/imported as JSON files for backup, version control, or promotion across dev/staging/production environments.
- **Role-Based Access Control (RBAC):** In Enterprise deployments, Perspectives are bound to Neo4j native security roles. Users only see Perspectives assigned to their authenticated role, enforcing strict read/write boundaries at the visualization layer.

______________________________________________________________________

## 3. Search, Querying & Pattern Discovery

Bloom replaces raw Cypher query authoring with three progressively advanced discovery mechanisms, ensuring accessibility for non-technical business users while preserving full expressive power for engineers.

### A. Near-Natural Language Graph Pattern Search

- **Tokenized Auto-Complete:** As a user types into the Search Bar, Bloom evaluates the input against the active Perspective’s Categories, Relationship Types, and indexed property values (case-insensitive matching).
- **Visual Pattern Construction:** Users construct multi-hop graph patterns sequentially using chip-based tokens (e.g., `[Person]` $\rightarrow$ `[ACTED_IN]` $\rightarrow$ `[Movie]`).
- **Implicit Any-Path Traversal:** Supports wildcard relationship matching between two categories (e.g., finding all connections between two specific entities regardless of intermediate relationship types).
- **Full-Text Index Integration:** Automatically leverages Neo4j full-text Lucene indexes (when configured) to perform fuzzy and substring matching across large text properties.

### B. Search Phrases (Parameterized Cypher Templates)

- **Template Authoring:** Developers author parameterized Cypher queries, bind them to natural-language phrases containing `$parameter` variables (e.g., *"Find transactions over `$amount` linked to `$account_id`"*), and save them inside the Perspective.
- **Dynamic Parameter Suggestions:** Developers can define a secondary "Suggestion Cypher Query" for each parameter, populating a live dropdown menu of valid database values for the end user.
- **User Execution:** Non-technical users execute complex graph algorithms, aggregations, or multi-hop filters simply by selecting the phrase and filling in the blank fields.

### C. Scene Actions (Contextual Query Execution)

- **Node/Relationship-Bound Cypher:** Custom Cypher queries can be bound directly to the right-click context menu of specific Categories or Relationship Types.
- **Dynamic Selection Injection:** When a user highlights one or more nodes in the Scene and triggers a Scene Action, Bloom dynamically injects the array of selected node IDs (`$nodes`) into the Cypher query, executing context-specific expansion or mutation logic on demand.

______________________________________________________________________

## 4. Visualization Engine, Layouts & Rendering

Bloom’s workspace is called the **Scene**. It is engineered to balance high-density rendering performance with aesthetic readability.

### Layout Algorithms

- **Force-Based Layout 1 (GPU-Accelerated):** Utilizes WebGL/GPU shaders to calculate physics simulations at scale. It renders dense, compact clusters rapidly and handles large visual subgraphs smoothly.
- **Force-Based Layout 2 (CPU/Spread-Out):** A non-GPU-accelerated force simulation optimized for smaller graphs where maximum spatial separation and readability of edge labels are prioritized over raw speed.
- **Hierarchical Layout:** Arranges nodes in top-down, bottom-up, left-right, or right-left directed tiers, ideal for supply chains, org charts, dependency trees, and lineage flows.
- **Coordinate Pinning & Manual Positioning:** Users can drag individual or multi-selected nodes to arbitrary coordinates; pinned positions can be preserved across layout recalculations.

### Visual Encoding & Data-Driven Styling

- **Static Category Styling:** Assign default node colors, geometric icons (built-in library + custom URL/SVG icon support), node radius sizes, and relationship stroke widths/colors per Category or Relationship Type.

- **Property-Based Rule Styling:** Users can define conditional styling rules evaluated dynamically against node/relationship properties. Rule types include:

- *Exact Match:* Apply a specific color/icon if `status == "FLAGGED"`.

- *Range-Based (Continuous Gradient):* Map numerical properties (e.g., `PageRank`, `transactionAmount`) to a continuous color spectrum or proportional node size scaling.

- *Unique Values:* Automatically assign distinct categorical colors across discrete property values.

- **Caption Configuration:** Multi-property node captions with automatic text truncation and dynamic font scaling relative to node zoom level.

### UI Overlays & Workspaces

- **Legend Panel:** Displays active Categories and Relationship Types present in the current Scene, counts of visible elements, and quick-access styling controls.
- **Inspector & Card List:** A floating or docked panel displaying tabular/card-based property views of currently selected nodes or relationships, enabling rapid reading without losing spatial context.
- **Mini-Map:** Provides an interactive viewport radar in the corner of the screen for navigating large canvases, complete with zoom percentage indicators and "Fit to Screen" triggers.
- **Presentation Mode:** Strips away administrative drawers and search chrome, maximizing canvas real estate for executive briefings and live storytelling.

______________________________________________________________________

## 5. Interactive Exploration & Graph Manipulation

Bloom provides a comprehensive suite of direct-manipulation mechanics via mouse/keyboard gestures and right-click context menus.

- **Incremental Expansion:** Double-clicking a node expands all connected neighbors. Via context menus, users can perform *Selective Expansion*—choosing to traverse only specific relationship types or target categories to prevent "hairball" graph explosions.

- **Shortest Path Calculation:** Selecting any two nodes and invoking *Shortest Path* triggers a backend shortest-path traversal (up to 20 hops by default) and highlights the resulting connecting path directly in the Scene.

- **Reveal Relationships:** Automatically queries the database for hidden edges existing between nodes already visible in the Scene, exposing latent connections without pulling in new nodes.

- **Selection Management:**

- *Lasso / Rubber-Band Selection:* Dragging a bounding box to select clusters.

- *Select Related Nodes:* Expands selection to immediate 1-hop neighbors of the active selection.

- *Invert Selection:* Reverses selected vs. unselected elements.

- *Dismiss Elements:* Removes unselected, selected, or orphaned/single nodes from the local canvas without deleting them from the underlying database.

- **Node Grouping (Super-Nodes):** Users can visually collapse clusters of selected nodes sharing common properties or relationships into aggregate "Group" nodes to simplify complex topologies while retaining edge connectivity indicators.

______________________________________________________________________

## 6. Filtering & Temporal/Numerical Slicing

To isolate signal from noise without re-running database queries, Bloom executes client-side visual filtering and slicing.

### A. Filter Drawer

- Construct complex boolean filter rules across visible node categories and relationship types using property operators (`equals`, `contains`, `greater than`, `less than`, `is null`, temporal comparisons).
- Includes timezone normalization controls (converting timestamps to local time, UTC/Zulu `+00:00`, or a user-specified region).
- Non-matching elements can be either faded out (maintaining context) or hidden completely from the canvas.

### B. The Slicer (Temporal & Numerical Histogram Playback)

- **Distribution Histograms:** Users select up to five parallel compound properties (e.g., `Order.orderDate`, `Product.unitsInStock`, or GDS centrality scores). Bloom renders interactive distribution histograms for each.
- **Dynamic Windowing:** Resizing or dragging the selection bracket across the histogram dynamically slices the Scene in real time, displaying only elements falling within the selected numeric or temporal bounds.
- **Playback Animation Mode:** Automates temporal or numerical storytelling with configurable playback speeds and three windowing modes:

1. *Slide Range to End:* Keeps the window width fixed and slides it forward chronologically across the axis.
1. *Start of Range to End:* Anchors the start point and expands the window cumulatively to show growth over time.
1. *Within Range:* Shrinks the active range inward toward the end anchor.

______________________________________________________________________

## 7. Graph Data Science (GDS) Integration

Bloom integrates directly with the **Neo4j Graph Data Science (GDS)** library (when installed on the connected server), allowing analysts to execute graph algorithms visually and write results back to the Scene:

- **Supported Algorithm Categories:** Typically exposes key centrality (e.g., PageRank, Degree Centrality) and community detection (e.g., Louvain) algorithms via dedicated UI controls.
- **Transient Property Storage:** GDS execution results (scores, community IDs) are injected directly into the client-side Scene as temporary properties without requiring write permissions or mutating the production database.
- **Immediate Visual Binding:** Once calculated, GDS scores immediately become available inside Rule-Based Styling (e.g., scaling node sizes by PageRank) and the Slicer histogram.

______________________________________________________________________

## 8. Data Mutation & CRUD Editing

For users granted explicit write privileges by the underlying Neo4j DBMS, Bloom acts as a visual graph editor:

- **Node Creation:** Instantiate new nodes directly on the canvas, assigning one or more labels and populating property key-value pairs.
- **Relationship Creation:** Drag-and-drop or context-menu link creation between existing visible nodes, defining relationship direction, type, and properties.
- **Property Editing:** Inline modification, addition, or deletion of node and relationship properties via the Inspector panel, committed directly to the database via Cypher transactions.
- **Deletion:** Permanent removal of nodes/relationships from the Neo4j DBMS (distinct from simply *dismissing* them from the local Scene).

______________________________________________________________________

## 9. Persistence, Collaboration & Export

- **Scene Persistence:** Users can save the exact state of their current exploration—including visible nodes/relationships, manual coordinate pins, active Perspective, Slicer ranges, and styling rules—as a named **Scene**.
- **Enterprise Scene Sharing:** With the Bloom Server plugin, Scenes are stored inside the Neo4j database and can be shared with specific Neo4j RBAC roles.
- **Image Export:** Generates high-resolution `.png` screenshots of the active Scene canvas for reports and slide decks.
- **Tabular Data Export:** Exports the currently visible subgraph's nodes and relationships (including properties) as structured `.csv` files for downstream ingestion into BI tools, spreadsheets, or Python notebooks.

______________________________________________________________________

## 10. Competitor Capability Benchmarking Matrix

Use the checklist below to map Neo4j Bloom’s exact functional footprint against competing platforms (e.g., Linkurious Enterprise, GraphAware Hume, TigerGraph GraphStudio, KeyLines):

| Functional Domain              | Neo4j Bloom Capability Status               | Benchmark Criteria / Differentiator Notes                                                                                                                            |
| ------------------------------ | ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Semantic Layer**             | Native (`Perspectives`)                     | Schema aliasing, label hiding, RBAC-scoped views.                                                                                                                    |
| **No-Code Querying**           | Native (`Search Bar`)                       | Natural-language chip builder + auto-complete.                                                                                                                       |
| **Custom Query Injection**     | Native (`Search Phrases` & `Scene Actions`) | Parameterized Cypher bound to UI search or context menus.                                                                                                            |
| **Physics / Layouts**          | GPU Force, CPU Force, Hierarchical          | Does *not* include native geospatial/GIS map overlays out of the box (unlike Linkurious/KeyLines).                                                                   |
| **Temporal Analytics**         | Native (`Slicer`)                           | Up to 5 parallel histogram ranges with playback animation.                                                                                                           |
| **Case Management / Alerting** | **Not Native**                              | Lacks built-in automated rule-based alert queues, investigative case workflows, or analyst collaboration comments (core strengths of Hume/Linkurious).               |
| **Graph Algorithms**           | Integrated (`GDS Plugin`)                   | Executes centrality/community algorithms visually; binds scores directly to node sizing/color.                                                                       |
| **CRUD / Data Editing**        | Native (Permission-gated)                   | Create/edit/delete nodes, edges, and properties directly on canvas.                                                                                                  |
| **Embeddability / SDK**        | Limited                                     | Designed as an end-user application; lacks a customizable JavaScript visualization SDK for embedding inside third-party React/Angular apps (unlike KeyLines/yFiles). |
| **Backend Database Support**   | Neo4j Exclusive                             | Tightly coupled to Neo4j DBMS & Cypher; vendor-locked compared to multi-database tools like Linkurious or KeyLines.                                                  |
