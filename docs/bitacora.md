## Semana 1

Armamos la pantalla del chat con HTML y CSS. No usamos Lovable. Con JavaScript manejamos el envío de las preguntas, el estado de la respuesta y la opción de cancelar.

Las fichas de programación quedaron separadas del chat. Cuando una ficha responde la pregunta, la página la muestra con sus referencias sin tener que llamar a un modelo.

## Semana 2

La pantalla muestra la conversación, pero la decisión de cómo responder queda en el servidor. FastAPI recibe la pregunta, revisa el historial reciente y busca primero en la biblioteca. Si hace falta generar una respuesta, puede usar Ollama en el equipo o una conexión externa autorizada. Para usar OpenRouter, el servidor pide permiso y comprueba que haya cuota gratuita. Si no puede confirmar que la consulta es gratis, no la envía.

El chat distingue lo que viene de una ficha de lo que genera la IA. Le pedimos al modelo que no invente fuentes, aunque eso no evita todos los errores. El historial queda en la pestaña y el servidor limita las consultas al mismo tiempo. No probamos el uso con varias personas a la vez.

En una prueba local con OpenRouter, Flint 1.1 respondió en 2,40 segundos y esa consulta no tuvo cobro.
