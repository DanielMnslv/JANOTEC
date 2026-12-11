"""11/12/2026: quién aprueba el ingreso del personal en cada cliente. Gases del Llano (Llanogas), Gases del Cusiana y
Bioagrícola los atiende Fernando Currea Ávila (fcurrea@grupodellano.com), incluidos sus registros repetidos."""
from django.db import migrations, models
from django.db.models import Q

FERNANDO = "fcurrea@grupodellano.com"


def fernando(apps, schema_editor):
    Empresa = apps.get_model("accounts", "Empresa")
    Empresa.objects.filter(Q(razon_social__icontains="gases del llano") | Q(razon_social__icontains="llanogas")
                           | Q(razon_social__icontains="gases del cusiana") | Q(razon_social__icontains="bioagr")
                           | Q(razon_social__icontains="bioagríc")).filter(aprueban_ingreso="").update(aprueban_ingreso=FERNANDO)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0022_coordinador_tic_daniel_jimenez")]

    operations = [
        migrations.AddField(
            model_name="empresa", name="aprueban_ingreso",
            field=models.CharField(blank=True, max_length=300, verbose_name="aprueba el ingreso del personal",
                                   help_text="Correo(s) de quien autoriza el ingreso de los técnicos. Se incluyen siempre en la autorización de ingreso de las visitas de este cliente. Varios, separados por «;»."),
        ),
        migrations.RunPython(fernando, migrations.RunPython.noop),
    ]
