from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import migrations, models


def consolidate_contact_email(apps, schema_editor):
    GeneralSettings = apps.get_model("website_content", "GeneralSettings")
    rows = GeneralSettings.objects.using(schema_editor.connection.alias)

    def valid(value):
        if not value:
            return False
        try:
            validate_email(value)
        except ValidationError:
            return False
        return True

    for row in rows.all().iterator():
        if not valid(row.support_email) and valid(row.site_email):
            rows.filter(pk=row.pk).update(support_email=row.site_email)


class Migration(migrations.Migration):
    dependencies = [("website_content", "0023_general_settings_singleton")]

    operations = [
        # Keep legacy storage intact; reversing must not erase contact updates.
        migrations.RunPython(consolidate_contact_email, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="generalsettings",
            name="site_email",
            field=models.EmailField(blank=True, default="", editable=False, max_length=254),
        ),
    ]
