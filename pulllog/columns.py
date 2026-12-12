"""Log column names -> canonical columns and units.

A header cell looks like ``Engine Speed (rpm)``: a name and a unit. Each canonical column lists the
names it accepts and, per source unit, a converter into the canonical unit. The active profile can
add more names (``aliases``). Anything that doesn't match stays in the sample's ``extra`` jsonb
under its raw header.
"""
import re

from . import profile

PSI_TO_BAR = 0.0689475729
PSI_TO_KPA = 6.89475729


def _same(x):
    return x


def _f2c(x):
    return (x - 32) / 1.8


# canonical: (canonical unit, [accepted names], {source unit (lower-case): converter})
CANON = {
    "rpm":         ("rpm",   ["Engine Speed", "RPM"],            {"rpm": _same}),
    "pedal":       ("%",     ["Pedal Pos", "Accelerator Pedal"], {"%": _same}),
    "tps":         ("%",     ["TPS", "Throttle"],                {"%": _same}),
    "boost_bar":   ("bar",   ["Boost"],                          {"bar": _same, "psi": lambda v: v * PSI_TO_BAR,
                                                                  "kpa": lambda v: v / 100.0, "hpa": lambda v: v / 1000.0}),
    "map_kpa":     ("kPa",   ["MAP"],                            {"kpa": _same, "hpa": lambda v: v / 10.0, "psi": lambda v: v * PSI_TO_KPA}),
    "map_sp_kpa":  ("kPa",   ["MAP SP"],                         {"kpa": _same, "hpa": lambda v: v / 10.0}),
    "put_kpa":     ("kPa",   ["PUT"],                            {"kpa": _same, "hpa": lambda v: v / 10.0}),
    "put_sp_kpa":  ("kPa",   ["PUT SP"],                         {"kpa": _same, "hpa": lambda v: v / 10.0}),
    "amb_kpa":     ("kPa",   ["Ambient Press"],                  {"kpa": _same, "hpa": lambda v: v / 10.0,
                                                                  "psi": lambda v: v * PSI_TO_KPA}),
    "knock1":      ("deg",   ["Knock Cyl 1"],                    {"°": _same, "deg": _same}),
    "knock2":      ("deg",   ["Knock Cyl 2"],                    {"°": _same, "deg": _same}),
    "knock3":      ("deg",   ["Knock Cyl 3"],                    {"°": _same, "deg": _same}),
    "knock4":      ("deg",   ["Knock Cyl 4"],                    {"°": _same, "deg": _same}),
    "ign":         ("deg",   ["Ign Avg", "Ignition Timing"],     {"°": _same, "deg": _same}),
    "lambda":      ("l",     ["Lambda"],                         {"l": _same, "": _same}),
    "lambda_sp":   ("l",     ["Lambda SP"],                      {"l": _same, "": _same}),
    "iat":         ("degC",  ["IAT"],                            {"°c": _same, "c": _same, "°f": _f2c, "f": _f2c}),
    "tat":         ("degC",  ["Turbo Air Temp"],                 {"°c": _same, "c": _same, "°f": _f2c, "f": _f2c}),
    "coolant":     ("degC",  ["Coolant Temp"],                   {"°c": _same, "c": _same, "°f": _f2c, "f": _f2c}),
    "oil":         ("degC",  ["Oil Temp"],                       {"°c": _same, "c": _same, "°f": _f2c, "f": _f2c}),
    "amb_temp":    ("degC",  ["Ambient Temp"],                   {"°c": _same, "c": _same, "°f": _f2c, "f": _f2c}),
    "fp_mpi":      ("bar",   ["FP MPI"],                         {"bar": _same}),
    "fp_mpi_sp":   ("bar",   ["FP MPI SP"],                      {"bar": _same}),
    "fp_di":       ("bar",   ["FP DI"],                          {"bar": _same}),
    "fp_di_sp":    ("bar",   ["FP DI SP"],                       {"bar": _same}),
    "lpfp_duty":   ("%",     ["LPFP Duty"],                      {"%": _same}),
    "hpfp_eff":    ("%",     ["HPFP Eff Vol"],                   {"%": _same}),
    "inj_di_ms":   ("ms",    ["Inj PW DI"],                      {"ms": _same}),
    "inj_mpi_ms":  ("ms",    ["Inj PW MPI"],                     {"ms": _same}),
    "torque":      ("Nm",    ["Torque"],                         {"nm": _same}),
    "torque_req":  ("Nm",    ["Torque Req"],                     {"nm": _same}),
    "wg":          ("%",     ["Wastegate"],                      {"%": _same}),
    "wg_sp":       ("%",     ["Wastegate SP"],                   {"%": _same}),
    "gear":        ("",      ["Gear"],                           {"": _same}),
    "speed_kmh":   ("km/h",  ["Vehicle Speed"],                  {"km/hr": _same, "km/h": _same, "kph": _same, "mph": lambda v: v * 1.609344}),
    "airmass":     ("mg/stk", ["Airmass"],                       {"mg/stk": _same}),
    "airflow":     ("kg/h",  ["Airflow"],                        {"kg/hr": _same, "kg/h": _same, "g/s": lambda v: v * 3.6}),
    "stft":        ("%",     ["STFT"],                           {"%": _same}),
    "ltft":        ("%",     ["LTFT"],                           {"%": _same}),
    "turbo_speed": ("krpm",  ["Turbo Speed"],                    {"rpm": _same, "krpm": _same}),  # PID is x/163.84 = krpm
    "hp_calc":     ("hp",    ["Calc HP"],                        {"hp": _same}),
    "tq_calc":     ("Nm",    ["Calc TQ"],                        {"nm": _same}),
    "misfires":    ("",      ["Misfires"],                       {"": _same}),
    "battery_v":   ("V",     ["Battery Voltage"],                {"v": _same}),
    "eth":         ("%",     ["Eth Content"],                    {"%": _same}),
    "cam_int":     ("deg",   ["Int Cam Pos"],                    {"°": _same}),
    "cam_exh":     ("deg",   ["Exhaust Cam Pos"],                {"°": _same}),
    "gps_speed":   ("km/h",  ["GPS Speed"],                      {"": _same, "km/hr": _same}),
    "gps_lat":     ("deg",   ["GPS Latitude"],                   {"": _same}),
    "gps_lon":     ("deg",   ["GPS Longitude"],                  {"": _same}),
}

