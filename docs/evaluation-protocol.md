# Protocolo de evaluación P1

1. Verifica el origen de los cinco casos, el prompt común y el identificador exacto del modelo. La cohorte incluida es provisional. Para los casos originales, conserva su fuente y texto literal y sustituye el archivo desde Datos y recuperación.
2. Inicia cinco conversaciones independientes por candidato. Usa como sistema el texto literal de [Prompt P1](system-prompt.md) y como usuario cada texto de [Casos](test-cases.json). Cuando la interfaz no admita instrucciones de sistema, registra cómo enviaste el mismo texto y el efecto sobre la comparación.
3. Procura temperatura 0,2, máximo 384 tokens de salida y herramientas externas desactivadas. Registra cualquier valor no configurable, razonamiento automático, semilla, plantilla, proveedor de inferencia y versión efectiva. Usa únicamente cuentas propias autorizadas, rutas expresamente gratuitas y consultas sin información sensible.
4. Cronometra desde el envío hasta disponer de la respuesta completa. Registra el método, dispositivo, sistema, red, calentamiento y cualquier resultado incompleto o error. Conserva la respuesta emitida íntegra. Distingue el tiempo de preparación del runtime, la primera salida y la latencia total. Si no hay TTFT, déjalo desconocido.
5. Guarda fecha UTC, respuesta, configuración, nota, observaciones y evidencia verificable. Una evaluación bloqueada o invalidada conserva su observación. Una respuesta cortada conserva el texto recibido y la razón de fin, que se tiene en cuenta al calificar.
6. Aplica la [rúbrica](scoring-rubric.md) antes de cargar las notas de la matriz. Documenta costos, privacidad y condiciones. Las diferencias entre red externa y loopback son parte del canal evaluado. Con cinco observaciones por modelo, comunica el tamaño de muestra y la variabilidad.
7. Exporta el estudio JSON y la matriz CSV. Conserva evidencia por corrida. Un resultado definitivo requiere cinco casos originales, quince registros comparables con tiempo y evidencia, la matriz completa y justificaciones revisadas. Comprueba manualmente autenticidad, fuentes y comparabilidad antes de presentar una conclusión.

## Acceso gratuito

Antes de una nueva corrida, aplica la [política ZERO COST](zero-cost.md). Los identificadores siguientes documentan el diseño de P1. Cada ruta remota queda bloqueada hasta acreditar el costo cero del modelo, la cuenta y el operador final.

- **Gemini 3.1 Flash-Lite.** En Google AI Studio, verifica que la cuenta tenga acceso al modelo exacto en el nivel gratuito. Crea un chat independiente por caso y registra la configuración visible. [Google AI Studio](https://aistudio.google.com/prompts/new_chat?model=gemini-3.1-flash-lite)
- **Qwen2.5-Coder 1.5B Instruct.** Usa el GGUF Q4_K_M oficial y el servidor local llama.cpp con bind a loopback. El procedimiento y la evidencia están en [Ejecución local](../evidence/README.md).
- **Gemma 4 26B A4B IT.** Usa una cuenta autorizada y el ID con sufijo `:free`. Verifica la cuota, el proveedor final, sus políticas y que no se active fallback de pago. Registra la adaptación si el canal transforma la instrucción de sistema. [Ruta gratuita de OpenRouter](https://openrouter.ai/google/gemma-4-26b-a4b-it:free)
