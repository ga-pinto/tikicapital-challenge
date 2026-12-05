CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    balance_cents INTEGER NOT NULL DEFAULT 0 CHECK (balance_cents BETWEEN 0 AND 9000000000000),
    last_transaction_id INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE TABLE shared_groups (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE TABLE group_members (
    group_id INTEGER NOT NULL REFERENCES shared_groups(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    joined_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (group_id, user_id)
) STRICT;

CREATE INDEX group_members_by_user ON group_members(user_id, group_id);

CREATE TABLE group_expenses (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES shared_groups(id),
    paid_by_user_id INTEGER NOT NULL,
    description TEXT NOT NULL,
    total_cents INTEGER NOT NULL CHECK (total_cents BETWEEN 1 AND 9000000000000),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (id, group_id),
    FOREIGN KEY (group_id, paid_by_user_id) REFERENCES group_members(group_id, user_id)
) STRICT;

CREATE INDEX group_expenses_by_group ON group_expenses(group_id, id);

CREATE TABLE expense_splits (
    expense_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 0 AND 9000000000000),
    PRIMARY KEY (expense_id, user_id),
    FOREIGN KEY (expense_id, group_id) REFERENCES group_expenses(id, group_id),
    FOREIGN KEY (group_id, user_id) REFERENCES group_members(group_id, user_id)
) STRICT;

CREATE TABLE transactions (
    id INTEGER PRIMARY KEY,
    reference_code TEXT NOT NULL UNIQUE,
    from_account_id INTEGER REFERENCES accounts(id),
    to_account_id INTEGER NOT NULL REFERENCES accounts(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents BETWEEN 1 AND 9000000000000),
    type TEXT NOT NULL,
    context_note TEXT,
    group_id INTEGER REFERENCES shared_groups(id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (from_account_id IS NULL OR from_account_id <> to_account_id),
    CHECK (
        (type = 'DEPOSIT' AND from_account_id IS NULL AND group_id IS NULL)
        OR (type = 'TRANSFER' AND from_account_id IS NOT NULL AND group_id IS NULL)
        OR (type = 'GROUP_SETTLEMENT' AND from_account_id IS NOT NULL AND group_id IS NOT NULL)
    )
) STRICT;

CREATE INDEX transactions_by_source ON transactions(from_account_id, id DESC);
CREATE INDEX transactions_by_destination ON transactions(to_account_id, id DESC);
CREATE INDEX transactions_by_group ON transactions(group_id, id);

CREATE TRIGGER transactions_cannot_update
BEFORE UPDATE ON transactions
BEGIN
    SELECT RAISE(ABORT, 'immutable_transaction');
END;

CREATE TRIGGER transactions_cannot_delete
BEFORE DELETE ON transactions
BEGIN
    SELECT RAISE(ABORT, 'immutable_transaction');
END;

CREATE TRIGGER accounts_start_zero
BEFORE INSERT ON accounts
WHEN NEW.balance_cents <> 0 OR NEW.last_transaction_id <> 0
BEGIN
    SELECT RAISE(ABORT, 'account_must_start_at_zero');
END;

CREATE TRIGGER accounts_cannot_delete_with_history
BEFORE DELETE ON accounts
WHEN OLD.last_transaction_id <> 0
BEGIN
    SELECT RAISE(ABORT, 'account_has_history');
END;

CREATE TRIGGER accounts_protect_identity
BEFORE UPDATE OF id, user_id ON accounts
WHEN NEW.id <> OLD.id OR NEW.user_id <> OLD.user_id
BEGIN
    SELECT RAISE(ABORT, 'immutable_account_identity');
END;

CREATE TRIGGER accounts_require_transaction
BEFORE UPDATE OF balance_cents, last_transaction_id ON accounts
WHEN NEW.last_transaction_id <= OLD.last_transaction_id OR NOT EXISTS (
    SELECT 1 FROM transactions
     WHERE id = NEW.last_transaction_id
       AND (
           (to_account_id = OLD.id AND NEW.balance_cents = OLD.balance_cents + amount_cents)
           OR (from_account_id = OLD.id AND NEW.balance_cents = OLD.balance_cents - amount_cents)
       )
)
BEGIN
    SELECT RAISE(ABORT, 'balance_requires_transaction');
END;

CREATE TRIGGER transactions_apply_balance
AFTER INSERT ON transactions
BEGIN
    SELECT RAISE(ABORT, 'transaction_out_of_order')
      WHERE EXISTS (
          SELECT 1 FROM accounts
           WHERE id IN (NEW.from_account_id, NEW.to_account_id) AND last_transaction_id >= NEW.id
      );
    SELECT RAISE(ABORT, 'insufficient_funds')
      WHERE (SELECT balance_cents FROM accounts WHERE id = NEW.from_account_id) < NEW.amount_cents;
    SELECT RAISE(ABORT, 'balance_limit')
      WHERE (SELECT balance_cents FROM accounts WHERE id = NEW.to_account_id) > 9000000000000 - NEW.amount_cents;
    UPDATE accounts
       SET balance_cents = balance_cents - NEW.amount_cents, updated_at = NEW.created_at,
           last_transaction_id = NEW.id
     WHERE id = NEW.from_account_id;
    UPDATE accounts
       SET balance_cents = balance_cents + NEW.amount_cents, updated_at = NEW.created_at,
           last_transaction_id = NEW.id
     WHERE id = NEW.to_account_id;
END;
