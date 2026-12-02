"""Analyses batches: run kind and options, batch rows, per-person settings, item nature."""

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("manuspectrum", "0021_measurement_files_workflow"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="measurementitem",
            name="nature",
            field=models.CharField(
                choices=[
                    ("measure", "measure"),
                    ("table", "table"),
                    ("annotations", "annotations"),
                    ("image", "image"),
                    ("document", "document"),
                    ("ignored", "ignored"),
                ],
                default="measure",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="measurementrun",
            name="kind",
            field=models.CharField(
                choices=[("files", "files"), ("analyses", "analyses")],
                default="files",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="measurementrun",
            name="options",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.CreateModel(
            name="AnalysisRow",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, primary_key=True, serialize=False
                    ),
                ),
                ("position", models.PositiveIntegerField()),
                (
                    "kind",
                    models.CharField(
                        choices=[("point", "point"), ("imaging", "imaging")],
                        default="point",
                        max_length=16,
                    ),
                ),
                ("key", models.CharField(max_length=96)),
                (
                    "origin",
                    models.CharField(
                        choices=[
                            ("sources", "sources"),
                            ("existing", "existing"),
                            ("typed", "typed"),
                        ],
                        max_length=16,
                    ),
                ),
                ("analysis_id", models.UUIDField(blank=True, null=True)),
                ("anchors", models.JSONField(blank=True, default=list)),
                ("cells", models.JSONField(blank=True, default=dict)),
                (
                    "state",
                    models.CharField(
                        choices=[
                            ("draft", "draft"),
                            ("ready", "ready"),
                            ("written", "written"),
                            ("failed", "failed"),
                            ("undone", "undone"),
                        ],
                        default="draft",
                        max_length=16,
                    ),
                ),
                ("written", models.JSONField(blank=True, default=dict)),
                ("error", models.CharField(blank=True, max_length=32)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "run",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="rows",
                        to="manuspectrum.measurementrun",
                    ),
                ),
            ],
            options={
                "db_table": "ms_analysis_row",
            },
        ),
        migrations.AddField(
            model_name="measurementitem",
            name="row",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="files",
                to="manuspectrum.analysisrow",
            ),
        ),
        migrations.CreateModel(
            name="AnalysisSetting",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("column", "column"),
                            ("word", "word"),
                            ("priority", "priority"),
                        ],
                        max_length=16,
                    ),
                ),
                ("key", models.CharField(max_length=200)),
                ("value", models.JSONField()),
                ("last_used_at", models.DateTimeField(blank=True, null=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="analysis_settings",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "ms_analysis_setting",
            },
        ),
        migrations.AddIndex(
            model_name="analysisrow",
            index=models.Index(
                fields=["run", "position"], name="ms_analysis_row_run_pos_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="analysisrow",
            constraint=models.UniqueConstraint(
                fields=("run", "key"), name="ms_analysis_row_run_key_uniq"
            ),
        ),
        migrations.AddConstraint(
            model_name="analysissetting",
            constraint=models.UniqueConstraint(
                fields=("user", "kind", "key"), name="ms_analysis_setting_uniq"
            ),
        ),
    ]
