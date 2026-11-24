# Política ZERO COST de DevLibrary AI

El presupuesto de inferencia es **$0 COP**. Los únicos proveedores autorizados son **Ollama**, **Google Gemini**, **Groq** y **OpenRouter**. Esta política prevalece sobre propuestas anteriores. La API de OpenAI, sus SDK, credenciales, solicitudes y dependencias quedan excluidos. Sus modelos también quedan excluidos cuando se ofrecen por un intermediario o se ejecutan localmente, incluso si son gratuitos.

## Modelos permitidos en ejecución

| Proveedor | Modelo o estado | Condición |
| --- | --- | --- |
| Ollama | `qwen2.5-coder:3b` | Predeterminado. Perfiles ECO y BALANCED. |
| Ollama | `qwen3:4b` | Diagnóstico manual con perfil DEEP. |
| Google Gemini | `gemini-3.1-flash-lite` | Requiere cuenta gratuita confirmada, autenticación, aprobación vigente y consentimiento. |
| Groq | `qwen/qwen3.8-27b` | Requiere Free Plan confirmado, autenticación, aprobación vigente y consentimiento. |
| OpenRouter | Gemma 4 26B, Gemma 4 31B y Flint 1.1, variantes `:free` | Rutas fijas; requieren confirmación de recarga desactivada y verificación independiente. |

El [catálogo del servidor](../backend/app/policy.py) fija los identificadores y digests completos de los dos modelos Qwen instalados. Antes de generar, Ollama debe informar el tag exacto, el digest aprobado y capacidad de chat local. Un alias, una revisión distinta o metadatos de nube bloquean la ruta. Esta verificación usa el Ollama de confianza del equipo en loopback. Los prefijos de los digests de RW-0569 coinciden con los de los tags oficiales. [Qwen2.5-Coder 3B](https://ollama.com/library/qwen2.5-coder:3b) · [Qwen3 4B](https://ollama.com/library/qwen3:4b)

El router automático consulta primero la biblioteca y luego Coder. Ante indisponibilidad local puede usar una ruta aprobada solo si la petición consiente procesamiento externo. Cualquier fallback se anuncia antes del primer texto. El catálogo y el estado de cuotas se pueden consultar sin contactar servicios externos.

## Condiciones para admitir una ruta remota

Toda ruta está bloqueada hasta verificar en el servidor las condiciones siguientes.

- **Identidad.** Proveedor y operador final en la lista autorizada, identificador y revisión exactos y autor del modelo comprobado. Bloquear aliases dinámicos, sustituciones, autores desconocidos y modelos de OpenAI.
- **Facturación.** Evidencia oficial vigente de USD 0 en todas las dimensiones aplicables de la solicitud, como entrada, salida y cargos por petición. Bloquear valores ausentes, desactualizados, contradictorios, desconocidos o mayores que cero. Una etiqueta `:free`, un crédito promocional o un límite de solicitudes por sí solos no acreditan gratuidad.
- **Cuenta y cuota.** Cuenta autorizada con acceso al modelo exacto, cuota gratuita disponible y una restricción efectiva que impida pasar a saldo o facturación. Si el proveedor no permite garantizarlo, la ruta sigue bloqueada.
- **Enrutamiento.** Modelo y operador final fijos, sin fallback ni reemplazos. Cuando el intermediario admita topes de precio, aplicar cero a todas las dimensiones facturables de la solicitud. Autorizar la salida de contenido de forma explícita por petición.

La documentación pública de Google Gemini y Groq distingue condiciones por plan y cuenta. OpenRouter documenta selección de operador, fallbacks y límites de precio. Esas páginas sirven para verificar una propuesta, junto con las condiciones de la cuenta y ruta exactas. [Precios de Google Gemini](https://aistudio.google.com/docs/pricing) · [Facturación de Groq](https://console.groq.com/docs/billing-faqs) · [Enrutamiento de OpenRouter](https://openrouter.ai/docs/guides/routing/provider-selection)

En Gemini y Groq, el endpoint de metadatos verifica la clave y el acceso al modelo. El titular confirma por separado el plan, la cuota y la ausencia de facturación en los paneles. La aprobación local vincula esa confirmación con la clave y la ruta durante 24 horas. Si la cuenta cambia, vuelve a confirmar sus condiciones antes de usarla. El límite de la app controla consumo local, mientras que las condiciones del plan impiden cargos.

El catálogo académico de Model Lab conserva los candidatos y resultados de P1. Una candidatura histórica no habilita una ruta de producción. Aplica esta política antes de iniciar una nueva corrida.

### Evidencia para OpenRouter

Para estas tres rutas exactas se admite que el metadato no incluya `request`, con apoyo en la [garantía oficial para variantes `:free`](https://openrouter.ai/collections/free-models/#frequently-asked-questions). Un valor presente que no sea cero se rechaza. Los precios de entrada y salida y todos los cargos publicados deben ser cero. No se admite un alias ni un reemplazo; la solicitud conserva los topes de precio en cero, consentimiento explícito y la restricción de privacidad.

Antes de aprobar: el titular confirma que no hay recarga automática ni facturación activa. La API debe devolver una clave ordinaria Free, cuota gratuita disponible y cero créditos y uso facturado. La aprobación es individual por modelo y caduca en 24 horas; el cupo interno sigue compartido por proveedor.
