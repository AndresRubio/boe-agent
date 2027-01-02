-- 0050_grants_by_beneficiary_nif.sql
--
-- An index on the NIF of the current grants. A dossier starts from the NIF inside its key
-- (`db/dossier.py`), and without this index it read the whole table for each of its three grant figures.
-- Grants without a NIF stay out of it: `grants_person_id_without_nif_current_idx` already finds them.
-- No row is added, removed or changed.

CREATE INDEX grants_beneficiary_nif_current_idx ON grants (beneficiary_nif)
 WHERE valid_to IS NULL AND beneficiary_nif IS NOT NULL;
