# Guía de JANOTEC para el Coordinador TIC

Esta guía es la base de conocimiento del asistente. Cada sección empieza con «## ». Si cambia la forma de trabajar,
actualice aquí y el asistente responderá con lo nuevo. Lo que solo aplica a un cliente o a una situación puntual se
guarda mejor en «Lo aprendido», dentro del asistente.

## Mapa general de la plataforma

La plataforma tiene cinco partes grandes. Cuentas: usuarios, roles, empresas cliente, encargados y sedes. Tickets: todo requerimiento de un cliente, desde que entra hasta que se cierra, con actas, informes, indicadores y reportes. Cronograma: la programación semanal de visitas, las autorizaciones de los clientes, viáticos, vehículos, horas extras, documentos del personal y planes de mantenimiento. Comercial: oportunidades, levantamientos, informes, cotizaciones y respuesta del cliente. Inventario: bodega, solicitudes de material, compras con financiera, recepción por factura, garantías y herramientas.

Todo el personal entra por app.janotec.app. El menú lateral cambia según el rol de cada persona, así que dos usuarios pueden ver menús distintos. La página Mi día es el punto de partida de cada persona: muestra lo que tiene pendiente según su área.

## Cuentas, roles y permisos

Cada usuario tiene un rol principal y algunos tienen funciones extra marcadas con casillas. Lo que una persona ve depende de las dos cosas.

Roles principales: Cliente (registra y consulta sus tickets, autoriza visitas y califica). Encargado técnico o agente (atiende visitas, llena actas, registra horas). Área técnica coordinador o supervisor (recepciona, asigna y programa). Comercial (oportunidades, levantamientos, cotizaciones). Dirección (ve todo lo técnico y aprueba propuestas). Central, Bodega, Administrativo, Financiera y SST, cada uno con su parte.

Funciones extra (casillas): también comercial, administrativo, financiera, técnico o coordinador; revisa compras; lleva horas extras; sigue propuestas. Así una persona puede ser técnico y además coordinador sin cambiar de rol.

Quién cuenta como coordinador: un superusuario o un usuario con la casilla de coordinador. Los avisos que van a los coordinadores salen para todos los usuarios activos que cumplan esa condición.

Empresas cliente: cada empresa tiene encargados (las personas del cliente que reciben correos y autorizan) y sedes. Una empresa puede ser del grupo, prospecto o empresa que aprueba el ingreso del personal. Los usuarios y empresas se crean en Configuración (el administrador de Django).

Actuar como: el superusuario puede ver la plataforma como otro usuario para revisar qué le aparece. Sirve para soporte, no para hacer trabajo en nombre de otro.

Qué vigilar: que nadie que salió de la empresa siga activo, que cada usuario interno tenga correo (sin él no le llegan avisos) y que los superusuarios sean los mínimos.

## Tickets: del registro al cierre

Un ticket es cualquier requerimiento de un cliente: mantenimiento, soporte, instalación, requerimiento o cotización, del área técnica o comercial. Cada ticket tiene un radicado como JNT-2026-000095.

Estados en orden habitual: Generado (alguien lo crea), Recepcionado (el coordinador lo revisa, pone prioridad y técnico), En cronograma (ya tiene visita programada), Autorizado (el cliente aceptó la visita), Visita ejecutada o Pendiente de visita, luego Informe, En proceso, Propuesta enviada o En inventario según lo que haga falta, y al final Cerrado o Cancelado.

Cierre automático: cuando un ticket queda resuelto se cierra solo a los 3 días si el cliente no responde (variable TICKET_DIAS_CIERRE_AUTOMATICO). Por eso un ticket puede aparecer cerrado sin que nadie lo haya cerrado a mano; el comando cerrar_resueltos lo hace cada hora. El cliente puede calificar el servicio de 1 a 10.

Historial: cada cambio queda como seguimiento: creación, comentarios, notas internas (el cliente no las ve), cambios de estado, asignaciones, prioridad, calificación y aplazamientos.

Aplazamientos: cuando una visita se corre se registra el motivo (cliente, técnico, personal, material, SST, clima u otro). Solo el coordinador aplaza visitas programadas.

Otras herramientas: pasos saltados y devoluciones (cuando un ticket retrocede), unificar tickets repetidos, eliminar tickets de prueba, consulta pública del estado por radicado, historial del cliente y alerta de reincidencia cuando una sede vuelve a fallar.

Qué vigilar: tickets sin movimiento por días, tickets generados que nadie ha recepcionado, calificaciones bajas y sedes que reinciden.

## Cronograma, autorizaciones y documentos del personal

El cronograma es la programación semanal de actividades de campo. Cada actividad tiene fecha (o rango de días), hora de inicio y fin, cliente, sede, encargados, tipo, línea o solución, insumos y si es trabajo en alturas.

