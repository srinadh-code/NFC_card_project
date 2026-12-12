from django.db import migrations, models


def preserve_review_destinations(apps, schema_editor):
    Recipient = apps.get_model("orders", "OrderRecipient")
    Profile = apps.get_model("profiles", "Profile")
    alias = schema_editor.connection.alias
    profiles = {p.user_id: p for p in Profile.objects.using(alias).exclude(google_review_url="", google_review_business_name="")}
    Item = apps.get_model("orders", "OrderItem")
    types = {}
    for order_id, card_type in Item.objects.using(alias).values_list("order_id", "card_type"):
        types.setdefault(order_id, set()).add(card_type)
    seen = set()
    for row in Recipient.objects.using(alias).filter(card_type__in=("REVIEW", "")).order_by("pk").iterator():
        if not row.card_type and types.get(row.order_id) != {"REVIEW"}:
            continue
        key = (row.order_id, row.shared_group) if row.profile_configuration == "SHARED" else ("individual", row.pk)
        if key in seen:
            continue
        seen.add(key)
        profile = profiles.get(row.user_id)
        if profile:
            Recipient.objects.using(alias).filter(pk=row.pk).update(
                review_business_name=profile.google_review_business_name, review_url=profile.google_review_url,
            )


class Migration(migrations.Migration):
    dependencies = [("orders", "0022_orderitem_repeat_source_orderrecipient_repeat_source_and_more")]
    operations = [
        migrations.AddField(model_name="orderrecipient", name="review_business_name", field=models.CharField(max_length=150, blank=True, default="")),
        migrations.AddField(model_name="orderrecipient", name="review_url", field=models.URLField(max_length=2048, blank=True, default="")),
        migrations.RunPython(preserve_review_destinations, migrations.RunPython.noop),
    ]
