from django.db import migrations, models

import materiel.validators


class Migration(migrations.Migration):

    dependencies = [
        ('materiel', '0003_annualmaterialneed'),
    ]

    operations = [
        migrations.AlterField(
            model_name='reception',
            name='justificatif',
            field=models.FileField(
                blank=True,
                upload_to='justificatifs/receptions/',
                validators=[materiel.validators.validate_upload],
            ),
        ),
        migrations.AlterField(
            model_name='stockmovement',
            name='document',
            field=models.FileField(
                blank=True,
                upload_to='justificatifs/mouvements/',
                validators=[materiel.validators.validate_upload],
            ),
        ),
    ]
