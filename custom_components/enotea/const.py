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

# The two auxiliary reads on the 30 s cycle are refreshed on their own slower
# timers, because neither changes at charging speed:
#
#   /transactions/live  the app does not poll it at all (no pollingInterval on
#                       any call site; it refetches on mount/focus). Poll it
#                       while a session is actually running, otherwise cache.
#   /users/me           balance and payment method move on the scale of days.
#                       The app never polls it.
LIVE_SESSION_INTERVAL = timedelta(seconds=30)   # only while a session is active
# No session running: re-check once a minute. Not the 5-minute TTL /users/me
# uses, because a session started in the app must become visible promptly.
LIVE_SESSION_IDLE_TTL = timedelta(seconds=60)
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

# States in which a START_CHARGING command may be accepted.
#
# STATUS_FINISHING belongs here. After a STOP_CHARGING the charger reports
# "Finishing" while it winds the session down, and it stays there for a while.
# Requiring "Available" disabled the Start button for the whole of that window
# even though the app still offers Start, leaving the user unable to restart
# charging. "Finishing" means the socket is free, so starting is valid.
STARTABLE_STATES = frozenset({STATUS_AVAILABLE, STATUS_FINISHING})
# States in which a STOP_CHARGING command makes sense.
STOPPABLE_STATES = frozenset(
    {STATUS_CHARGING, STATUS_PREPARING, STATUS_SUSPENDED_CAR, STATUS_SUSPENDED_CHARGER}
)

# A statusReport older than this, combined with activeConnection False, means we
# treat the charger as offline regardless of the reported status.
STALE_STATUS_SECONDS = 60

# --- server error codes the app maps ---------------------------------------
ERR_NO_PAYMENT_METHOD = "NO_PAYMENT_METHOD"
ERR_RFID_ALREADY_USED = "RFID_ALREADY_USED"
