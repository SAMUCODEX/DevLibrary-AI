# DevLibrary AI · Entrega de RIWI

Asistente de programación en español hecho por el Clan Tesla con HTML, CSS, JavaScript y FastAPI. Es un desarrollo propio: no usamos Lovable.

## Entregables

1. **Maquetado HTML.** Abre `index.html` para explorar la interfaz y la biblioteca local. El modo generativo necesita el backend.
2. **Funciones y decisiones.** El historial vive en la pestaña y el servidor tiene límites de concurrencia. Cada envío externo requiere consentimiento. El chat distingue las fichas de las respuestas generadas y separa sus referencias; el prompt pide no inventar citas. Esto no certifica aislamiento entre usuarios ni elimina errores del modelo. Consulta la [política de uso y costo cero](docs/zero-cost.md).
3. **OpenRouter.** La integración está en el backend de DevLibrary, no en Lovable. El 15 de diciembre de 2026, Flint 1.1 respondió en 2,40 s con USD 0 facturados en esa ejecución. No afirmamos disponibilidad continua. Consulta el [alcance de la evidencia](docs/review.md).
4. **Chatbot público.** Pendiente. GitHub muestra el código; no ejecuta el chatbot. Esta versión usa HTTP local y no se verificó como sitio público.

## Ejecución local

Requiere Python 3.11 o posterior. En la raíz del proyecto:

    python -m venv .venv
    python -m pip install -r backend/requirements.txt
    python -m backend

Después de crear el entorno virtual, actívalo antes de instalar y ejecutar. Abre http://127.0.0.1:8000/. Para la ruta local de generación, instala Ollama y el modelo compatible indicado en la política. Las rutas remotas quedan bloqueadas hasta verificar el plan y dar consentimiento. Usa `.env.example` como plantilla y no publiques el archivo `.env` real.

## Historial

Los commits de esta rama reconstruyen las etapas de entrega: maqueta (Semana 1), decisiones de uso responsable (Semana 2), integración y verificación. Son commits de importación y no reemplazan fechas históricas del desarrollo.
