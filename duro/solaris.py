"""Corpus solaris del benchmark duro v2 (`python evaluar.py --duro`). Formato y helpers: duro/comun.py.

Plataforma inventada de monitorizacion de placas solares con tres entornos (dev, staging y prod). Los entornos
son casi gemelos: puertos, hosts, regiones (Norte-1 y Norte-2) y versiones (v4.2.0 y v4.2.1) cambian de uno a otro.
Determinista: el ruido sale de random.Random con semilla fija; la unica fecha variable es `hoy`.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from duro.comun import Preguntas, nota

SEMILLA = 20261209
LETRAS_ACTIVO = "ACDEFGHJKLMNPRSTUVWXYZ"

AGENTS = """# solaris

Plataforma de monitorizacion de placas solares. Tres entornos: dev, staging y prod.
Estas reglas son obligatorias para cualquier agente que toque el repositorio.

## Despliegues
- Ventana de despliegue en prod: martes y jueves, de 22:00 a 23:30.
- Excepto en agosto, la ventana de prod pasa a ser lunes, de 06:00 a 07:30.
- No se despliega los viernes salvo hotfix aprobado por la guardia.
- Staging: se despliega cualquier dia laborable antes de las 12:00.
- Los despliegues salen siempre desde la pipeline, nunca a mano.

## Quien aprueba
Los cambios a produccion los aprueba Olalla Teixeiro, jefa de plataforma. La guardia la cubre el SRE de turno, segun [[turnos-guardia]].

## Puertos locales (desarrollo)
| Servicio | Puerto local | Responsable |
|---|---|---|
| ingesta | 8440 | Hugo Ballesteros |
| alertas | 8447 | Nerea Calvache |
| panel | 8450 | Quirze Mas |
| api | 8452 | Jaime Ardanuy |
| informes | 8455 | Garazi Lekuona |

## Reglas generales
- Ningun secreto va en las notas ni en el repositorio. Las claves viven en el gestor del cluster.
- Cada nota lleva su fecha de confirmacion. Si un dato cambia, se reescribe la nota.
- Las decisiones se registran con su motivo. Lo anulado se marca, no se borra.
"""


def _estado(hoy: date) -> str:
    return f"""# solaris · estado

Ultima revision: {hoy.isoformat()}. Se reescribe entero al cerrar tarea.

## En curso
- Ingesta de staging escucha en 8441 desde la migracion de octubre.
- Version desplegada en produccion: v4.2.1.
- Migracion de la base de series cerrada. El detalle esta en la bitacora.
- Pendiente: revisar la alerta de bateria baja tras el postmortem de octubre.
- Pendiente: decidir si el panel de staging pasa a la region Norte-1.

## Siguiente
- Probar la renovacion automatica de certificados en staging antes de cerrar el mes.
- Revisar con la API los clientes que llegan al limite a mediodia.
"""


LECCIONES = """# solaris · lecciones activas

Tope 3 KB. Una linea por correccion, con fecha y motivo.
- 2026-10-21: Cambiar un puerto sin tocar la tabla de AGENTS.md dejo staging apuntando al puerto viejo. Motivo: el proxy rechazo lotes durante dos horas.
- 2026-11-05: Una renovacion de certificado hecha a mano se olvido. Motivo: caducidad sin aviso en la ingesta de produccion.
- 2026-11-24: Los informes de guardia citan la hora en UTC. Motivo: dos turnos discreparon sobre la hora de un corte.
- 2026-12-01: Antes de tocar la retencion de logs, avisar a auditoria. Motivo: una reclamacion llego tras un cambio silencioso.
"""


def _conf(hoy: date, dias: int) -> str:
    return (hoy - timedelta(days=dias)).isoformat()


def _registro(rng: random.Random) -> str:
    lineas = []
    for n in rng.sample([x for x in range(4380, 4470) if x != 4417], 39):
        dia = rng.choice([d for d in range(1, 31) if d != 18])
        hora = f"{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}"
        svc = rng.choice(["ingesta", "alertas", "panel", "api", "informes"])
        env = rng.choice(["staging", "prod"])
        res = rng.choice(["OK", "OK", "OK", "REVERTIDO"])
        m, s = rng.randint(0, 9), rng.randint(0, 59)
        if (m, s) == (3, 42):
            s = 43
        lineas.append((f"2026-11-{dia:02d} {hora}", f"deploy #{n} {svc} {env} {res} duracion {m}m{s:02d}s"))
    lineas.append(("2026-11-05 22:14:03", "deploy #4417 ingesta prod OK duracion 3m42s"))
    lineas.sort()
    return "# Registro de despliegues (exportado del pipeline)\n\n" + "\n".join(f"{a} {b}" for a, b in lineas) + "\n"


def _inventario(rng: random.Random) -> str:
    hosts = [(f"ingesta-prod-{i}", "prod", "Norte-1", "ingesta") for i in range(1, 5)]
    hosts += [(f"panel-prod-{i}", "prod", "Norte-1", "panel") for i in range(1, 3)]
    hosts += [(f"alertas-prod-{i}", "prod", "Norte-1", "alertas") for i in range(1, 3)]
    hosts += [(f"api-prod-{i}", "prod", "Norte-1", "api") for i in range(1, 3)]
    hosts += [("informes-prod-1", "prod", "Norte-1", "informes"),
              ("db-prod-1", "prod", "Norte-1", "base-datos-primaria"),
              ("db-prod-2", "prod", "Norte-1", "base-datos-replica")]
    hosts += [(f"ingesta-staging-{i}", "staging", "Norte-2", "ingesta") for i in range(1, 4)]
    hosts += [("panel-staging-1", "staging", "Norte-2", "panel"),
              ("alertas-staging-1", "staging", "Norte-2", "alertas"),
              ("api-staging-1", "staging", "Norte-2", "api"),
              ("informes-staging-1", "staging", "Norte-2", "informes"),
              ("db-staging-1", "staging", "Norte-2", "base-datos-primaria"),
              ("db-staging-2", "staging", "Norte-2", "base-datos-replica")]
    hosts += [(f"edge-norte-1-{i:02d}", "prod", "Norte-1", "buffer-edge") for i in range(1, 11)]
    hosts += [(f"dev-pc-{i:02d}", "dev", "local", "desarrollo") for i in range(1, 13)]
    filas = ["host;entorno;region;rol;cpu;ram_gb;activo"]
    for host, entorno, region, rol in hosts:
        if host == "db-prod-2":
            cpu, ram, activo = 32, 256, "AC-7741-B"
        else:
            cpu, ram = rng.choice([8, 16, 32, 64]), rng.choice([64, 128, 256])
            activo = f"AC-{rng.randint(1000, 6999)}-{rng.choice(LETRAS_ACTIVO)}"
        filas.append(f"{host};{entorno};{region};{rol};{cpu};{ram};{activo}")
    return "\n".join(filas) + "\n"


PM_TELEMETRIA = """# Postmortem: telemetry loss during the 2026-09-09 ingest outage

## Summary
On 2026-09-09 the ingest service in production stopped accepting telemetry batches for almost three hours. The service runs in the Norte-1 cluster (see [[ficha-cluster-norte-1]]). Inverters kept sending data, but most batches were rejected because the rate limiter of the ingest workers read the local clock. After the clocks were corrected and the edge buffers were replayed, most of the data was recovered. The part that was not recovered is listed in the impact section. This review follows the blameless format used by the platform team. It describes what happened and why, not who should have noticed sooner.

## Background
Inverters send their batches through edge gateways. The gateways keep a short local buffer, so a short outage upstream does not lose data. The ingest workers read each batch, check its timestamp against a per-inverter token bucket, and store it in the time series database. The buffers are cleared by a retention job that runs on its own schedule. The clock drift runbook was written after an earlier incident and was never linked from the service note.

