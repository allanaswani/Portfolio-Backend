"""Feedback product type: the bank's product (product_mapping.product_description, up to 255 characters) instead
of Deposit / Loan / Both. Widening a varchar keeps every existing row as it is."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('portfolio', '0005_alter_profile_branch'),
    ]

    operations = [
        migrations.AlterField(
            model_name='feedback',
            name='product_type',
            field=models.CharField(max_length=255),
        ),
        migrations.AlterField(
            model_name='historicalfeedback',
            name='product_type',
            field=models.CharField(max_length=255),
        ),
    ]
