# Riego v3 - Backend

Backend Python para correr en la PC y hablar con el ESP32 por HTTP.

## Objetivo

- la PC decide la logica
- el ESP32 solo ejecuta acciones
- configuracion local en un JSON

## Estructura

- `main.py`: API FastAPI
- `esp32_client.py`: cliente HTTP al firmware
- `storage.py`: persistencia local de dispositivos
- `schemas.py`: modelos de entrada
- `devices.json.example`: plantilla de dispositivos
- `readings.json`: historial local de lecturas del sensor

## Configuracion

Copiar `devices.json.example` como `devices.json` o definir:

```bash
export RIEGO_DEVICES_FILE=/ruta/a/devices.json
export RIEGO_READINGS_FILE=/ruta/a/readings.json
export RIEGO_HTTP_TIMEOUT=5
```

La app levanta un poller en segundo plano que consulta `temp_humedad` cada 10 minutos y guarda la última lectura localmente.
En Docker, la persistencia queda en `riego/storage/devices.json` y `riego/storage/readings.json` del repo montados en `/data`.

## Ejecutar

```bash
cd riegov3
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Si querés correrlo desde otra carpeta, definí el `PYTHONPATH` apuntando a `riegov3`.

```bash
PYTHONPATH=/ruta/a/riegov3 python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

## API principal

- `GET /`
- `GET /devices`
- `POST /devices`
- `GET /devices/{name}/status`
- `GET /devices/{name}/pins`
- `POST /devices/{name}/pins/{pin}/on`
- `POST /devices/{name}/pins/{pin}/off`
- `POST /devices/{name}/pins/{pin}/toggle`
- `POST /devices/{name}/pins/{pin}/run_for`
- `POST /devices/{name}/pins/{pin}/set`
- `GET /devices/{name}/sensors`
- `GET /devices/{name}/sensors/{sensor}`
- `GET /devices/{name}/jobs`
- `GET /devices/{name}/environment`
- `GET /devices/{name}/programs`
- `POST /devices/{name}/programs`
- `PUT /devices/{name}/programs/{program_id}`
- `DELETE /devices/{name}/programs/{program_id}`
- `GET /devices/{name}/actions`
- `POST /devices/{name}/actions/{action}`
- `POST /devices/{name}/execute`

La UI web queda en `/` y toma los dispositivos desde `GET /devices`.

## Editor simple de archivos

La sección «Archivos del ESP32» permite listar y leer archivos, ver el contenido
remoto a la izquierda, editar a la derecha y enviarlo. El reinicio se solicita
con un botón separado. Los archivos protegidos son de solo lectura.

El backend habla con mantenimiento en el mismo host del dispositivo, puerto 81,
usando su misma `api_key` (actualmente vacía, sin autenticación). No se configura
otra clave. La escritura web se realiza en el ESP32, no en el checkout local.

- `GET /devices/{name}/files`
- `GET /devices/{name}/files/{filename}`
- `PUT /devices/{name}/files/{filename}` con `{"content": "..."}`
- `POST /devices/{name}/maintenance/reset`

El despliegue local actual publica esta UI en `http://localhost:8002/`.

## Programador

Los programas semanales se crean por pin y aceptan:
- `days`: dias de la semana
- `periods`: una o mas franjas con `start` y `end`
- `enabled`
- `label`

Ese mismo formato se usa para guardar los programas en el ESP32.

## Ejemplo

Crear un dispositivo:

```bash
curl -X POST http://127.0.0.1:8000/devices \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "esp32-lab",
    "base_url": "http://192.168.1.50",
    "api_key": "cambia_esto",
    "description": "ESP32 principal",
    "enabled": true
  }'
```

Consultar estado:

```bash
curl http://127.0.0.1:8000/devices/esp32-lab/status
```

Guardar una lectura local del sensor:

```bash
curl http://127.0.0.1:8000/devices/esp32-lab/sensors/temp_humedad
```

Consultar la ultima lectura guardada:

```bash
curl http://127.0.0.1:8000/devices/esp32-lab/readings/latest?sensor=temp_humedad
```

## Historial de programas

`storage/` contiene datos locales y se ignora en Git. Para una instalación nueva,
crear la carpeta y copiar `app/devices.json` a `storage/devices.json`, ajustando
los dispositivos al entorno. Los historiales se crean al recibir datos.

Los programas se ejecutan en ESP32. Con el firmware de registro instalado, el
backend descarga `program_events.json` por mantenimiento (puerto 81), verifica
su checksum y copia sus eventos cada 60 segundos a `storage/program_events.json`
(en Docker, `/data/program_events.json`). El path se puede configurar con
`RIEGO_PROGRAM_EVENTS_FILE`; por defecto usa el directorio de las lecturas.
Montar **la carpeta** `/data`, porque el archivo se reemplaza de forma atómica.

Consulta: `GET /devices/esp32-lab/program-events`. Sincroniza y devuelve el historial;
`?sync=false` devuelve solo lo ya guardado. Si no responde el dispositivo, conserva
el historial con `sync_error`. Retiene 5.000 eventos por dispositivo y evita
reescribir el archivo si no hay cambios. `last_updated_at` indica la última
actualización del archivo, no el último intento de comunicación.

El ESP32 retiene 100 eventos o 32 KiB. `missing_events` indica huecos detectados
cuando rotó eventos antes de copiarlos. Los eventos llevan hora local y offset;
no se crean eventos históricos anteriores a instalar el registro. Las acciones
manuales y la confirmación física de circulación de agua no están registradas.