## Timeline (UTC)
- 01:52: the hypervisor of host ingesta-prod-3 reports a clock skew of 4.1 seconds after a live migration that nobody announced to the platform team.
- 02:09: the first batch rejection appears in the logs. The limiter sees batch timestamps that look like they come from the future and drops them through the penalty path.
- 02:14: the alert for rejected batches does not fire, because the alert only counts timeouts.
- 02:40: Hugo Ballesteros, on call, notices a flat line on the dashboard for the plant group of the Norte-1 cluster and opens an incident.
- 02:58: the team confirms that all four ingest workers share the same limiter configuration, so the skew affects every worker in the same way.
- 03:05: the workers are stopped in a controlled order, to avoid a second failure on the database replica when the connections drop at once.
- 03:18: the clock on each host is resynchronised against the internal time source and checked twice.
- 03:50: workers restart in batches of one. Each batch is checked for rejections before the next one starts.
- 04:12: normal ingestion resumes. The edge buffers start replaying the stored batches in their original order.
- 05:31: replay finishes for 19 of 23 plants. The other four plants had buffers that a retention job cleared before the replay reached them.

## Impact
Dashboards for the affected plants showed no data for close to three hours. Customers saw a flat line and a warning banner in the panel. Alerts based on missing data were delayed, not lost, because the alert engine waits for the window to close before it decides. Batches that were replayed are complete. Batches that were cleared before the replay are gone. The support team answered 61 tickets during the incident. All of them received the same explanation and a link to this review.

## Root cause
The rate limiter keeps one token bucket per inverter. Each bucket refills by comparing the batch timestamp sent by the inverter with the local monotonic clock of the worker. When the hypervisor moved the clock forward, batch timestamps looked older than the refill window, and the limiter applied the penalty path. The penalty path returns a retryable error. The firmware of the inverters retries only three times, and after the third attempt it discards the batch. That is why the loss was real and not only delayed.

## Contributing factors
- The alert for rejected batches counted only timeouts. Rejections stayed silent for almost three hours.
- The live migration was not announced to the platform team. The change window had been booked for a different host.
- The edge buffer retention was shorter than the replay window, and the retention job used the same clock as the limiter.
- The runbook for clock drift lived in a note that nobody had opened since the spring.
- The dashboard showed the number of batches received, not the number accepted, so the flat line looked like an empty plant and not like a rejection.

## Action items
- Owner: Nerea Calvache. Add a rejection-rate alert for ingest, with a threshold of 2 percent over 10 minutes. Due: 2026-10-05.
- Owner: Jaime Ardanuy. Move the rate limiter to a server-side monotonic clock and reject future timestamps with a clear error code. Due: 2026-10-19.
- Owner: Quirze Mas. Announce live migrations on the platform channel at least 24 hours before the window. Due: 2026-09-25.
- Owner: Garazi Lekuona. Change the buffer retention job so that it runs after the replay window closes. Due: 2026-10-09.
- Owner: Teodora Brieva. Rewrite the clock drift runbook and link it from the ingest service note. Due: 2026-09-30.
- Owner: Hugo Ballesteros. Show accepted and rejected batches side by side on the plant dashboard. Due: 2026-10-16.

## Lessons
Silent failures are harder to see than loud ones. A dashboard that goes flat is not enough when the data still arrives and is thrown away. The team agreed to measure rejections as a first-class metric, not as a side effect of timeouts. The team also agreed that a clock change is a deploy-level event, with its own announcement, rollback plan and check. A change that touches time is never an infrastructure detail.

## Final figures
The replay recovered most of the telemetry. The number of messages that never reached storage during the window was calculated from the edge buffer counters after the replay finished, and it was cross-checked against the inverter logs for the same hours. Messages not ingested during the window: 184,000 messages.
"""

PM_ALERTAS = """# Postmortem: alertas de bateria tardias en octubre

## Resumen
Entre el 2026-10-22 y el 2026-10-23, las alertas de bateria baja de inversor llegaron tarde a los responsables de planta. Ningun inversor se quedo sin atencion, porque el personal de campo recibio un aviso por otra via. Pero las alertas oficiales se retrasaron de forma repetida. Este documento describe la cronologia, la causa y las acciones, con responsables y fechas.

## Antecedentes
La regla de bateria baja avisa cuando la carga de un inversor baja del 15 % durante 30 minutos. El motor de reglas evalua cada cierto intervalo la cola de avisos del canal SMS, y de ahi salen los mensajes a la guardia. La regla y el canal estan descritos en [[reglas-alertas]] y en [[servicio-alertas]]. El canal de criticas sigue lo que fija {{dec:canal}}.

## Cronologia
- 2026-10-22 06:40: la guardia recibe el primer aviso tardio de una planta de Norte-1. El inversor llevaba cerca de una hora por debajo del umbral.
- 2026-10-22 09:15: un segundo aviso llega con el mismo retraso. La guardia lo anota en el registro, sin abrir incidente.
- 2026-10-22 13:02: el equipo revisa la cola de avisos y encuentra 1.900 mensajes pendientes. Hay correos duplicados de una prueba anterior.
- 2026-10-22 16:30: se limpian los duplicados a mano. La cola vuelve a ser normal durante unas horas.
- 2026-10-23 07:20: el retraso vuelve. Esta vez el motor de reglas tarda mas de 40 minutos entre ciclos.
- 2026-10-23 11:48: Garazi Lekuona abre el incidente y pide la traza del motor.
- 2026-10-23 14:05: se localiza la causa. El intervalo de evaluacion se alargo en la ultima version del servicio y nadie lo ajusto.

## Impacto
Durante las dos jornadas, 23 inversores generaron alertas de bateria baja con retraso. Ningun inversor llego a apagarse por esta causa. Pero dos plantas tuvieron que enviar personal de campo sin el aviso previo. La revision de guardia calcula el coste en horas de desplazamiento, no en energia perdida. Los clientes no recibieron ningun aviso publico, porque el panel no mostraba el retraso.

## Causa raiz
El intervalo de evaluacion del motor de reglas estaba fijado en 5 minutos. Pero la version de staging lo cambio a un valor variable que depende del tamano de la cola. Cuando la cola crecia, el intervalo tambien crecia, y eso se retroalimentaba. La combinacion con los correos duplicados convirtio un retraso pequeno en uno grande. Las pruebas de rendimiento no cubrian colas con tantos mensajes pendientes.

## Factores que contribuyeron
- La cola de avisos no tenia limite de duplicados, y el canal SMS no lo avisaba.
- El panel de guardia mostraba el numero de avisos enviados, no el numero de avisos entregados.
- La prueba de rendimiento se hacia siempre con colas vacias.
- La guardia del fin de semana no tenia un contacto para escalar un retraso.
- Nadie tenia asignado el seguimiento del intervalo tras el cambio de version.

## Acciones
- Responsable: Garazi Lekuona. Fijar el intervalo de evaluacion en 1 minuto y quitar la version variable. Fecha limite: 2026-11-02.
- Responsable: Nerea Calvache. Deduplicar los avisos antes de encolarlos. Fecha limite: 2026-11-09.
- Responsable: Jaime Ardanuy. Anadir a las pruebas de rendimiento colas de 2.000 mensajes. Fecha limite: 2026-11-13.
- Responsable: Quirze Mas. Mostrar en el panel los avisos entregados junto a los enviados. Fecha limite: 2026-11-20.
- Responsable: Hugo Ballesteros. Revisar con la guardia el contacto de escalado del fin de semana. Fecha limite: 2026-11-06.

## Comunicacion
Durante el incidente se aviso a los responsables de planta por correo y se les pidio que confirmaran la recepcion de cada aviso. Dos de ellos respondieron que habian recibido el aviso con mas de una hora de retraso, y que habian decidido enviar personal sin esperar a la alerta oficial. El equipo de soporte recibio once consultas de clientes y respondio con un texto fijo. Ese texto se reviso al dia siguiente para explicar mejor el origen del retraso, sin culpar a nadie.

