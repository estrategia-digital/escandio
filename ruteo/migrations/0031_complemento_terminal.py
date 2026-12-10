from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ruteo', '0030_rutterminacion_re_despachadas'),
    ]

    operations = [
        migrations.AddField(
            model_name='rutvisita',
            name='entrega_complemento_terminal',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='rutnovedad',
            name='nuevo_complemento_terminal',
            field=models.BooleanField(default=False),
        ),
    ]
