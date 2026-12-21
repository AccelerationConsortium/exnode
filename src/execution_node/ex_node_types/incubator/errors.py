"""Incubator-specific exceptions."""


class IncubatorOperationalError(Exception):
    """Expected, user-correctable condition (e.g. another drawer open).

    The driver session stays connected; callers should show the message and allow retry.
    """


class IncubatorDeviceStateError(IncubatorOperationalError):
    """The instrument refused a command because its own state machine forbids it.

    Distinct from its parent so drivers can tell "the *device* is wedged" (a reset
    clears it) from "the *caller* asked for something invalid" (a reset would not,
    and firing one would be wrong). On the Scila this is the ``ScilaError: Command
    not allowed in this state`` family, which blocks drawer motion in both
    directions until the firmware state machine is reset.
    """


class DeviceConfigUnreadable(Exception):
    """The device row could not be read, so nothing is known about the device.

    Not the same as a row that configures nothing. That is an answer; this is
    the absence of one, and the two were indistinguishable while a failed read
    returned an empty configuration. A database refusing new connections then
    read as a device with no driver, and connect quietly fell back to the mock
    with the real reason logged at debug level.
    """