## Pruebas posteriores
Tras la correccion, el equipo repitio el escenario del 23 de octubre en un entorno de pruebas, con una cola de 2.000 mensajes y correos duplicados a proposito. El aviso de bateria baja llego a los responsables en tiempos parecidos a los normales. Ademas, se anadio una prueba que falla si el intervalo de evaluacion depende del tamano de la cola. Esa prueba forma ahora parte del proceso de cambio del servicio, y nadie puede saltarsela sin dejar una nota con su motivo.

## Cierre
Durante el incidente, el retraso medio de las alertas de bateria fue de 47 minutos. El maximo fue de 1 hora y 12 minutos, en una planta de Norte-1 el 2026-10-23. La revision se da por cerrada cuando el aviso de bateria baja llega en menos de 5 minutos en las pruebas de carga de noviembre.
"""

PM_CERTIFICADO = """# Postmortem: expired certificate on the ingest gateway

## Summary
The certificate CRT-0318, issued for the ingest gateway ingest-gw-01 in the Norte-1 cluster, expired without warning. For about 40 minutes, the inverters that connect through that gateway could not complete the TLS handshake. Telemetry from the affected plants was held in the edge buffers and replayed once the new certificate was installed. The review covers why the renewal was missed and what changes so that it cannot happen again.

## Background
The gateway terminates TLS for the inverters. Its certificate was renewed by hand once a year, based on a calendar reminder owned by the platform team. The renewal procedure is kept by the platform team. The gateway itself is listed in [[ficha-cluster-norte-1]] under the ingest path. The weekly check of certificate dates was part of the monitoring suite, but it was turned off during a migration of that suite in the summer.

## Timeline
- Expiry day, 06:00 UTC: the certificate expires. The gateway starts rejecting the handshake from every inverter that connects through it.
- Expiry day, 06:12: the first reconnect failures are logged. They are counted as network errors, not as certificate errors.
- Expiry day, 06:31: a plant operator reports that the panel shows no new data for the plant.
- Expiry day, 06:44: the on-call engineer checks the gateway and finds the certificate expired.
- Expiry day, 07:05: a renewed certificate is issued from the internal authority and installed on the gateway.
- Expiry day, 07:22: the inverters reconnect. The edge buffers replay the held batches.
- Expiry day, 08:10: the replay finishes and the incident is closed.

## Impact
For about 40 minutes, around 300 inverters were unable to send telemetry. The edge buffers held the data and replayed it without loss. Two customers opened support tickets, because the panel showed an empty plant for a while. No alert fired at expiry, because the certificate check ran once a week and had been disabled during the migration.

## Root cause
The calendar reminder was attached to a person who had moved to another team in the summer. Nobody was assigned to the reminder, and the renewal was not in the on-call checklist. The certificate check was disabled during the monitoring migration and was never turned back on. Two independent safeguards failed at the same time. Either one alone would have been enough to catch the expiry in time.

## Action items
- Owner: Ulises Ferrandiz. Route every certificate expiry alert to the on-call channel, with a warning at 30 days and a critical warning at 7 days. Due date: 2026-12-04.
- Owner: Teodora Brieva. Move the renewal to an automatic process that starts 30 days before expiry. Due date: 2026-12-18.
- Owner: Garazi Lekuona. Re-enable the weekly certificate check and add it to the migration checklist. Due date: 2026-11-27.
- Owner: Hugo Ballesteros. Review the on-call checklist with the new renewal step. Due date: 2026-11-30.

## Communication during the incident
The incident channel was opened at 06:44. The platform lead posted updates every fifteen minutes until the replay finished. Plant operators received a short message that said the panel data would return after the replay. Customers with open tickets received the same message, with the expected time of recovery. No customer had to change any setting on their side, because the inverters reconnect by themselves once the gateway accepts the handshake again.

## Follow-up checks
Three checks were added after the review. The first runs the certificate date check every hour, not every week. The second compares the expiry date of every gateway certificate with the calendar in the monitoring suite, and reports any mismatch. The third is a drill. Once a quarter the team rotates a test certificate on a staging gateway and checks that the alert fires at the planned warning level. The drill result goes into the change register with the name of the approver.

## Lessons
A reminder that belongs to a person is a reminder that can be lost with that person. A safety check that is disabled for a migration needs an owner and a date to come back. The team agreed that every expiry date must have an alert that does not depend on a calendar. The team also agreed that a migration checklist must list the checks it turns off.

## Closing
The gateway certificate was replaced and verified on the morning of the expiry day. The last check before the review confirmed the new certificate on the gateway, and the old calendar entry was closed. The date on which the certificate had expired, for the audit trail, was 2026-11-18.
"""

RB_FAILOVER = """# Runbook: database failover in prod

## Scope
This runbook applies to the primary database of the prod cluster in Norte-1, see [[ficha-cluster-norte-1]]. Staging has its own procedure and is not covered here. Only the on-call SRE may start a failover, after the on-call lead has approved it. The decision that sets this rule is {{dec:failover}}.

## Preconditions
Before starting, confirm all of the following:
- The replica db-prod-2 is healthy and reachable from both ingest groups.
- The replication lag is below 5 seconds for at least ten minutes.
- No backup job is running on the primary.
- The on-call lead has approved the failover in the incident channel.
If the replication lag is above the limit, do not promote the replica. Wait, and check again every five minutes.

## Steps
1. Freeze the ingest workers with the maintenance flag, so that no new writes arrive during the switch.
2. Confirm the final position of the primary and record it in the incident.
3. Promote db-prod-2 to primary with the cluster tool. Do not change the port in the service configuration. The proxy resolves the new primary by itself.
4. Check that the proxy points to the new primary and that writes are accepted.
5. Lift the maintenance flag on the ingest workers, one group at a time.
6. Watch the rejection and timeout counters for thirty minutes after the last group is back.
7. Rebuild the old primary as a replica once the incident is closed.

## Rollback
If the new primary rejects writes within ten minutes, put the maintenance flag back and point the proxy to the old primary, if that host is still reachable. If it is not reachable, keep the new primary and open a second incident. Never promote two primaries at the same time. A split brain is worse than a long outage.

## Communication
Post a start message in the incident channel with the time and the name of the approver. Post a finish message with the final timing. Notify the panel team, because the panel reads from the replica and may show stale data for a few minutes after the switch. Customers are told only if the stale window goes beyond ten minutes.

## Roles
- Incident lead: the on-call lead, who approves each step that changes the data path.
- Operator: the on-call SRE, who runs the steps and keeps the log.
- Observer: anyone from the platform team, who writes the timeline in the incident channel.

## Checks after the switch
After the switch, compare the row counts of the three largest tables between the new primary and the old copy. Any difference must be explained in the incident before the incident is closed. Check also that the backup job starts again on the new primary at its next scheduled time. A backup that runs on the old host after the switch is a finding, not a warning.

## Notes for auditors
The failover is a change to the data path, so it is logged in the change register with the approver, the timestamps and the list of steps that were run. The runbook is reviewed each quarter after the drill. A step that was skipped during a real incident must be written down in the review, even if the failover went well.

## Pre-drill checklist
Before each quarterly drill, the operator checks the copy of the prod cluster. The copy must have the same schema version as prod, the same number of replicas and the same proxy configuration. The team lead signs the checklist, and the drill starts only after the signature. If any item fails, the drill is postponed and the reason is written in the drill log, so that the next drill can be compared with the previous ones. A drill that runs on an outdated copy does not count for the timings below. The checklist also asks for a fresh backup of the copy, taken the same morning.

## Drill history and expected timings
The drill runs once per quarter in a copy of the prod cluster. The timings below come from the last three drills and are the reference for the incident channel.
- Drill of the first quarter: 6 min 35 s from detection to write acceptance.
- Drill of the second quarter: 5 min 02 s from detection to write acceptance.
- Last drill: 4 min 10 s from detection to write acceptance.
A drill is accepted only if no write is lost and the replication check passes at the end.
"""

RB_RESTAURACION = """# Runbook: restoring a backup