CANON_COLS = list(CANON)

def _names(prof):
    out = {}
    for col, (_unit, names, _conv) in CANON.items():
        for n in names:
            out[n.lower()] = col
    for col, names in (prof.get("aliases") or {}).items():
        if col not in CANON:
            raise ValueError(f"profile alias for unknown column '{col}'")
        for n in names:
            out[n.lower()] = col
    return out

HEADER_RE = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")


def split_header(cell):
    """'Engine Speed (rpm)' -> ('Engine Speed', 'rpm'); 'Time' -> ('Time', '')."""
    m = HEADER_RE.match(cell.strip())
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return cell.strip(), ""


def resolve(cell, prof=None):
    """Map a header cell to (canonical column, converter, None) or (None, None, reason or None)."""
    name, unit = split_header(cell)
    col = _names(prof or profile.active()).get(name.lower())
    if not col:
        return None, None, None
    conv = CANON[col][2].get(unit.lower())
    if conv is None:
        return None, None, f"{cell}: unit '{unit}' not known for {col}, kept raw"
    return col, conv, None


# DashDeck logger (DataHub.LOG_COLUMNS): header "time_ms,rpm,boost,...", no units.
# Units are already canonical there (kPa, bar, deg, Nm, %; knock negative = retard).
# Keys not listed here (afr, knockAvg, clutch*, *Dev, Haldex values, speed, cruise) go to `extra`.
DASH_MAP = {
    "rpm": "rpm", "boost": "boost_bar", "map": "map_kpa", "mapSp": "map_sp_kpa", "ambient": "amb_kpa",
    "iat": "iat", "coolant": "coolant", "oil": "oil",
    "knock1": "knock1", "knock2": "knock2", "knock3": "knock3", "knock4": "knock4", "timing": "ign",
    "wastegate": "wg", "put": "put_kpa", "putSp": "put_sp_kpa", "lambda": "lambda", "lambdaSp": "lambda_sp",
    "stft": "stft", "ltft": "ltft", "fpDi": "fp_di", "fpDiSp": "fp_di_sp", "fpMpi": "fp_mpi", "fpMpiSp": "fp_mpi_sp",
    "lpfpDuty": "lpfp_duty", "pedal": "pedal", "throttle": "tps", "ecuSpeed": "speed_kmh", "gear": "gear",
    "torque": "torque", "torqueReq": "torque_req", "battery": "battery_v",
}
