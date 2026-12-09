-- Experiment/cache store for the code-intelligence bench.
-- Target: SQL Server 2025, separate database (e.g. deepwiki_lab).

CREATE TABLE experiments (
    id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY DEFAULT NEWID(),
    name NVARCHAR(200) NOT NULL,
    git_commit CHAR(40) NULL,
    created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE TABLE arms (
    id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY DEFAULT NEWID(),
    experiment_id UNIQUEIDENTIFIER NOT NULL REFERENCES experiments(id),
    name NVARCHAR(200) NOT NULL,
    config_json NVARCHAR(MAX) NOT NULL,
    cache_key CHAR(64) NULL
);

CREATE TABLE queries (
    id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY DEFAULT NEWID(),
    experiment_id UNIQUEIDENTIFIER NOT NULL REFERENCES experiments(id),
    ordinal INT NOT NULL,
    text NVARCHAR(MAX) NOT NULL,
    expected_json NVARCHAR(MAX) NULL
);

CREATE TABLE candidates (
    id BIGINT IDENTITY PRIMARY KEY,
    query_id UNIQUEIDENTIFIER NOT NULL REFERENCES queries(id),
    arm_id UNIQUEIDENTIFIER NOT NULL REFERENCES arms(id),
    rank INT NOT NULL,
    path NVARCHAR(512) NOT NULL,
    start_line INT NULL,
    end_line INT NULL,
    vector_score FLOAT NULL,
    matched BIT NOT NULL
);

CREATE TABLE reranks (
    id BIGINT IDENTITY PRIMARY KEY,
    query_id UNIQUEIDENTIFIER NOT NULL REFERENCES queries(id),
    arm_id UNIQUEIDENTIFIER NOT NULL REFERENCES arms(id),
    model NVARCHAR(100) NOT NULL,
    doc_hash CHAR(64) NOT NULL,
    rank INT NOT NULL,
    score FLOAT NOT NULL,
    tokens INT NULL
);

CREATE TABLE answers (
    id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY DEFAULT NEWID(),
    query_id UNIQUEIDENTIFIER NOT NULL REFERENCES queries(id),
    arm_id UNIQUEIDENTIFIER NOT NULL REFERENCES arms(id),
    model NVARCHAR(100) NOT NULL,
    text NVARCHAR(MAX) NOT NULL,
    citations_json NVARCHAR(MAX) NULL,
    usage_json NVARCHAR(MAX) NULL
);

CREATE TABLE judgments (
    id BIGINT IDENTITY PRIMARY KEY,
    answer_id UNIQUEIDENTIFIER NOT NULL REFERENCES answers(id),
    ordinal INT NOT NULL,
    claim NVARCHAR(MAX) NOT NULL,
    label NVARCHAR(20) NOT NULL,
    support FLOAT NULL,
    contradicts FLOAT NULL,
    checkable FLOAT NULL,
    tokens INT NULL
);

-- Content-addressed cache. text_hash/doc_hash are sha256 hex.

CREATE TABLE cache_embeddings (
    text_hash CHAR(64) NOT NULL,
    model NVARCHAR(100) NOT NULL,
    input_type NVARCHAR(20) NOT NULL,
    dims INT NOT NULL,
    vector VARBINARY(MAX) NOT NULL,
    tokens INT NULL,
    created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_cache_embeddings PRIMARY KEY (text_hash, model, input_type, dims)
);

CREATE TABLE cache_rerank (
    query_hash CHAR(64) NOT NULL,
    doc_hash CHAR(64) NOT NULL,
    model NVARCHAR(100) NOT NULL,
    prompt_hash CHAR(64) NOT NULL,
    score FLOAT NOT NULL,
    tokens INT NULL,
    created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_cache_rerank PRIMARY KEY (query_hash, doc_hash, model, prompt_hash)
);

CREATE TABLE cache_generation (
    question_hash CHAR(64) NOT NULL,
    context_hash CHAR(64) NOT NULL,
    model NVARCHAR(100) NOT NULL,
    prompt_hash CHAR(64) NOT NULL,
    answer NVARCHAR(MAX) NOT NULL,
    citations_json NVARCHAR(MAX) NULL,
    usage_json NVARCHAR(MAX) NULL,
    created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_cache_generation PRIMARY KEY (question_hash, context_hash, model, prompt_hash)
);

CREATE TABLE cache_judgments (
    claim_hash CHAR(64) NOT NULL,
    passages_hash CHAR(64) NOT NULL,
    model NVARCHAR(100) NOT NULL,
    answers_json NVARCHAR(MAX) NOT NULL,
    tokens INT NULL,
    created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_cache_judgments PRIMARY KEY (claim_hash, passages_hash, model)
);

CREATE TABLE query_results (
    id BIGINT IDENTITY PRIMARY KEY,
    query_id UNIQUEIDENTIFIER NOT NULL REFERENCES queries(id),
    arm_id UNIQUEIDENTIFIER NOT NULL REFERENCES arms(id),
    vector_rank INT NULL,
    rerank_rank INT NULL,
    metric FLOAT NULL
);