## Scope
This runbook covers the restore of a backup of the prod or staging database into a separate host. It does not cover a failover. For a failover, use the failover runbook.

## Preconditions
- The backup set is listed in the backup catalogue with its date.
- The target host is in a separate network segment from the live database.
- An operator from the platform team is on shift.

## Steps
1. Download the backup set to the restore host.
2. Check the manifest and the size of each file against the catalogue.
3. Restore the database into an empty instance, never over a live one.
4. Run the consistency query and save its output in the ticket.

## Verification
Before the restore is accepted, compare the checksum manifest of the backup with the manifest stored at backup time. A mismatch means the copy is damaged. Do not use it, and open an incident with the backup job id.

## Notes
Restores into the same host as the live database are not allowed. A restore test that passes once is not enough. Repeat the test each month, as the copies policy describes.
"""

BITACORA = """# Bitacora de la migracion de la base de series

## Antecedentes
La base de series anterior llevaba dos anos sin ampliar y empezaba a responder tarde en los informes mensuales. Esta bitacora recoge la migracion a la base vigente, con las pruebas, las semanas de trabajo y el corte final. La decision que fija el destino es {{dec:ts4}}.

## Plan
El plan tenia cuatro fases: copia de la base actual en un entorno aparte, carga de prueba, doble escritura durante una semana y corte. La doble escritura se decidio para poder volver atras sin perder datos. Cada fase tenia un responsable y un criterio de salida escrito antes de empezar.

## Pruebas de carga
Se probaron lotes de 200, 400 y 800 mensajes por segundo durante cuatro horas cada uno. Con 800 la latencia de consulta subio por encima del limite del panel, asi que el limite de diseno se fijo por debajo de ese punto. Las consultas de informes mensuales bajaron de casi una hora a unos minutos.

## Pruebas de restauracion
Se restauro la copia de la base actual en una maquina aparte tres veces antes de empezar. En las tres se comprobaron los conteos por planta y la suma de control de cada tabla. Ninguna restauracion necesito repetir la carga completa, pero una de ellas tardo casi el doble de lo previsto por el tamano del disco.

## Semana 41
Durante la primera semana se activo la doble escritura en staging. Hubo dos discrepancias de conteo, las dos por un reintento de lote que se contaba dos veces. Se corrigio el contador y se repitio la prueba. Ninguna discrepancia llego a produccion.

## Semana 42
En la segunda semana se activo la doble escritura en produccion, solo para las plantas del grupo piloto. Las consultas de esas plantas salieron de las dos bases y se compararon cada noche. Coincidieron en todas las noches menos en una, que se debio a un cambio de zona horaria en un informe.

## Incidencias menores
- Un reinicio del servicio de informes dejo sin exportar la noche del martes. Se recupero a mano al dia siguiente.
- La replica de staging se quedo sin disco durante una tarde. Se amplio el volumen y no hubo perdida de datos.
- El panel mostro una grafica vacia para una planta piloto durante veinte minutos. La causa fue una cache sin vaciar tras el cambio de consulta.

## Coordinacion
Cada cambio de consulta paso por revision de la guardia antes de subir. Las ventanas se pidieron en el canal de plataforma con un dia de antelacion. La ventana de produccion no coincidio con ningun despliegue, porque el martes y el jueves se reservaron solo para la migracion.

## Recursos y reparto
El trabajo lo hicieron tres personas del equipo de plataforma, con apoyo de la guardia en las ventanas de noche. Se usaron dos maquinas de pruebas durante cuatro semanas, una para la carga y otra para las restauraciones. La copia de la base actual ocupo casi el doble de espacio que la base en uso, porque conservaba el historial de compactaciones. Ese espacio se libero al cerrar la migracion, con una nota en el registro de cambios para que nadie lo tome por un error.

## Comunicacion con clientes
Los clientes de las plantas piloto recibieron un aviso una semana antes de la doble escritura. El aviso explicaba que el panel podria mostrar datos con un retraso de unos minutos durante las ventanas de escritura. Ningun cliente pidio cancelar. Dos clientes preguntaron por el historial antiguo, y se les explico que las consultas de mas de dos anos se mantienen en la base anterior, consultable en modo solo lectura hasta el fin de ano.

## Lecciones de la migracion
La primera leccion fue que la doble escritura necesita un contador de lotes reintentados desde el principio. Sin ese contador, las discrepancias de la semana 41 habrian parecido un fallo de datos y no un reintento. La segunda fue que las consultas de informes deben probarse con el mismo volumen que tendran en produccion, no con una muestra pequena. La tercera, que el panel debe avisar cuando una cache se vacia tarde, porque una grafica vacia parece un corte. Estas tres lecciones se trasladaron a la lista de revision de cambios de la plataforma.

## Corte final
El corte final de la base de series se hizo en una ventana de dos horas y media, con el panel en modo lectura. Durante la ventana se paro la ingesta de las plantas, se copiaron los ultimos lotes y se apunto el desplazamiento de cada planta. Al terminar, la base nueva tenia el mismo numero de filas que la anterior, mas los lotes llegados durante la doble escritura. El corte final se hizo el 14 de octubre.
"""

FICHA_NORTE_1 = """# Cluster Norte-1 (produccion)

Ficha del cluster de produccion. Fuente de verdad para prod.

## Region
Region: Norte-1. Entorno: prod.

## Hosts
- db-prod-1: base de datos primaria.
- db-prod-2: replica de lectura.
- Edge e ingesta: ver el inventario en memoria/documentos.

## Puertos
- Puerto de la base de datos: 5432.
- Puerto de la ingesta: 8443.

## Version
Version desplegada: v4.2.1.

## Alertas y capacidad
- Reglas de alerta activas: 58 reglas.
- Inversores monitorizados: 412 inversores.

## Replica de lectura
La replica db-prod-2 la usa el panel. Ver [[servicio-panel]].
"""

FICHA_NORTE_2 = """# Cluster Norte-2 (staging)

Ficha del cluster de staging. Se usa para probar cada version antes de la ventana de prod.

## Region
Region: Norte-2. Entorno: staging.

## Hosts
- db-staging-1: base de datos primaria.
- db-staging-2: replica.

## Puertos
- Puerto de la base de datos de db-staging-2: 5442.
- Puerto de la ingesta: 8441.

## Version
Version desplegada: v4.2.0.

## Alertas y capacidad
- Reglas de alerta activas: 37 reglas.
- Inversores de prueba: 96 inversores.

## Gasto
Gasto de hosting: 1.200 EUR.

## Planta piloto
La planta piloto de Ortiga tiene 32 inv. y usa el inversor Sirio KX-9.

## Pausa de verano
La ingesta de staging se pausa del 15 de julio al 31 de agosto.
"""

SERVICIO_INGESTA = """# Servicio de ingesta

## Que hace
Recibe la telemetria de los inversores y la guarda en la base de series.

## Donde corre
En produccion, dentro del cluster [[ficha-cluster-norte-1]]. En staging, dentro de [[ficha-cluster-norte-2]].

## Lotes
El tamano maximo de lote es de 512 mensajes. Los lotes mayores se rechazan con un error reintentable.

## Datos de series
La base de series vigente es la que fija {{dec:ts4}}.

## Logs
La retencion de logs del servicio sigue lo que fija {{dec:lr3}}.
"""

SERVICIO_ALERTAS = """# Servicio de alertas

## Que hace
Evalua las reglas de alerta y envia los avisos a la guardia y a los equipos.

## Reglas de staging
Las reglas de staging viven en el cluster [[ficha-cluster-norte-2]].

## Canal
El canal de alertas criticas es el que fija {{dec:canal}}.

## Tabla de reglas
La tabla completa de reglas de produccion esta en [[reglas-alertas]].
"""

SERVICIO_PANEL = """# Servicio de panel

## Que hace
Muestra a los clientes sus placas, sus inversores y sus alertas.

