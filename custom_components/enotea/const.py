"""Constants for the enotea integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "enotea"
# The API host is mygrid's; "Enotea" is only the white-label app brand.
# Renaming the integration must never rewrite this hostname.
DEFAULT_BASE_URL = "https://backoffice.mygrid.services/api"

# Live state is polled. /chargers is the only call that carries socket status,
# power and meter values, so it sets the real update cadence.
#
# The app polls the same query every 15 s (disassembly of index.android.bundle:
# useGetChargersQuery({pollingInterval: 15000})). We stay at 30 s deliberately,
# to be a good citizen on a shared production API. Do not raise this to match
# the app without a reason: it doubles request volume for no new information.
DEFAULT_SCAN_INTERVAL = timedelta(seconds=30)
MIN_SCAN_INTERVAL = timedelta(seconds=15)

# /transactions/live follows the same 30 s cycle as /chargers, always -- not
# only while a session is running. It carries the only source of live power and
# session energy, and polling it unconditionally means a session started or
# stopped anywhere shows up within one cycle.
#
# (The app does not poll this endpoint at all; it refetches on screen focus.
# 30 s flat is deliberate here so Home Assistant never lags the app.)
LIVE_SESSION_INTERVAL = timedelta(seconds=30)

# /users/me is the only read that moved off the fast cycle: balance and payment
# method move on the scale of days, and the app never polls it.
USER_INFO_TTL = timedelta(minutes=15)

HISTORY_SCAN_INTERVAL = timedelta(minutes=15)

# Tariffs change rarely; cache them for an hour.
TARIFF_TTL = timedelta(hours=1)
# Lifetime energy needs a full history scan; refresh it every 6 hours.
LIFETIME_REFRESH = timedelta(hours=6)

# The API's meter counters are watt-hours; Home Assistant energy sensors report
# kWh. Verified live: meterValue 7182105.3 Wh is the app's 7182.1 kWh.
WH_PER_KWH = 1000.0

# The app allows 15 s for a command to take effect before giving up.
COMMAND_TIMEOUT = 15

# --- command types (proven from the app's Hermes bytecode) -------------------
CMD_START_CHARGING = "START_CHARGING"
CMD_STOP_CHARGING = "STOP_CHARGING"
CMD_SET_CABLE_LOCK = "SET_CABLE_LOCK"

# --- socket / charger status vocabulary (complete, from label_* constants) --
STATUS_AVAILABLE = "Available"
STATUS_CHARGING = "Charging"
STATUS_PREPARING = "Preparing"
STATUS_FINISHING = "Finishing"
STATUS_SUSPENDED_CAR = "SuspendedCAR"
STATUS_SUSPENDED_CHARGER = "SuspendedCHARGER"
STATUS_OFFLINE = "Offline"
STATUS_UNAVAILABLE = "Unavailable"
STATUS_ERROR = "Error"
STATUS_UNKNOWN = "Unknown"

SOCKET_STATUSES: tuple[str, ...] = (
    STATUS_AVAILABLE,
    STATUS_CHARGING,
    STATUS_PREPARING,
    STATUS_FINISHING,
    STATUS_SUSPENDED_CAR,
    STATUS_SUSPENDED_CHARGER,
    STATUS_OFFLINE,
    STATUS_UNAVAILABLE,
    STATUS_ERROR,
    STATUS_UNKNOWN,
)

# Button gating, derived from the app's own hook rather than guessed.
#
# The charger-details screen computes both flags from a single reading
# (`ChargerDetails` in index.android.bundle). Decompiled condition:
#
#   status in {Charging, SuspendedCAR}
#     canStop = status == Charging OR !hasPaymentMethod
#     canStart = false
#
#   status in {Preparing, Finishing}
#     canStart = !userId || !user.paymentMethodMandatory
#     canStop  = hasPaymentMethod
#
#   any other status (Available, SuspendedCHARGER, Offline, ...)
#     canStart = false, canStop = false
#
# The important consequence: **"Preparing" means waiting for a charge to start,
# not charging.** It is the state the socket sits in while the car is plugged in
# and the session has not begun — the app labels it "Warte auf Freigabe" and
# shows a Start button. An earlier version of this integration offered *Stop*
# there, which is exactly backwards: nothing is running to stop.
#
# "Finishing" is the mirror image: the app keeps Start available while the
# socket winds down, so Stop never leaves you stranded.

# States in which the app lets you start a session.
STARTABLE_STATES = frozenset({STATUS_PREPARING, STATUS_FINISHING})

# States in which the app lets you stop a session. Charging is the only state
# where a session is actually delivering energy.
STOPPABLE_STATES = frozenset({STATUS_CHARGING})

# SuspendedCAR would expose Stop too, but only when the account has no payment
# method. That needs the user record at button-availability time, which an
# availability property does not have; Charging alone covers every case where a
# stop is genuinely useful, and a payment problem surfaces as a clear refusal
# rather than a disabled button.

# A statusReport older than this, combined with activeConnection False, means we
# treat the charger as offline regardless of the reported status.
STALE_STATUS_SECONDS = 60

# --- server error codes the app maps ---------------------------------------
ERR_NO_PAYMENT_METHOD = "NO_PAYMENT_METHOD"
ERR_RFID_ALREADY_USED = "RFID_ALREADY_USED"
