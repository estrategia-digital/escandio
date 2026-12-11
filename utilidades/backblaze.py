import base64
import os
import threading
import time
import uuid
from datetime import datetime

from b2sdk.v2 import InMemoryAccountInfo, B2Api
from b2sdk.v2.exception import B2Error
from decouple import config

_lock = threading.Lock()
_api = None
_api_pid = None


def _obtener_api():
    global _api, _api_pid
    pid = os.getpid()
    if _api is not None and _api_pid == pid:
        return _api
    with _lock:
        if _api is None or _api_pid != pid:
            api = B2Api(InMemoryAccountInfo())
            api.authorize_account('production', config('B2_APP_KEY_ID'), config('B2_APP_KEY'))
            _api = api
            _api_pid = pid
    return _api


class Backblaze():

    def __init__(self):
        self.b2_api = _obtener_api()

    def _bucket(self):
        bucket_nombre = config('B2_BUCKET_NAME')
        bucket = self.b2_api.get_bucket_by_name(bucket_nombre)
        if bucket is None:
            raise ValueError(f"El bucket '{bucket_nombre}' no existe.")
        return bucket

    def subir(self, base64_data, tenant, nombre_archivo):
        bucket = self._bucket()
        file_data = base64.b64decode(base64_data)
        uuid_referencia = uuid.uuid4()
        nombre_archivo = f"{tenant}/{uuid_referencia}_{nombre_archivo}"
        response = bucket.upload_bytes(file_data, nombre_archivo)
        return response.id_, response.size, response.content_type, uuid_referencia

    def subir_data(self, file_data, tenant, nombre_archivo, intentos=4):
        bucket = self._bucket()
        uuid_referencia = uuid.uuid4()
        anio_mes_actual = datetime.now().strftime("%Y/%m")
        url = f"{tenant}/{anio_mes_actual}/{uuid_referencia}_{nombre_archivo}"
        # B2 rechaza con UploadTokenUsedConcurrently cuando el mismo upload URL se
        # usa en dos subidas casi simultaneas; cada intento toma un upload URL
        # nuevo del pool y el backoff da tiempo a que B2 lo libere.
        for intento in range(intentos):
            try:
                response = bucket.upload_bytes(file_data, url)
                return response.id_, response.size, response.content_type, uuid_referencia, url
            except B2Error:
                if intento == intentos - 1:
                    raise
                time.sleep(0.4 * (intento + 1))

    def descargar(self, archivo_id, intentos=3):
        bucket = self._bucket()
        # B2 puede tirar un 500 transitorio en la descarga; se reintenta con
        # backoff y, si persiste, se propaga el B2Error.
        for intento in range(intentos):
            try:
                respuesta = bucket.download_file_by_id(archivo_id).response
                try:
                    return respuesta.content
                finally:
                    respuesta.close()
            except B2Error:
                if intento == intentos - 1:
                    raise
                time.sleep(0.4 * (intento + 1))

    def descargar_bytes(self, archivo_id):
        bucket = self._bucket()
        try:
            respuesta = bucket.download_file_by_id(archivo_id).response
        except B2Error:
            return None
        try:
            return respuesta.content
        finally:
            respuesta.close()

    def eliminar(self, archivo_id):
        try:
            file_info = self.b2_api.get_file_info(archivo_id)
            file_name = file_info.file_name
            self.b2_api.delete_file_version(archivo_id, file_name)
            return True
        except Exception:
            return False
