"""Join the FORS already-computed preset (0019) and the measurement files migrations."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("manuspectrum", "0019_fors_reflectance_preset"),
        ("manuspectrum", "0021_measurement_files_workflow"),
    ]

    operations = []
