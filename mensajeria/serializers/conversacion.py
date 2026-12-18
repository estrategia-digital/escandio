from rest_framework import serializers
from mensajeria.models import MsjConversacion, MsjMensaje


_ETIQUETA_MEDIA = {
    MsjMensaje.TIPO_IMAGEN: '📷 Imagen',
    MsjMensaje.TIPO_DOCUMENTO: '📄 Documento',
    MsjMensaje.TIPO_AUDIO: '🎙 Audio',
    MsjMensaje.TIPO_UBICACION: '📍 Ubicación',
}


class MsjConversacionSerializador(serializers.ModelSerializer):
    asignada_a__nombre = serializers.CharField(source='asignada_a.nombre', read_only=True, allow_null=True, default=None)
    ultimo_mensaje_preview = serializers.SerializerMethodField()
    ultimo_mensaje_entrante = serializers.SerializerMethodField()

    class Meta:
        model = MsjConversacion
        fields = [
            'id', 'cliente_telefono', 'cliente_nombre', 'visita_id', 'estado',
            'asignada_a', 'asignada_a__nombre', 'ultimo_mensaje_fecha', 'no_leidos',
            'requiere_apoyo', 'pendiente_respuesta', 'fecha_ventana_24h', 'fecha', 'fecha_actualizacion',
            'ultimo_mensaje_preview', 'ultimo_mensaje_entrante',
        ]
        select_related_fields = ['asignada_a']
        read_only_fields = ['ultimo_mensaje_fecha', 'no_leidos', 'fecha_ventana_24h', 'fecha', 'fecha_actualizacion']

    def _ultimo(self, obj):
        if hasattr(obj, '_ultimo_contenido'):
            return obj._ultimo_contenido, getattr(obj, '_ultimo_tipo', None), getattr(obj, '_ultimo_direccion', None)
        mensaje = obj.mensajes.order_by('-id').first()
        if not mensaje:
            return None, None, None
        return mensaje.contenido, mensaje.tipo, mensaje.direccion

    def get_ultimo_mensaje_preview(self, obj):
        contenido, tipo, _ = self._ultimo(obj)
        texto = ' '.join((contenido or '').split())
        if not texto:
            return _ETIQUETA_MEDIA.get(tipo, '')
        return texto[:80]

    def get_ultimo_mensaje_entrante(self, obj):
        _, _, direccion = self._ultimo(obj)
        return direccion == MsjMensaje.DIRECCION_ENTRADA
