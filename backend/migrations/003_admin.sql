ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'USER' CHECK (role IN ('USER', 'ADMIN'));

CREATE INDEX transactions_by_date ON transactions(created_at, id);
