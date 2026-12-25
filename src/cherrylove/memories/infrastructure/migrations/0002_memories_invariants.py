from django.db import migrations

# DATA-001 §4: the targets of the composite FKs, so a memory can only link inside its couple.
ADD_COUPLE_UNIQUES = """
ALTER TABLE memories_place ADD CONSTRAINT memories_place_couple_id_key UNIQUE (couple_id, id);
ALTER TABLE memories_song ADD CONSTRAINT memories_song_couple_id_key UNIQUE (couple_id, id);
"""

DROP_COUPLE_UNIQUES = """
ALTER TABLE memories_song DROP CONSTRAINT memories_song_couple_id_key;
ALTER TABLE memories_place DROP CONSTRAINT memories_place_couple_id_key;
"""

# DATA-001 §1: the author must be a member of the row's couple.
ADD_AUTHOR_MEMBERSHIP_FKS = """
ALTER TABLE memories_place
    ADD CONSTRAINT memories_place_author_membership_fk
    FOREIGN KEY (couple_id, author_id)
    REFERENCES identity_couple_membership (couple_id, user_id)
    ON DELETE RESTRICT;
ALTER TABLE memories_song
    ADD CONSTRAINT memories_song_author_membership_fk
    FOREIGN KEY (couple_id, author_id)
    REFERENCES identity_couple_membership (couple_id, user_id)
    ON DELETE RESTRICT;
ALTER TABLE memories_memory
    ADD CONSTRAINT memories_memory_author_membership_fk
    FOREIGN KEY (couple_id, author_id)
    REFERENCES identity_couple_membership (couple_id, user_id)
    ON DELETE RESTRICT;
"""

DROP_AUTHOR_MEMBERSHIP_FKS = """
ALTER TABLE memories_memory DROP CONSTRAINT memories_memory_author_membership_fk;
ALTER TABLE memories_song DROP CONSTRAINT memories_song_author_membership_fk;
ALTER TABLE memories_place DROP CONSTRAINT memories_place_author_membership_fk;
"""

# DATA-001 §4: the column list keeps couple_id when the linked row is hard deleted.
ADD_LINK_FKS = """
ALTER TABLE memories_memory
    ADD CONSTRAINT memories_memory_song_fk
    FOREIGN KEY (couple_id, song_id)
    REFERENCES memories_song (couple_id, id)
    ON DELETE SET NULL (song_id);
ALTER TABLE memories_memory
    ADD CONSTRAINT memories_memory_place_fk
    FOREIGN KEY (couple_id, place_id)
    REFERENCES memories_place (couple_id, id)
    ON DELETE SET NULL (place_id);
"""

DROP_LINK_FKS = """
ALTER TABLE memories_memory DROP CONSTRAINT memories_memory_place_fk;
ALTER TABLE memories_memory DROP CONSTRAINT memories_memory_song_fk;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("memories", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(ADD_COUPLE_UNIQUES, DROP_COUPLE_UNIQUES),
        migrations.RunSQL(ADD_AUTHOR_MEMBERSHIP_FKS, DROP_AUTHOR_MEMBERSHIP_FKS),
        migrations.RunSQL(ADD_LINK_FKS, DROP_LINK_FKS),
    ]
