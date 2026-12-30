import django.db.models.deletion
from django.db import migrations, models


def add_what_is_missing(apps, schema_editor):
    """Create the column and the table, but skip anything that already exists.

    The live database got them from a migration that was run from a local
    computer and never committed. A plain AddField fails there with "column
    already exists". On an empty database this does the same as AddField and
    CreateModel.
    """
    connection = schema_editor.connection

    def columns(table):
        with connection.cursor() as cursor:
            return {c.name for c in connection.introspection.get_table_description(cursor, table)}

    def add_missing_columns(model):
        existing = columns(model._meta.db_table)
        for field in model._meta.local_fields:
            if field.column not in existing:
                schema_editor.add_field(model, field)

    add_missing_columns(apps.get_model("subscriptions", "Subscription"))

    price = apps.get_model("subscriptions", "SubscriptionPrice")
    if price._meta.db_table in connection.introspection.table_names():
        add_missing_columns(price)
    else:
        schema_editor.create_model(price)


class Migration(migrations.Migration):

    dependencies = [
        ("subscriptions", "0007_rename_subscription_m2m_fields"),
    ]

    operations = [
        # Tell Django about the change here, and make it in the database below.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name="subscription",
                    name="stripe_id",
                    field=models.CharField(blank=True, max_length=120, null=True),
                ),
                migrations.CreateModel(
                    name="SubscriptionPrice",
                    fields=[
                        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                        ("stripe_id", models.CharField(blank=True, max_length=120, null=True)),
                        ("interval", models.CharField(choices=[("month", "Monthly"), ("year", "Yearly")], default="month", max_length=120)),
                        ("price", models.DecimalField(decimal_places=2, default=99.99, max_digits=10)),
                        ("subscription", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to="subscriptions.subscription")),
                    ],
                ),
            ],
        ),
        migrations.RunPython(add_what_is_missing, migrations.RunPython.noop),
    ]
