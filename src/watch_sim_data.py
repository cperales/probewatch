# SPDX-License-Identifier: AGPL-3.0-or-later
"""Seeded response table for the watch simulator (`watch_sim.py`).

Data only: the text_format bodies (or responders) the model answers with, kept apart from the
protocol engine so `watch_sim.py` stays small. Grown by diffing against real captures; the
"Recording a finding" rules in AGENTS.md apply.
"""

from __future__ import annotations

from collections.abc import Callable

from xiaomi_protos import xiaomi_pb2

# What an unknown (type, subtype) answers: the watch's common "not implemented" status.
DEFAULT_RESPONSE = "status: 1"

# A responder builds a reply body (text_format) from the request, or None for no reply.
Responder = Callable[[xiaomi_pb2.Command], str | None]

# 2/39: the workout types the firmware supports (142 on 2.2.111). Firmware-defined, not user
# state, so it is worth modelling; the responder keeps the seed compact.
_WORKOUT_TYPES = (
    1,
    2,
    8,
    15,
    6,
    3,
    14,
    4,
    5,
    200,
    201,
    202,
    203,
    204,
    205,
    206,
    207,
    16,
    12,
    7,
    11,
    13,
    300,
    302,
    324,
    303,
    304,
    305,
    306,
    307,
    308,
    309,
    301,
    310,
    311,
    312,
    313,
    314,
    315,
    316,
    317,
    318,
    319,
    320,
    321,
    322,
    323,
    325,
    327,
    328,
    326,
    329,
    330,
    331,
    332,
    333,
    399,
    400,
    401,
    402,
    403,
    404,
    405,
    406,
    407,
    408,
    409,
    410,
    411,
    412,
    499,
    500,
    501,
    502,
    503,
    504,
    505,
    506,
    507,
    508,
    509,
    510,
    511,
    609,
    601,
    619,
    600,
    602,
    603,
    604,
    605,
    606,
    607,
    608,
    610,
    611,
    612,
    613,
    614,
    615,
    616,
    617,
    618,
    621,
    622,
    623,
    624,
    625,
    626,
    708,
    709,
    710,
    700,
    707,
    701,
    702,
    703,
    704,
    705,
    706,
    800,
    801,
    802,
    803,
    804,
    805,
    806,
    807,
    808,
    809,
    810,
    620,
    627,
    811,
    900,
    901,
    902,
    903,
    904,
    10000,
    10001,
    10002,
)


def _respond_workout_types(_cmd: xiaomi_pb2.Command) -> str:
    entries = " ".join(f"workoutType {{ type: {t} unknown2: 1 }}" for t in _WORKOUT_TYPES)
    return f"system {{ workoutTypes {{ {entries} unknown2: 1 }} }}"


# 2/53: the widget-part catalogue (69 entries, Spanish locale on this watch). A responder keeps
# the seed compact; the titles are locale/device state and will differ on another watch.
_WIDGET_PARTS = (
    (1, 2, 3089, "Estadísticas"),
    (2, 2, 3105, "Estadísticas"),
    (1, 2, 3090, "Pasos"),
    (1, 2, 3346, "Pasos"),
    (2, 2, 3106, "Pasos"),
    (2, 2, 3362, "Pasos"),
    (1, 2, 3091, "Calorías"),
    (1, 2, 3347, "Calorías"),
    (2, 2, 3107, "Calorías"),
    (2, 2, 3363, "Calorías"),
    (1, 2, 3093, "Movimiento"),
    (1, 2, 3349, "Movimiento"),
    (2, 2, 3109, "Movimiento"),
    (2, 2, 3365, "Movimiento"),
    (1, 2, 3092, "Levantado"),
    (1, 2, 3348, "Levantado"),
    (2, 2, 3108, "Levantado"),
    (2, 2, 3364, "Levantado"),
    (1, 3, 4113, "Ritmo cardíaco"),
    (1, 3, 4369, "Ritmo cardíaco"),
    (2, 3, 4130, "Ritmo cardíaco"),
    (2, 3, 4386, "Ritmo cardíaco"),
    (4, 3, 4162, "Ritmo cardíaco"),
    (1, 20, 7185, "SpO₂"),
    (1, 20, 7441, "SpO₂"),
    (2, 20, 7202, "SpO₂"),
    (2, 20, 7458, "SpO₂"),
    (4, 20, 7234, "SpO₂"),
    (1, 4, 6161, "Estrés"),
    (1, 4, 6417, "Estrés"),
    (2, 4, 6178, "Estrés"),
    (2, 4, 6434, "Estrés"),
    (4, 4, 6209, "Estrés"),
    (1, 6, 8209, "Sueño"),
    (1, 6, 8465, "Sueño"),
    (2, 6, 8225, "Sueño"),
    (2, 6, 8481, "Sueño"),
    (4, 6, 8257, "Sueño"),
    (1, 16, 2065, "Entrenamiento"),
    (1, 16, 2321, "Entrenamiento"),
    (2, 16, 2081, "Entrenamiento"),
    (2, 16, 2337, "Entrenamiento"),
    (1, 9, 18450, "Eventos"),
    (1, 9, 18706, "Eventos"),
    (2, 9, 18465, "Eventos"),
    (1, 13, 10257, "Tiempo"),
    (1, 13, 10513, "Tiempo"),
    (2, 13, 10273, "Tiempo"),
    (2, 13, 10529, "Tiempo"),
    (1, 18, 14353, "Música"),
    (1, 18, 14609, "Música"),
    (2, 18, 14369, "Música"),
    (2, 18, 14625, "Música"),
    (1, 23, 17, "Batería"),
    (1, 12, 17425, "Temporizador"),
    (2, 12, 17442, "Temporizador"),
    (1, 29, 24593, "Puntuación de Vitalidad"),
    (1, 29, 24849, "Puntuación de Vitalidad"),
    (2, 29, 24609, "Puntuación de Vitalidad"),
    (2, 29, 24865, "Puntuación de Vitalidad"),
    (4, 29, 24641, "Puntuación de Vitalidad"),
    (1, 7, 5137, "Respiración"),
    (1, 7, 5393, "Respiración"),
    (2, 7, 5153, "Respiración"),
    (2, 7, 5409, "Respiración"),
    (1, 11, 16401, "Cronómetro"),
    (1, 10, 25617, "Alarma"),
    (1, 5, 18, "Linterna"),
    (4, 19, 11330, "Alexa"),
)


