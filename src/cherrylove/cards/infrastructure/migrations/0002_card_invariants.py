from django.db import migrations

# DATA-001 §1: the author must be a member of the card's couple.
ADD_AUTHOR_MEMBERSHIP_FK = """
ALTER TABLE cards_card
    ADD CONSTRAINT cards_card_author_membership_fk
    FOREIGN KEY (couple_id, author_id)
    REFERENCES identity_couple_membership (couple_id, user_id)
    ON DELETE RESTRICT;
"""

DROP_AUTHOR_MEMBERSHIP_FK = "ALTER TABLE cards_card DROP CONSTRAINT cards_card_author_membership_fk;"

# REQ-F-CARD-07, DATA-001 §4. OLD, not NEW: one UPDATE may edit and publish at the same time.
ADD_PUBLISHED_READ_ONLY = """
CREATE FUNCTION cards_card_published_read_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.published_at IS NOT NULL AND (
        NEW.body_enc IS DISTINCT FROM OLD.body_enc
        OR NEW.publish_at IS DISTINCT FROM OLD.publish_at
        OR NEW.deleted_at IS DISTINCT FROM OLD.deleted_at
    ) THEN
        RAISE EXCEPTION 'a published card is read-only (REQ-F-CARD-07)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER cards_card_published_read_only
    BEFORE UPDATE ON cards_card
    FOR EACH ROW EXECUTE FUNCTION cards_card_published_read_only();
"""

DROP_PUBLISHED_READ_ONLY = """
DROP TRIGGER cards_card_published_read_only ON cards_card;
DROP FUNCTION cards_card_published_read_only();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("cards", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(ADD_AUTHOR_MEMBERSHIP_FK, DROP_AUTHOR_MEMBERSHIP_FK),
        migrations.RunSQL(ADD_PUBLISHED_READ_ONLY, DROP_PUBLISHED_READ_ONLY),
    ]
