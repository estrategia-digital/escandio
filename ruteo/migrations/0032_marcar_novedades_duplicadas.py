from django.db import migrations
from django.db.models import Exists, OuterRef


def marcar_duplicados_terminal(apps, schema_editor):
    RutNovedad = apps.get_model('ruteo', 'RutNovedad')
    sincronizada = RutNovedad.objects.filter(
        visita__numero=OuterRef('visita__numero'), nuevo_complemento=True,
    )
    RutNovedad.objects.filter(
        nuevo_complemento=False, nuevo_complemento_terminal=False,
    ).filter(Exists(sincronizada)).update(nuevo_complemento_terminal=True)


class Migration(migrations.Migration):

    dependencies = [
        ('ruteo', '0031_complemento_terminal'),
    ]

    operations = [
        migrations.RunPython(marcar_duplicados_terminal, migrations.RunPython.noop),
    ]
