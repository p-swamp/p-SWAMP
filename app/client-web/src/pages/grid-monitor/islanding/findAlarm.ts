/** The fields an alarm is found by: kept narrow so the unit test needs no whole wire alarm. */
type Identified = { uuid: string }

/**
 * An alarm by id: in the list the socket sends (`live`: the commands act on
 * it), else, unless this is a replay (whose alarms are its own), in the live
 * grid's recorded history, read only. `null` when neither holds it.
 */
export function findAlarm<A extends Identified>(
  uuid: string | null,
  listed: readonly A[] | undefined,
  recorded: readonly A[],
  replay: boolean,
): { alarm: A; live: boolean } | null {
  if (!uuid) return null
  const inList = listed?.find((alarm) => alarm.uuid === uuid)
  if (inList) return { alarm: inList, live: true }
  if (replay) return null
  const old = recorded.find((alarm) => alarm.uuid === uuid)
  return old ? { alarm: old, live: false } : null
}
