from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        # The app role gets its DML grants from the default privileges (ADR-008 §4).
        ("shared", "0001_app_role_default_privileges"),
    ]

    operations = [
        migrations.CreateModel(
            name="BackofficeSetting",
            fields=[
                ("key", models.TextField(primary_key=True, serialize=False)),
                ("value", models.JSONField()),
            ],
            options={
                "db_table": "backoffice_setting",
            },
        ),
    ]