# Four "Entrenamiento" parts carry an explicit `subType: 0`; the rest omit it.
_WIDGET_PARTS_SUBTYPE0 = {(1, 16, 2065), (1, 16, 2321), (2, 16, 2081), (2, 16, 2337)}


def _respond_widget_parts(_cmd: xiaomi_pb2.Command) -> str:
    parts = []
    for t, f, i, title in _WIDGET_PARTS:
        sub = " subType: 0" if (t, f, i) in _WIDGET_PARTS_SUBTYPE0 else ""
        parts.append(f'widgetPart {{ type: {t} function: {f} id: {i} title: "{title}"{sub} }}')
    return f"system {{ widgetParts {{ {' '.join(parts)} }} }}"


def _respond_misc_setting_get(cmd: xiaomi_pb2.Command) -> str | None:
    """2/14: the reply is a miscSettingSet-shaped snapshot that depends on `setting`."""
    setting = cmd.system.miscSettingGet.setting
    if setting == 1:
        return (
            "system { miscSettingSet { miscNotificationSettings { wakeScreen: 2"
            " onlyWhenPhoneLocked: 1 onlyWhenWorn: 1 } } }"
        )
    if setting == 2:
        return (
            "system { miscSettingSet { miscNotificationSettings { wakeScreen: 0"
            " onlyWhenPhoneLocked: 0 } dndSync { enabled: 0 } } }"
        )
    return DEFAULT_RESPONSE


