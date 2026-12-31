"""Analyses batches: a row may be kept by an undo, a person remembers technique choices."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("manuspectrum", "0023_analysis_batches"),
    ]

    operations = [
        migrations.AlterField(
            model_name="analysisrow",
            name="state",
            field=models.CharField(
                choices=[
                    ("draft", "draft"),
                    ("ready", "ready"),
                    ("written", "written"),
                    ("failed", "failed"),
                    ("undone", "undone"),
                    ("kept", "kept"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="analysissetting",
            name="kind",
            field=models.CharField(
                choices=[
                    ("column", "column"),
                    ("word", "word"),
                    ("priority", "priority"),
                    ("technique", "technique"),
                ],
                max_length=16,
            ),
        ),
    ]
