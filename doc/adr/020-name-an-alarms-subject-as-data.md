# ADR-020: Name what an alarm is about as data, in an optional `subject`

- Status: Proposed
- Date: 2026-12-03

## Context

The grid monitor is getting one dashboard per module, and an alarm opens its
module's dashboard. The dashboard then has to show what the alarm is about: the
mode bank's mode, the line that tripped, the island that formed. Today an
`AlarmEvent` (`pswamp_models.common`) says that only in its `message`, as text
for a person (`"Mode 3 at 0.62 Hz, damping 2.1 %: excited, Alert."`). A view
that parses that text breaks whenever the wording changes.

The mode bank could instead list each mode's open `alarm_uuid` in its result,
and the server could join the two. But that joins a stream of alarms to a
stream of results, and an alarm can arrive before the result that names it.
Every other module that wants to say what its alarm is about would need a join
of its own.

[ADR-008](008-make-every-message-a-versioned-json-model.md) leaves open how a
message changes within a version. Pydantic ignores unknown fields, so an older
reader can read a message that has an extra optional field.

## Decision

We will add an optional field to `AlarmEvent`, within `v1`:
`subject: dict[str, str | int | float] | None = None`.

- The module that raises the alarm sets it on `init`, with keys it chooses
  and documents. The mode bank uses `{"mode_id": <int>}`. Later modules can
  use, for example, `{"branch": "<GridBranch.name>"}` for a line outage and
  `{"island": <index>}` for islanding.
- Whatever keeps the alarm list stores the subject of the `init` event. Later
  events (`not_critical`, operator actions) neither carry a subject nor erase
  the stored one. The grid monitor's wire `Alarm` carries the same field to
  the browser.
- The values are flat scalars, so the field stays easy to show, filter and
  record. A view that does not know a key ignores it.

## Consequences

- A dashboard opened from an alarm can select what the alarm is about without
  parsing text. The message stays what it is, one line for a person.
- `subject` is not typed per module. A key's spelling is a convention between a
  module and the views that read it, and no schema checks it. A module that
  renames a key breaks those views silently, so a key is documented beside the
  module's messages.
- A mode id is only meaningful within the run that numbered the modes. A view
  showing results that were recomputed later (an offline replay) has to match
  the mode another way, by frequency and damping.
- ADR-019 (alarm records in the recorder, proposed on branch
  `docs(adr)/recording-alarms-and-measurements`) adds `origin` to
  `AlarmEvent`. Both fields are optional within `v1`, and neither depends on
  the other. A recorded alarm keeps its subject.

## Alternatives considered

- **Parse the message.** This needs no change, but the text is meant for a
  person and changes freely.
- **List the open `alarm_uuid` per mode in `ModeBankResult`, and join the two
  in the server.** This leaves the contract alone, but each module needs its
  own join, and the join fails when the alarm arrives before the result.
- **A typed field per module (`mode_id: int | None`).** This is checked by the
  schema, but every module that names a subject would add a field to the
  shared model.
