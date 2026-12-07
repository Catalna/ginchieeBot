-- Seed an interaction timestamp for existing accounts from their latest user
-- message; fall back to account creation for users without conversation history.
INSERT INTO user_interactions (user_id, last_interaction_at, updated_at)
SELECT
    u.user_id,
    COALESCE(MAX(c.created_at) FILTER (WHERE c.role = 'user'), u.created_at),
    now()
FROM users AS u
LEFT JOIN conversations AS c ON c.user_id = u.user_id
GROUP BY u.user_id, u.created_at
ON CONFLICT (user_id) DO NOTHING;