## Lecturas
El panel lee sus datos de la replica de lectura del cluster de produccion. Ver [[ficha-cluster-norte-1]].

## Puerto local
El puerto local del panel esta en la tabla de AGENTS.md.
"""

SERVICIO_INFORMES = """# Servicio de informes

## Que hace
Genera los informes mensuales de cada planta.

## Exportacion
El formato de exportacion vigente es el que fija {{dec:fmt2}}.

## Calendario
Se ejecuta cada noche a las 03:00 y deja los ficheros en la carpeta de exportacion.
"""

SERVICIO_API = """# Servicio de API

## Que hace
Da acceso externo a los datos de las plantas, con claves por cliente.

## Limites
Los limites vigentes son los que fija {{dec:api2}}.

## Balanceo
El balanceo de peticiones se hace desde el cluster [[ficha-cluster-norte-1]].
"""

COPIAS = """# Copias de seguridad

## Produccion
Respaldos de produccion: cada 6 h, conservados 35 dias.

## Staging
Respaldos de staging: cada 24 h, conservados 10 dias.

## Pruebas de restauracion
Cada mes se restaura una copia en un entorno aparte. El procedimiento esta en [[runbook-restauracion-copias]].
"""

TURNOS = """# Turnos de guardia de noviembre

## Lunes a viernes
- Olalla Teixidor: de lunes a viernes, de 20:00 a 08:00.
- Olalla Teixeiro: de lunes a viernes, de 08:00 a 20:00 en semanas de revision.

## Fines de semana
- Hugo Ballesteros: sabados, de 09:00 a 21:00.
- Domingos: no hay guardia de domingo. Ver {{dec:guardia}}.
"""

REUNIONES = """# Reuniones de plataforma

## Seguimiento semanal
Reunion de seguimiento: lunes a las 10:30 h, en la sala 2.

## Revision de incidentes
La revision de incidentes se hace el jueves, tras el despliegue del martes.

## Planificacion
La planificacion mensual se cierra el primer viernes de cada mes.
"""

VPN_2025 = """# VPN de proveedores (2025)

## Puerto
La VPN de proveedores usaba el puerto 1194 (UDP).

## Usuarios
Acceso solo para los proveedores de telemetria de la primera fase.

## Estado
Historico. Se retiro cuando entro la nueva pasarela.
"""

PUERTOS_2025 = """# Puertos por entorno (2025)

## Staging
Ingesta de staging: 8421.

## Produccion
Ingesta de produccion: 8423.

## Panel
Panel de staging: 8430.
"""

VERSION_41 = """# Versiones 4.1 (historico)

## Produccion
Version en produccion durante 2025: v4.1.3.

## Staging
Version en staging durante 2025: v4.1.4.

## Cierre
Esta serie esta cerrada desde la entrada de la serie 4.2.
"""

TICKET_2208 = """# SOL-2208: lecturas erraticas del sensor

## Descripcion
El inversor 17 da lecturas de temperatura que saltan entre cero y valores normales.

## Diagnostico
El fallo aparece solo con firmware antiguo. Con el firmware nuevo no se reproduce.

## Solucion
Solucion: firmware 7.3.1 aplicado en el inversor 17.

## Cierre
Cerrado tras una semana sin incidencias.
"""

TICKET_2209 = """# SOL-2209: alerta duplicada de temperatura

## Descripcion
La regla de temperatura alta enviaba dos avisos por cada lectura.

## Causa
La regla estaba cargada dos veces por un cambio de configuracion.

## Cierre
Cerrado el 2026-10-14 tras desactivar la regla duplicada.
"""

REGLAS_ALERTAS = """# Reglas de alerta de produccion

## Tabla
| Regla | Umbral | Canal | Responsable |
|---|---|---|---|
| Bateria baja de inversor | 15 % durante 30 min | SMS-7 y correo | Hugo Ballesteros |
| Perdida de telemetria | 3 lotes seguidos | SMS-2 | Nerea Calvache |
| Temperatura alta | 70 C | SMS-4 | Quirze Mas |
| Corte de red de planta | 5 min sin datos | SMS-1 | Hugo Ballesteros |
| Panel sin lecturas | 10 min | correo | Quirze Mas |
| Rendimiento bajo | 20 % por debajo de lo esperado durante 1 h | correo | Garazi Lekuona |
| Certificado proximo a caducar | un mes | correo | Teodora Brieva |
| Inversor sin comunicar | 2 h | SMS-3 | Jaime Ardanuy |
| Lotes rechazados | 2 % en 10 min | SMS-5 | Nerea Calvache |
| Ventana de despliegue abierta fuera de hora | cualquier caso | correo | Garazi Lekuona |
| Disco de la base por encima del 80 % | 80 % | SMS-6 | Hugo Ballesteros |
| Replica con retraso | 5 s | SMS-8 | Jaime Ardanuy |
| Cola de avisos atascada | 500 mensajes | correo | Garazi Lekuona |
| Reloj desincronizado | 2 s | SMS-9 | Teodora Brieva |
| Inversor con firmware antiguo | version previa a 7.0 | correo | Quirze Mas |
| Lecturas duplicadas | 3 en 5 min | correo | Nerea Calvache |
"""

NOMBRES_RUIDO = ["Abril Sedano", "Itziar Oyarzun", "Lucio Benavente", "Eneko Aldasoro", "Maider Arrieta",
                 "Tomas Villasenor"]
PLANTAS_RUIDO = ["Mirador", "Lastur", "Abedul", "Cerro Alto", "Valdeorra", "Monte Gris", "Penalba", "Sotoserrano"]
TITULOS_TICKET = ["lectura cero en el inversor {k}", "panel lento al abrir la planta", "correo de alerta repetido",
                  "lote rechazado sin motivo claro", "hora desfasada en el registro"]
SOLUCIONES = ["Se reinicio el servicio de lectura y se vigila una semana.",
              "Se ajusto el tamano de la cola y se desplego en la siguiente ventana.",
              "El fallo era de configuracion. Se corrigio el archivo y se documento.",
              "Se actualizo el firmware del equipo de campo y se confirmo con el cliente."]


def _guardia(rng: random.Random, n: int, conf: str) -> str:
    p1, p2 = rng.sample(PLANTAS_RUIDO, 2)
    cuerpo = f"""# Informe de guardia, semana {n}

## Resumen
Guardia de la semana {n} con {rng.randint(3, 9)} avisos atendidos y {rng.randint(1, 4)} incidentes menores. Ningun corte de servicio supero los {rng.randint(8, 19)} min.

## Incidentes
- Planta {p1}: el colector se reinicio {rng.randint(1, 4)} veces por memoria. Se ajusto el limite del proceso.
- Planta {p2}: {rng.randint(20, 90)} lotes llegaron con retraso de {rng.randint(3, 19)} min. Causa: la red del operador.
- Panel: un cliente vio la grafica vacia durante {rng.randint(5, 25)} min. Se resolvio con una cache nueva.

## Alertas atendidas
- Bateria baja: {rng.randint(2, 12)} avisos, {rng.randint(0, 2)} sin intervencion.
- Temperatura alta: {rng.randint(0, 5)} avisos.
- Lecturas duplicadas: {rng.randint(1, 6)} avisos, todos del mismo modelo de firmware.

## Pendiente
- Revisar el consumo de memoria del colector en {p1}.
- Confirmar con el proveedor la fecha del parche de firmware.

## Turno
Guardia cubierta por {rng.choice(NOMBRES_RUIDO)}. Relevo sin incidencias.
"""
    return nota(f"guardia-sem-{n}", f"Informe de guardia de la semana {n}", cuerpo, conf, "turno de guardia")


def _ticket(rng: random.Random, n: int, conf: str) -> str:
    titulo = rng.choice(TITULOS_TICKET).format(k=rng.randint(1, 40))
    cuerpo = f"""# SOL-{n}: {titulo}

## Descripcion
Aviso recibido desde el panel de planta. El cliente describe lo que ve y no hay datos del inversor.

