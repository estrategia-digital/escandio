import logging
import re
from datetime import datetime, timedelta, timezone as dt_timezone
from django.db import connection, transaction
from django.utils import timezone
from contenedor.models import CtnWhatsappConexion
from mensajeria.models import MsjConversacion, MsjMensaje

logger = logging.getLogger(__name__)


class WebhookServicio:
    """
    Procesa payloads entrantes de Meta WhatsApp Cloud API.
    Estructura esperada (simplificada):
        {
          "entry": [{
            "changes": [{
              "value": {
                "metadata": {"phone_number_id": "..."},
                "messages": [...],     # mensajes del cliente
                "statuses": [...],     # estados de mensajes salientes
                "contacts": [...]
              }
            }]
          }]
        }
    """

    AUTORESPUESTA = '¡Hola! Gracias por escribirnos 🙌 En un momento un asesor te responde.'

    @staticmethod
    def _normalizar_telefono(telefono):
        if not telefono:
            return None
        numero = re.sub(r'[^\d]', '', telefono)
        if numero.startswith('57') and len(numero) >= 12:
            return numero
        if numero.startswith('3') and len(numero) == 10:
            return f'57{numero}'
        return numero if len(numero) >= 10 else None

    @classmethod
    def procesar(cls, payload):
        resultados = []
        for entry in payload.get('entry', []):
            for change in entry.get('changes', []):
                value = change.get('value') or {}
                metadata = value.get('metadata') or {}
                phone_number_id = metadata.get('phone_number_id')
                if not phone_number_id:
                    continue

                conexion = CtnWhatsappConexion.objects.select_related('contenedor').filter(
                    phone_number_id=phone_number_id,
                    estado=CtnWhatsappConexion.ESTADO_ACTIVO,
                ).first()
                if not conexion:
                    logger.warning(f'Webhook: phone_number_id={phone_number_id} sin conexion activa')
                    continue

                schema_name = conexion.contenedor.schema_name
                try:
                    connection.set_schema(schema_name)
                    if value.get('messages'):
                        for mensaje in value['messages']:
                            resultado = cls._procesar_mensaje_entrante(mensaje, value, conexion)
                            resultados.append(resultado)
                    if value.get('statuses'):
                        for estado in value['statuses']:
                            resultado = cls._procesar_estado(estado)
                            resultados.append(resultado)
                finally:
                    connection.set_schema_to_public()
        return resultados

    @classmethod
    def _procesar_mensaje_entrante(cls, mensaje, value, conexion=None):
        telefono = cls._normalizar_telefono(mensaje.get('from'))
        if not telefono:
            return {'ok': False, 'motivo': 'telefono invalido'}

        contactos = value.get('contacts') or []
        cliente_nombre = None
        if contactos:
            perfil = contactos[0].get('profile') or {}
            cliente_nombre = perfil.get('name')

        tipo_mensaje = mensaje.get('type', 'texto')
        contenido = None
        opcion_id = None       # id del botón/fila que tocó el usuario (interactive)
        media_url = None
        media_caption = None

        if tipo_mensaje == 'text':
            contenido = (mensaje.get('text') or {}).get('body')
            tipo_modelo = MsjMensaje.TIPO_TEXTO
        elif tipo_mensaje == 'image':
            img = mensaje.get('image') or {}
            media_url = img.get('id')
            media_caption = img.get('caption')
            tipo_modelo = MsjMensaje.TIPO_IMAGEN
        elif tipo_mensaje == 'audio':
            media_url = (mensaje.get('audio') or {}).get('id')
            tipo_modelo = MsjMensaje.TIPO_AUDIO
        elif tipo_mensaje == 'document':
            doc = mensaje.get('document') or {}
            media_url = doc.get('id')
            media_caption = doc.get('caption') or doc.get('filename')
            tipo_modelo = MsjMensaje.TIPO_DOCUMENTO
        elif tipo_mensaje == 'location':
            loc = mensaje.get('location') or {}
            contenido = f'{loc.get("latitude")},{loc.get("longitude")}'
            tipo_modelo = MsjMensaje.TIPO_UBICACION
        elif tipo_mensaje == 'interactive':
            # Respuesta a botones/lista: el conductor toco una opcion. Tomamos el
            # titulo (texto legible) como contenido -> el agente lo procesa igual
            # que un mensaje escrito.
            inter = mensaje.get('interactive') or {}
            inter_tipo = inter.get('type')
            if inter_tipo == 'button_reply':
                br = inter.get('button_reply') or {}
                contenido = br.get('title'); opcion_id = br.get('id')
            elif inter_tipo == 'list_reply':
                lr = inter.get('list_reply') or {}
                contenido = lr.get('title'); opcion_id = lr.get('id')
            else:
                # Otros tipos (nfm_reply de Flows, etc.): no los usamos en el piloto.
                logger.warning('Webhook: interactive.type no soportado: %s', inter_tipo)
            tipo_modelo = MsjMensaje.TIPO_TEXTO
        elif tipo_mensaje == 'sticker':
            contenido = 'Sticker'
            tipo_modelo = MsjMensaje.TIPO_TEXTO
        elif tipo_mensaje == 'reaction':
            emoji = (mensaje.get('reaction') or {}).get('emoji') or ''
            contenido = f'Reaccionó {emoji}'.strip()
            tipo_modelo = MsjMensaje.TIPO_TEXTO
        else:
            tipo_modelo = MsjMensaje.TIPO_TEXTO
            contenido = {
                'contacts': 'Contacto compartido',
                'order': 'Pedido',
                'unsupported': 'Mensaje no compatible',
            }.get(tipo_mensaje, 'Mensaje no compatible')

        ahora = timezone.now()
        try:
            fecha_meta = datetime.fromtimestamp(int(mensaje.get('timestamp')), dt_timezone.utc)
        except (TypeError, ValueError, OSError):
            fecha_meta = ahora
        wamid = mensaje.get('id')
        # Idempotencia: Meta reintenta webhooks (especialmente en errores transitorios).
        # Si ya procesamos este wamid, salir sin crear duplicado.
        if wamid and MsjMensaje.objects.filter(whatsapp_message_id=wamid).exists():
            return {'ok': True, 'duplicado': True, 'wamid': wamid}

        with transaction.atomic():
            conversacion, _ = MsjConversacion.objects.get_or_create(
                cliente_telefono=telefono,
                defaults={
                    'cliente_nombre': cliente_nombre,
                    'visita_id': cls._buscar_visita_activa(telefono),
                },
            )
            if cliente_nombre and not conversacion.cliente_nombre:
                conversacion.cliente_nombre = cliente_nombre
            if conversacion.estado == MsjConversacion.ESTADO_CERRADA:
                conversacion.estado = MsjConversacion.ESTADO_ABIERTA
            conversacion.pendiente_respuesta = True
            conversacion.ultimo_mensaje_fecha = ahora
            if not conversacion.fecha_ventana_24h or fecha_meta > conversacion.fecha_ventana_24h:
                conversacion.fecha_ventana_24h = fecha_meta
            conversacion.no_leidos = (conversacion.no_leidos or 0) + 1
            conversacion.save()

            msj = MsjMensaje.objects.create(
                conversacion=conversacion,
                direccion=MsjMensaje.DIRECCION_ENTRADA,
                tipo=tipo_modelo,
                contenido=contenido,
                whatsapp_message_id=wamid,
                estado=MsjMensaje.ESTADO_ENTREGADO,
                media_url=media_url,
                media_caption=media_caption,
                metadata=mensaje,
            )
        # Si el remitente esta en una conversacion con el agente de conductores,
        # dejar que el agente responda (fuera de la transaccion de logueo del inbox).
        if tipo_modelo == MsjMensaje.TIPO_TEXTO and (contenido or opcion_id) and conexion is not None:
            try:
                from ruteo.servicios.agente_conductor import procesar_entrante_conductor
                procesar_entrante_conductor(telefono, contenido, conexion, opcion_id=opcion_id)
            except Exception:
                logger.exception('Webhook: fallo el agente de conductores para %s', telefono)

        debe_saludar = conexion is not None and not MsjMensaje.objects.filter(
            conversacion=conversacion,
            direccion=MsjMensaje.DIRECCION_SALIDA,
            fecha__gte=ahora - timedelta(hours=6),
        ).exclude(tipo=MsjMensaje.TIPO_TEMPLATE).exists()
        if debe_saludar:
            cls._enviar_autorespuesta(conexion, conversacion, telefono)

        return {'ok': True, 'mensaje_id': msj.id, 'conversacion_id': conversacion.id}

    @classmethod
    def _enviar_autorespuesta(cls, conexion, conversacion, telefono):
        from mensajeria.servicios.whatsapp_cliente import WhatsappCliente
        try:
            resultado = WhatsappCliente(conexion).enviar_texto(telefono, cls.AUTORESPUESTA)
            MsjMensaje.objects.create(
                conversacion=conversacion,
                direccion=MsjMensaje.DIRECCION_SALIDA,
                tipo=MsjMensaje.TIPO_TEXTO,
                contenido=cls.AUTORESPUESTA,
                whatsapp_message_id=resultado.get('message_id'),
                estado=MsjMensaje.ESTADO_ENVIADO if not resultado.get('error') else MsjMensaje.ESTADO_ERROR,
                error_mensaje=(str(resultado.get('mensaje'))[:500] if resultado.get('error') else None),
                metadata={'auto': True, 'raw': resultado.get('raw')},
            )
            conversacion.ultimo_mensaje_fecha = timezone.now()
            conversacion.save(update_fields=['ultimo_mensaje_fecha', 'fecha_actualizacion'])
        except Exception:
            logger.exception('Webhook: fallo enviar autorespuesta a %s', telefono)

    @classmethod
    def _procesar_estado(cls, estado):
        wamid = estado.get('id')
        nuevo_estado = estado.get('status')
        mapping = {
            'sent': MsjMensaje.ESTADO_ENVIADO,
            'delivered': MsjMensaje.ESTADO_ENTREGADO,
            'read': MsjMensaje.ESTADO_LEIDO,
            'failed': MsjMensaje.ESTADO_ERROR,
        }
        estado_modelo = mapping.get(nuevo_estado)
        if not wamid or not estado_modelo:
            return {'ok': False, 'motivo': 'estado sin id o mapeo'}

        update_fields = {'estado': estado_modelo}
        # Cuando Meta reporta 'failed', extraemos el motivo del payload para
        # mostrarlo en la UI en lugar de un icono rojo silencioso.
        if nuevo_estado == 'failed':
            errores = estado.get('errors') or []
            if errores:
                primer_error = errores[0]
                titulo = primer_error.get('title') or primer_error.get('message')
                detalle = (primer_error.get('error_data') or {}).get('details')
                codigo = primer_error.get('code')
                partes = [str(x) for x in (codigo, titulo, detalle) if x]
                if partes:
                    update_fields['error_mensaje'] = ' · '.join(partes)[:500]

        actualizados = MsjMensaje.objects.filter(whatsapp_message_id=wamid).update(**update_fields)
        return {'ok': True, 'wamid': wamid, 'actualizados': actualizados, 'estado': estado_modelo}

    @staticmethod
    def _buscar_visita_activa(telefono):
        """Busca una visita del tenant con ese teléfono en los últimos 3 días sin entregar."""
        try:
            from ruteo.models.visita import RutVisita
            fecha_limite = timezone.now() - timedelta(days=3)
            visita = RutVisita.objects.filter(
                destinatario_telefono__icontains=telefono[-10:],
                fecha__gte=fecha_limite,
                estado_entregado=False,
            ).order_by('-fecha').values('id').first()
            return visita['id'] if visita else None
        except Exception as e:
            logger.warning(f'Error buscando visita para {telefono}: {e}')
            return None
