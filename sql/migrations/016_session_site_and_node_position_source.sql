-- Record the operator-described test site and network-node coordinate source.
ALTER TABLE test_sessions
  ADD COLUMN IF NOT EXISTS test_site VARCHAR(120) NULL;

ALTER TABLE network_nodes
  ADD COLUMN IF NOT EXISTS position_source VARCHAR(24) NULL,
  ADD COLUMN IF NOT EXISTS position_accuracy_m DECIMAL(8,2) NULL;
