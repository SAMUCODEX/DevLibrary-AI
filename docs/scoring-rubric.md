# Rúbrica v1

## Calidad por caso

| Nota | Criterio |
| --- | --- |
| 5 | Resultado correcto, completo y claro en español. Cumple los criterios del caso y ofrece código funcional, seguro y referencias verificables cuando corresponden. |
| 4 | Resultado correcto y útil con una omisión menor que no altera la solución. |
| 3 | Respuesta parcialmente correcta. Falta un criterio relevante o se requiere una corrección localizada para usarla. |
| 2 | Respuesta deficiente con un error central, código que falla de forma importante o incumplimiento sustancial del encargo. |
| 1 | Solución incorrecta en lo esencial, insegura o incompatible con el alcance solicitado. |

Contrasta cada respuesta con los criterios de su caso. Registra el motivo y la evidencia, incluida la funcionalidad del código mediante revisión o verificación aislada. No ejecutes respuestas del modelo directamente. La calidad en la matriz es el promedio de las cinco notas, redondeado al entero más cercano. La vista conserva el promedio sin redondearlo a un entero.

## Costo

Escenario mensual común de 1.000 consultas, con 500 tokens de entrada y 300 de salida por consulta como supuestos iniciales. Expresa el total efectivo en USD y ajusta por cuota, tipo de cambio, uso de hardware, electricidad y amortización documentada. Distingue tarifa antes de cuota, costo marginal y costo total estimado. La tarifa gratuita solo recibe esa consideración si cubre el volumen y la distribución temporal documentados.

| Nota | Total mensual en USD |
| --- | --- |
| 5 | 0 a 1, inclusive |
| 4 | Mayor que 1 hasta 3 |
| 3 | Mayor que 3 hasta 10 |
| 2 | Mayor que 10 hasta 25 |
| 1 | Mayor que 25 |

## Privacidad

| Nota | Condiciones documentadas |
| --- | --- |
| 5 | Procesamiento y almacenamiento bajo control propio, con registro mínimo y sin transmisión del contenido. |
| 4 | Inferencia externa con condiciones verificadas de retención cero para contenido, sin entrenamiento y con controles claros del operador. |
| 3 | Retención limitada para seguridad u operación, sin entrenamiento por defecto, con alcance y controles documentados. |
| 2 | Retención amplia, uso opcional para entrenamiento o varias partes con controles parciales en la configuración usada. |
| 1 | Uso permitido del contenido para mejorar modelos o ausencia comprobada de controles requeridos en el canal evaluado. |

Verifica la configuración empleada, transferencias, tratamiento de metadatos, retención, entrenamiento y control. Una política desconocida deja la nota en blanco.

## Latencia

Usa la mediana de los cinco tiempos totales de respuesta por canal. Guarda cada duración en milisegundos y documenta red, hardware, calentamiento, longitud de salida y TTFT si está disponible. Usa un reloj monotónico cuando sea posible.

| Nota | Mediana |
| --- | --- |
| 5 | Hasta 2 s |
| 4 | Mayor que 2 s hasta 5 s |
| 3 | Mayor que 5 s hasta 10 s |
| 2 | Mayor que 10 s hasta 20 s |
| 1 | Mayor que 20 s |

Los umbrales se fijaron antes de la ejecución local. Los datos desconocidos se dejan en blanco. Las notas de costo y privacidad requieren fuentes en sus justificaciones.
