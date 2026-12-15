-- 0007_food_log_unit.sql
-- Keep the portion unit the user spoke in ("porsi", "potong", ...) next to the
-- gram estimate, so a correction can show what was originally recorded.
ALTER TABLE food_logs ADD COLUMN IF NOT EXISTS unit TEXT;
