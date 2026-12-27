ALTER TABLE auth.roles ADD COLUMN description text NOT NULL DEFAULT '';
-- what one person may do besides what their roles allow
ALTER TABLE auth.users ADD COLUMN permissions text[] NOT NULL DEFAULT '{}';