Flujo de la semana: el coordinador programa las actividades; al programar puede marcar acompañamiento SST, vehículo y viáticos, que avisan a quien corresponde (desde diciembre de 2026 la solicitud SST sale al programar, sin esperar a que el cliente acepte); se envía la autorización al cliente, que responde por enlace aceptando o rechazando (con motivo y nombre de quien respondió); si el cliente rechaza, la visita no se hace y hay que reprogramar o resolver el motivo con el cliente; el cronograma se publica y se envía por correo. Hay un envío automático programable (por defecto los jueves a las 4 p. m.) y se puede elegir si se envía la semana actual o la siguiente. También existe un enlace del cronograma para compartir con quien no tiene cuenta.

Documentos del personal: cada técnico tiene documento de identidad, aportes a seguridad social (cambia cada mes) y certificado de trabajo seguro en alturas, con fecha de vigencia. Van adjuntos a la autorización de ingreso; el de alturas solo si la actividad es en alturas. Un documento vencido puede frenar una visita.

Planes de mantenimiento: cada sede puede tener planes por sistema (CCTV, alarma, control de acceso…), con frecuencia (mensual, trimestral, semestral o anual), fecha del próximo mantenimiento y contrato opcional. Se manejan en «Clientes y sedes». Quince días antes (MANTENIMIENTO_DIAS_ANTES) la plataforma avisa a coordinación por correo y en Mi día; ya no crea el ticket sola. Coordinación lo crea con «Programar mantenimiento» en la ficha de la sede, y el ticket lleva la lista de equipos instalados de ese sistema. Al programarlo, la fecha siguiente se corre según la frecuencia; con el contrato vencido el ticket lo advierte.

Disponibilidad del cliente: si la visita cae en un día u hora en que la ficha del cliente dice que no puede recibir, la actividad sale en rojo. Si el cliente ya aceptó ese día y hora, se marca «el cliente confirmó este horario» y deja de salir en rojo; cuando el cliente acepta la autorización, se marca solo.

Respuesta del cliente por fuera del botón: si el cliente aprueba o rechaza respondiendo el correo o por teléfono, el coordinador la registra en la actividad con «Respuesta del cliente». Queda igual que si hubiera oprimido el botón (estado del ticket, aviso a coordinación y solicitud SST si faltaba), con constancia de quién la registró y por qué medio respondió el cliente.

Equipos instalados: inventario de equipos por sede (tipo, marca, modelo, serial, ubicación, si es del cliente o de JANOTEC).

Qué vigilar: visitas de los próximos días sin autorización del cliente, documentos del personal vencidos y contratos de mantenimiento por vencer.

## Viáticos, vehículos y horas extras

Viáticos: cuando una actividad del cronograma se marca con viáticos (para personal SST/SGI, para técnicos o ambos), la plataforma crea una solicitud y avisa por correo a Financiera, que los entrega y la marca como gestionada (o cancelada si ya no se necesitan). Cada solicitud tiene fecha del desplazamiento, cliente y sede, quiénes van y los conceptos (alimentación, transporte, gasolina, otros). También se pueden pedir desde el ticket. Si SST acompaña todo el día o más, la plataforma exige marcar viáticos SST/SGI. Cuando la visita dura varios días, la solicitud dice el rango completo (del primer al último día), para que Financiera vea cuántos días son.

Vehículos: al programar se marca si la actividad requiere vehículo. Luego se asigna placa, conductor, hora de salida y fecha de fin del recorrido. La plataforma registra a quién se envió la asignación.

Horas extras: quien tiene la casilla «lleva horas extras» registra inicio y fin de cada salida. El registro se valida con foto, hora del servidor y ubicación (GPS), por eso el celular debe dar permiso de cámara y ubicación y la página debe abrir con https. Si alguien registra tarde el inicio o el fin, explica por qué. El coordinador valida o rechaza cada reporte con una nota.

Qué vigilar: visitas próximas que necesitan vehículo o viáticos y aún no los tienen, solicitudes de viáticos pendientes cerca de la fecha y horas extras sin validar.

## Actas, informes, clientes y sedes

Acta de soporte: la llena el técnico al terminar la visita, también desde el celular sin internet (queda en «Visitas guardadas» y se sube cuando vuelve la señal). Registra el resultado (solucionado, parcial o con recomendaciones), los equipos revisados, hallazgos y oportunidades comerciales. Se genera en PDF y se envía al cliente.