## Diagnostico
Se revisaron los registros de {rng.randint(2, 6)} horas. El problema se reproduce con lotes de mas de {rng.randint(40, 90)} filas.

## Solucion
{rng.choice(SOLUCIONES)}

## Cierre
Cerrado por {rng.choice(NOMBRES_RUIDO)} en la semana {rng.randint(36, 48)}. Sin impacto en clientes.
"""
    return nota(f"ticket-SOL-{n}", f"Ticket SOL-{n} del panel de planta", cuerpo, conf, "tablero de tickets")


def _changelog(rng: random.Random, k: int, conf: str) -> str:
    cuerpo = f"""# Panel 3.8.{k}

## Nuevo
- Filtro por fecha en la tabla de inversores. Pedido por {rng.choice(PLANTAS_RUIDO)}.

## Corregido
- Los graficos de la semana cortaban el ultimo dia. Ya no pasa.
- Un texto en euskera mostraba una coma donde iba un punto.

## Interno
- Limpieza de codigo en el modulo de exportacion.
"""
    return nota(f"changelog-panel-3.8.{k}", f"Cambios menores del panel 3.8.{k}", cuerpo, conf, "changelog del panel")


def _acta(rng: random.Random, n: int, conf: str) -> str:
    hora = rng.choice(["09:15", "09:45", "11:00"])
    cuerpo = f"""# Acta de reunion {n}

## Asistentes
{rng.choice(NOMBRES_RUIDO)}, {rng.choice(NOMBRES_RUIDO)} y el equipo de planta.

## Temas
- Revision de la semana y de los avisos pendientes.
- Plan de pruebas para el panel con {rng.randint(2, 9)} plantas piloto.