# Seeded command responses, as text_format bodies (or responders) parsed into a Command whose
# type/subtype echo the request. Grown by diffing against real captures; unknown ids answer the
# default.
DEFAULT_RESPONSES: dict[tuple[int, int], str | Responder] = {
    # `lastCharge` was missing from commands-tested.md until a 2.2.111 capture (2026-11-30).
    (2, 1): (
        "system { power { battery { level: 98 state: 2"
        " lastCharge { state: 0 timestampSeconds: 1795905105 } } } }"
    ),
    (2, 2): (
        'system { deviceInfo { serialNumber: "SIM" firmware: "2.2.111"'
        ' unknown3: "(null)" model: "M2351W1" } }'
    ),
    (2, 14): _respond_misc_setting_get,  # payload-dependent: setting 1 vs 2
    (
        2,
        24,
    ): "system { raiseToWake { mode: 2 start { hour: 8 minute: 0 } end { hour: 22 minute: 0 } } }",
    # read calls verified live on 2.2.111 (2026-11-30)
    (8, 2): 'health { activityRequestFileIds: "" }',
    (8, 29): "health { workoutStatusWatchV2 { status: 0 } }",
    (8, 35): "health { vitalityScore { sevenDay: false dailyProgress: false } }",
    # from commands-tested.md; not re-sent live so the active watchface is left alone
    (4, 1): "watchface { ack: 1 }",
    (4, 4): "watchface {}",  # install status: empty, verified live 2026-11-30
    (8, 8): (
        "health { spo2 { allDayCapable: 1 mode: SPO2_MODE_OFF"
        " alarmLow { alarmLowEnabled: false alarmLowThreshold: 80 } } }"
    ),
    (8, 42): (
        "health { goalsConfig { currentGoals { id: 1 } currentGoals { id: 2 }"
        " currentGoals { id: 3 } supportedGoals { id: 1 } supportedGoals { id: 2 }"
        " supportedGoals { id: 3 } supportedGoals { id: 4 } } }"
    ),
    (2, 39): _respond_workout_types,  # firmware workout-type list (142 entries)
    # alarm layout, verified live 2026-11-30 (a snapshot of the current alarms)
    (17, 0): (
        "schedule { alarms { alarm { id: 1 alarmDetails { time { hour: 8 minute: 39 }"
        " repeatMode: 4 enabled: false smart: 2 } }"
        " alarm { id: 2 alarmDetails { time { hour: 12 minute: 30 }"
        " repeatMode: 0 enabled: false smart: 2 } }"
        " alarm { id: 0 alarmDetails { time { hour: 18 minute: 50 }"
        " repeatMode: 0 enabled: false smart: 2 } }"
        " maxAlarms: 10 unknown4: 1 } }"
    ),
    # device-state snapshots from the 2026-11-30 capture (differ with user config and locale)
    (4, 0): (
        'watchface { watchfaceList { watchface { id: "120917343714" name: "Swirl"'
        ' active: false canDelete: false unknown11: 0 } watchface { id: "120917343716"'
        ' name: "Dynamic data" active: false canDelete: false unknown11: 0 } watchface'
        ' { id: "120917343715" name: "Step space" active: true canDelete: false unknown11: 0 }'
        ' watchface { id: "120917344160" name: "Twilight" active: false canDelete: true'
        ' unknown6: 1 unknown11: 0 } watchface { id: "120917343665" name: "Light burst"'
        " active: false canDelete: true unknown6: 1 unknown11: 0 } watchface"
        ' { id: "120917399999" name: "Pip-Boy" active: false canDelete: true'
        " unknown6: 1 unknown11: 0 } } }"
    ),
    # the out-of-range times match the real watch; the HourMinute mapping is known-broken here
    (8, 12): (
        "health { standingReminder { enabled: true start { hour: 14 minute: 96 }"
        " end { hour: 14 minute: 96 } dnd: true dndStart { hour: 17 minute: 2 }"
        " dndEnd { hour: 160 minute: 30 } } }"
    ),
    (2, 51): (
        "system { widgetScreens { widgetScreen { id: 1 layout: 2 widgetPart { type: 2"
        ' function: 13 id: 10273 title: "Tiempo" appId: "" unknown7: "" } widgetPart'
        ' { type: 1 function: 6 id: 8465 title: "Sueño" appId: "" unknown7: "" } widgetPart'
        ' { type: 1 function: 16 id: 2321 title: "Correr al aire libre" subType: 1'
        ' appId: "" unknown7: "" } } widgetScreen { id: 2 layout: 1 widgetPart { type: 1'
        ' function: 3 id: 4113 title: "Ritmo cardíaco" appId: "" unknown7: "" } widgetPart'
        ' { type: 1 function: 20 id: 7441 title: "SpO₂" appId: "" unknown7: "" } widgetPart'
        ' { type: 1 function: 7 id: 5393 title: "Respiración" appId: "" unknown7: "" }'
        ' widgetPart { type: 1 function: 4 id: 6161 title: "Estrés" appId: "" unknown7: "" } }'
        " widgetScreen { id: 3 layout: 128 widgetPart { type: 4 function: 19 id: 11330"
        ' title: "Alexa" appId: "" unknown7: "" } } widgetScreen { id: 4 layout: 4'
        ' widgetPart { type: 1 function: 10 id: 25617 title: "Alarma" appId: "" unknown7: "" }'
        ' widgetPart { type: 1 function: 12 id: 17425 title: "Temporizador" appId: ""'
        ' unknown7: "" } widgetPart { type: 2 function: 18 id: 14625 title: "Música"'
        ' appId: "" unknown7: "" } } widgetsCapabilities { minWidgets: 1 maxWidgets: 4'
        " supportedLayoutStyles: 135 } } }"
    ),
    (2, 53): _respond_widget_parts,
    # write acknowledgements, from commands-tested.md (not re-sent to avoid side effects)
    (2, 15): "status: 0",
    (2, 18): "status: 0",
    (2, 19): "system {}",  # authorize-unlock status: empty, verified live 2026-12-01
    (17, 5): "schedule { ackId: 0 }",
}

# Commands the watch ACKs at transport level but does not answer (commands-tested.md).
# 2/25 (raise-to-wake set), 8/3 (past activity), 8/45 (starts the 8/47 stream, no reply),
# 17/6/17/16 (weekday info, alert/dismiss).
SILENT: set[tuple[int, int]] = {(2, 25), (8, 3), (8, 30), (8, 45), (17, 6), (17, 16)}
