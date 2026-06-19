CREATE TABLE IF NOT EXISTS submissions (
  id TEXT PRIMARY KEY,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  card_name TEXT,
  set_name TEXT,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS images (
  id TEXT PRIMARY KEY,
  submission_id TEXT REFERENCES submissions(id),
  path TEXT NOT NULL,
  role TEXT,
  width INT, height INT, bytes INT
);

CREATE TABLE IF NOT EXISTS appraisals (
  id TEXT PRIMARY KEY,
  submission_id TEXT REFERENCES submissions(id),
  role TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  rag_chunk_ids TEXT,
  raw_response TEXT,
  psa_10_probability REAL,
  ace_10_probability REAL,
  confidence TEXT,
  image_quality TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS final_grades (
  submission_id TEXT PRIMARY KEY REFERENCES submissions(id),
  status TEXT NOT NULL,
  psa_10_probability REAL,
  ace_10_probability REAL,
  reviewer_verdict TEXT,
  failure_modes TEXT,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS eval_runs (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  reference_card_id TEXT NOT NULL,
  expected_psa_10 INT,
  expected_ace_10 INT,
  predicted_psa_10 REAL,
  predicted_ace_10 REAL,
  failure_modes_detected TEXT,
  brier_psa REAL,
  brier_ace REAL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
