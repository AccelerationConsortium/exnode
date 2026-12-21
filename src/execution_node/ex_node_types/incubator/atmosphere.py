"""
Atmosphere telemetry classification (H-IN2)
> ExNodeFactory - Inheco Scila

The Scila reports its gas and water subsystem as short strings rather than
numbers, so "is this a fault?" is a vocabulary question, not a threshold one.
This module owns that vocabulary and nothing else: no I/O, no driver, no device
session. Keeping it separate is what lets the risky part -- deciding what counts
as an alarm -- be tested exhaustively without hardware.

Observed on the lab unit 2026-08-09, after Reset+Initialize (these reads are
refused before that, and they are asynchronous: the value arrives in the SiLA
ResponseEvent callback, not in the reply to the POST):

    CO2FlowStatus   "NOK"
    LiquidLevel     "Empty"
    Valves          {"H2O": "Opened", "CO2 Normal": "Opened", "CO2 Boost": "Closed"}

IMPORTANT LIMIT: only FAULT values have been observed. Nothing has yet shown
what this device reports when the gas and water are healthy. So the rule here is
"alarm on known-bad", not "alarm on anything not known-good" -- the latter would
turn every unseen-but-healthy word into a false alarm, and an alarm that cries
wolf gets ignored, which is worse than the silence H-IN2 is fixing.

The cost of that choice is the opposite error: an unrecognised FAULT word would
read as UNKNOWN rather than ALARM. That is why UNKNOWN is a distinct outcome and
is surfaced rather than folded into OK -- it is the signal that this vocabulary
needs extending, and it should be acted on, not ignored.
"""

from __future__ import annotations

from typing import Any

#: Outcome of classifying one reading.
OK = "ok"
ALARM = "alarm"
UNKNOWN = "unknown"

#: Values that mean the CO2 supply is not flowing. "NOK" is the device's own
#: negation of "OK" and is what the lab unit reported with the valves open.
CO2_FLOW_ALARM_VALUES = frozenset({"nok", "not ok", "error", "fault", "off"})
#: Values known to mean the CO2 supply is healthy.
CO2_FLOW_OK_VALUES = frozenset({"ok", "on", "flowing", "normal"})

#: Water reservoir states that need a human before humidity can be maintained.
LIQUID_LEVEL_ALARM_VALUES = frozenset({"empty", "low", "error", "fault"})
#: Reservoir states that need nobody.
LIQUID_LEVEL_OK_VALUES = frozenset({"ok", "full", "normal", "sufficient", "high"})

#: Valve positions are reported as Opened/Closed. Neither is a fault on its own:
#: a closed valve is correct when the setpoint is satisfied, and an open one is
#: correct when it is not. They are recorded for diagnosis -- an open H2O valve
#: beside an Empty reservoir is what tells you the device is *trying* -- but they
#: never raise an alarm by themselves.
VALVE_POSITIONS = frozenset({"opened", "open", "closed", "close"})


def _classify(value: str | None, ok_values: frozenset[str], alarm_values: frozenset[str]) -> str:
    if value is None:
        return UNKNOWN
    normalised = str(value).strip().lower()
    if not normalised:
        return UNKNOWN
    if normalised in alarm_values:
        return ALARM
    if normalised in ok_values:
        return OK
    return UNKNOWN


def classify_co2_flow(value: str | None) -> str:
    """OK / ALARM / UNKNOWN for a CO2FlowStatus reading."""
    return _classify(value, CO2_FLOW_OK_VALUES, CO2_FLOW_ALARM_VALUES)


def classify_liquid_level(value: str | None) -> str:
    """OK / ALARM / UNKNOWN for a LiquidLevel reading."""
    return _classify(value, LIQUID_LEVEL_OK_VALUES, LIQUID_LEVEL_ALARM_VALUES)


def evaluate_atmosphere(
    co2_flow: str | None = None,
    liquid_level: str | None = None,
    valves: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Fold the raw readings into telemetry plus a list of things a human must fix.

    Returns the readings verbatim alongside their classification, so a caller can
    always see what the device actually said rather than only this module's
    opinion of it. ``alarms`` is the actionable part and is empty when there is
    nothing to act on.
    """
    co2_state = classify_co2_flow(co2_flow)
    liquid_state = classify_liquid_level(liquid_level)

    alarms: list[str] = []
    if co2_state == ALARM:
        alarms.append(f"CO2 flow fault (reported {co2_flow!r})")
    if liquid_state == ALARM:
        alarms.append(f"water reservoir {liquid_level!r} — humidity cannot be maintained")

    unknown: list[str] = []
    if co2_state == UNKNOWN and co2_flow is not None:
        unknown.append(f"CO2FlowStatus={co2_flow!r}")
    if liquid_state == UNKNOWN and liquid_level is not None:
        unknown.append(f"LiquidLevel={liquid_level!r}")

    return {
        "co2_flow": co2_flow,
        "co2_flow_state": co2_state,
        "liquid_level": liquid_level,
        "liquid_level_state": liquid_state,
        "valves": dict(valves) if valves else None,
        "alarms": alarms,
        # Words this module does not recognise. Not a fault in itself, but the
        # only way the vocabulary above ever gets corrected, so it is reported
        # rather than swallowed.
        "unrecognised": unknown,
    }