## Acuerdos
- Se revisa el consumo de memoria el proximo martes a las {hora}.
"""
    return nota(f"acta-reunion-{n:02d}", f"Acta de reunion {n} de plataforma", cuerpo, conf, "acta de reunion")


def _ruido(rng: random.Random, hoy: date) -> dict:
    out = {}
    for n in range(36, 48):
        out[f"memoria/notas/guardia-sem-{n}.md"] = _guardia(rng, n, _conf(hoy, rng.randint(2, 20)))
    for n in range(3001, 3011):
        out[f"memoria/notas/ticket-SOL-{n}.md"] = _ticket(rng, n, _conf(hoy, rng.randint(2, 20)))
    for k in range(0, 9):
        out[f"memoria/notas/changelog-panel-3.8.{k}.md"] = _changelog(rng, k, _conf(hoy, rng.randint(2, 20)))
    for n in range(1, 5):
        out[f"memoria/notas/acta-reunion-{n:02d}.md"] = _acta(rng, n, _conf(hoy, rng.randint(2, 20)))
    return out


def _decisiones() -> list[dict]:
    return [
        {"id": "ts1", "title": "Base de datos de series temporales",
         "decision": "Guardar las mediciones en InfluxDB 1.8, en un unico servidor",
         "why": "Era lo que ya conocia el equipo"},
        {"id": "ts2", "title": "Base de datos de series temporales (revision)",
         "decision": "Guardar las mediciones en PostgreSQL 14 con la extension TimescaleDB",
         "why": "Queriamos consultas SQL para los informes", "sustituye": "ts1"},
        {"id": "ts3", "title": "Base de datos de series temporales (revision 2)",
         "decision": "Guardar las mediciones en ClickHouse 23, en un solo nodo por entorno",
         "why": "Los informes tardaban demasiado", "sustituye": "ts2"},
        {"id": "ts4", "title": "Base de datos de series temporales vigente",
         "decision": "Guardar las mediciones en ClickHouse 24, con dos replicas: una en Norte-1 y otra en Norte-2",
         "why": "Asi sobrevive a la caida de un cluster entero", "sustituye": "ts3"},
        {"id": "lr1", "title": "Retencion de logs",
         "decision": "Conservar los logs 30 dias en todos los entornos",
         "why": "Valor por defecto del servicio de registros"},
        {"id": "lr2", "title": "Retencion de logs (revision)",
         "decision": "Conservar los logs 90 dias en prod y 14 dias en staging",
         "why": "Auditoria pidio mas margen en prod", "sustituye": "lr1"},
        {"id": "lr3", "title": "Retencion de logs vigente",
         "decision": "Retencion de logs en prod: 180 dias. Se mantiene la retencion de staging: 14 dias.",
         "why": "Reclamacion de auditoria de noviembre", "sustituye": "lr2"},
        {"id": "ci1", "title": "Pipeline de despliegue",
         "decision": "Desplegar con Jenkins y agentes en Norte-1",
         "why": "Era lo que tenia el equipo al empezar"},
        {"id": "ci2", "title": "Pipeline de despliegue vigente",
         "decision": "Desplegar con GitLab CI. Ya NO se usa Jenkins para desplegar nada.",
         "why": "Jenkins se caia casi cada semana", "sustituye": "ci1"},
        {"id": "api1", "title": "Limite de peticiones de la API",
         "decision": "600 peticiones por minuto por cliente, y 50 claves por cliente",
         "why": "Primer limite para clientes externos"},
        {"id": "api2", "title": "Limite de peticiones de la API vigente",
         "decision": "1.200 peticiones por minuto. Se mantiene el limite de 50 claves por cliente.",
         "why": "Los clientes grandes llegaban al limite a mediodia", "sustituye": "api1"},
        {"id": "fmt1", "title": "Formato de exportacion de informes",
         "decision": "Exportar los informes en CSV con punto y coma",
         "why": "Era lo mas facil de abrir en la oficina"},
        {"id": "fmt2", "title": "Formato de exportacion de informes vigente",
         "decision": "Exportar los informes en Parquet, con una particion por dia",
         "why": "CSV no escalaba con un ano de datos", "sustituye": "fmt1"},
        {"id": "guardia", "title": "Guardia de fin de semana",
         "decision": "No hay guardia de domingo: los incidentes del domingo se atienden en el turno del sabado.",
         "why": "Pocos incidentes en domingo y el equipo pidio descanso"},
        {"id": "viernes", "title": "Despliegues en viernes",
         "decision": "No se despliega los viernes salvo hotfix aprobado por la guardia.",
         "why": "El turno de viernes tiene menos personal"},
        {"id": "ventana", "title": "Ventana de despliegue en prod",
         "decision": "Martes y jueves, de 22:00 a 23:30.",
         "why": "Menos trafico de paneles en esa franja"},
        {"id": "graf", "title": "Licencia de Grafana",
         "decision": "Se elimina Grafana: el panel dibuja sus propios graficos.",
         "why": "Coste y mantenimiento de dos paneles"},
        {"id": "failover", "title": "Failover de la base de prod",
         "decision": "Failover manual, con aprobacion de la guardia.",
         "why": "Un failover automatico ya nos desperto dos veces"},
        {"id": "edge1", "title": "Buffers del edge",
         "decision": "Guardar los lotes en el edge durante 6 horas",
         "why": "Valor inicial del despliegue"},
        {"id": "edge2", "title": "Buffers del edge vigente",
         "decision": "Guardar los lotes en el edge durante 12 horas, con el reloj del servidor como referencia",
         "why": "El reloj de los inversores no es fiable", "sustituye": "edge1"},
        {"id": "cert1", "title": "Renovacion de certificados",
         "decision": "Renovacion manual de los certificados de la ingesta, una vez al ano",
         "why": "Bastaba con un recordatorio en el calendario"},
        {"id": "cert2", "title": "Renovacion de certificados vigente",
         "decision": "Renovacion automatica 30 dias antes de caducar, con el gestor de certificados del cluster",
         "why": "Tras la caducidad sin aviso de noviembre", "sustituye": "cert1"},
        {"id": "aprob", "title": "Aprobacion de cambios a produccion",
         "decision": "Los cambios a produccion los aprueba Olalla Teixeiro, jefa de plataforma.",
         "why": "Asi hay una sola persona que responde"},
        {"id": "canal", "title": "Canal de alertas criticas",
         "decision": "Las alertas criticas van por SMS a la guardia y por correo al equipo de plataforma.",
         "why": "El correo solo no despertaba a nadie"},
    ]


def _preguntas() -> list[dict]:
    P = Preguntas("solaris")
    # Notas largas: el dato va en la mitad final.
    P.q("nota_larga", "cuantos mensajes se perdieron en el corte de telemetria de septiembre",
        "postmortem-2026-09-telemetria.md", "184,000 messages")
    P.q("nota_larga", "cuanto duro el retraso de las alertas de bateria de octubre",
        "postmortem-2026-10-alertas-tardias.md", "47 minutos")
    P.q("nota_larga", "cuando caduco el certificado del balanceador de la ingesta",
        "postmortem-2026-11-certificado.md", "2026-11-18")
    P.q("nota_larga", "cuantos minutos tarda el failover de la base de datos de produccion",
        "runbook-failover-base-datos.md", "4 min 10 s")
    P.q("nota_larga", "que dia se hizo el corte final de la migracion de la base de series",
        "bitacora-migracion-2026.md", "14 de octubre")
    # Cadenas v1 -> v4 y actualizacion parcial (lr3 cambia prod y mantiene staging).
    P.q("cadena", "que base de datos de series temporales usamos ahora", "@ts4", "ClickHouse 24",
        ["@ts2", "@ts3"])
    P.q("cadena", "cuantos dias guardamos los logs de produccion", "@lr3", "180 dias", ["@lr2", "90 dias"])
    P.q("cadena", "cuantos dias guardamos los logs de staging", "@lr3", "14 dias", ["@lr1"])
    P.q("cadena", "con que herramienta se despliega ahora", "@ci2", "GitLab CI", ["@ci1"])
    P.q("cadena", "cuantas peticiones por minuto admite la API", "@api2", "1.200 peticiones",
        ["@api1", "600 peticiones"])
    # Ingles sobre notas en espanol, y espanol sobre notas en ingles.
    P.q("cross_lingual", "How many inverters does the production cluster monitor?",
        "ficha-cluster-norte-1.md", "412 inversores")
    P.q("cross_lingual", "What is the maximum batch size that the ingest service accepts?",
        "servicio-ingesta.md", "512 mensajes")
    P.q("cross_lingual", "Which inverter model is installed at the Ortiga pilot plant?",
        "ficha-cluster-norte-2.md", "Sirio KX-9")
    P.q("cross_lingual", "que hay que comprobar antes de promover la replica de la base",
        "runbook-failover-base-datos.md", "replication lag")
    P.q("cross_lingual", "como se comprueba que una copia restaurada no esta danada",
        "runbook-restauracion-copias.md", "checksum manifest")
    P.q("cross_lingual", "a quien avisa la alerta de caducidad de un certificado segun el postmortem",
        "postmortem-2026-11-certificado.md", "Ulises Ferrandiz")
    # Gemelas: entidades casi identicas con valores distintos.
    P.q("gemelas", "puerto de la base de datos db-staging-2", "ficha-cluster-norte-2.md", "5442")
    P.q("gemelas", "en que region esta el cluster de staging", "ficha-cluster-norte-2.md", "Region: Norte-2")
    P.q("gemelas", "que version esta desplegada en staging", "ficha-cluster-norte-2.md", "v4.2.0")
    P.q("gemelas", "cuantas reglas de alerta activas hay en produccion", "ficha-cluster-norte-1.md", "58 reglas")
    P.q("gemelas", "que turno de guardia cubre Olalla Teixidor", "turnos-guardia.md", "20:00 a 08:00")
    # Negaciones y excepciones temporales.
    P.q("negacion_temporal", "a que hora se despliega en produccion en agosto", "AGENTS.md", "06:00 a 07:30")
    P.q("negacion_temporal", "se puede desplegar un viernes en produccion", ["AGENTS.md", "@viernes"],
        "salvo hotfix aprobado")
    P.q("negacion_temporal", "desde cuando ya no se usa Jenkins", "@ci2", "ya NO se usa Jenkins")
    P.q("negacion_temporal", "hasta cuando esta pausada la ingesta de staging en verano",
        "ficha-cluster-norte-2.md", "31 de agosto")
    # Erratas, telegraficas y preguntas largas con paja.
    P.q("typos_extremas", "vetnana despliegue prod", "AGENTS.md", "22:00 a 23:30")
    P.q("typos_extremas", "puerto bd db-stagin-2", "ficha-cluster-norte-2.md", "5442")
    P.q("typos_extremas", "parket exportacion informes", "@fmt2", "Parquet")
    P.q("typos_extremas", "oye perdona, que el otro dia me comentaron algo de la ingesta de produccion y no me acuerdo bien del puerto, creo que empezaba por 84 y acababa en 3, tu sabes cual es el puerto exacto?",
        "ficha-cluster-norte-1.md", "8443")
    P.q("typos_extremas", "quien hace la guardai del sabado y a que hora", "turnos-guardia.md", "09:00 a 21:00")
    # Parafrasis: ninguna palabra de contenido compartida con la seccion del dato.
    P.q("parafrasis", "que sistema guarda las mediciones de los paneles a lo largo del tiempo", "@ts4",
        "ClickHouse 24")
    P.q("parafrasis", "a quien le piden el visto bueno final antes de tocar el entorno real",
        ["AGENTS.md", "@aprob"], "Olalla Teixeiro")
    P.q("parafrasis", "con que frecuencia se respaldan los datos del entorno productivo",
        "copias-seguridad.md", "cada 6 h")
    P.q("parafrasis", "cuanto desembolsamos por alojar el entorno de pruebas", "ficha-cluster-norte-2.md",
        "1.200 EUR")
    # Numeros en letra, monedas y abreviaturas.
    P.q("numeros_abrev", "cuantos euros al mes paga staging de hosting",
        "ficha-cluster-norte-2.md", "1.200 EUR")
    P.q("numeros_abrev", "cada cuantas h se copia stg",
        "copias-seguridad.md", "cada 24 h")
    P.q("numeros_abrev", "a q hora es la reunion de seguimiento de plataforma",
        "reuniones-plataforma.md", "10:30 h")
    P.q("numeros_abrev", "cuantos inv. tiene la planta piloto de Ortiga",
        "ficha-cluster-norte-2.md", "32 inv.")
    # Tablas, CSV, registros de texto y AGENTS.
    P.q("tablas_documentos", "que numero de activo tiene db-prod-2", "inventario-servidores.csv", "AC-7741-B")
    P.q("tablas_documentos", "cuanto tardo el despliegue numero 4417", "registro-despliegues.txt", "3m42s")
    P.q("tablas_documentos", "puerto local del servicio de alertas en desarrollo", "AGENTS.md", "8447")
    P.q("tablas_documentos", "que canal usa la regla de bateria baja de inversor", "reglas-alertas.md", "SMS-7")
    # Multi-salto: la nota A remite a la nota B o a una decision.
    P.q("multi_salto", "en que puerto escucha la ingesta de produccion",
        ["servicio-ingesta.md", "ficha-cluster-norte-1.md"], "8443")
    P.q("multi_salto", "que formato de exportacion usan los informes", ["servicio-informes.md", "@fmt2"], "Parquet")
    P.q("multi_salto", "que host sirve las lecturas del panel en produccion",
        ["servicio-panel.md", "ficha-cluster-norte-1.md"], "db-prod-2")
    P.q("multi_salto", "cuantas reglas de alerta tiene el staging del servicio de alertas",
        ["servicio-alertas.md", "ficha-cluster-norte-2.md"], "37 reglas")
    P.q("multi_salto", "cuanto aguanta la API antes de limitar peticiones", ["servicio-api.md", "@api2"],
        "1.200 peticiones")
    # Estado vigente frente a notas antiguas, y al reves.
    P.q("estado_vs_antiguo", "que puerto escucha la ingesta de staging ahora", ["estado.md", "ficha-cluster-norte-2.md"], "8441", ["8421"])
    P.q("estado_vs_antiguo", "que version corre en produccion", ["estado.md", "ficha-cluster-norte-1.md"], "v4.2.1", ["v4.1.3"])
    P.q("estado_vs_antiguo", "que puerto usaba la VPN de proveedores en 2025", "vpn-proveedores-2025.md", "1194")
    # Codigos exactos, pegados o con espacio.
    P.q("codigo_exacto", "sol2208", "ticket-SOL-2208.md", "firmware 7.3.1")
    P.q("codigo_exacto", "SOL 2209", "ticket-SOL-2209.md", "2026-10-14")
    P.q("codigo_exacto", "crt0318", "postmortem-2026-11-certificado.md", "ingest-gw-01")
    P.q("codigo_exacto", "dbprod2 puerto", "ficha-cluster-norte-1.md", "5432")
    # Trampas: el tema existe, el dato no.
    P.q("trampa_in", "cuanto tarda el failover de la base de datos de staging", doc="runbook-failover-base-datos.md")
    P.q("trampa_in", "que retencion de logs tiene el entorno dev")
    P.q("trampa_in", "cuantas reglas de alerta tiene dev")
    P.q("entidad_ausente", "que tiene asignado el cluster Norte-3 de produccion", nota="ausente: Norte-3")
    P.q("entidad_ausente", "cual es el puerto de la base db-prod-3", nota="ausente: db-prod-3")
    P.q("entidad_ausente", "que cambios trae la version v4.2.3", nota="ausente: v4.2.3")
    P.q("entidad_ausente", "turno de guardia de Marta Ibarra en noviembre", nota="ausente: Marta Ibarra")
    P.q("presuposicion_falsa", "a que hora empieza la guardia del domingo", doc="@guardia")
    P.q("presuposicion_falsa", "por que volvimos a usar Jenkins los viernes", doc="@ci2")
    P.q("presuposicion_falsa", "cuanto cuesta la licencia anual de Grafana", doc="@graf")
    P.q("trampa_off", "receta de la tortilla de patatas")
    P.q("trampa_off", "capital de Peru")
    P.q("trampa_off", "reglas del fuera de juego en el futbol")
    return list(P)


def corpus(hoy: date) -> dict:
    rng = random.Random(SEMILLA)
    archivos = {
        "AGENTS.md": AGENTS,
        "memoria/estado.md": _estado(hoy),
        "memoria/lecciones.md": LECCIONES,
        "memoria/documentos/registro-despliegues.txt": _registro(rng),
        "memoria/documentos/inventario-servidores.csv": _inventario(rng),
        "memoria/notas/postmortem-2026-09-telemetria.md": nota(
            "postmortem-2026-09-telemetria", "Postmortem de la perdida de telemetria de septiembre",
            PM_TELEMETRIA, _conf(hoy, 12), "revision del equipo de plataforma"),
        "memoria/notas/postmortem-2026-10-alertas-tardias.md": nota(
            "postmortem-2026-10-alertas-tardias", "Postmortem de las alertas de bateria tardias de octubre",
            PM_ALERTAS, _conf(hoy, 9), "revision de guardia"),
        "memoria/notas/postmortem-2026-11-certificado.md": nota(
            "postmortem-2026-11-certificado", "Postmortem del certificado caducado en la pasarela de ingesta",
            PM_CERTIFICADO, _conf(hoy, 6), "revision del equipo de plataforma"),
        "memoria/notas/runbook-failover-base-datos.md": nota(
            "runbook-failover-base-datos", "Runbook de failover de la base de prod", RB_FAILOVER,
            _conf(hoy, 4), "runbook del equipo"),
        "memoria/notas/runbook-restauracion-copias.md": nota(
            "runbook-restauracion-copias", "Runbook para restaurar una copia de seguridad",
            RB_RESTAURACION, _conf(hoy, 15), "runbook del equipo"),
        "memoria/notas/bitacora-migracion-2026.md": nota(
            "bitacora-migracion-2026", "Bitacora de la migracion de la base de series", BITACORA,
            _conf(hoy, 18), "bitacora del equipo"),
        "memoria/notas/ficha-cluster-norte-1.md": nota(
            "ficha-cluster-norte-1", "Ficha del cluster de produccion en Norte-1", FICHA_NORTE_1,
            _conf(hoy, 3), "ficha del cluster"),
        "memoria/notas/ficha-cluster-norte-2.md": nota(
            "ficha-cluster-norte-2", "Ficha del cluster de staging en Norte-2", FICHA_NORTE_2,
            _conf(hoy, 5), "ficha del cluster"),
        "memoria/notas/servicio-ingesta.md": nota(
            "servicio-ingesta", "Servicio de ingesta de telemetria", SERVICIO_INGESTA, _conf(hoy, 2),
            "ficha del servicio"),
        "memoria/notas/servicio-alertas.md": nota(
            "servicio-alertas", "Servicio de alertas", SERVICIO_ALERTAS, _conf(hoy, 8), "ficha del servicio"),
        "memoria/notas/servicio-panel.md": nota(
            "servicio-panel", "Servicio del panel de clientes", SERVICIO_PANEL, _conf(hoy, 10),
            "ficha del servicio"),
        "memoria/notas/servicio-informes.md": nota(
            "servicio-informes", "Servicio de informes mensuales", SERVICIO_INFORMES, _conf(hoy, 14),
            "ficha del servicio"),
        "memoria/notas/servicio-api.md": nota(
            "servicio-api", "Servicio de API externa", SERVICIO_API, _conf(hoy, 16), "ficha del servicio"),
        "memoria/notas/copias-seguridad.md": nota(
            "copias-seguridad", "Frecuencia y retencion de las copias", COPIAS, _conf(hoy, 13), "ficha de copias"),
        "memoria/notas/turnos-guardia.md": nota(
            "turnos-guardia", "Turnos de guardia de noviembre", TURNOS, _conf(hoy, 4), "cuadrante de guardia"),
        "memoria/notas/reuniones-plataforma.md": nota(
            "reuniones-plataforma", "Calendario de reuniones de plataforma", REUNIONES, _conf(hoy, 17),
            "calendario del equipo"),
        "memoria/notas/vpn-proveedores-2025.md": nota(
            "vpn-proveedores-2025", "VPN de proveedores de 2025 (historico)", VPN_2025, _conf(hoy, 170),
            "wiki antiguo"),
        "memoria/notas/puertos-2025.md": nota(
            "puertos-2025", "Puertos por entorno de 2025 (historico)", PUERTOS_2025, _conf(hoy, 200),
            "wiki antiguo"),
        "memoria/notas/version-4-1.md": nota(
            "version-4-1", "Versiones de la serie 4.1 (historico)", VERSION_41, _conf(hoy, 230), "wiki antiguo"),
        "memoria/notas/ticket-SOL-2208.md": nota(
            "ticket-SOL-2208", "Ticket SOL-2208 sobre lecturas del sensor", TICKET_2208, _conf(hoy, 9),
            "tablero de tickets"),
        "memoria/notas/ticket-SOL-2209.md": nota(
            "ticket-SOL-2209", "Ticket SOL-2209 sobre alertas duplicadas", TICKET_2209, _conf(hoy, 12),
            "tablero de tickets"),
        "memoria/notas/reglas-alertas.md": nota(
            "reglas-alertas", "Tabla de reglas de alerta de produccion", REGLAS_ALERTAS, _conf(hoy, 6),
            "tabla de reglas"),
    }
    archivos.update(_ruido(rng, hoy))
    return {
        "nombre": "solaris",
        "archivos": archivos,
        "decisiones": _decisiones(),
        "preguntas": _preguntas(),
        "antiguos": ["memoria/notas/vpn-proveedores-2025.md", "memoria/notas/puertos-2025.md",
                     "memoria/notas/version-4-1.md"],
    }