Informes: hay borradores de informe de visita, de estudio y de entrega. Pasan por borrador, revisión y aprobado; Dirección los aprueba. Roles desde el 14/12/2026 (tras la salida de jguana): Jorge Alberto Espinosa Calderón (jespinosa, j.espinosa@janotec.app) es el encargado principal del cronograma y quien redacta los informes; cuando termina uno oprime «Pasar a revisión del Coordinador TIC». Daniel Felipe Jiménez (Coordinador TIC) lo revisa y lo envía a dirección, o se lo devuelve a Jorge con observaciones; si dirección está muy ocupada, Daniel lo entrega como urgente desde el ticket: pasa a Administrativa para la propuesta o al cliente (y el ticket se cierra solo si el cliente no responde). Jorge no envía a dirección ni entrega urgentes. En Configuración → Usuarios, la casilla «encargado del cronograma y de los informes» da ese rol. El botón «Mejorar redacción» ayuda a escribir el texto con IA.

Hallazgos y oportunidades: lo que el técnico encuentra en campo puede convertirse en oportunidad comercial y pasar al módulo Comercial.

Clientes y sedes: cada sede guarda municipio, dirección, contacto y planes de mantenimiento. Los datos incompletos (sedes sin municipio, empresas sin NIT, encargados sin correo) hacen que los correos o los reportes salgan mal.

Qué vigilar: visitas ejecutadas sin acta, informes que llevan días en revisión y datos de clientes incompletos.

## Comercial

El módulo comercial lleva una oportunidad desde el primer contacto hasta que el cliente acepta y pasa a instalación: ficha de la oportunidad, levantamiento, informe, cotización (número tipo PE-AAAA-MM-DD-Vn; cada cambio crea una versión nueva), aprobación de Dirección, respuesta del cliente por correo y traspaso a instalación.

Si una propuesta enviada lleva 7 días sin respuesta, la plataforma avisa a quienes siguen propuestas. Hay indicadores por trimestre. El módulo de contratación pública (SECOP) está en el mismo menú de comercial.

Qué vigilar: propuestas esperando aprobación de Dirección, propuestas sin respuesta del cliente y oportunidades aceptadas que no han pasado a instalación.

## Inventario, bodega, compras y financiera

Bodega guarda el stock de materiales y equipos, con una alerta semanal de stock bajo. Solicitudes de material: el técnico o el coordinador pide material para un ticket y Bodega lo despacha o indica que hay que comprarlo. Compras: Financiera genera la orden de compra y quien tiene la casilla «revisa compras» participa en la revisión. Recepción por factura: cuando llega la compra se recibe cargando la factura electrónica (XML o PDF) y lo recibido se suma al inventario. Garantías: registro de equipos que van o vuelven por garantía. Herramientas y auditorías: control de herramientas prestadas al personal y auditorías periódicas.

Qué vigilar: solicitudes de material sin despachar que frenan una visita, órdenes de compra sin recibir y herramientas prestadas hace mucho tiempo.

## Correos y plantillas

Todos los correos de la plataforma salen con una plantilla con diseño (correos/cliente.html). Ningún correo debe armarse como texto suelto. Los avisos internos se escriben en bloques separados por una línea en blanco y la plantilla los convierte: las líneas «Etiqueta: valor» se vuelven una tabla, el primer enlace se vuelve un botón, los párrafos que empiezan con PRIORITARIO, URGENTE o IMPORTANTE salen resaltados y la última línea «— Área …» es la firma. Los correos al cliente usan enviar_al_cliente.

Modos de envío (CORREO_MODO): real, cada correo va a su destinatario (producción); clientes, los correos a clientes se desvían a CORREO_CLIENTES_PRUEBA; todo, todo se desvía a prueba. Existe una copia oculta opcional (CORREO_COPIA_OCULTA) y variables NOTIFICAR_* para elegir quién recibe cada aviso interno. El comando python manage.py probar_correo envía un correo de prueba.

Qué vigilar: que en producción CORREO_MODO sea real, que ningún correo nuevo salga sin la plantilla y que los encargados de cada cliente tengan el correo correcto.

## Correos de clientes, central de monitoreo y qué programar

Mientras los clientes se acostumbran a radicar en la plataforma, siguen pidiendo servicios por correo. La plataforma lee en modo solo lectura el buzón del Coordinador TIC (comando revisar_buzon, cada 10 minutos; variables BUZON_IMAP_HOST, BUZON_IMAP_USUARIO y BUZON_IMAP_CLAVE en el .env del servidor). Cada conversación de un cliente queda en Área técnica, «Correos de clientes», como solicitud de servicio, cotización o mensaje sobre un ticket. Desde ahí se crea el ticket con los datos del correo, o se marca como ya gestionado o descartado. Los correos internos, automáticos y de remitentes que no son clientes no se avisan.

La central de monitoreo de Seguridad Jano manda cada día una tabla de Excel con las alarmas y cámaras que tienen falla (abonado, app, cámaras, cuenta y observación). Entra sola si llega por correo al buzón desde la central (BUZON_CENTRAL_REMITENTES), o el coordinador la sube en «Novedades de monitoreo». Cada fila se ubica en su sede por el abonado de alarma, por una cuenta ya asignada o por el nombre. Si la misma falla sigue al día siguiente, se suma a la misma novedad (no se duplica); si un reporte ya no la trae, queda marcada «no aparece». Desde las novedades se crea el ticket de la sede.

