from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('mensajeria', '0002_msjconversacion_requiere_apoyo'),
    ]

    operations = [
        migrations.AddField(
            model_name='msjconversacion',
            name='pendiente_respuesta',
            field=models.BooleanField(default=False),
        ),
    ]
