from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("credit_alm", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="RestructureSource",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(choices=[("profits", "Profits postings"), ("listing", "Credit's listing")],
                                            default="profits", max_length=10)),
                ("codes", models.JSONField(blank=True, default=list)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("updated_by", models.CharField(blank=True, default="", max_length=150)),
            ],
            options={"db_table": "credit_alm_restructure_source"},
        ),
    ]
