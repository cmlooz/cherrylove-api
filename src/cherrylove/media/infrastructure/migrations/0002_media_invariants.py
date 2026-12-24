from django.db import migrations

# DATA-001 §1: the owner must be a member of the asset's couple.
ADD_OWNER_MEMBERSHIP_FK = """
ALTER TABLE media_asset
    ADD CONSTRAINT media_asset_owner_membership_fk
    FOREIGN KEY (couple_id, owner_id)
    REFERENCES identity_couple_membership (couple_id, user_id)
    ON DELETE RESTRICT;
"""

DROP_OWNER_MEMBERSHIP_FK = "ALTER TABLE media_asset DROP CONSTRAINT media_asset_owner_membership_fk;"


class Migration(migrations.Migration):
    dependencies = [
        ("media", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(ADD_OWNER_MEMBERSHIP_FK, DROP_OWNER_MEMBERSHIP_FK),
    ]