Lista de lo que hay que programar: el asistente junta en una sola lista los correos de clientes que piden un servicio o una cotización, las fallas de la central sin ticket y los tickets recepcionados o pendientes de nueva visita que aún no están en el cronograma. Lo de la misma sede sale en un solo renglón: si el cliente escribió y la central reporta la misma sede, el renglón dice que lo reportan los dos y no se avisa dos veces. Un correo se junta con una sede cuando nombra la sede o su abonado, cuando el cliente tiene una sola sede activa o cuando habla del ticket de esa sede. La lista sale en Alertas del asistente (la primera), en Mi día y, cada mañana, por correo con el comando resumen_diario.

Correo diario: resumen_diario corre todos los días antes de las 8 a. m. (por ejemplo a las 7:30), revisa el buzón y envía solo la lista. Va a los correos de ASISTENTE_RESUMEN_PARA (por ejemplo un correo personal, para verla sin entrar a la plataforma) o, si no existe, a los coordinadores. Si no hay nada por programar no envía nada. Para probarlo sin enviar: python manage.py resumen_diario --simular.

Qué vigilar: que el cron de revisar_buzon y el de resumen_diario estén programados, que las sedes tengan su abonado de alarma (así la central se ubica sola) y que las cuentas que quedan «sin sede» se asignen una vez, porque la plataforma las recuerda.

## Indicadores, reportes y Mi día

Mi día: cada persona ve lo que tiene pendiente según su área. Para el coordinador incluye correos de clientes, fallas de la central de monitoreo sin ticket, tickets por recepcionar, por programar, mantenimientos por programar, visitas pasadas sin acta, informes pendientes y autorizaciones sin respuesta. Dirección ve además lo que espera su aprobación.

Centro de indicadores: tiempos de respuesta, cumplimiento, calificaciones y volumen por cliente, técnico y tipo, con metas para comparar. Reportes en Excel: exportación de tickets, actividades y otros datos.

Qué vigilar: revisar Mi día al empezar la jornada y los indicadores una vez por semana comparando con la semana anterior.

## Tareas automáticas y despliegue

Algunas tareas corren solas porque el servidor las programa (cron). Si una no está programada, esa parte deja de funcionar sin avisar: cerrar_resueltos (cada hora), enviar_cronograma (jueves en la tarde), generar_mantenimientos (diario, avisa los mantenimientos que llegan), alerta_stock (semanal), avisar_propuestas_sin_respuesta (diario), secop_automatico (diario a las 6 a. m.: trae procesos del SECOP II y los revisa con IA dentro de un tope), informe_mejora (lunes, informe del asistente), revisar_buzon (cada 10 minutos: correos de clientes y reporte de la central) y resumen_diario (diario antes de las 8 a. m.: lista de lo que hay que programar, por correo).

Despliegue: el README describe que cada cambio en main de GitHub llega al servidor por Plesk Git, que migra, recoge estáticos y reinicia, con actualizar.sh como respaldo. En diciembre de 2026 el código también se ha copiado y migrado a mano con /opt/plesk/python/3/bin/python3.10 como usuario y.prada. Conviene dejar un solo método claro.

Diagnóstico: python manage.py estado_plataforma (estado sin mostrar secretos), python manage.py check --deploy (seguridad para producción) y python manage.py probar_correo.

Regla de trabajo: ningún cambio llega a producción sin revisión y sin el visto bueno del coordinador.

## Inteligencia artificial en la plataforma

La plataforma no aprende sola de todo lo que pasa en ella. Guarda todo (historial, actas, hallazgos, cambios), y el asistente del coordinador es lo que revisa esa información para proponer mejoras.

Mejorar redacción: antes de reescribir un texto busca los documentos aprobados más parecidos, les quita los datos del cliente y los usa como ejemplo de estilo; también aprende de ejemplos enseñados y de las correcciones de los usuarios. No se reentrena ningún modelo. Usa REDACCION_API_KEY, con tope de 100 mejoras por persona al día.

Asistente del coordinador: Preguntar (responde con esta guía y con lo aprendido), Alertas (revisión sin IA de lo que hay por programar y de lo que se está quedando atrás), Informes de mejora (cada lunes, por correo) y Lo aprendido (reglas que guarda el coordinador). Usa ASISTENTE_API_KEY. Sin clave funciona igual, pero sin redacción con IA: muestra las secciones de la guía que coinciden y un informe armado con reglas.

Cada módulo con IA tiene su propia clave en el .env del servidor (REDACCION_API_KEY, SECOP_API_KEY, ASISTENTE_API_KEY) para llevar el gasto por separado. La clave nunca va en el repositorio ni en un chat.
