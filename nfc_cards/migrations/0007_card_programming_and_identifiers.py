from django.db import migrations, models
from django.db.models.functions import Lower


def check_identifiers(apps, schema_editor):
    Card = apps.get_model("nfc_cards", "NfcCard")
    for field in ("uid", "serial_number"):
        duplicates = Card.objects.using(schema_editor.connection.alias).annotate(
            folded=Lower(field),
        ).values("folded").annotate(total=models.Count("pk")).filter(total__gt=1)
        if duplicates.exists():
            raise RuntimeError(f"Case-insensitive duplicate NFC {field} values exist. Review those inventory records before migrating; no records were changed.")


class Migration(migrations.Migration):
    dependencies = [("nfc_cards", "0006_alter_nfccard_card_type")]
    operations = [
        migrations.RunPython(check_identifiers, migrations.RunPython.noop),
        migrations.AddField(model_name="nfccard", name="programmed_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddConstraint(model_name="nfccard", constraint=models.UniqueConstraint(Lower("uid"), name="unique_nfc_uid_casefold")),
        migrations.AddConstraint(model_name="nfccard", constraint=models.UniqueConstraint(Lower("serial_number"), name="unique_nfc_serial_casefold")),
    ]
